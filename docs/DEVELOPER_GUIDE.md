# SAFF developer guide

This document describes the source layout and technical boundaries for
maintainers. For the user-facing overview, see [`README.md`](../README.md);
for build commands, see [`BUILDING.md`](BUILDING.md).

## Source layout

| Path | Role |
| --- | --- |
| `Generalized/api.py` | Framework-neutral programmatic boundary (`inspect_source`, `convert_human`) |
| `Generalized/inspect_clip.py` | Source preflight and compatibility classification |
| `Generalized/hkx_format.py` | Binary Havok packfile header detection (Skyrim LE `win32`, SE `amd64`, Fallout 4, malformed/unsupported) |
| `Generalized/clip_job.py` | Isolated one-clip conversion orchestration, validation and manifest generation |
| `Generalized/profile.py` | Pinned Standard95 conversion profile, tool-hash verification and deterministic Java resolution |
| `Generalized/body97.py`, `pose_*.py`, `static_policy.py`, `motion_metrics.py` | Reviewed anonymous 97-track body-only gate, pose preparation and motion classification |
| `Generalized/annotations.py` | Framework-neutral timed event reading and preservation planning (`preserve_all_timed_events_on_root_track_v1`) |
| `Generalized/annotation_editor.py`, `annotation_editor_cli.py` | Generic annotation-name editor (scan, plan, targeted XML edit, codec round-trip and invariance verification) and CLI |
| `Generalized/m3/` | Retargeting engine, codec reader/encoder, skeleton parsing, `fo4_animation_template.xml`-based XML generation and CLI |
| `Generalized/m3/tools/` | Pinned `hkxc.exe`, upstream unmodified `hkxpack-cli.jar`, `human.json`, `skyrim_skeleton.xml`, `fo4_animation_template.xml` and third-party license texts |
| `Generalized/m3/pose_data/` | Sanitized 97-track name reference and vanilla-derived frame-0 translation fingerprint |
| `Generalized/vanilla95/fo4_vanilla95.xml` | 95-bone vanilla-derived Fallout 4 target skeleton |
| `Generalized/esp_tools/builder.py` | Fallout 4 ESP/IDLE writer, parser, ESL handling, staging and safe update/backup |
| `Generalized/gui/` | PySide6 desktop UI, batch controller, isolated inspection worker, ESP dialog, annotation dialog, About SAFF dialog, branding/icons/path helpers (`branding.py`, `icons.py`) and `--selftest` harness |
| `Generalized/gui/icons.py` | Resolves bundled icons/docs, portable `Documentation/` lookups and the automatic `Logs/` directory |
| `Generalized/tests/` | Public redistributable synthetic test suite |
| `assets/about_flower.svg` | Original SAFF About illustration source (rendered to `Generalized/gui/about_flower.png`; runtime needs no QtSvg) |
| `fixtures/synthetic/` | Committed codec-produced synthetic LE/SE HKX fixtures with manifest |
| `tools/` | Icon generator, fixture generator, release build, Qt minimization, qualification harnesses and provenance audit |
| `notices/` | Third-party licences, notices and Qt attribution texts |

## Conversion pipeline

1. `api.convert_human()` resolves the pinned Standard95 profile and verifies
   pinned tool SHA-256 hashes before any job runs.
2. `inspect_clip` / `hkx_format` decode the binary header and unpack the
   source with pinned `hkxc.exe`; `body97` may admit the reviewed anonymous
   97-track body-only layout via its frame-0 fingerprint gate.
3. `m3/engine.py` reads decoded tracks and timed events, checks source
   skeleton order, applies `vanilla_rest` calibration (target skeleton rest
   pose is the calibration authority), retargets transform channels to the
   95-track Standard95 target, and plans preservation of **all** meaningful
   timed annotation events on target track 0 (stable-sorted by time,
   equal-timestamp order preserved, Skyrim `trackName` values never copied).
   Optional `annotation_edit` rules apply at this stage.
4. `hkxpack-cli.jar` packs the generated FO4 XML to HKX; SAFF unpacks it with
   `hkxpack-cli.jar` again and validates spline data, timing, track count,
   emitted annotations and checksums before returning `ConvertedClip`.
5. The GUI aggregates per-clip manifests into `batch-summary.json` and never
   overwrites an existing output folder.

## Annotation policy and caveats

- Policy: `preserve_all_timed_events_on_root_track_v1`, framework-neutral.
- Default editor rules split annotation text at the first `.` and rename only
  the event-name portion, leaving payloads verbatim. `--full-text` / the
  "Edit complete text" checkbox explicitly opts into whole-string editing.
- No automatic OStim-to-4Stim renaming, no framework mapping database, no
  timeline/timestamp editing, no semantic translation of equipment-slot masks.
- HKX annotation `time` is float32 (~1e-7 relative precision);
  `clip_job.py` uses a float32-aware verification tolerance
  `max(1e-6, abs(expected_time) * 2e-7)` while text, count and order remain
  exact.
- `hkxc.exe` cannot re-encode arbitrary ElementTree-serialized XML (self-
  closing empty `hkparam` tags are rejected). `annotation_editor.py` therefore
  applies targeted substitutions to `<hkparam name="text">` nodes in the
  original decoded XML bytes and independently verifies
  transform/timing/track invariance.
- In-game annotation cue delivery in Fallout 4 has **not** been verified;
  runtime delivery remains unverified unless separately demonstrated.

## Portable distribution and logging

- `tools/build_release.py` keeps the established one-folder PyInstaller
  architecture, with dependencies and bundled runtime data under `_internal/`.
- The portable root holds `SAFF.exe`, `README.md` and the active `LICENSE`.
  Supplementary documents and third-party notices live under
  `Documentation/`; packaged relative links are rewritten for that layout.
- `Generalized/gui/icons.py` centralises package-root, documentation and log
  path resolution. Frozen builds use the executable directory; source mode
  uses the repository root.
- `MainWindow` creates `<package root>/Logs/` automatically and writes
  `saff-session.log` and `saff-session-diagnostics.log`. Explicit `log_path`
  arguments (used by selftests) are still honoured. If the primary folder is
  not writable, logging falls back to a per-user temporary `SAFF/Logs` folder.
- Application identity is configured by `configure_application()` in
  `Generalized/gui/app.py`; `applicationDisplayName` is deliberately empty so
  Qt does not append a redundant application-name suffix to the native window
  title.

## Excluded functionality

The public repository intentionally excludes ZeX/SOS extended-skeleton data,
mappings and experimental conversion paths, legacy converter code,
third-party animation packs, private qualification corpora and historical
executables. `human.json` is kept byte-identical to the pinned qualified file
to preserve its SHA-256; its unused `"target": "fo4_skeleton.xml"` and
`"zex"` profile entries are legacy keys with no corresponding assets or code
in the public distribution.

## Adding a dependency

Do not add third-party dependencies without checking licence compatibility
and notice/corresponding-source obligations. Update `requirements.txt`,
`THIRD_PARTY_NOTICES.md`, `notices/`, `CORRESPONDING_SOURCE.md` and the pinned
hashes in `profile.py` together.
