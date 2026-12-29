# SAFF conversion backend (`Generalized`)

`Generalized` is the production Python package used by the SAFF GUI, CLI and
packaged Windows executable. It is framework-neutral: nothing in this package
imports AAF, NAF, OStim, 4Stim or any other animation framework.

## Supported input and output

- **Input:** Skyrim Legendary Edition (LE, 32-bit `win32`) and Skyrim Special
  Edition (SE, 64-bit `amd64`) HKX animations (`hk_2010.2.0-r1`). The binary
  header is detected automatically; there is no LE/SE selector.
- **Output:** vanilla Fallout 4 human HKX (`hk_2014.1.0-r1`), 95-track
  Standard95 layout. This is the only public output target.
- **Annotations:** all meaningful timed events (`time`/`text` records) are
  preserved verbatim on target track 0 with original text, payloads,
  duplicates and same-timestamp ordering. Skyrim `trackName` strings are never
  copied into Fallout 4 output. Automatic framework-specific renaming is not
  performed.

Supported source layouts are named 99-track human clips, accepted named
242-track clips, and the reviewed anonymous 97-track body-only layout admitted
by the `body_only_97` frame-0 finger-print gate. Unsupported Havok versions or
layouts, behavior/skeleton HKX, float tracks, meaningful root/extracted motion,
malformed files and unrecognized track layouts are rejected with a diagnostic
category.

## Programmatic boundary

```python
from Generalized.api import convert_human, inspect_source

inspection = inspect_source("input.hkx", "inspect-dir")
result = convert_human("input.hkx", "new-output-directory")

if result.success:
    print(result.status, result.output_path, result.output_sha256)
    print(result.output_timing)
    print(result.provenance["retarget"]["annotation_policy"])
else:
    print(result.status, result.errors)
print(result.warnings)
```

`convert_human()` performs preflight inspection, runs the isolated conversion
worker, packs and unpacks with the pinned HKXPack CLI, validates the result,
and returns a `ConvertedClip` record. Optional `annotation_edit` rules
(individual rename or batch find/replace) apply before output generation.

The standalone generic annotation editor is available as a module or CLI:

```powershell
python -B -m Generalized.annotation_editor_cli scan clip.hkx
python -B -m Generalized.annotation_editor_cli preview clip.hkx --find OldEvent --replace NewEvent
python -B -m Generalized.annotation_editor_cli apply clip.hkx --find OldEvent --replace NewEvent --out-dir edited
```

By default the editor splits annotation text at the first `.` and rewrites only
the event name, preserving payloads verbatim. `--full-text` explicitly enables
whole-string editing. Existing files are never overwritten; edited copies get
an `_edited.hkx` suffix and are independently verified for transform and
timing invariance.

## Setup

1. **Python 3.15** (standard library only for the backend and CLI).
2. **Java 25** for HKXPack. Resolution order: explicit `java=`,
   `GENERALIZED_JAVA`, `JAVA_HOME/bin/java`, then `PATH`. Java is external and
   is not bundled or auto-downloaded.
3. Pinned tools and reference data under `Generalized/m3/tools`,
   `Generalized/m3/pose_data` and `Generalized/vanilla95`, verified by SHA-256
   before conversion.

Windows x86-64 is the supported platform for the pinned `hkxc.exe` and Java
launch path.

## Tests and fixture policy

```powershell
python -B -m unittest discover -s Generalized/tests -t . -v
```

The public test suite uses redistributable synthetic fixtures generated from
project-owned reference data (see `tools/build_synthetic_fixtures.py` and
`../docs/TESTING.md`). Third-party animation packs and private qualification
corpora are not part of this repository.
