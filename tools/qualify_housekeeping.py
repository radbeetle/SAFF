"""Publication-housekeeping qualification for SAFF 1.0.0.

Run from the SAFF repository root after building a new candidate:
    python -B tools/qualify_housekeeping.py --release-dir release_publication

Verifies the portable distribution against the previous qualified candidate:
- converted-output equivalence for representative LE and SE fixtures;
- identical pinned codec, mapping, skeleton and pose data hashes;
- identical Qt/PySide6 DLL hashes, icon/About-illustration resources;
- documentation/notice inventory, no duplicate docs, no generated logs;
- relative Markdown links resolve inside the fresh ZIP extraction;
- version/layout metadata consistency.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from Generalized.gui.branding import FULL_PRODUCT_NAME, VERSION  # noqa: E402
from Generalized.profile import EXPECTED_EFFECTIVE_SETTINGS, resolve_java  # noqa: E402
from tools import audit_package  # noqa: E402

PINNED_DATA = (
    "_internal/Generalized/m3/tools/hkxc.exe",
    "_internal/Generalized/m3/tools/hkxpack-cli.jar",
    "_internal/Generalized/m3/tools/human.json",
    "_internal/Generalized/m3/tools/skyrim_skeleton.xml",
    "_internal/Generalized/m3/tools/fo4_animation_template.xml",
    "_internal/Generalized/vanilla95/fo4_vanilla95.xml",
    "_internal/Generalized/m3/pose_data/body97_reference_frame0.json",
    "_internal/Generalized/m3/pose_data/97_track_fingerprint.json",
)
BRANDING_RESOURCES = (
    "_internal/Generalized/gui/about_flower.png",
    "_internal/saff-icon.ico",
    "_internal/saff-icon.png",
)
MARKDOWN_LINK_RE = re.compile(r"\[[^\]]+\]\(([^)]+)\)")


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def extract(zip_path: Path, target: Path) -> Path:
    target.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path) as archive:
        archive.extractall(target)
    return target / "SAFF"


def worker_output(exe: Path, app_dir: Path, fixture: Path, work: Path) -> dict:
    jar = app_dir / "_internal" / "Generalized" / "m3" / "tools" / "hkxpack-cli.jar"
    java = resolve_java()
    work.mkdir(parents=True, exist_ok=True)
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
    proc = subprocess.run([str(exe), "--conversion-worker", str(job_file)],
                          capture_output=True, text=True, timeout=600, cwd=str(work))
    result_file = work / "converter_result.json"
    if proc.returncode != 0 or not result_file.is_file():
        raise RuntimeError(f"conversion-worker failed for {fixture.name}: {proc.returncode} {proc.stderr[-300:]}")
    result = json.loads(result_file.read_text(encoding="utf-8"))
    if not result.get("success") or not xml_out.is_file():
        raise RuntimeError(f"conversion-worker did not succeed for {fixture.name}: {result.get('error')}")
    env = os.environ.copy()
    env["JAVA_TOOL_OPTIONS"] = "-Xms64m -Xmx512m"
    pack = subprocess.run([str(java), "-jar", str(jar), "pack", str(xml_out)],
                          capture_output=True, text=True, env=env, timeout=300)
    packed = xml_out.with_suffix(".hkx")
    if pack.returncode != 0 or not packed.is_file():
        raise RuntimeError(f"HKXPack pack failed for {fixture.name}: {pack.stdout[-200:]} {pack.stderr[-200:]}")
    return {
        "fixture": fixture.name,
        "generated_xml_sha256": sha256_file(xml_out),
        "packed_hkx_sha256": sha256_file(packed),
    }


def relative_link_findings(app_dir: Path) -> list[str]:
    findings = []
    for path in sorted(app_dir.rglob("*.md")):
        text = path.read_text(encoding="utf-8", errors="ignore")
        for match in MARKDOWN_LINK_RE.finditer(text):
            target = match.group(1).strip()
            if target.startswith(("http://", "https://", "mailto:", "#")):
                continue
            link = target.split("#")[0]
            if not link:
                continue
            if not (path.parent / link).resolve().exists():
                findings.append(f"{path.relative_to(app_dir).as_posix()} -> {target}")
    return findings


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release-dir", type=Path, default=REPO / "release_publication")
    parser.add_argument("--previous-dir", type=Path, default=REPO / "release_final")
    args = parser.parse_args()
    release = args.release_dir.resolve()
    previous = args.previous_dir.resolve()
    zip_path = release / "SAFF.zip"
    prev_zip = previous / "SAFF.zip"
    qual_dir = release / "qualification"
    qual_dir.mkdir(parents=True, exist_ok=True)
    fixture_dir = REPO / "fixtures" / "synthetic"
    failures: list[str] = []

    if not zip_path.is_file():
        print(f"ERROR: missing new ZIP: {zip_path}", file=sys.stderr)
        return 2
    if not prev_zip.is_file():
        print(f"ERROR: missing previous candidate ZIP: {prev_zip}", file=sys.stderr)
        return 2

    with tempfile.TemporaryDirectory(prefix="saff-housekeeping-") as tmp:
        temp_root = Path(tmp)
        app_dir = extract(zip_path, temp_root / "new")
        prev_dir = extract(prev_zip, temp_root / "previous")
        top_entries = sorted(p.name for p in app_dir.iterdir())
        docs_dir = app_dir / "Documentation"
        docs_entries = sorted(p.name for p in docs_dir.iterdir()) if docs_dir.is_dir() else []
        notice_files = sorted(p.relative_to(app_dir).as_posix() for p in (docs_dir / "notices").rglob("*")
                              if p.is_file()) if (docs_dir / "notices").is_dir() else []
        link_findings = relative_link_findings(app_dir)
        if link_findings:
            failures.append(f"broken packaged links: {link_findings}")
        if notice_files and len(notice_files) != 58:
            failures.append(f"expected 58 notice files, found {len(notice_files)}")
        if any(n.startswith("_internal/notices/") for n in (p.relative_to(app_dir).as_posix() for p in app_dir.rglob("*"))):
            failures.append("notices duplicated under _internal/")

        data_compare = {}
        for rel in PINNED_DATA:
            new_path, old_path = app_dir / rel, prev_dir / rel
            new_hash = sha256_file(new_path) if new_path.is_file() else None
            old_hash = sha256_file(old_path) if old_path.is_file() else None
            data_compare[rel] = {"new": new_hash, "previous": old_hash, "identical": new_hash == old_hash and new_hash is not None}
            if not data_compare[rel]["identical"]:
                failures.append(f"pinned runtime data changed: {rel}")

        branding_compare = {}
        for rel in BRANDING_RESOURCES:
            new_path, old_path = app_dir / rel, prev_dir / rel
            new_hash = sha256_file(new_path) if new_path.is_file() else None
            old_hash = sha256_file(old_path) if old_path.is_file() else None
            branding_compare[rel] = {"new": new_hash, "previous": old_hash, "identical": new_hash == old_hash and new_hash is not None}
            if not branding_compare[rel]["identical"]:
                failures.append(f"branding resource changed unexpectedly: {rel}")

        qt_compare = {}
        for rel in sorted(p.relative_to(prev_dir).as_posix() for p in (prev_dir / "_internal" / "PySide6").glob("Qt6*.dll")):
            new_path, old_path = app_dir / rel, prev_dir / rel
            new_hash = sha256_file(new_path) if new_path.is_file() else None
            old_hash = sha256_file(old_path) if old_path.is_file() else None
            qt_compare[rel] = {"new": new_hash, "previous": old_hash, "identical": new_hash == old_hash and new_hash is not None}
            if not qt_compare[rel]["identical"]:
                failures.append(f"Qt binary changed unexpectedly: {rel}")

        conversion_compare = {}
        for name in ("le_named99_rich.hkx", "se_named99_rich.hkx"):
            fixture = fixture_dir / name
            new_out = worker_output(app_dir / "SAFF.exe", app_dir, fixture, temp_root / "conv_new" / name.replace(".hkx", ""))
            old_out = worker_output(prev_dir / "SAFF.exe", prev_dir, fixture, temp_root / "conv_prev" / name.replace(".hkx", ""))
            identical = (
                new_out["generated_xml_sha256"] == old_out["generated_xml_sha256"]
                and new_out["packed_hkx_sha256"] == old_out["packed_hkx_sha256"]
            )
            conversion_compare[name] = {"new": new_out, "previous": old_out, "identical": identical}
            if not identical:
                failures.append(f"conversion output differs from previous candidate for {name}")

        new_identity = json.loads((app_dir / "_internal" / "build_identity.json").read_text(encoding="utf-8"))
        old_identity = json.loads((prev_dir / "_internal" / "build_identity.json").read_text(encoding="utf-8"))
        identity_checks = {
            "version": new_identity.get("version") == VERSION,
            "author": new_identity.get("author") == "radbeetle",
            "repository": new_identity.get("official_repository") == "https://github.com/radbeetle/SAFF",
            "layout": new_identity.get("distribution_layout") == "portable-v2",
            "calibration_unchanged": new_identity.get("calibration") == old_identity.get("calibration") == "vanilla_rest",
            "target_unchanged": new_identity.get("target") == old_identity.get("target") == "Standard95",
            "python_unchanged": new_identity.get("python") == old_identity.get("python"),
            "license_active": (
                new_identity.get("license_file") == "LICENSE"
                and (app_dir / "LICENSE").is_file()
                and not (app_dir / "LICENSE.DRAFT.md").exists()
            ),
        }
        if not all(identity_checks.values()):
            failures.append(f"identity checks failed: {identity_checks}")

        readme = (app_dir / "README.md").read_text(encoding="utf-8")
        changelog = (docs_dir / "CHANGELOG.md").read_text(encoding="utf-8")
        version_checks = {
            "readme_title": FULL_PRODUCT_NAME in readme and f"Version {VERSION}" in readme,
            "changelog": f"## {VERSION}" in changelog,
            "readme_layout": "Documentation/" in readme and "Logs/" in readme,
            "readme_license": "[`LICENSE`](LICENSE)" in readme and "LICENSE.DRAFT.md" not in readme,
        }
        if not all(version_checks.values()):
            failures.append(f"packaged documentation version/layout checks failed: {version_checks}")
        license_check = {
            "root_license_present": (app_dir / "LICENSE").is_file(),
            "no_draft_license": not (app_dir / "LICENSE.DRAFT.md").exists(),
            "packaged_equals_source_sha256": (
                (app_dir / "LICENSE").is_file()
                and sha256_file(app_dir / "LICENSE") == sha256_file(REPO / "LICENSE")
            ),
            "source_license_sha256": sha256_file(REPO / "LICENSE"),
            "packaged_license_sha256": sha256_file(app_dir / "LICENSE") if (app_dir / "LICENSE").is_file() else None,
        }
        if not all(license_check[k] for k in ("root_license_present", "no_draft_license", "packaged_equals_source_sha256")):
            failures.append(f"active license checks failed: {license_check}")

        zip_audit = audit_package.audit_zip(zip_path)
        source_audit = audit_package.audit_source_tree()
        if not zip_audit["passed"]:
            failures.append(f"ZIP audit failed: {zip_audit['findings']}")
        if not source_audit["passed"]:
            failures.append(f"source audit failed: {source_audit['findings']}")

        report = {
            "generated_at_utc": datetime.now(timezone.utc).isoformat(),
            "release_dir": str(release),
            "zip_sha256": sha256_file(zip_path),
            "zip_bytes": zip_path.stat().st_size,
            "previous_candidate_zip": str(prev_zip),
            "previous_candidate_sha256": sha256_file(prev_zip),
            "extracted_top_level": top_entries,
            "extracted_documentation": docs_entries,
            "notice_file_count": len(notice_files),
            "notice_files": notice_files,
            "broken_relative_links": link_findings,
            "pinned_data_comparison": data_compare,
            "branding_resource_comparison": branding_compare,
            "qt_dll_comparison": qt_compare,
            "conversion_output_comparison": conversion_compare,
            "identity_checks": identity_checks,
            "documentation_version_checks": version_checks,
            "license_checks": license_check,
            "zip_audit": zip_audit,
            "source_audit": source_audit,
            "failures": failures,
            "passed": not failures,
        }
        (qual_dir / "housekeeping_qualification.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(json.dumps({
            "passed": report["passed"],
            "failures": failures,
            "conversion_identical": {k: v["identical"] for k, v in conversion_compare.items()},
            "pinned_data_identical": all(v["identical"] for v in data_compare.values()),
            "qt_identical": all(v["identical"] for v in qt_compare.values()),
            "branding_identical": all(v["identical"] for v in branding_compare.values()),
            "notice_file_count": len(notice_files),
            "zip_sha256": report["zip_sha256"],
        }, indent=2))
        return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
