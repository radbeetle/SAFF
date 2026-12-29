"""Publicly reproducible LE/SE conversion and annotation-preservation suite.

Uses only the synthetic fixtures generated from project-owned reference data
by ``tools/build_synthetic_fixtures.py``. No third-party animation pack or
private qualification corpus is required.
"""
from __future__ import annotations

import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from Generalized import api
from Generalized.annotation_editor import AnnotationEditRules, edit_hkx, scan_hkx
from Generalized.hkx_format import detect_hkx_format
from Generalized.profile import EXPECTED_TOOL_HASHES, VANILLA95_SKELETON_SHA256, default_profile
from Generalized.tests._public import fixture, java_unpack, load_manifest, sha256


class FixtureIntegrityTests(unittest.TestCase):
    def test_manifest_hashes_match_committed_fixtures(self):
        manifest = load_manifest()
        self.assertEqual(len(manifest["fixtures"]), 8)
        for row in manifest["fixtures"]:
            path = fixture(row["name"])
            self.assertTrue(path.is_file(), path)
            self.assertEqual(sha256(path), row["sha256"], row["name"])

    def test_fixture_formats_are_le_and_se(self):
        manifest = load_manifest()
        for row in manifest["fixtures"]:
            info = detect_hkx_format(fixture(row["name"]))
            expected = "skyrim_le" if row["platform"] == "win32" else "skyrim_se"
            self.assertTrue(info.readable, row["name"])
            self.assertEqual(info.format_id, expected, row["name"])
            self.assertEqual(info.contents_version, "hk_2010.2.0-r1")


class ConversionAndAnnotationTests(unittest.TestCase):
    def test_all_synthetic_fixtures_convert_with_exact_annotation_preservation(self):
        manifest = load_manifest()
        with tempfile.TemporaryDirectory(prefix="saff-public-convert-") as temp:
            root = Path(temp)
            for index, row in enumerate(manifest["fixtures"]):
                with self.subTest(fixture=row["name"]):
                    src = fixture(row["name"])
                    out = root / f"out_{index}"
                    work = root / f"work_{index}"
                    inspect_dir = root / f"inspect_{index}"
                    inspection = api.inspect_source(src, inspect_dir)
                    self.assertEqual(inspection.status.value, "COMPATIBLE", inspection.reasons)
                    result = api.convert_human(src, out, work_root=work)
                    self.assertTrue(result.success, (row["name"], result.errors))
                    self.assertEqual(result.status, "converted")
                    self.assertEqual(result.output_timing["tracks"], 95)
                    retarget = result.provenance["retarget"]
                    self.assertEqual(retarget["annotation_policy"],
                                     "preserve_all_timed_events_on_root_track_v1")
                    summary = retarget["annotation_summary"]
                    self.assertEqual(summary["source_event_count"], len(row["expected_events"]))
                    self.assertEqual(summary["emitted_event_count"], len(row["expected_events"]))
                    self.assertEqual(summary["target_track_index"], 0)

                    # Independent decode with HKXPack CLI (not SAFF's validation path).
                    xml_path = java_unpack(Path(result.output_path), root / f"unpacked_{index}.xml")
                    anim = ET.parse(xml_path).getroot().find(
                        ".//hkobject[@class='hkaSplineCompressedAnimation']")
                    self.assertIsNotNone(anim)
                    self.assertEqual(anim.findtext("hkparam[@name='numberOfTransformTracks']"), "95")
                    tracks = anim.find("hkparam[@name='annotationTracks']").findall("hkobject")
                    self.assertEqual(len(tracks), 95)
                    self.assertFalse(any((t.findtext("hkparam[@name='trackName']") or "").strip()
                                         for t in tracks))
                    actual = []
                    for ev in tracks[0].find("hkparam[@name='annotations']"):
                        actual.append((float(ev.findtext("hkparam[@name='time']")),
                                       ev.findtext("hkparam[@name='text']")))
                    # Stable sort by time only; equal-timestamp source order is preserved.
                    expected = [(float(e["time"]), e["text"])
                                for e in sorted(row["expected_events"], key=lambda e: float(e["time"]))]
                    self.assertEqual(len(actual), len(expected))
                    for got, want in zip(actual, expected):
                        self.assertEqual(got[1], want[1])
                        self.assertLessEqual(abs(got[0] - want[0]),
                                             max(1e-6, abs(want[0]) * 2e-7))
                    for track in tracks[1:]:
                        self.assertEqual(track.find("hkparam[@name='annotations']").get("numelements"), "0")

    def test_le_and_se_equivalent_fixtures_produce_identical_output(self):
        with tempfile.TemporaryDirectory(prefix="saff-public-le-se-") as temp:
            root = Path(temp)
            for profile in ("anon97_rich", "anon97_clean", "named99_rich", "named99_clean"):
                with self.subTest(profile=profile):
                    le = api.convert_human(fixture(f"le_{profile}"),
                                           root / f"le_{profile}", work_root=root / f"wle_{profile}")
                    se = api.convert_human(fixture(f"se_{profile}"),
                                           root / f"se_{profile}", work_root=root / f"wse_{profile}")
                    self.assertTrue(le.success, le.errors)
                    self.assertTrue(se.success, se.errors)
                    self.assertEqual(sha256(Path(le.output_path)), sha256(Path(se.output_path)))

    def test_annotation_edit_at_conversion_time_and_on_fo4_hkx(self):
        src = fixture("le_anon97_rich")
        rules = AnnotationEditRules(find="Synthetic", replace="Generic")
        with tempfile.TemporaryDirectory(prefix="saff-public-edit-") as temp:
            root = Path(temp)
            conv = api.convert_human(src, root / "converted", work_root=root / "conv_work",
                                     annotation_edit=rules.to_dict())
            self.assertTrue(conv.success, conv.errors)
            conv_events = conv.provenance["retarget"]["emitted_annotations"]
            self.assertEqual(len(conv_events), 6)
            self.assertEqual(conv_events[0]["text"], "Generic.Start")
            # Payload after the first dot is preserved; the dotted prefix is not event-name text.
            self.assertEqual(conv_events[1]["text"], "UnmappedTrack.Synthetic.0x2C90004")
            self.assertEqual(conv_events[2]["text"], "Generic.Event.arg,1,0")
            self.assertEqual(conv_events[3]["text"], "Generic.Event.arg,1,0")
            self.assertEqual(conv_events[4]["text"], "Generic.DupAtTime")
            self.assertEqual(conv_events[5]["text"], "Generic.End")

            edited = root / "converted" / "edited.hkx"
            edit_hkx(Path(conv.output_path), edited, rules, work_root=root / "edit_work")
            scan = scan_hkx(edited, work_root=root / "scan_work")
            self.assertEqual([e["text"] for e in scan["events"]],
                             [e["text"] for e in conv_events])

    def test_annotation_editor_preserves_payloads_and_never_overwrites(self):
        src = fixture("se_named99_rich")
        before = sha256(src)
        with tempfile.TemporaryDirectory(prefix="saff-public-editor-") as temp:
            root = Path(temp)
            scan = scan_hkx(src, work_root=root / "scan")
            destination = root / "edited" / "out.hkx"
            rules = AnnotationEditRules(find="Synthetic", replace="Renamed")
            edit_hkx(src, destination, rules, work_root=root / "work")
            after = scan_hkx(destination, work_root=root / "after")
            self.assertEqual(sha256(src), before)
            self.assertEqual(len(after["events"]), len(scan["events"]))
            self.assertEqual([e["time"] for e in after["events"]],
                             [e["time"] for e in scan["events"]])
            for old, new in zip(scan["events"], after["events"]):
                self.assertEqual(old["text"][old["text"].find("."):],
                                 new["text"][new["text"].find("."):])
            with self.assertRaises(FileExistsError):
                edit_hkx(src, destination, rules, work_root=root / "work2")


