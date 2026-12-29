# SAFF — Skyrim Animation to Fallout 4 HKX Converter

**Version 1.0.0 · Created by radbeetle**

[Official GitHub repository](https://github.com/radbeetle/SAFF) ·
[Nexus Mods profile](https://www.nexusmods.com/profile/radbeetle) ·
[Documentation](https://github.com/radbeetle/SAFF#readme)

SAFF converts human animations from Skyrim Legendary Edition (LE) and Skyrim
Special Edition (SE) into vanilla Fallout 4 human HKX animations. It is a
standalone desktop utility: **Skyrim does not need to be installed**, and you
do not need AAF, NAF, 4Stim or any other animation framework to run it.

## What it does

- Takes Skyrim LE (32-bit `win32`) and Skyrim SE (64-bit `amd64`) HKX animation
  files and converts them directly to Fallout 4 human HKX for the vanilla
  95-bone Standard95 skeleton. LE and SE files can be mixed in the same batch;
  the format is detected automatically from the binary header, with no LE/SE
  selector and no pre-conversion step.
- Handles **static poses** and **moving animations** within the supported
  skeleton and animation layouts described below.
- Supports **batch conversion**: add files or a folder, choose an output
  folder, convert selected rows. Each animation gets its own numbered output
  folder with a `converted.manifest.json` report, plus a top-level
  `batch-summary.json`. Existing outputs are never overwritten; duplicate
  output names are skipped and bad files are reported without stopping the
  batch.
- Includes basic **Make ESP / IDLE generation** for the converted animations,
  with optional staging and ESL flagging.
- **Preserves timed HKX annotation events** verbatim by default (text,
  payloads, duplicates, equal-timestamp ordering) on the Fallout 4 root
  annotation track, without copying Skyrim skeleton track names. SAFF does
  **not** automatically rename events for any framework.
- Includes an optional **Edit Annotations** tool (in the GUI and as a CLI) for
  plain-text event-name renaming: individual rename or batch Find/Replace,
  with preview, reset and cancel. Payloads are preserved by default; an
  explicit full-text mode is available. It writes only new `_edited.hkx`
  copies and never overwrites the original.
- Operates **framework-neutrally**: no AAF, NAF, OStim, 4Stim or other
  framework adapter is required or bundled.

For annotations: preserving text verbatim does **not** guarantee equivalent
framework behaviour. For example, Skyrim/OStim undress bitmasks and Fallout 4
biped equipment-slot bitmasks are different; **SAFF does not perform automatic
equipment-slot bitmask translation**. In-game delivery of preserved or renamed
annotations in Fallout 4 has **not** been verified; runtime testing remains
pending.

## Requirements and installation

- **Windows x86-64** (the pinned `hkxc.exe` codec and packaged executable are
  Windows x64).
- **Java 25** — required by the bundled HKXPack CLI, installed separately.
  Download [Eclipse Temurin Java 25 LTS](https://adoptium.net/temurin/releases/?version=25).
  SAFF does not bundle or auto-download Java. During conversion SAFF resolves
  Java from `GENERALIZED_JAVA`, `JAVA_HOME`, or `PATH`.
- **No Python installation is needed** to use the packaged Windows build.
  Extract `SAFF.zip` and run `SAFF\SAFF.exe`.
- **Skyrim does not need to be installed.**

## Package layout

The portable ZIP extracts into a single `SAFF` folder:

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
    Logs/            (created automatically when the application runs)
```

Session and diagnostics logs are written to `Logs\saff-session.log` and
`Logs\saff-session-diagnostics.log` next to `SAFF.exe`. **Open Session Log**
opens the current session log. Logs are not included in the release archive.

## Basic GUI workflow

1. Launch `SAFF.exe`.
2. Add Files or Add Folder (or drag and drop HKX files onto the window), then
   wait for inspection to finish. Inspection details show the detected source
   format (`Skyrim Legendary Edition (LE) — 32-bit HKX (win32)` or
   `Skyrim Special Edition (SE) — 64-bit HKX (amd64)`).
3. Tick the animations you want to convert and choose an output folder.
4. Click **Convert Selected**. Each result is reported as `Success`, `Success
   with warnings`, `Skipped`, or `Unsupported`, with a diagnostic category and
   technical detail in the manifest when something is rejected.
5. Optionally click **Make ESP** to create an IDLE plugin for the converted
   outputs, or **Edit Annotations** to scan and rename annotation event names.
   **Help → About SAFF** shows version, credits, links and licensing access.

## Known limitations

- Not every HKX file from Skyrim LE or SE is supported. Supported inputs are
  named 99-track Skyrim human clips, accepted named 242-track clips, and the
  reviewed anonymous 97-track body-only layout admitted by the
  `body_only_97` frame-0 fingerprint gate. Behavior/skeleton HKX, unsupported
  Havok versions or layouts, float tracks, meaningful root/extracted motion,
  malformed files and unrecognized track layouts are rejected with diagnostics.
- Cross-skeleton retargeting can require manual adjustment for precise
  contact, alignment or prop placement; SAFF does not perform scene-specific
  contact correction. Weapon/attachment helper bones carry calibration-dependent
  neutral offsets that may affect weapon alignment.
- **Root motion / extracted-motion conversion is not supported.**
- **Facial expression conversion is not supported.**
- Extended skeletons (ZeX/SOS) are not supported and are not part of the
  product.
- Annotation text is float32-timed (~1e-7 relative precision), and framework
  semantic translation (such as Skyrim to Fallout 4 equipment-slot masks) is
  out of scope. In-game annotation cue delivery is not claimed.

## Free to use, voluntary support

**Free to use. Donations appreciated.** If SAFF has helped you, voluntary
support is welcome through my [Nexus Mods
profile](https://www.nexusmods.com/profile/radbeetle). Donations are entirely
optional and will never be required to access any features. There are no
premium versions, paid features, paid early access, exclusive paid builds or
mandatory payments, and no donation pop-ups or payment integrations.

## Animation ownership and redistribution

SAFF does **not** own the animations you feed into it, and using SAFF does not
give you permission to redistribute those animations. Converted third-party
animations remain the property of their original creators. Before sharing a
converted pack, get permission from the original animation creators and follow
the game's and the distribution platform's rules.

Where third-party converted animation packs are released on Nexus Mods,
permission to redistribute the animations is separate from permission to
participate in the Donation Points system. See
[`docs/NEXUS_PERMISSIONS.md`](docs/NEXUS_PERMISSIONS.md) for details, including
the separate voluntary Donation Points sharing request.

## Source availability and licensing

SAFF is **source-available**, not OSI-approved open-source software. SAFF's
custom source-available license is in [`LICENSE`](LICENSE). Please do not
reupload, mirror or publish unauthorized modified distributions of SAFF
without explicit owner permission. Reusing portions of project-owned source
code in genuinely independent projects with attribution, and ordinary GitHub
development forks for contributing improvements upstream, are permitted
under the license. The license permits lawful commercial and non-commercial
use of SAFF as a tool while prohibiting unauthorized sale or paywalling of
SAFF itself.

Bundled third-party components keep their own licenses and notices in
[`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md), [`notices/`](notices/) and
[`CORRESPONDING_SOURCE.md`](CORRESPONDING_SOURCE.md).

## AI-assisted development

SAFF was created and developed by radbeetle using AI-assisted programming
tools.

The project began with my own experiments in manually retargeting Skyrim
animations to Fallout 4. I understood the process, but wanted to automate the
considerable amount of repetitive work involved.

AI tools were used extensively for code implementation, technical research,
debugging, automated testing and documentation. I directed the development
process, established the requirements, reviewed results, made design and
compatibility decisions, and performed manual testing in Fallout 4.

SAFF itself does not use generative AI to convert or create animations. It
performs conventional skeletal retargeting and Havok animation data
conversion.

The separate original saffron flower illustration used in the About SAFF
dialog was created specifically for SAFF during development discussions with
Linden and is disclosed separately in [`AI_DISCLOSURE.md`](AI_DISCLOSURE.md).
Nexus Mods AI classification and disclosure details are also provided there
and on the SAFF mod page when published.

## Reporting bugs

Please report bugs through the issue tracker of the
[official SAFF repository](https://github.com/radbeetle/SAFF) or via the
owner's [Nexus Mods profile](https://www.nexusmods.com/profile/radbeetle).
Include:

- SAFF version and Windows version;
- Java version;
- the exact source game and edition (Skyrim LE or SE);
- the diagnostic category and message from the inspection/conversion details;
- a minimal reproducer if you can share one **that you own or have permission
  to share** (do not upload third-party animations without permission);
- relevant `converted.manifest.json` or `batch-summary.json` content with any
  personal paths removed.

## Building from source

Developers can build SAFF from this clean repository. See
[`docs/BUILDING.md`](docs/BUILDING.md) for Python/Java prerequisites, running
the public synthetic test suite, and the release build command
(`python -B tools/build_release.py`). Technical architecture and fixture
policy are documented in [`docs/DEVELOPER_GUIDE.md`](docs/DEVELOPER_GUIDE.md)
and [`docs/TESTING.md`](docs/TESTING.md).

---

SAFF is not affiliated with or endorsed by Bethesda Softworks LLC, Havok/Autodesk
or any animation framework or mod author whose assets are processed with it.
