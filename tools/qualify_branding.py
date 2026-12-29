"""Public branding and About SAFF dialog qualification.

Run from the SAFF repository root:
    python -B tools/qualify_branding.py [--screenshots DIR] [--scale 1.0]

Checks icon resources, product identity, version consistency, About dialog
content/links/illustration/close behaviour and layout sizing. Screenshots of
the main window and About dialog are written when --screenshots is given.
"""
from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import os
import re
import struct
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from PySide6.QtWidgets import QApplication, QDialog, QPushButton  # noqa: E402
from Generalized.gui import __version__  # noqa: E402
from Generalized.gui.about_dialog import AboutDialog  # noqa: E402
from Generalized.gui.app import MainWindow, configure_application  # noqa: E402
from Generalized.gui.branding import (  # noqa: E402
    ABOUT_CAPTION, ABOUT_EXPANSION, AUTHOR_CREDIT, DOCUMENTATION_URL,
    FREE_SUPPORT_STATEMENT, FULL_PRODUCT_NAME, GITHUB_REPOSITORY_URL,
    NEXUS_PROFILE_URL, VERSION, WINDOW_CREDIT,
)
from Generalized.gui.icons import app_icon, resource_path  # noqa: E402


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def ico_sizes(path: Path) -> list[int]:
    data = path.read_bytes()
    reserved, kind, count = struct.unpack_from("<HHH", data, 0)
    if (reserved, kind) != (0, 1):
        raise ValueError("invalid ICONDIR")
    sizes = []
    for i in range(count):
        width, height = struct.unpack_from("<BB", data, 6 + i * 16)
        sizes.append(width or 256)
    return sizes


def version_consistency() -> dict:
    readme = (REPO / "README.md").read_text(encoding="utf-8")
    changelog = (REPO / "CHANGELOG.md").read_text(encoding="utf-8")
    spec = (REPO / "tools" / "saff_version_info.txt").read_text(encoding="utf-8")
    build = (REPO / "tools" / "build_release.py").read_text(encoding="utf-8")
    checks = {
        "gui_init": __version__ == VERSION,
        "readme": f"Version {VERSION}" in readme and FULL_PRODUCT_NAME in readme,
        "changelog": f"## {VERSION}" in changelog,
        "exe_version_resource": "'1.0.0'" in spec and "filevers=(1, 0, 0, 0)" in spec,
        "build_identity": '"version": "1.0.0"' in build,
        "active_license": (REPO / "LICENSE").is_file() and not (REPO / "LICENSE.DRAFT.md").exists(),
        "readme_license": "[`LICENSE`](LICENSE)" in readme,
    }
    return {"version": VERSION, "checks": checks, "passed": all(checks.values())}


