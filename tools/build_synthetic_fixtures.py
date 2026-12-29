"""Generate redistributable synthetic HKX fixtures for the public test suite.

All transform data and track names come from project-owned reference data:

- ``Generalized/m3/pose_data/97_track_fingerprint.json`` (sanitized first 97
  Skyrim skeleton bone names);
- ``Generalized/m3/pose_data/body97_reference_frame0.json`` (97 frame-0
  translations regenerated from the vanilla Skyrim SE male idle);
- ``Generalized/m3/tools/skyrim_skeleton.xml`` (XPMSSE-derived source skeleton
  retained with credit under the documented distribution decision).

Annotation text is invented for these fixtures (``Synthetic.*``), contains no
framework-specific event names and is authored for this repository. No
third-party animation pack or private qualification fixture is read.

The XML follows the pinned ``hkxc.exe`` 2010 packfile grammar and is packed to
Skyrim LE (``win32``) and SE (``amd64``) HKX with that same pinned codec. Every
fixture is decoded back and its timed events are asserted equal to the intended
control list before it is written to ``fixtures/synthetic/``.
"""
from __future__ import annotations

import hashlib
import json
import struct
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from Generalized.annotations import read_events  # noqa: E402
from Generalized.m3.skeleton import parse_packfile_skeleton  # noqa: E402

HKXC = REPO / "Generalized" / "m3" / "tools" / "hkxc.exe"
POSE_DATA = REPO / "Generalized" / "m3" / "pose_data"
TOOLS = REPO / "Generalized" / "m3" / "tools"
OUT = REPO / "fixtures" / "synthetic"
MANIFEST = OUT / "synthetic_fixtures.json"
FRAMES = 4
FRAME_DURATION = 1.0 / 30.0
DURATION = (FRAMES - 1) * FRAME_DURATION


def _xml_escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _events_xml(events: list[tuple[float, str]]) -> str:
    return "".join(
        f'<hkobject><hkparam name="time">{t:.6f}</hkparam>'
        f'<hkparam name="text">{_xml_escape(text)}</hkparam></hkobject>'
        for t, text in events
    )


