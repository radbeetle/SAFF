"""Audit a built SAFF release ZIP and the public source tree for excluded material.

Usage:
    python -B tools/audit_package.py [--zip release_publication/SAFF.zip]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import posixpath
import re
import zipfile
from pathlib import Path, PurePosixPath

REPO = Path(__file__).resolve().parents[1]
UPSTREAM_HKXPACK_SHA256 = "393abbbdac009624733388ff671c9cee15207ff1a3356077f709a6b2b954b7c5"
UPSTREAM_HKXC_SHA256 = "53bb7e65ce22080ac7edf4dcc434eff966266e397e4af00927028bb802981e2c"
FORBIDDEN_NAMES = {
    "idle.xml", "t-pose-HU-M1.hkx", "GhostHugMale_EnPose.hkx",
    "hkxpack-core.jar", "SOSSkeleton.xml", "fo4_skeleton.xml",
    "source_hashes.csv", "source_evidence.json",
    "NEXUS_PERMISSIONS_DRAFT.md", "QT_THIRD_PARTY_PENDING.md",
    "LICENSE.DRAFT.md",
}
FORBIDDEN_PATTERNS = (
    re.compile(r"[A-Za-z]:[\\/]Users[\\/]"),
    re.compile(r"[A-Za-z]:[\\/]SSE Mods"),
    re.compile(r"[A-Za-z]:[\\/]SteamLibrary"),
)
TEXT_SUFFIXES = (".py", ".txt", ".json", ".md", ".cfg", ".ini", ".csv", ".toml", ".xml")
RELEASE_DIRS = ("release_candidate/", "release_final/", "release_publication/", "release_1.0.0/")
REQUIRED_ROOT_DOCS = (
    "SAFF/README.md",
    "SAFF/Documentation/CHANGELOG.md",
    "SAFF/Documentation/CORRESPONDING_SOURCE.md",
    "SAFF/Documentation/NEXUS_PERMISSIONS.md",
    "SAFF/Documentation/THIRD_PARTY_NOTICES.md",
    "SAFF/Documentation/AI_DISCLOSURE.md",
)
MARKDOWN_LINK_RE = re.compile(r"\[[^\]]+\]\(([^)]+)\)")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _skip_release_dir(rel: str) -> bool:
    return any(rel.startswith(prefix) for prefix in RELEASE_DIRS)


def audit_source_tree() -> dict:
    findings = []
    files = 0
    for path in sorted(REPO.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(REPO).as_posix()
        if rel.startswith(".git/") or _skip_release_dir(rel) or "__pycache__" in path.parts:
            continue
        if rel.startswith("Logs/") or ".saff_annotation_scan" in path.parts:
            continue
        files += 1
        if path.name in FORBIDDEN_NAMES:
            findings.append(f"forbidden filename: {rel}")
        low = rel.lower()
        if "zex_data/" in low or "sosskeleton" in low or "zex.py" in low:
            findings.append(f"excluded asset/module: {rel}")
        if "virtualkeyboard" in low:
            findings.append(f"excluded Qt component: {rel}")
        if path.suffix.lower() == ".log":
            findings.append(f"generated log in source tree: {rel}")
        if path.suffix.lower() in TEXT_SUFFIXES:
            text = path.read_text(encoding="utf-8", errors="ignore")
            for pattern in FORBIDDEN_PATTERNS:
                if pattern.search(text) and rel != "tools/audit_package.py":
                    findings.append(f"{rel}: matches {pattern.pattern}")
    hkxpack = REPO / "Generalized" / "m3" / "tools" / "hkxpack-cli.jar"
    hkxc = REPO / "Generalized" / "m3" / "tools" / "hkxc.exe"
    return {
        "files_scanned": files,
        "findings": findings,
        "hkxpack_cli_sha256": sha256_bytes(hkxpack.read_bytes()),
        "hkxpack_matches_upstream": sha256_bytes(hkxpack.read_bytes()) == UPSTREAM_HKXPACK_SHA256,
        "hkxc_sha256": sha256_bytes(hkxc.read_bytes()),
        "hkxc_matches_qualified": sha256_bytes(hkxc.read_bytes()) == UPSTREAM_HKXC_SHA256,
        "passed": (not findings
                   and sha256_bytes(hkxpack.read_bytes()) == UPSTREAM_HKXPACK_SHA256
                   and sha256_bytes(hkxc.read_bytes()) == UPSTREAM_HKXC_SHA256),
    }


def audit_zip(zip_path: Path) -> dict:
    findings = []
    with zipfile.ZipFile(zip_path, "r") as archive:
        if archive.testzip() is not None:
            findings.append("corrupt ZIP member")
        members = [info for info in archive.infolist() if not info.is_dir()]
        names = [info.filename for info in members]
        name_set = set(names)
        notices = 0
        hkxpack = None
        identity = None
        markdown = {}
        for info in members:
            name = info.filename
            low = name.lower()
            parts = PurePosixPath(name).parts
            if Path(name).name in FORBIDDEN_NAMES:
                findings.append(f"forbidden filename: {name}")
            if name not in ("SAFF",) and not name.startswith("SAFF/"):
                findings.append(f"member outside single SAFF/ root: {name}")
            if "Logs" in parts or low.endswith(".log") or "-diagnostics.log" in low:
                findings.append(f"generated log in archive: {name}")
            if any(token in low for token in ("zex_data/", "sosskeleton", "fo4_skeleton",
                                              "virtualkeyboard", "qt6qml", "qt6quick",
                                              "qt6pdf", "qt6svg", "qt6network")):
                findings.append(f"excluded member: {name}")
            data = archive.read(info)
            if name.endswith("hkxpack-cli.jar"):
                hkxpack = sha256_bytes(data)
            if name.endswith("build_identity.json"):
                identity = json.loads(data.decode("utf-8"))
            if name.startswith("SAFF/Documentation/notices/") and not name.endswith("/"):
                notices += 1
            if name.lower().endswith(TEXT_SUFFIXES):
                text = data.decode("utf-8", errors="ignore")
                for pattern in FORBIDDEN_PATTERNS:
                    if pattern.search(text):
                        findings.append(f"{name}: matches {pattern.pattern}")
            if name.lower().endswith(".md"):
                markdown[name] = data.decode("utf-8", errors="ignore")

    for required in REQUIRED_ROOT_DOCS:
        if required not in name_set:
            findings.append(f"missing required document: {required}")
    if "SAFF/SAFF.exe" not in name_set:
        findings.append("missing SAFF/SAFF.exe at distribution root")
    if "SAFF/LICENSE" not in name_set:
        findings.append("missing active SAFF/LICENSE at distribution root")
    if identity and identity.get("license_file") != "LICENSE":
        findings.append(f"build identity license file is not active LICENSE: {identity.get('license_file')}")
    if any(name.startswith("SAFF/_internal/notices/") for name in names):
        findings.append("duplicate notices tree under _internal/notices")
    if "SAFF/Documentation/notices/README.md" not in name_set:
        findings.append("missing Documentation/notices/README.md")

    # Verify packaged relative Markdown links resolve inside the archive.
    for name, text in markdown.items():
        base = posixpath.dirname(name)
        for match in MARKDOWN_LINK_RE.finditer(text):
            target = match.group(1).strip()
            if target.startswith(("http://", "https://", "mailto:", "#")):
                continue
            path_part = target.split("#")[0]
            if not path_part:
                continue
            resolved = posixpath.normpath(posixpath.join(base, path_part))
            prefix = resolved.rstrip("/") + "/"
            exists = resolved in name_set or resolved in {posixpath.dirname(n) for n in name_set} or any(
                n.startswith(prefix) for n in name_set
            )
            if not exists:
                findings.append(f"broken packaged link: {name} -> {target}")

    return {
        "zip": str(zip_path),
        "member_count": len(members),
        "notice_files": notices,
        "build_identity": identity,
        "hkxpack_cli_sha256": hkxpack,
        "hkxpack_matches_upstream": hkxpack == UPSTREAM_HKXPACK_SHA256,
        "findings": findings,
        "passed": not findings and notices > 0 and hkxpack == UPSTREAM_HKXPACK_SHA256,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--zip", type=Path, default=None)
    args = parser.parse_args()
    report = {"source_tree": audit_source_tree()}
    if args.zip:
        if not args.zip.is_file():
            parser.error(f"missing ZIP: {args.zip}")
        report["release_zip"] = audit_zip(args.zip)
    print(json.dumps(report, indent=2))
    return 0 if all(item["passed"] for item in report.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
