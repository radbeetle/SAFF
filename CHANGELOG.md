# Changelog

All notable changes to SAFF are recorded here.

## 1.0.0

Initial public release candidate.

- Application identity: **SAFF — Skyrim Animation to Fallout 4 HKX Converter**,
  version 1.0.0, `Created by radbeetle`, official GitHub repository
  `https://github.com/radbeetle/SAFF` and verified Nexus Mods profile
  `https://www.nexusmods.com/profile/radbeetle`.
- Recoloured saffron flower application icon applied to the packaged
  executable, main window, Windows taskbar and application dialogs, with a
  separate original saffron flower illustration in the new About SAFF dialog.
- About SAFF dialog with version, credits, links, license and third-party
  credits access, and the free-access / voluntary-support statement; restrained
  author/version credit in the main window.
- Native Skyrim Legendary Edition (LE, 32-bit `win32`) and Skyrim Special
  Edition (SE, 64-bit `amd64`) HKX input with automatic binary header
  detection; mixed LE/SE batches supported; Skyrim does not need to be
  installed.
- Direct conversion to vanilla Fallout 4 human HKX (Standard95, 95 tracks,
  `hk_2014.1.0-r1`) with `vanilla_rest` calibration.
- Static pose and moving animation support for named 99-track, accepted named
  242-track, and reviewed anonymous 97-track body-only layouts; categorized
  diagnostics for unsupported or malformed files.
- Batch conversion with isolated per-clip output folders, manifests and
  batch summaries; duplicate-name protection and cooperative cancellation.
- Basic framework-neutral Make ESP / IDLE generation with optional staging
  and ESL flagging.
- Generic timed annotation preservation by default (verbatim text, payloads,
  duplicates and equal-timestamp ordering on target track 0; Skyrim skeleton
  `trackName` values never copied).
- Generic annotation-name editor (GUI dialog and CLI: scan, unique names,
  individual rename, batch Find/Replace, preview, reset, cancel, default
  payload preservation, optional full-text mode, conversion-time editing)
  writing only new `_edited.hkx` copies.
- Minimized one-folder Windows x64 package with Qt Virtual Keyboard and
  unused Qt modules removed; third-party notices and LGPL/GPL attribution
  texts bundled, with exact Qt/PySide6 6.12.1 corresponding-source
  information.
- Clean standalone public source repository with redistributable synthetic
  fixtures and public qualification harnesses.
- Portable distribution layout: `SAFF.exe`, `README.md` and the license at the
  extracted root, with supplementary documentation and third-party notices
  under `Documentation/`; `_internal/` keeps the existing one-folder
  dependencies and LGPL library replacement layout.
- Application session and diagnostics logs moved to an automatically created
  `Logs/` directory beside `SAFF.exe`; generated logs are excluded from the
  release archive.
- Corrected the main window title so Qt no longer appends a redundant
  application-name suffix; title is
  `SAFF — Skyrim Animation to Fallout 4 HKX Converter`.
- Released under the custom source-available `LICENSE` (not OSI-approved
  open-source software); third-party components retain their own licenses.

### Known limitations and scope

No automatic equipment-slot bitmask translation; no root motion or facial
expression conversion; no ZeX/SOS or other extended-skeleton support; no
scene-specific contact correction; no framework adapters; in-game annotation
cue delivery not claimed.
