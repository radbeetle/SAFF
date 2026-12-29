# -*- mode: python ; coding: utf-8 -*-

# Relative-path reference spec. The supported release build is
# `python -B tools/build_release.py --release-dir <dir>`, which adds Qt
# minimization, the portable distribution layout (README/LICENSE/
# Documentation/notices) and audits. PyInstaller's generated spec is written
# to the build directory so this reference file is never overwritten.

from pathlib import Path

SPECPATH = Path(SPECPATH)
REPO = SPECPATH.parent

datas = [
    (str(REPO / "Generalized" / "m3" / "tools"), "Generalized/m3/tools"),
    (str(REPO / "Generalized" / "vanilla95"), "Generalized/vanilla95"),
    (str(REPO / "Generalized" / "m3" / "pose_data"), "Generalized/m3/pose_data"),
    (str(REPO / "saff-icon.ico"), "."),
    (str(REPO / "saff-icon.png"), "."),
    (str(REPO / "Generalized" / "gui" / "about_flower.png"), "Generalized/gui"),
]

a = Analysis(
    [str(REPO / "Generalized" / "gui" / "launch_gui.py")],
    pathex=[str(REPO)],
    binaries=[],
    datas=datas,
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='SAFF',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=[str(REPO / "saff-icon.ico")],
    version=str(REPO / "tools" / "saff_version_info.txt"),
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='SAFF',
)
