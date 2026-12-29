# SAFF desktop GUI

Launch from the project root with:

```powershell
python -m Generalized.gui
```

The GUI is a thin client over `Generalized.api`. It does not contain a
second converter and it does not shell out to the CLI.

## Dependency

The GUI needs one GUI-only package that the backend does not need:

```powershell
python -m pip install PySide6
```

The backend and CLI continue to work on a machine without PySide6. See
`requirements.txt` in this folder and
[`docs/DEVELOPER_GUIDE.md`](../../docs/DEVELOPER_GUIDE.md).

## Basic workflow

Add Files or Add Folder, wait for inspection, tick the animations you want,
choose an output folder, then choose Convert Selected.

Each converted animation is written to its own numbered folder such as
`my-animation__001` inside the chosen output folder, together with a
`converted.manifest.json` report and a top-level `batch-summary.json`.
Existing outputs are never overwritten.

## Skyrim LE and SE input

Both Skyrim Legendary Edition (LE) 32-bit HKX and Skyrim Special Edition (SE)
64-bit HKX files are accepted automatically and can be mixed in the same
batch. There is no LE/SE selector and no separate LE-to-SE conversion step.
Inspection details show the detected source format (LE/SE, pointer width and
endianness). Supported skeleton/animation-layout restrictions still apply to
both editions; unsupported, malformed or unrecognized files are reported with
a diagnostic category and never block the rest of the batch. Existing
personal-use and redistribution guidance is unchanged.

## Edit Annotations

The **Edit Annotations** button opens a generic annotation-name editor for
Skyrim LE/SE or Fallout 4 HKX files. It scans timed annotations, lists unique
event names with occurrence counts, supports individual renaming and batch
Find/Replace, previews changes before applying, and offers Reset and Cancel.
Event payloads after the first `.` (such as `.spank,0,1,0` or `.0xC80000`) are
preserved unless full-text editing is explicitly enabled. SAFF never
automatically renames framework-specific annotation text (for example OStim to
4Stim); any such replacement is an ordinary user-requested text edit. Edited
HKX files are written as new `_edited.hkx` copies; originals are never
overwritten, and transforms, frame counts and durations are verified unchanged.

