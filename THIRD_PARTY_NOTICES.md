# Third-party notices

SAFF bundles or depends on third-party software. Those components are **not**
covered by SAFF's own source-available license; each remains under its
respective license, and all rights granted by those licenses are preserved.
Full license texts and attributions are in [`notices/`](notices/).

| Component | Version | License | Notices |
| --- | --- | --- | --- |
| HKXPack CLI (`hkxpack-cli.jar`) | 0.1.6-beta | MIT for HKXPack code; embedded Guava 19.0 Apache-2.0 (Public Suffix List MPL-2.0 conservatively) | `notices/HKXPack-MIT.txt`, `Guava-19.0-COPYING.txt`, `Apache-2.0.txt`, `MPL-2.0.txt`, `CLASSXML_PROVENANCE.txt` |
| hkxc (serde-hkx CLI, `hkxc.exe`) | 2.0.0 | MIT OR Apache-2.0 | `notices/hkxc-MIT.txt`, `hkxc-APACHE-2.0.txt`, `Generalized/m3/tools/LICENSES.hkxc.toml` |
| Qt / PySide6 / shiboken6 | 6.12.1 | LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only (SAFF uses the LGPL-3.0 route) | `notices/LGPL-3.0.txt`, `GPL-2.0.txt`, `GPL-3.0.txt`, `QT_BUILD_INFO.txt`, `QT_PYSIDE_NOTICE.txt`, `qt/LICENSES/` |
| CPython | 3.15.2 | PSF-2.0 and incorporated notices | `notices/Python-3.15.2-LICENSE.txt`, `libffi-LICENSE.txt`, `Mesa-license.rst` |
| PyInstaller | 6.22.3 | GPL-2.0-or-later with Bootloader Exception; runtime hooks Apache-2.0 | `notices/PyInstaller-COPYING.txt`, `GPL-2.0.txt`, `Apache-2.0.txt` |
| Microsoft VC++ runtime | packaged DLLs | Microsoft runtime terms | `notices/MICROSOFT_RUNTIME.txt` |

**Java 25** is an external prerequisite (download
[Eclipse Temurin Java 25 LTS](https://adoptium.net/temurin/releases/?version=25));
it is not bundled or auto-downloaded.

**Runtime reference data provenance** is documented in
[`docs/DATA_PROVENANCE.md`](docs/DATA_PROVENANCE.md). Vanilla Fallout 4 and
Skyrim derived reference data and the XPMSSE-derived source skeleton are
retained with credit; no third-party animation packs are included.

**Important:** the `CLASSXML_PROVENANCE.txt` statement is informational and
grants no rights. HKXPack's MIT license covers HKXPack's code, not the Havok
class-reflection metadata embedded in its upstream JAR. The legal status of
that metadata remains unresolved; see `notices/CLASSXML_PROVENANCE.txt`.

Nothing in SAFF's custom source-available license restricts modification or
replacement of LGPL-covered libraries, or reverse engineering of the combined
application as necessary to debug modifications to those libraries. Qt Virtual
Keyboard and unused Qt modules are excluded from the build.

Corresponding-source information, exact SHA-256 hashes, no-charge access
instructions and compatible-library replacement instructions are in
[`CORRESPONDING_SOURCE.md`](CORRESPONDING_SOURCE.md) and
[`docs/BUILDING.md`](docs/BUILDING.md). SAFF's own custom source-available
license is [`LICENSE`](LICENSE) (not OSI-approved open-source software).
