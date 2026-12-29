"""Repeatable one-folder minimized Windows build for SAFF from a clean checkout.

Run from the SAFF repository root:
    python -B tools/build_release.py --release-dir release_publication

Outputs are isolated to the chosen ``--release-dir`` (default
``release_candidate/``) inside the checkout.  The build derives every path
from this script's location; it never references a private development
workspace.  Requires Python 3.15.2, PySide6 6.12.1, PyInstaller 6.22.3 and
Java 25 on PATH (or via GENERALIZED_JAVA / JAVA_HOME).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import platform
import posixpath
import re
import shutil
import subprocess
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

REPO = Path(__file__).resolve().parents[1]
SRC = REPO / "Generalized"
TOOLS = SRC / "m3" / "tools"
GITHUB_BLOB_BASE = "https://github.com/radbeetle/SAFF/blob/main/"
DOC_FILES = (
    ("README.md", "README.md"),
    ("CHANGELOG.md", "Documentation/CHANGELOG.md"),
    ("CORRESPONDING_SOURCE.md", "Documentation/CORRESPONDING_SOURCE.md"),
    ("THIRD_PARTY_NOTICES.md", "Documentation/THIRD_PARTY_NOTICES.md"),
    ("AI_DISCLOSURE.md", "Documentation/AI_DISCLOSURE.md"),
    ("docs/NEXUS_PERMISSIONS.md", "Documentation/NEXUS_PERMISSIONS.md"),
)
MARKDOWN_LINK_RE = re.compile(r"(\[[^\]]+\]\()([^)\s]+)(\))")


def active_license_name() -> str:
    if not (REPO / "LICENSE").is_file():
        raise FileNotFoundError("active LICENSE file is required for packaging")
    return "LICENSE"


def dist_destination(source_rel: str) -> str | None:
    """Map a repository-relative path to its portable distribution path or URL."""
    source_rel = PurePosixPath(source_rel).as_posix()
    license_name = active_license_name()
    if source_rel == license_name:
        return license_name
    for src, dest in DOC_FILES:
        if source_rel == src:
            return dest
    if source_rel == "notices" or source_rel.startswith("notices/"):
        return "Documentation/notices" + source_rel[len("notices"):]
    candidate = REPO / source_rel
    if candidate.exists():
        suffix = "/" if candidate.is_dir() else ""
        return GITHUB_BLOB_BASE + source_rel + suffix
    return None


def rewrite_markdown_links(text: str, source_rel: str, dest_rel: str) -> str:
    """Rewrite relative Markdown links for the portable distribution layout."""
    def replace(match: re.Match) -> str:
        prefix, target, suffix = match.groups()
        if target.startswith(("http://", "https://", "mailto:", "#")):
            return match.group(0)
        path_part, sep, anchor = target.partition("#")
        if not path_part:
            return match.group(0)
        trailing_slash = path_part.endswith("/")
        if path_part.startswith("/"):
            return match.group(0)
        source_dir = PurePosixPath(source_rel).parent
        resolved = posixpath.normpath(posixpath.join(str(source_dir), path_part))
        if resolved == ".":
            resolved = ""
        if resolved.startswith("../"):
            return match.group(0)
        mapped = dist_destination(resolved) if resolved else None
        if mapped is None:
            if resolved and (REPO / resolved).exists():
                url = GITHUB_BLOB_BASE + resolved + ("/" if trailing_slash else "")
                return prefix + url + (("#" + anchor) if sep else "") + suffix
            return match.group(0)
        if mapped.startswith(("http://", "https://")):
            return prefix + mapped + (("#" + anchor) if sep else "") + suffix
        dest_dir = PurePosixPath(dest_rel).parent
        relative = posixpath.relpath(mapped, str(dest_dir) or ".")
        if trailing_slash and not relative.endswith("/"):
            relative += "/"
        return prefix + relative + (("#" + anchor) if sep else "") + suffix
    return MARKDOWN_LINK_RE.sub(replace, text)


def write_packaged_doc(source: Path, dest: Path, source_rel: str, dest_rel: str) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if source.suffix.lower() == ".md":
        text = source.read_text(encoding="utf-8")
        dest.write_text(rewrite_markdown_links(text, source_rel, dest_rel), encoding="utf-8")
    else:
        shutil.copy2(source, dest)


def package_documents(app_dir: Path) -> dict:
    """Create the portable root docs and Documentation/ tree (no duplicates)."""
    license_name = active_license_name()
    root = app_dir
    for src_rel, dest_rel in DOC_FILES:
        source = REPO / src_rel
        if not source.is_file():
            raise FileNotFoundError(f"missing public document: {src_rel}")
        write_packaged_doc(source, root / dest_rel, src_rel, dest_rel)
    license_source = REPO / license_name
    shutil.copy2(license_source, root / license_name)
    notices_src = REPO / "notices"
    notices_dest = root / "Documentation" / "notices"
    notice_count = 0
    for source in sorted(p for p in notices_src.rglob("*") if p.is_file()):
        rel = source.relative_to(notices_src).as_posix()
        source_rel = "notices/" + rel
        dest_rel = "Documentation/notices/" + rel
        if source.name == "SHA256SUMS":
            continue
        write_packaged_doc(source, root / dest_rel, source_rel, dest_rel)
        notice_count += 1
    sums = []
    for path in sorted(p for p in notices_dest.rglob("*") if p.is_file() and p.name != "SHA256SUMS"):
        sums.append(f"{sha256_file(path)}  {path.relative_to(notices_dest).as_posix()}")
    (notices_dest / "SHA256SUMS").write_text("\n".join(sums) + "\n", encoding="utf-8")
    notice_count += 1
    return {
        "license_file": license_name,
        "documentation_files": [dest for _, dest in DOC_FILES],
        "notice_files": notice_count,
    }


def verify_packaged_links(app_dir: Path) -> list[str]:
    """Return broken relative Markdown links in the packaged distribution."""
    broken = []
    for path in sorted(app_dir.rglob("*.md")):
        text = path.read_text(encoding="utf-8", errors="ignore")
        for match in MARKDOWN_LINK_RE.finditer(text):
            target = match.group(2)
            if target.startswith(("http://", "https://", "mailto:", "#")):
                continue
            link = target.split("#")[0]
            if not link:
                continue
            resolved = (path.parent / link).resolve()
            if not resolved.exists():
                broken.append(f"{path.relative_to(app_dir).as_posix()}: {target}")
    return broken

FORBIDDEN_NAMES = {
    "idle.xml",
    "t-pose-HU-M1.hkx",
    "GhostHugMale_EnPose.hkx",
    "hkxpack-core.jar",
    "SOSSkeleton.xml",
    "fo4_skeleton.xml",
}
FORBIDDEN_PATTERNS = (
    re.compile(r"[A-Za-z]:[\\/]Users[\\/]"),
    re.compile(r"[A-Za-z]:[\\/]SSE Mods"),
    re.compile(r"[A-Za-z]:[\\/]SteamLibrary"),
)
FORBIDDEN_ASSET_TOKENS = ("zex_data", "sosskeleton", "fo4_skeleton")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def source_tree_sha256() -> str:
    h = hashlib.sha256()
    for path in sorted((p for p in SRC.rglob("*.py")
                        if "tests" not in p.parts and "__pycache__" not in p.parts),
                       key=lambda p: p.relative_to(SRC).as_posix()):
        h.update(path.relative_to(SRC).as_posix().encode("utf-8"))
        h.update(b"\0")
        h.update(hashlib.sha256(path.read_bytes()).digest())
    return h.hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--release-dir", type=Path, default=REPO / "release_candidate",
        help="output directory for the built candidate (default: release_candidate)",
    )
    args = parser.parse_args()
    RELEASE = args.release_dir.resolve()
    DIST = RELEASE / "dist"
    BUILD = RELEASE / "build"
    APP_DIR = DIST / "SAFF"
    ZIP_PATH = RELEASE / "SAFF.zip"

    RELEASE.mkdir(parents=True, exist_ok=True)
    for target in (DIST, BUILD, ZIP_PATH, RELEASE / "SHA256SUMS.txt",
                   RELEASE / "release_manifest.json",
                   RELEASE / "qt_minimization_report.json"):
        if target.is_dir():
            shutil.rmtree(target)
        elif target.exists():
            target.unlink()

    data_args = []
    for src_dir in (TOOLS, SRC / "vanilla95", SRC / "m3" / "pose_data"):
        if src_dir.is_dir():
            data_args += ["--add-data", f"{src_dir};Generalized/{src_dir.relative_to(SRC).as_posix()}"]
    for icon_name in ("saff-icon.ico", "saff-icon.png"):
        if (REPO / icon_name).is_file():
            data_args += ["--add-data", f"{REPO / icon_name};."]
    about_flower = SRC / "gui" / "about_flower.png"
    if about_flower.is_file():
        data_args += ["--add-data", f"{about_flower};Generalized/gui"]
    BUILD.mkdir(parents=True, exist_ok=True)
    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm", "--clean", "--windowed",
        "--name", "SAFF",
        "--icon", str(REPO / "saff-icon.ico"),
        "--version-file", str(REPO / "tools" / "saff_version_info.txt"),
        "--distpath", str(DIST),
        "--workpath", str(BUILD),
        "--specpath", str(BUILD),
        "--paths", str(REPO),
        *data_args,
        str(SRC / "gui" / "launch_gui.py"),
    ]
    print("RUN:", " ".join(cmd), flush=True)
    subprocess.run(cmd, check=True)

    if not APP_DIR.is_dir():
        candidates = [p for p in DIST.glob("*/") if p.is_dir()]
        app_dir = candidates[0] if candidates else DIST
    else:
        app_dir = APP_DIR

    # Fail-closed removal of excluded assets and Qt Virtual Keyboard.
    for path in list(app_dir.rglob("*")):
        if path.is_file() and path.name in FORBIDDEN_NAMES:
            path.unlink()
    for path in sorted(app_dir.rglob("*"), key=lambda p: len(p.parts), reverse=True):
        low = path.name.lower()
        if any(token in low for token in FORBIDDEN_ASSET_TOKENS) or "virtualkeyboard" in low:
            if path.is_file():
                path.unlink()
            elif path.is_dir():
                shutil.rmtree(path, ignore_errors=True)

    report_path = RELEASE / "qt_minimization_report.json"
    subprocess.run(
        [sys.executable, "-B", str(REPO / "tools" / "minimize_qtdeps.py"),
         str(app_dir), "--report", str(report_path)],
        check=True,
    )

    # Never ship generated runtime logs or diagnostics in a fresh package.
    logs_dir = app_dir / "Logs"
    if logs_dir.exists():
        shutil.rmtree(logs_dir)
    for log_file in list(app_dir.rglob("*.log")):
        if log_file.is_file():
            log_file.unlink()

    doc_info = package_documents(app_dir)
    broken_links = verify_packaged_links(app_dir)
    if broken_links:
        print("BROKEN PACKAGED DOCUMENTATION LINKS:")
        for item in broken_links:
            print(" -", item)
        return 4

    exe_path = app_dir / "SAFF.exe"
    exe_sha = sha256_file(exe_path)
    identity = {
        "product": "SAFF - Skyrim Animation to Fallout 4 HKX Converter",
        "version": "1.0.0",
        "author": "radbeetle",
        "official_repository": "https://github.com/radbeetle/SAFF",
        "nexus_profile": "https://www.nexusmods.com/profile/radbeetle",
        "icon_source": "saff_icon_new.png",
        "icon_ico_sizes": [16, 24, 32, 48, 64, 128, 256],
        "distribution_layout": "portable-v2",
        "license_file": doc_info["license_file"],
        "documentation_dir": "Documentation",
        "logs_dir": "Logs",
        "calibration": "vanilla_rest",
        "target": "Standard95",
        "build_id": f"saff-{exe_sha[:16]}",
        "built_at_utc": datetime.now(timezone.utc).isoformat(),
        "exe_path": "SAFF.exe",
        "exe_sha256": exe_sha,
        "source_tree_sha256": source_tree_sha256(),
        "python": platform.python_version(),
        "platform": platform.platform(),
        "qt_minimization_policy": "m8.1-qt-minimization-v1",
        "qt_minimization_report_sha256": sha256_file(report_path),
        "build_command": "python -B tools/build_release.py",
    }
    (app_dir / "_internal" / "build_identity.json").write_text(
        json.dumps(identity, indent=2), encoding="utf-8")

    bad = []
    if (app_dir / "Logs").exists():
        bad.append(str(app_dir / "Logs"))
    for path in app_dir.rglob("*"):
        if path.is_file():
            if path.name in FORBIDDEN_NAMES:
                bad.append(str(path))
            if path.suffix.lower() == ".log" or path.name.endswith("-diagnostics.log"):
                bad.append(f"generated log included: {path}")
            low = path.name.lower()
            if any(token in low for token in FORBIDDEN_ASSET_TOKENS):
                bad.append(str(path))
            if path.suffix.lower() in (".py", ".txt", ".json", ".md", ".cfg",
                                       ".ini", ".csv", ".toml"):
                text = path.read_text(encoding="utf-8", errors="ignore")
                for pattern in FORBIDDEN_PATTERNS:
                    if pattern.search(text):
                        bad.append(f"{path}: matches {pattern.pattern}")
    if bad:
        print("FORBIDDEN FINDINGS:")
        for item in bad[:100]:
            print(" -", item)
        return 3

    files = []
    for path in sorted((p for p in app_dir.rglob("*") if p.is_file()),
                       key=lambda p: p.relative_to(app_dir).as_posix()):
        files.append({
            "path": path.relative_to(app_dir).as_posix(),
            "size": path.stat().st_size,
            "sha256": sha256_file(path),
        })
    manifest = {
        "file_count": len(files),
        "total_bytes": sum(item["size"] for item in files),
        "files": files,
    }
    (RELEASE / "release_manifest.json").write_text(
        json.dumps(manifest, indent=2), encoding="utf-8")

    with zipfile.ZipFile(ZIP_PATH, "w", compression=zipfile.ZIP_DEFLATED,
                         compresslevel=9) as archive:
        for path in sorted((p for p in app_dir.rglob("*") if p.is_file()),
                           key=lambda p: p.relative_to(app_dir).as_posix()):
            archive.write(path, "SAFF/" + path.relative_to(app_dir).as_posix())
    zip_sha = sha256_file(ZIP_PATH)
    (RELEASE / "SHA256SUMS.txt").write_text(
        f"{zip_sha}  SAFF.zip\n{exe_sha}  SAFF.exe\n", encoding="utf-8")
    print("BUILD COMPLETE:", app_dir)
    print("files:", len(files), "bytes:", manifest["total_bytes"])
    print("exe_sha256:", exe_sha)
    print("zip_sha256:", zip_sha, "zip_bytes:", ZIP_PATH.stat().st_size)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