def _build_xml(
    track_names: list[str],
    translations: list[tuple[float, float, float]],
    events_by_track: dict[int, list[tuple[float, str]]],
) -> str:
    num_tracks = len(track_names)
    assert len(translations) == num_tracks
    headers = (bytes([0x49, 0x07, 0x00, 0x00]) * num_tracks)
    channels = b"".join(struct.pack("<3f", *[float(v) for v in xyz]) for xyz in translations)
    data = headers + channels
    tracks = "\n".join(
        f'\t\t\t\t<hkobject><hkparam name="trackName">{_xml_escape(track_names[i])}</hkparam>'
        f'<hkparam name="annotations" numelements="{len(events_by_track.get(i, []))}">'
        f'{_events_xml(events_by_track.get(i, []))}</hkparam></hkobject>'
        for i in range(num_tracks)
    )
    return f"""<?xml version='1.0' encoding='ascii'?>
<hkpackfile classversion="8" contentsversion="hk_2010.2.0-r1" toplevelobject="#0001">
\t<hksection name="__data__">
\t\t<hkobject name="#0003" class="hkaSplineCompressedAnimation" signature="0x792ee0bb">
\t\t\t<hkparam name="type">HK_SPLINE_COMPRESSED_ANIMATION</hkparam>
\t\t\t<hkparam name="duration">{DURATION:.6f}</hkparam>
\t\t\t<hkparam name="numberOfTransformTracks">{num_tracks}</hkparam>
\t\t\t<hkparam name="numberOfFloatTracks">0</hkparam>
\t\t\t<hkparam name="extractedMotion">null</hkparam>
\t\t\t<hkparam name="annotationTracks" numelements="{num_tracks}">
{tracks}
\t\t\t</hkparam>
\t\t\t<hkparam name="numFrames">{FRAMES}</hkparam>
\t\t\t<hkparam name="numBlocks">1</hkparam>
\t\t\t<hkparam name="maxFramesPerBlock">256</hkparam>
\t\t\t<hkparam name="maskAndQuantizationSize">{4 * num_tracks}</hkparam>
\t\t\t<hkparam name="blockDuration">8.500000</hkparam>
\t\t\t<hkparam name="blockInverseDuration">0.117647</hkparam>
\t\t\t<hkparam name="frameDuration">{FRAME_DURATION:.6f}</hkparam>
\t\t\t<hkparam name="blockOffsets" numelements="1">0</hkparam>
\t\t\t<hkparam name="floatBlockOffsets" numelements="1">{len(data)}</hkparam>
\t\t\t<hkparam name="transformOffsets" numelements="0"></hkparam>
\t\t\t<hkparam name="floatOffsets" numelements="0"></hkparam>
\t\t\t<hkparam name="data" numelements="{len(data)}">{' '.join(map(str, data))}</hkparam>
\t\t\t<hkparam name="endian">0</hkparam>
\t\t</hkobject>
\t\t<hkobject name="#0004" class="hkaAnimationBinding" signature="0x66eac971">
\t\t\t<hkparam name="originalSkeletonName">NPC Root [Root]</hkparam>
\t\t\t<hkparam name="animation">#0003</hkparam>
\t\t\t<hkparam name="transformTrackToBoneIndices" numelements="0"></hkparam>
\t\t\t<hkparam name="floatTrackToFloatSlotIndices" numelements="0"></hkparam>
\t\t\t<hkparam name="blendHint">NORMAL</hkparam>
\t\t</hkobject>
\t\t<hkobject name="#0002" class="hkaAnimationContainer" signature="0x8dc20333">
\t\t\t<hkparam name="skeletons" numelements="0"></hkparam>
\t\t\t<hkparam name="animations" numelements="1">#0003</hkparam>
\t\t\t<hkparam name="bindings" numelements="1">#0004</hkparam>
\t\t\t<hkparam name="attachments" numelements="0"></hkparam>
\t\t\t<hkparam name="skins" numelements="0"></hkparam>
\t\t</hkobject>
\t\t<hkobject name="#0001" class="hkRootLevelContainer" signature="0x2772c11e">
\t\t\t<hkparam name="namedVariants" numelements="1">
\t\t\t\t<hkobject><hkparam name="name">Merged Animation Container</hkparam><hkparam name="className">hkaAnimationContainer</hkparam><hkparam name="variant">#0002</hkparam></hkobject>
\t\t\t</hkparam>
\t\t</hkobject>
\t</hksection>
</hkpackfile>
"""


def _make(name: str, profile: str, platform: str,
          track_names: list[str], translations: list[tuple[float, float, float]],
          events_by_track: dict[int, list[tuple[float, str]]], note: str) -> dict:
    OUT.mkdir(parents=True, exist_ok=True)
    hkx_path = OUT / f"{name}.hkx"
    with tempfile.TemporaryDirectory(prefix="saff-fixture-build-") as temp:
        xml_path = Path(temp) / f"{name}.xml"
        decoded_path = Path(temp) / f"{name}.decoded.xml"
        xml_path.write_text(_build_xml(track_names, translations, events_by_track), encoding="ascii")
        proc = subprocess.run([str(HKXC), "convert", "-i", str(xml_path),
                               "-o", str(hkx_path), "-v", platform],
                              capture_output=True, text=True)
        if proc.returncode != 0 or not hkx_path.is_file():
            raise RuntimeError(f"hkxc pack failed for {name}: {proc.stderr[:600]}")
        proc = subprocess.run([str(HKXC), "convert", "-i", str(hkx_path),
                               "--format", "xml", "-o", str(decoded_path)],
                              capture_output=True, text=True)
        if proc.returncode != 0 or not decoded_path.is_file():
            raise RuntimeError(f"hkxc decode failed for {name}: {proc.stderr[:600]}")
        actual = [(e["source_track_index"], round(e["time"], 6), e["text"])
                  for e in read_events(ET.parse(decoded_path).getroot())]
    expected = [(i, round(t, 6), text)
                for i in sorted(events_by_track) for t, text in events_by_track[i]]
    if actual != expected:
        raise RuntimeError(f"{name}: decoded events {actual} != expected {expected}")
    return {
        "name": name,
        "platform": platform,
        "profile": profile,
        "note": note,
        "duration": DURATION,
        "num_frames": FRAMES,
        "num_tracks": len(track_names),
        "path": f"fixtures/synthetic/{name}.hkx",
        "sha256": hashlib.sha256(hkx_path.read_bytes()).hexdigest(),
        "expected_events": [
            {"source_track_index": i, "time": t, "text": text}
            for i, t, text in expected
        ],
    }


