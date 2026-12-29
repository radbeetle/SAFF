# Building SAFF from source

These instructions assume a clean checkout of this repository only. No private
development workspace, external animation corpus or absolute path is needed.

## Prerequisites (development / build)

- **Windows x86-64** (required for the pinned `hkxc.exe` and packaged Windows
  build).
- **Python 3.15.2** (backend and CLI use the standard library only).
- **Java 25** (download
  [Eclipse Temurin Java 25 LTS](https://adoptium.net/temurin/releases/?version=25))
  for the bundled HKXPack CLI. Install it separately and ensure `java` is on
  `PATH`, or set `GENERALIZED_JAVA` to the full path of `java.exe` or
  `JAVA_HOME` to the JDK root. SAFF does not bundle or auto-download Java.
- For the GUI and packaged build only:

```powershell
python -m pip install -r requirements.txt
```

This installs `PySide6==6.12.1`, `shiboken6==6.12.1` and
`PyInstaller==6.22.3`, matching the pinned 1.0.0 build.

## Running the GUI or backend from source

From the repository root:

```powershell
python -B -m Generalized.gui
python -B -m Generalized.m3 input.hkx OutputDirectory
python -B -m Generalized.annotation_editor_cli scan input.hkx
```

`Generalized.m3` defaults to the public Standard95 output target; there is no
LE/SE selector and no extended-skeleton target.

## Regenerating and running the public synthetic fixtures and tests

```powershell
python -B tools/build_synthetic_fixtures.py
python -B -m unittest discover -s Generalized/tests -t . -v
python -B tools/qualify_annotations.py
python -B tools/qualify_annotation_editor.py
python -B tools/qualify_branding.py
python -B tools/audit_package.py
```

`tools/build_icons.py` regenerates the multi-size Windows ICO, the 256x256 Qt
icon PNG and the About illustration PNG from `saff_icon_new.png` and
`assets/about_flower.svg` (requires PySide6/QtSvg at build time only).

The fixture generator uses only project-owned reference data and the pinned
`hkxc.exe`. See [`TESTING.md`](TESTING.md) for what is and is not covered by
the public suite.

## Building the packaged Windows executable

```powershell
python -B tools/build_release.py --release-dir release_publication
python -B tools/audit_package.py --zip release_publication/SAFF.zip
python -B tools/qualify_packaged.py --release-dir release_publication
python -B tools/qualify_housekeeping.py --release-dir release_publication
```

Use `--release-dir <directory>` to build into a different output location
without replacing an existing candidate. `tools/build_release.py` runs
PyInstaller against `Generalized/gui/launch_gui.py`, bundles the pinned tools,
vanilla95 skeleton, pose data and branding resources inside `_internal/`,
applies the executable version resource from `tools/saff_version_info.txt`,
prunes unused Qt components and Qt Virtual Keyboard using
`tools/minimize_qtdeps.py`, writes `_internal/build_identity.json`, and creates
the portable distribution layout:

```text
SAFF/
    SAFF.exe
    README.md
    LICENSE
    Documentation/
        CHANGELOG.md
        CORRESPONDING_SOURCE.md
        NEXUS_PERMISSIONS.md
        THIRD_PARTY_NOTICES.md
        AI_DISCLOSURE.md
        notices/
    _internal/
```

Relative Markdown links in the packaged copies are rewritten for this layout
(developer docs remain in the source repository and are linked to the official
GitHub repository). The build fails closed on broken packaged links, forbidden
files or paths, and any generated `Logs/` or `*.log` files. It writes
`SAFF.zip` (a single `SAFF/` root folder), `SHA256SUMS.txt`,
`release_manifest.json` and `qt_minimization_report.json` into the chosen
release directory.

At runtime the GUI creates `<package root>/Logs/` automatically and writes
`saff-session.log` and `saff-session-diagnostics.log` there (or a per-user
temporary fallback if the package folder is read-only). Open Session Log
opens the current session log. Generated logs are never included in a fresh
release archive.

`SAFF.spec` is included as a relative-path reference spec; the supported build
entry point is `tools/build_release.py`, which also places the portable
documentation tree after PyInstaller finishes.

## Replacing Qt / PySide6 (LGPL relinking)

The one-folder package keeps Qt and PySide6 as separate DLLs, `.pyd` bindings
and plugins under `SAFF/_internal/PySide6/` and `SAFF/_internal/shiboken6/`.
There is no static linking of Qt into `SAFF.exe` and no DRM. A compatible
LGPL-3.0 build of Qt/PySide6 6.12.1 built from the exact corresponding source
named in [`CORRESPONDING_SOURCE.md`](../CORRESPONDING_SOURCE.md) can replace
those files. Reverse engineering of those LGPL-covered libraries for debugging
modifications is permitted under LGPL-3.0 / GPL-3.0.
