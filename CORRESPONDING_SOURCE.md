# Qt / PySide6 corresponding source

The packaged SAFF Windows build uses unmodified official PySide6 6.12.1 wheels
containing Qt 6.12.1 (`Qt6Core`, `Qt6Gui`, `Qt6Widgets`, `Qt6Test`) and
shiboken6 6.12.1, under the **LGPL-3.0-only** option of
`LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only`.

Exact corresponding source for the distributed binaries:

| File | Bytes | SHA-256 | Upstream URL |
| --- | ---: | --- | --- |
| `qtbase-everywhere-src-6.12.1.tar.xz` | 51,507,200 | `cd837bb9fd631e20439a04eaa0c2f252f19ad92fdf5adf10229d0fbc2fab2d53` | `https://download.qt.io/official_releases/qt/6.12/6.12.1/submodules/qtbase-everywhere-src-6.12.1.tar.xz` |
| `pyside-setup-everywhere-src-6.12.1.tar.xz` (contains shiboken6) | 18,260,624 | `0aa1cc6fccad1a3d326c01a793597d2c7cc9c81a9da2c2dd37e5d0bab04f2300` | `https://download.qt.io/official_releases/QtForPython/pyside6/PySide6-6.12.1-src/pyside-setup-everywhere-src-6.12.1.tar.xz` |
| **Total** | **69,767,824** | | |

Both archives together are 69,767,824 bytes. They contain the upstream CMake
configuration, build scripts and installation rules; SAFF makes no
modifications to Qt, PySide6 or shiboken6.

## No-charge access to the exact corresponding source

The prepared distribution arrangement (pending final owner approval and
publication; the archives are **not yet publicly available**) provides
equivalent no-charge access through two documented locations:

1. **Official SAFF GitHub Release (tag `v1.0.0`)** — intended static release
   assets, with the exact filenames and SHA-256 hashes above in the release
   notes:
   - `https://github.com/radbeetle/SAFF/releases/download/v1.0.0/qtbase-everywhere-src-6.12.1.tar.xz`
   - `https://github.com/radbeetle/SAFF/releases/download/v1.0.0/pyside-setup-everywhere-src-6.12.1.tar.xz`
   - Release page: `https://github.com/radbeetle/SAFF/releases/tag/v1.0.0`
2. **Optional Nexus Mods companion download** — clearly labelled
   **"SAFF third-party corresponding source (Qt/PySide6 6.12.1)"**. The
   prepared companion ZIP is
   `SAFF-third-party-corresponding-source-Qt-PySide6-6.12.1.zip`
   (69,768,812 bytes, SHA-256
   `ad6a5e7783397fc6bdde811953972896348c83b2a1582f18c0315191fc44a640`),
   containing the same two archives and a hash/instructions file, with a
   visible notice on the SAFF Nexus Mods file page linking to the GitHub
   Release assets.

Both locations are offered at no charge. A bare upstream homepage link is not
used as the sole source offer. SAFF's packaged `Documentation/CORRESPONDING_SOURCE.md`
and the public release notes carry the same hashes and instructions so
recipients can verify the exact archives.

## Relinking / compatible-library replacement

Qt and PySide6 are dynamic libraries kept as separate, replaceable files in
`SAFF/_internal/PySide6/` and `SAFF/_internal/shiboken6/`. There is no static
linking of Qt into `SAFF.exe` and no DRM restricting replacement. A user may
replace those DLLs, `.pyd` bindings and plugins with a compatible LGPL-3.0
build of Qt/PySide6 6.12.1 built from the corresponding source. Reverse
engineering of the LGPL-covered libraries for debugging modifications to
those libraries is permitted under LGPL-3.0 / GPL-3.0.

See `notices/QT_BUILD_INFO.txt`, `notices/QT_PYSIDE_NOTICE.txt`,
`notices/LGPL-3.0.txt`, `notices/GPL-3.0.txt`, `notices/qt/LICENSES/` and
[`docs/BUILDING.md`](docs/BUILDING.md).
