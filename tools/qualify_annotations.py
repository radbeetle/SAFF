"""Public annotation-preservation qualification harness.

Runs SAFF conversions on the committed synthetic LE/SE fixtures, independently
unpacks every output with the pinned upstream HKXPack CLI, and compares emitted
timed events against the fixture manifest.  No private qualification corpus or
third-party animation is read.

Usage:
    python -B tools/qualify_annotations.py [--out OUTPUT_JSON]
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from Generalized import api  # noqa: E402
from Generalized.tests._public import fixture, java_unpack, load_manifest, sha256  # noqa: E402


def unpack_events(xml_path: Path) -> tuple[list[dict], int]:
    anim = ET.parse(xml_path).getroot().find(
        ".//hkobject[@class='hkaSplineCompressedAnimation']")
    if anim is None:
        raise RuntimeError("independent decode: no hkaSplineCompressedAnimation")
    tracks = anim.find("hkparam[@name='annotationTracks']").findall("hkobject")
    events = []
    for index, track in enumerate(tracks):
        entries = track.find("hkparam[@name='annotations']")
        for ev in (entries if entries is not None else []):
            events.append({
                "index": index,
                "time": float(ev.findtext("hkparam[@name='time']") or 0),
                "text": ev.findtext("hkparam[@name='text']") or "",
            })
    return events, len(tracks)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=None,
                        help="Optional path for the JSON report (default: temporary file)")
    args = parser.parse_args()
    manifest = load_manifest()
    cases = []
    with tempfile.TemporaryDirectory(prefix="saff-public-annotation-qual-") as temp:
        root = Path(temp)
        for index, row in enumerate(manifest["fixtures"]):
            src = fixture(row["name"])
            result = api.convert_human(src, root / f"out_{index}",
                                       work_root=root / f"work_{index}")
            expected = [(float(e["time"]), e["text"])
                        for e in sorted(row["expected_events"], key=lambda e: float(e["time"]))]
            checks = {
                "conversion_success": bool(result.success),
                "standard95_output": result.success and result.output_timing["tracks"] == 95,
                "manifest_policy": (result.provenance.get("retarget", {}).get("annotation_policy")
                                    == "preserve_all_timed_events_on_root_track_v1"),
                "emitted_count": len(expected),
            }
            actual = []
            if result.success:
                xml_path = java_unpack(Path(result.output_path), root / f"unpacked_{index}.xml")
                events, track_count = unpack_events(xml_path)
                actual = [(e["time"], e["text"]) for e in events]
                checks["independent_track_count"] = track_count == 95
                checks["all_events_on_root_track"] = all(e["index"] == 0 for e in events)
                checks["event_count"] = len(actual) == len(expected)
                checks["event_text_and_order"] = (
                    [a[1] for a in actual] == [e[1] for e in expected])
                checks["event_timing"] = (
                    len(actual) == len(expected) and all(
                        abs(a[0] - e[0]) <= max(1e-6, abs(e[0]) * 2e-7)
                        for a, e in zip(actual, expected)))
            passed = bool(result.success) and all(
                v for k, v in checks.items() if isinstance(v, bool))
            cases.append({
                "fixture": row["name"],
                "platform": row["platform"],
                "profile": row["profile"],
                "source_sha256": sha256(src),
                "output_sha256": result.output_sha256,
                "checks": checks,
                "expected_events": [{"time": t, "text": text} for t, text in expected],
                "actual_events": [{"time": t, "text": text} for t, text in actual],
                "passed": passed,
            })
    report = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "scope": "public synthetic fixtures; no third-party animation corpus",
        "case_count": len(cases),
        "passed_count": sum(1 for c in cases if c["passed"]),
        "cases": cases,
        "passed": all(c["passed"] for c in cases),
    }
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n",
                            encoding="utf-8")
        print("report:", args.out)
    print(f"annotation preservation: {report['passed_count']}/{report['case_count']} PASS")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