def main() -> int:
    ref = json.loads((POSE_DATA / "body97_reference_frame0.json").read_text(encoding="utf-8"))
    anon97_names = [""] * 97
    anon97_trans = [tuple(v) for v in ref["translations_frame0"]]
    assert len(anon97_trans) == 97

    skeleton = parse_packfile_skeleton(str(TOOLS / "skyrim_skeleton.xml"))
    named99_names = list(skeleton.bones[:99])
    named99_trans = list(skeleton.t[:99])

    rich97 = {
        0: [(0.0, "Synthetic.Start"),
            (0.2, "Synthetic.Event.arg,1,0"),
            (0.2, "Synthetic.Event.arg,1,0"),
            (0.2, "Synthetic.DupAtTime"),
            (0.299999, "Synthetic.End")],
        2: [(0.1, "UnmappedTrack.Synthetic.0x2C90004")],
    }
    rich99 = {
        0: [(0.0, "Synthetic.Start"),
            (0.1, "Synthetic.Event.arg,1,0"),
            (0.1, "Synthetic.Event.arg,1,0")],
        3: [(0.2, "UnmappedTrack.Synthetic.0x8")],
    }

    fixtures = [
        _make("le_anon97_rich", "body_only_97", "win32", anon97_names, anon97_trans, rich97,
              "LE anonymous 97 body-only: duplicates, payloads, same-timestamp, unmapped track"),
        _make("se_anon97_rich", "body_only_97", "amd64", anon97_names, anon97_trans, rich97,
              "SE anonymous 97 body-only: same control set in amd64"),
        _make("le_anon97_clean", "body_only_97", "win32", anon97_names, anon97_trans, {},
              "LE anonymous 97 body-only: no timed events (control)"),
        _make("se_anon97_clean", "body_only_97", "amd64", anon97_names, anon97_trans, {},
              "SE anonymous 97 body-only: no timed events (control)"),
        _make("le_named99_rich", "named_99", "win32", named99_names, named99_trans, rich99,
              "LE named 99: duplicates, payloads, unmapped track"),
        _make("se_named99_rich", "named_99", "amd64", named99_names, named99_trans, rich99,
              "SE named 99: same control set in amd64"),
        _make("le_named99_clean", "named_99", "win32", named99_names, named99_trans, {},
              "LE named 99: no timed events (control)"),
        _make("se_named99_clean", "named_99", "amd64", named99_names, named99_trans, {},
              "SE named 99: no timed events (control)"),
    ]
    MANIFEST.write_text(json.dumps({
        "schema": "saff.public-synthetic-fixtures.v1",
        "provenance": {
            "body97_translations": "Generalized/m3/pose_data/body97_reference_frame0.json (vanilla Skyrim SE male idle, owner accepted)",
            "named99_tracks": "Generalized/m3/tools/skyrim_skeleton.xml (XPMSSE-derived, owner accepted)",
            "annotation_text": "Synthetic authored text; no third-party animation or framework-specific event names",
            "codec": "pinned hkxc.exe in XML->HKX and HKX->XML verification mode",
        },
        "fixtures": fixtures,
    }, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"built {len(fixtures)} verified public synthetic fixtures -> {MANIFEST}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
