"""Reproducible Qt/PySide6 dependency minimization for the SAFF one-folder build.

The policy is intentionally explicit and fail-closed: required files must
exist after pruning, and every removed file is recorded with its byte size and
reason in the JSON report.  No manual deletions outside this script are part
of the public SAFF build.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

REQUIRED = (
    "_internal/PySide6/Qt6Core.dll",
    "_internal/PySide6/Qt6Gui.dll",
    "_internal/PySide6/Qt6Widgets.dll",
    "_internal/PySide6/Qt6Test.dll",
    "_internal/PySide6/QtCore.pyd",
    "_internal/PySide6/QtGui.pyd",
    "_internal/PySide6/QtWidgets.pyd",
    "_internal/PySide6/QtTest.pyd",
    "_internal/PySide6/pyside6.abi3.dll",
    "_internal/PySide6/plugins/platforms/qwindows.dll",
    "_internal/PySide6/plugins/styles/qmodernwindowsstyle.dll",
    "_internal/PySide6/plugins/imageformats/qico.dll",
)

REMOVE_TOP_PATTERNS = (
    ("Qt6Qml", "Qml/Quick declarative modules are not imported by SAFF"),
    ("Qt6Quick", "Qml/Quick declarative modules are not imported by SAFF"),
    ("Qt6Pdf", "PDF rendering is not used by SAFF"),
    ("Qt6Network", "No network I/O; QtNetwork module removed"),
    ("Qt6OpenGL", "Widget painter path works without QtOpenGL; validated by qualification"),
    ("Qt6Svg", "No SVG assets or QtSvg imports; ICO/PNG handled by qico/QtGui"),
    ("QtNetwork.pyd", "No Python QtNetwork binding is imported"),
    ("QtOpenGL.pyd", "No Python QtOpenGL binding is imported"),
    ("opengl32sw.dll", "Mesa software OpenGL is not needed for Qt Widgets"),
    ("Qt6VirtualKeyboard", "Virtual keyboard is not part of the application"),
)


def _files(root: Path):
    return sorted((p for p in root.rglob("*") if p.is_file()), key=lambda p: p.relative_to(root).as_posix().lower())


def minimize(app_dir: Path, report_path: Path) -> int:
    ps = app_dir / "_internal" / "PySide6"
    if not ps.is_dir():
        raise SystemExit(f"PySide6 directory not found: {ps}")
    before = _files(app_dir)
    before_bytes = sum(p.stat().st_size for p in before)
    removals = []

    def remove(path: Path, reason: str) -> None:
        if not path.exists():
            return
        if path.is_dir():
            for child in _files(path):
                removals.append({"path": child.relative_to(app_dir).as_posix(), "bytes": child.stat().st_size, "reason": reason})
            shutil.rmtree(path)
        elif path.is_file():
            removals.append({"path": path.relative_to(app_dir).as_posix(), "bytes": path.stat().st_size, "reason": reason})
            path.unlink()

    # Top-level Qt binaries/modules.
    for item in sorted(ps.iterdir()):
        if item.is_file():
            for pattern, reason in REMOVE_TOP_PATTERNS:
                if item.name.startswith(pattern):
                    remove(item, reason)
                    break

    # Qt plugins by demonstrated application requirements.
    plugins = ps / "plugins"
    if plugins.is_dir():
        for subdir_name, reason in (
            ("tls", "No network/TLS use"),
            ("networkinformation", "No network/TLS use"),
            ("generic", "qtuiotouchplugin not needed for desktop widgets"),
            ("qmltooling", "Qml/Quick debugging not used"),
            ("iconengines", "No SVG icon engine is required; ICO loaded via qico"),
            ("platformthemes", "No platform theme plugin is required"),
            ("platforminputcontexts", "No third-party input context plugin is required"),
        ):
            remove(plugins / subdir_name, reason)
        if (plugins / "platforms").is_dir():
            for item in sorted((plugins / "platforms").iterdir()):
                if item.name.lower() != "qwindows.dll":
                    remove(item, "Only the Windows platform plugin (qwindows) is required")
        if (plugins / "styles").is_dir():
            for item in sorted((plugins / "styles").iterdir()):
                if item.name.lower() != "qmodernwindowsstyle.dll":
                    remove(item, "Only the shipped modern Windows style is required")
        if (plugins / "imageformats").is_dir():
            for item in sorted((plugins / "imageformats").iterdir()):
                if item.name.lower() != "qico.dll":
                    remove(item, "Unused image-format plugin; qico retained for application icon")

    # All Qt translations are unused by this English-only UI.
    remove(ps / "translations", "UI strings and Qt dialogs are English-only; translations unused")

    # Any remaining plugin directories that are empty can be removed.
    if plugins.is_dir():
        for directory in sorted((p for p in plugins.rglob("*") if p.is_dir()), reverse=True):
            try:
                directory.rmdir()
            except OSError:
                pass

    after = _files(app_dir)
    missing = [rel for rel in REQUIRED if not (app_dir / rel).is_file()]
    if missing:
        print("REQUIRED QT FILES MISSING:", missing, file=sys.stderr)
        return 2
    report = {
        "policy": "m8.1-qt-minimization-v1",
        "app_dir": str(app_dir),
        "before": {"files": len(before), "bytes": before_bytes},
        "after": {"files": len(after), "bytes": sum(p.stat().st_size for p in after)},
        "removed_file_count": len(removals),
        "removed_bytes": sum(item["bytes"] for item in removals),
        "removed": removals,
        "required_kept": list(REQUIRED),
        "kept_qt_top_level": sorted(p.name for p in ps.iterdir() if p.is_file()),
        "kept_qt_plugins": sorted(p.relative_to(ps).as_posix() for p in (ps / "plugins").rglob("*") if p.is_file()) if (ps / "plugins").is_dir() else [],
        "justification": {
            "kept": "QtCore/QtGui/QtWidgets runtime and bindings, qwindows platform, qmodernwindowsstyle, qico for the application icon, QtTest/QtTest.pyd for packaged self-tests, shiboken6 and Microsoft runtime DLLs.",
            "removed": "Qml/Quick/Pdf/Network/OpenGL/Svg modules and bindings, Mesa opengl32sw, unused image/icon/network/touch/platform plugins, and all Qt translations have no demonstrated application consumer.",
        },
    }
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"QT MINIMIZED: {len(before)} -> {len(after)} files; {before_bytes} -> {report['after']['bytes']} bytes; removed {len(removals)} files ({report['removed_bytes']} bytes)")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("app_dir", type=Path)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    return minimize(args.app_dir.resolve(), args.report.resolve())


if __name__ == "__main__":
    raise SystemExit(main())
