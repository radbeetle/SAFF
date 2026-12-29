"""Public packaged-SAFF qualification harness.

Run from the SAFF repository root after building a candidate:
    python -B tools/qualify_packaged.py --release-dir release_publication

Extracts the release ZIP into a clean temporary directory and exercises the
packaged executable there: hidden selftest scenarios, portable layout and
documentation checks, default Logs/ creation from a different working
directory, About document access, direct conversion workers with renamed
annotations (LE and SE), independent HKXPack pack/unpack verification, EXE
version/icon resources, Qt minimization, library replacement accessibility and
the source-tree/ZIP provenance audits.
"""
from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from Generalized.gui.branding import FULL_PRODUCT_NAME  # noqa: E402
from Generalized.profile import EXPECTED_EFFECTIVE_SETTINGS, resolve_java  # noqa: E402
from tools import audit_package  # noqa: E402

REQUIRED_DOCS = (
    "Documentation/CHANGELOG.md",
    "Documentation/CORRESPONDING_SOURCE.md",
    "Documentation/NEXUS_PERMISSIONS.md",
    "Documentation/THIRD_PARTY_NOTICES.md",
    "Documentation/AI_DISCLOSURE.md",
    "Documentation/notices/README.md",
)


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run_selftest(exe: Path, report: Path, scenario: str, fixture_dir: Path,
                 artifact_dir: Path, cwd: Path | None = None) -> dict:
    env = os.environ.copy()
    env["SAFF_SELFTEST_FIXTURE_DIR"] = str(fixture_dir)
    env["SAFF_SELFTEST_ARTIFACT_DIR"] = str(artifact_dir)
    proc = subprocess.run(
        [str(exe), "--selftest", str(report), scenario],
        capture_output=True, text=True, env=env, timeout=600,
        cwd=str(cwd) if cwd else None,
    )
    if proc.returncode != 0 or not report.is_file():
        raise RuntimeError(f"selftest {scenario} failed: exit={proc.returncode} stderr={proc.stderr[-400:]}")
    return json.loads(report.read_text(encoding="utf-8"))


def conversion_worker_check(exe: Path, app_dir: Path, fixture: Path, work: Path) -> dict:
    jar = app_dir / "_internal" / "Generalized" / "m3" / "tools" / "hkxpack-cli.jar"
    java = resolve_java()
    temp_dir = work / "temp"
    temp_dir.mkdir(exist_ok=True)
    staged = work / fixture.name
    shutil.copy2(fixture, staged)
    xml_out = work / (fixture.stem + "_generated.xml")
    job_file = work / "converter_job.json"
    job_file.write_text(json.dumps({
        "tool_dir": str(app_dir / "_internal" / "Generalized" / "m3" / "tools"),
        "temp_dir": str(temp_dir),
        "source_hash": sha256_file(staged),
        "input": str(staged),
        "output": str(xml_out),
        "config": EXPECTED_EFFECTIVE_SETTINGS,
        "annotation_edit": {"find": "Synthetic", "replace": "Generic"},
    }, indent=2), encoding="utf-8")
    proc = subprocess.run(
        [str(exe), "--conversion-worker", str(job_file)],
        capture_output=True, text=True, timeout=600, cwd=str(work),
    )
    result_file = work / "converter_result.json"
    if proc.returncode != 0 or not result_file.is_file():
        raise RuntimeError(f"conversion-worker failed for {fixture.name}: {proc.returncode} {proc.stderr[-400:]}")
    result = json.loads(result_file.read_text(encoding="utf-8"))
    if not result.get("success") or not xml_out.is_file():
        raise RuntimeError(f"conversion-worker did not succeed for {fixture.name}: {result.get('error')}")

    env = os.environ.copy()
    env["JAVA_TOOL_OPTIONS"] = "-Xms64m -Xmx512m"
    pack = subprocess.run([str(java), "-jar", str(jar), "pack", str(xml_out)],
                          capture_output=True, text=True, env=env, timeout=300)
    packed = xml_out.with_suffix(".hkx")
    if pack.returncode != 0 or not packed.is_file():
        raise RuntimeError(f"packaged HKXPack pack failed: {pack.stdout[-300:]} {pack.stderr[-300:]}")
    unpack_xml = work / (fixture.stem + "_unpacked.xml")
    unpack = subprocess.run([str(java), "-jar", str(jar), "unpack", str(packed), "-o", str(unpack_xml)],
                            capture_output=True, text=True, env=env, timeout=300)
    if unpack.returncode != 0 or not unpack_xml.is_file():
        raise RuntimeError(f"packaged HKXPack unpack failed: {unpack.stdout[-300:]} {unpack.stderr[-300:]}")

    root = ET.parse(unpack_xml).getroot()
    anim = root.find(".//hkobject[@class='hkaSplineCompressedAnimation']")
    if anim is None:
        raise RuntimeError(f"independent decode of {fixture.name}: no hkaSplineCompressedAnimation")
    annotation_tracks = anim.find("hkparam[@name='annotationTracks']")
    events = []
    for index, track in enumerate(annotation_tracks.findall("hkobject") if annotation_tracks is not None else []):
        for event in track.findall("hkparam[@name='annotations']/hkobject"):
            events.append({
                "index": index,
                "text": event.findtext("hkparam[@name='text']") or "",
                "time": event.findtext("hkparam[@name='time']"),
            })
    num_tracks = anim.findtext("hkparam[@name='numTracks']")
    manifest = result.get("manifest") or {}
    annotation_summary = manifest.get("annotation_summary") or result.get("annotation_summary") or {}
    return {
        "fixture": fixture.name,
        "worker_success": result["success"],
        "output_tracks": int(num_tracks) if num_tracks else len(annotation_tracks.findall("hkobject") if annotation_tracks is not None else []),
        "generated_xml_sha256": sha256_file(xml_out),
        "packed_hkx_sha256": sha256_file(packed),
        "unpacked_events": events,
        "annotation_policy": annotation_summary.get("policy"),
    }


