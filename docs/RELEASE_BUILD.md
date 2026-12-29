# Release build instructions

For maintainers preparing a packaged SAFF 1.0.0 release from this repository.

## Build

```powershell
python -B tools/build_release.py --release-dir release_1.0.0
python -B tools/audit_package.py --zip release_1.0.0/SAFF.zip
python -B tools/qualify_packaged.py --release-dir release_1.0.0
python -B tools/qualify_housekeeping.py --release-dir release_1.0.0
```

Prerequisites and artifact layout are described in [`BUILDING.md`](BUILDING.md).
`--release-dir` allows a new candidate location without overwriting a previous
verification build. `tools/build_icons.py` regenerates the branded icon and
About illustration resources from `saff_icon_new.png` and
`assets/about_flower.svg` when needed.

The build script is fail-closed: it removes Qt Virtual Keyboard and unused Qt
components, deletes excluded assets, keeps generated `Logs/` and `*.log` files
out of the package, rewrites and verifies packaged documentation links, scans
text files for private absolute paths, and verifies that the bundled
`hkxpack-cli.jar` matches the upstream SHA-256
`393abbbdac009624733388ff671c9cee15207ff1a3356077f709a6b2b954b7c5`
and `hkxc.exe` matches
`53bb7e65ce22080ac7edf4dcc434eff966266e397e4af00927028bb802981e2c`.

## Portable distribution layout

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

`Logs/` is created automatically beside `SAFF.exe` at runtime and is never
part of a fresh archive.

## Before uploading anything

1. Confirm the activated `LICENSE` is present and unchanged, and that the
   remaining approvals (AI disclosure classification and corresponding-source
   hosting arrangement) are recorded before publication.
2. Run the public suite, both annotation qualification harnesses,
   `tools/qualify_branding.py`, packaged qualification and housekeeping
   checks; record results and hashes.
3. Run `tools/audit_package.py` on the source tree and final ZIP with zero
   findings.
4. Verify all 58 notice files are packaged under
   `Documentation/notices/` (not duplicated under `_internal/`), including
   LGPL/GPL texts, Qt third-party licenses, HKXPack MIT, Guava Apache-2.0,
   hkxc MIT/Apache-2.0, Python and PyInstaller notices.
5. Verify the extracted ZIP has one `SAFF/` root, `SAFF.exe` immediately
   visible, README/license at the root, `Documentation/` present and no
   generated logs or private files.
6. Verify Qt Virtual Keyboard and pruned Qt modules are absent, and that
   version 1.0.0 is consistent across the GUI, EXE version resource,
   `build_identity.json`, documentation and release artifacts.
7. Publish exact Qt/PySide6 6.12.1 corresponding-source archives with hashes
   and no-charge access instructions as described in
   [`CORRESPONDING_SOURCE.md`](../CORRESPONDING_SOURCE.md) so corresponding
   source is accessible when the application binaries become publicly
   available.
8. Confirm no third-party animation packs, private qualification evidence,
   credentials or personal local paths are included.
9. Keep the GitHub repository private until owner approval; do not publish
   unreviewed source or unresolved licensing material.