class PortabilityTests(unittest.TestCase):
    def test_pinned_tool_hashes_match_public_production_files(self):
        for name, expected in EXPECTED_TOOL_HASHES.items():
            path = Path(__file__).resolve().parents[1] / "m3" / "tools" / name
            self.assertTrue(path.is_file(), path)
            self.assertEqual(sha256(path), expected, name)
        vanilla = Path(__file__).resolve().parents[1] / "vanilla95" / "fo4_vanilla95.xml"
        self.assertEqual(sha256(vanilla), VANILLA95_SKELETON_SHA256)

    def test_public_source_has_no_private_paths_or_zex_sos_assets(self):
        repo = Path(__file__).resolve().parents[2]
        import re
        forbidden_patterns = (re.compile(r"[A-Za-z]:[\\/]Users[\\/]"),
                              re.compile(r"[A-Za-z]:[\\/]SSE Mods"),
                              re.compile(r"[A-Za-z]:[\\/]SteamLibrary"))
        for path in (repo / "Generalized").rglob("*.py"):
            if "tests" in path.parts:
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
            for pattern in forbidden_patterns:
                self.assertIsNone(pattern.search(text), f"{path}: {pattern.pattern}")
        for name in ("zex.py", "zex_data", "SOSSkeleton.xml", "fo4_skeleton.xml",
                     "idle.xml", "t-pose-HU-M1.hkx", "hkxpack-core.jar"):
            self.assertFalse((repo / "Generalized" / "m3" / name).exists(), name)

    def test_public_profile_is_standard95_only(self):
        profile = default_profile()
        self.assertEqual(profile.target, "standard")
        self.assertEqual(profile.layout_id, "internal_standard95")
        self.assertEqual(profile.annotation_policy, "preserve_all_timed_events_on_root_track_v1")
        self.assertFalse(profile.vanilla95_only is False)
        with self.assertRaises(ValueError):
            default_profile("zex")
        with self.assertRaises(ValueError):
            default_profile(source="sos")


if __name__ == "__main__":
    unittest.main()