def version_resource(exe: Path) -> dict:
    size = ctypes.windll.version.GetFileVersionInfoSizeW(str(exe), None)
    buf = ctypes.create_string_buffer(size)
    ctypes.windll.version.GetFileVersionInfoW(str(exe), None, size, buf)
    val = ctypes.c_void_p()
    ln = ctypes.c_uint()
    out = {}
    for key in ("FileVersion", "ProductVersion", "ProductName", "FileDescription",
                "CompanyName", "LegalCopyright", "InternalName", "OriginalFilename"):
        ctypes.windll.version.VerQueryValueW(buf, "\\StringFileInfo\\040904B0\\" + key,
                                             ctypes.byref(val), ctypes.byref(ln))
        out[key] = ctypes.wstring_at(val.value) if val.value else None
    large, small = ctypes.c_void_p(), ctypes.c_void_p()
    count = ctypes.windll.shell32.ExtractIconExW(str(exe), 0, ctypes.byref(large), ctypes.byref(small), 1)
    if large.value:
        ctypes.windll.user32.DestroyIcon(large)
    if small.value:
        ctypes.windll.user32.DestroyIcon(small)
    out["icon_resource_count"] = count
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release-dir", type=Path, default=REPO / "release_final")
    args = parser.parse_args()
    release = args.release_dir.resolve()
    zip_path = release / "SAFF.zip"
    fixture_dir = REPO / "fixtures" / "synthetic"
    qual_dir = release / "qualification"
    artifact_dir = release / "screenshots"
    qual_dir.mkdir(parents=True, exist_ok=True)
    artifact_dir.mkdir(parents=True, exist_ok=True)
    failures: list[str] = []

    if not zip_path.is_file():
        print(f"ERROR: missing packaged ZIP: {zip_path}", file=sys.stderr)
        return 2

    with zipfile.ZipFile(zip_path) as archive:
        bad_member = archive.testzip()
        names = [info.filename for info in archive.infolist() if not info.is_dir()]
    if bad_member is not None:
        failures.append(f"corrupt ZIP member: {bad_member}")
    if any(not n.startswith("SAFF/") for n in names):
        failures.append("ZIP does not extract into a single SAFF/ root")
    if any(n.startswith("SAFF/Logs/") or n.lower().endswith(".log") for n in names):
        failures.append("ZIP contains generated log files")

    with tempfile.TemporaryDirectory(prefix="saff-qualify-packaged-") as tmp:
        temp_root = Path(tmp)
        extract_root = temp_root / "extract"
        extract_root.mkdir()
        with zipfile.ZipFile(zip_path) as archive:
            archive.extractall(extract_root)
        app_dir = extract_root / "SAFF"
        exe = app_dir / "SAFF.exe"
        if not exe.is_file():
            print(f"ERROR: extracted ZIP has no SAFF/SAFF.exe", file=sys.stderr)
            return 2
        top_entries = sorted(p.name for p in app_dir.iterdir())
        docs_entries = sorted(p.name for p in (app_dir / "Documentation").iterdir()) if (app_dir / "Documentation").is_dir() else []
        notices_dir = app_dir / "Documentation" / "notices"
        notice_count = sum(1 for p in notices_dir.rglob("*") if p.is_file()) if notices_dir.is_dir() else 0
        license_files = sorted(p.name for p in app_dir.iterdir() if p.name in ("LICENSE", "LICENSE.DRAFT.md"))
        missing_docs = [d for d in REQUIRED_DOCS if not (app_dir / d).is_file()]
        if missing_docs:
            failures.append(f"missing packaged docs: {missing_docs}")
        if license_files != ["LICENSE"]:
            failures.append(f"expected only active root LICENSE, found {license_files}")
        license_sha = sha256_file(app_dir / "LICENSE") if (app_dir / "LICENSE").is_file() else None
        if license_sha != sha256_file(REPO / "LICENSE"):
            failures.append(f"packaged LICENSE hash differs from active source LICENSE: {license_sha}")
        obsolete_license_markers = (
            "LICENSE.DRAFT", "DRAFT FOR FINAL OWNER REVIEW", "STATUS: DRAFT",
            "custom license is pending", "license is not yet active", "not yet active",
        )
        obsolete_hits = []
        for doc in sorted(app_dir.rglob("*")):
            if not doc.is_file() or doc.suffix.lower() not in (".md", ".txt"):
                continue
            text = doc.read_text(encoding="utf-8", errors="ignore")
            for marker in obsolete_license_markers:
                if marker in text:
                    obsolete_hits.append({"file": doc.relative_to(app_dir).as_posix(), "marker": marker})
        if obsolete_hits:
            failures.append(f"obsolete draft-license references in package: {obsolete_hits}")
        if notice_count != 58:
            failures.append(f"expected 58 notice files under Documentation/notices, found {notice_count}")
        if (app_dir / "_internal" / "notices").exists():
            failures.append("duplicate notices tree exists under _internal/notices")
        if "Logs" in top_entries:
            failures.append("fresh extraction unexpectedly contains Logs/")
        for required_top in ("SAFF.exe", "README.md", "Documentation", "_internal"):
            if required_top not in top_entries:
                failures.append(f"missing root entry: {required_top}")

        identity = json.loads((app_dir / "_internal" / "build_identity.json").read_text(encoding="utf-8"))
        if identity.get("distribution_layout") != "portable-v2":
            failures.append(f"unexpected distribution_layout: {identity.get('distribution_layout')}")
        if identity.get("license_file") != "LICENSE":
            failures.append(f"build identity license_file is not active LICENSE: {identity.get('license_file')}")
        vr = version_resource(exe)
        if vr["FileVersion"] != "1.0.0" or vr["ProductVersion"] != "1.0.0":
            failures.append("EXE version resource is not 1.0.0")
        if vr["ProductName"] != "SAFF" or vr["CompanyName"] != "radbeetle":
            failures.append("EXE product/company metadata mismatch")
        if vr["icon_resource_count"] < 1:
            failures.append("EXE icon resource missing")

        selftests = {}
        for scenario in ("worker", "startup", "public_packaged"):
            report = qual_dir / f"{scenario}.json"
            selftests[scenario] = run_selftest(exe, report, scenario, fixture_dir, artifact_dir)
            if selftests[scenario].get("error"):
                failures.append(f"selftest {scenario}: {selftests[scenario]['error']}")
            if selftests[scenario].get("executable_sha256") != identity["exe_sha256"]:
                failures.append(f"selftest {scenario}: EXE hash mismatch with build identity")

        startup = selftests["startup"]["startup"]
        if startup["window_title"] != FULL_PRODUCT_NAME:
            failures.append(f"startup window title mismatch: {startup['window_title']!r}")
        if startup.get("native_window_title") != FULL_PRODUCT_NAME:
            failures.append(f"startup native window title mismatch: {startup.get('native_window_title')!r}")
        if startup.get("application_display_name") != "":
            failures.append(f"startup applicationDisplayName not empty: {startup.get('application_display_name')!r}")
        if not startup["credit_matches_brand"] or startup["about_dialog"]["illustration_null"]:
            failures.append("startup branding/About illustration check failed")
        license_doc = Path(startup["about_dialog"]["license_document"])
        credits_doc = Path(startup["about_dialog"]["credits_document"])
        if not startup["about_dialog"]["license_document_exists"] or license_doc != (app_dir / "LICENSE").resolve():
            failures.append(f"About license document not resolved to active root LICENSE: {license_doc}")
        if not startup["about_dialog"]["credits_document_exists"] or credits_doc.parent != (app_dir / "Documentation").resolve():
            failures.append(f"About credits document not resolved under Documentation/: {credits_doc}")

        public = selftests["public_packaged"]
        if not public["conversion"]["finished"] or public.get("eligible_count") != 3:
            failures.append("public packaged conversion workflow did not complete 3 fixtures")
        esp = public.get("make_esp", {})
        if not esp.get("success") or esp.get("parsed", {}).get("idle_count") != 3:
            failures.append("packaged ESP generation check failed")

        # Default Logs/ logging with cwd different from the executable directory.
        other_cwd = temp_root / "different-cwd"
        other_cwd.mkdir()
        logs_report_path = qual_dir / "logs_default.json"
        logs_selftest = run_selftest(exe, logs_report_path, "logs_default", fixture_dir, artifact_dir, cwd=other_cwd)
        if logs_selftest.get("error"):
            failures.append(f"selftest logs_default: {logs_selftest['error']}")
        if logs_selftest.get("executable_sha256") != identity["exe_sha256"]:
            failures.append("selftest logs_default: EXE hash mismatch with build identity")
        logs = logs_selftest.get("logs", {})
        logs_expected = {
            "logs_dir_exists": True,
            "logs_dir_is_package_root_logs": True,
            "cwd_has_logs_dir": False,
            "log_exists": True,
            "diagnostics_exists": True,
            "log_has_start": True,
            "log_has_batch_finished": True,
            "log_has_worker_line": True,
            "diagnostics_has_worker_start": True,
            "diagnostics_has_finish_slot": True,
            "open_log_matches": True,
        }
        for key, expected in logs_expected.items():
            if logs.get(key) != expected:
                failures.append(f"logs_default {key}: {logs.get(key)!r} != {expected!r}")
        if logs.get("cwd_log_files"):
            failures.append(f"log files created in cwd: {logs.get('cwd_log_files')}")
        if not (app_dir / "Logs" / "saff-session.log").is_file():
            failures.append("expected Logs/saff-session.log beside extracted SAFF.exe")
        if not (app_dir / "Logs" / "saff-session-diagnostics.log").is_file():
            failures.append("expected Logs/saff-session-diagnostics.log beside extracted SAFF.exe")
        logs_rows = logs_selftest.get("rows", [])
        if not logs_rows or logs_rows[0].get("result") not in ("Success", "Success with warnings") or logs_rows[0].get("output_tracks") != 95:
            failures.append(f"logs_default conversion row failed: {logs_rows}")
        logs_after_entries = sorted(p.name for p in (app_dir / "Logs").iterdir()) if (app_dir / "Logs").is_dir() else []

        workers = {}
        for name in ("le_named99_rich.hkx", "se_named99_rich.hkx"):
            folder = temp_root / name.replace(".hkx", "")
            folder.mkdir()
            try:
                workers[name] = conversion_worker_check(exe, app_dir, fixture_dir / name, folder)
            except Exception as exc:
                failures.append(f"conversion-worker {name}: {exc}")
                continue
            rec = workers[name]
            if rec["output_tracks"] != 95:
                failures.append(f"{name}: expected 95 tracks, got {rec['output_tracks']}")
            texts = [event["text"] for event in rec["unpacked_events"]]
            if not any(t.startswith("Generic.") for t in texts):
                failures.append(f"{name}: renamed annotations not found in packed HKX")
            if any(t.startswith("Synthetic.") for t in texts):
                failures.append(f"{name}: unrenamed synthetic annotations remain")

        # Qt dependency inventory and library replacement accessibility.
        pyside_dir = app_dir / "_internal" / "PySide6"
        shiboken_dir = app_dir / "_internal" / "shiboken6"
        qt_dlls = sorted(p.name for p in pyside_dir.glob("Qt6*.dll"))
        expected_qt = ["Qt6Core.dll", "Qt6Gui.dll", "Qt6Test.dll", "Qt6Widgets.dll"]
        if qt_dlls != expected_qt:
            failures.append(f"unexpected Qt module set: {qt_dlls}")
        if any("virtualkeyboard" in p.name.lower() for p in app_dir.rglob("*")):
            failures.append("Qt Virtual Keyboard present in package")
        replacement_files = {
            "pyside_dll": pyside_dir / "Qt6Core.dll",
            "pyside_binding": pyside_dir / "pyside6.abi3.dll",
            "shiboken_binding": shiboken_dir / "shiboken6.abi3.dll",
        }
        replacement = {
            key: {"path": str(path.relative_to(app_dir).as_posix()), "exists": path.is_file(),
                  "writable": bool(path.is_file() and os.access(path, os.W_OK))}
            for key, path in replacement_files.items()
        }
        for key, rec in replacement.items():
            if not rec["exists"] or not rec["writable"]:
                failures.append(f"library replacement file unavailable: {key} {rec}")

        zip_report = audit_package.audit_zip(zip_path)
        if not zip_report["passed"]:
            failures.append(f"ZIP audit failed: {zip_report['findings']}")
        source_report = audit_package.audit_source_tree()
        if not source_report["passed"]:
            failures.append(f"source-tree audit failed: {source_report['findings']}")

        report = {
            "zip": str(zip_path),
            "zip_sha256": sha256_file(zip_path),
            "zip_bytes": zip_path.stat().st_size,
            "extracted_top_level": top_entries,
            "extracted_documentation": docs_entries,
            "extracted_license_files": license_files,
            "extracted_license_sha256": license_sha,
            "obsolete_license_reference_hits": obsolete_hits,
            "extracted_notice_count": notice_count,
            "logs_after_default_run": logs_after_entries,
            "build_identity": identity,
            "version_resource": vr,
            "selftest_scenarios": {k: v.get("scenario") for k, v in selftests.items()},
            "startup": {
                "window_title": startup["window_title"],
                "native_window_title": startup.get("native_window_title"),
                "application_display_name": startup.get("application_display_name"),
                "about_license_document": str(license_doc),
                "about_credits_document": str(credits_doc),
                "about_license_exists": startup["about_dialog"]["license_document_exists"],
                "about_credits_exists": startup["about_dialog"]["credits_document_exists"],
            },
            "public_packaged": {
                "eligible_count": public.get("eligible_count"),
                "conversion_finished": public["conversion"]["finished"],
                "outputs": [Path(p).name for p in public.get("conversion_outputs", [])],
                "make_esp": esp,
            },
            "logs_default": logs,
            "conversion_worker": workers,
            "qt_dlls": qt_dlls,
            "library_replacement": replacement,
            "audit": {"source_tree": source_report, "release_zip": zip_report},
            "failures": failures,
            "passed": not failures,
        }
        (qual_dir / "packaged_qualification.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(json.dumps({k: report[k] for k in ("zip_sha256", "qt_dlls", "failures", "passed")}, indent=2))
        return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