def native_window_title(window) -> str | None:
    if os.name != "nt":
        return None
    try:
        buffer = ctypes.create_unicode_buffer(512)
        ctypes.windll.user32.GetWindowTextW(int(window.winId()), buffer, 512)
        return buffer.value
    except Exception:
        return None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--screenshots", type=Path, default=None)
    parser.add_argument("--scale", type=float, default=1.0)
    args = parser.parse_args()

    failures: list[str] = []
    ico = REPO / "saff-icon.ico"
    sizes = ico_sizes(ico) if ico.is_file() else []
    expected_sizes = [16, 24, 32, 48, 64, 128, 256]
    if sizes != expected_sizes:
        failures.append(f"ICO sizes {sizes} != {expected_sizes}")
    vc = version_consistency()
    if not vc["passed"]:
        failures.append(f"version consistency failed: {vc['checks']}")

    app = QApplication.instance() or QApplication(["SAFF-branding-qualification"])
    configure_application(app)
    icon = app_icon()
    if icon.isNull():
        failures.append("app_icon() returned a null QIcon")
    if app.applicationDisplayName() != "":
        failures.append(f"applicationDisplayName must be empty, got {app.applicationDisplayName()!r}")
    log_dir = Path(tempfile.gettempdir()) / "SAFF-qual-branding-logs" / str(os.getpid()) / "Logs"
    window = MainWindow(log_path=log_dir / "saff-session.log")
    window.show()
    app.processEvents()
    native_title = native_window_title(window)
    window_title = window.windowTitle()
    if window.windowTitle() != FULL_PRODUCT_NAME:
        failures.append(f"main window title mismatch: {window.windowTitle()!r}")
    if os.environ.get("QT_QPA_PLATFORM", "").lower() == "windows" and native_title != FULL_PRODUCT_NAME:
        failures.append(f"native main window title mismatch: {native_title!r}")
    if window.credit_label.text() != WINDOW_CREDIT:
        failures.append("main window credit mismatch")
    if window.windowIcon().isNull():
        failures.append("main window icon is null")
    if not hasattr(window, "about_btn") or not hasattr(window, "about_action"):
        failures.append("About entry point missing from main window")

    about = AboutDialog(window)
    about.show()
    app.processEvents()
    info = about.qualification_info()
    expected = {
        "window_title": "About SAFF",
        "name": "SAFF",
        "version": f"Version {VERSION}",
        "expansion": ABOUT_EXPANSION,
        "author": AUTHOR_CREDIT,
    }
    for key, value in expected.items():
        if info[key] != value:
            failures.append(f"About {key}: {info[key]!r} != {value!r}")
    if info["icon_is_null"]:
        failures.append("About dialog icon is null")
    if info["illustration_null"]:
        failures.append("About illustration PNG did not load")
    if ABOUT_CAPTION not in info["caption"]:
        failures.append("About caption missing")
    if FREE_SUPPORT_STATEMENT not in info["support"]:
        failures.append("About free-access/voluntary-support statement missing")
    if info["links"] != {"nexus": NEXUS_PROFILE_URL, "github": GITHUB_REPOSITORY_URL, "docs": DOCUMENTATION_URL}:
        failures.append(f"About links mismatch: {info['links']}")
    if not info["has_close_button"]:
        failures.append("About Close button missing")
    if not info["license_document_exists"]:
        failures.append(f"About license document missing: {info['license_document']}")
    if not info["credits_document_exists"]:
        failures.append(f"About third-party credits document missing: {info['credits_document']}")
    if Path(info["license_document"]).name != "LICENSE":
        failures.append(f"About license is not active LICENSE: {info['license_document']}")
    labels = {b.text(): b for b in about.findChildren(QPushButton)}
    for label in ("Nexus Mods profile", "GitHub repository", "Documentation", "License", "Third-party credits", "Close"):
        if label not in labels:
            failures.append(f"About dialog missing control: {label}")

    # Scaling / readability checks: word wrap on prose, minimum width and
    # close behaviour under the requested display scale factor.
    if not about.caption_label.wordWrap() or not about.support_label.wordWrap():
        failures.append("About prose labels do not word-wrap")
    if about.minimumWidth() > 1024:
        failures.append(f"About minimum width {about.minimumWidth()} exceeds narrow-desktop budget")
    if about.sizeHint().width() > 1200:
        failures.append(f"About sizeHint width {about.sizeHint().width()} is too wide")

    screenshots = []
    if args.screenshots is not None:
        out = args.screenshots.resolve()
        out.mkdir(parents=True, exist_ok=True)
        suffix = "" if args.scale == 1.0 else f"_{str(args.scale).replace('.', 'p')}x"
        main_target = out / f"main_window{suffix}.png"
        about_target = out / f"about_dialog{suffix}.png"
        if not window.grab().save(str(main_target)):
            failures.append(f"failed to save {main_target}")
        else:
            screenshots.append(str(main_target))
        if not about.grab().save(str(about_target)):
            failures.append(f"failed to save {about_target}")
        else:
            screenshots.append(str(about_target))

    about.close_button.click()
    if about.result() != QDialog.DialogCode.Rejected:
        failures.append("About Close button did not close the dialog")
    window.close()

    report = {
        "scale_factor": args.scale,
        "window_title": window_title,
        "native_window_title": native_title,
        "application_display_name": app.applicationDisplayName(),
        "icon_ico_sizes": sizes,
        "icon_ico_sha256": sha256_file(ico),
        "icon_source_sha256": sha256_file(REPO / "saff_icon_new.png"),
        "about_flower_png_sha256": sha256_file(resource_path("Generalized", "gui", "about_flower.png")),
        "about_flower_svg_sha256": sha256_file(REPO / "assets" / "about_flower.svg"),
        "version_consistency": vc,
        "about_info": info,
        "about_size_hint": [about.sizeHint().width(), about.sizeHint().height()],
        "screenshots": screenshots,
        "failures": failures,
        "passed": not failures,
    }
    print(json.dumps(report, indent=2))
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
