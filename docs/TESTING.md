# Testing and qualification scope

## Publicly reproducible tests (in this repository)

Run from the repository root:

```powershell
python -B tools/build_synthetic_fixtures.py
python -B -m unittest discover -s Generalized/tests -t . -v
python -B tools/qualify_annotations.py
python -B tools/qualify_annotation_editor.py
python -B tools/qualify_branding.py
python -B tools/build_release.py --release-dir release_publication
python -B tools/audit_package.py --zip release_publication/SAFF.zip
python -B tools/qualify_packaged.py --release-dir release_publication
python -B tools/qualify_housekeeping.py --release-dir release_publication
```

The public suite covers:

- SHA-256 integrity and LE/SE header classification of all 8 committed
  synthetic fixtures;
- conversion of LE and SE anonymous 97-track body-only and named 99-track
  fixtures to Standard95, with identical output for equivalent LE/SE pairs;
- independent HKXPack unpack verification of emitted annotation events,
  track names, track count and timing;
- annotation preservation planning and generic annotation-name editor
  (payload preservation, full-text mode, no-overwrite, preview/reset,
  conversion-time equivalence);
- ESP/IDLE creation, update, backup, staging, ESL flags and malformed plugin
  rejection using synthetic inputs;
- offscreen Qt GUI smoke tests for the main window, About dialog, annotation
  dialog, default `Logs/` directory creation, documentation path resolution and
  application icon resources;
- packaged executable checks on a fresh extraction of the release ZIP: single
  `SAFF/` root, portable documentation layout and relative links, complete
  notice inventory, no generated logs in the archive, corrected native window
  title, log creation from a different working directory, Open Session Log
  target, worker/conversion/ESP smoke checks and comparison of representative
  conversion output with the previous qualified candidate;
- pinned tool hashes, Standard95-only profile and absence of excluded assets
  or private absolute paths.

`tools/build_synthetic_fixtures.py` generates fixtures solely from
project-owned reference data and the pinned `hkxc.exe`, decodes each back, and
asserts the expected timed events before writing them.

## Private qualification (owner workspace only)

Additional owner-side qualification harnesses use genuine third-party
animation corpora, controlled LE conversions of those corpora, retail Fallout
4 data and FO4Dump validation. Those harnesses and fixtures are **not**
committed to this public repository. Private results are reported separately
from the publicly reproducible checks above; no public gate replaces or
weakens them.

## Manual Windows and Fallout 4 runtime acceptance

The owner manually launched and tested the branded 1.0.0 application and
visually accepted the main window, corrected application icon and About
dialog. That acceptance is carried forward for the publication housekeeping
build, which changes only distribution layout, log location and the window
title suffix; a short smoke check of the extracted package layout,
documentation access, startup and logging covers the changed areas.

Runtime acceptance of converted genuine LE moving animations in Fallout 4 and
in-game annotation cue delivery remain **explicitly unverified** unless
separately demonstrated and recorded. **No runtime annotation delivery is
claimed by SAFF or by the public test suite.**
