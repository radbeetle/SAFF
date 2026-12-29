"""Prepare an admitted reviewed 97-track pose for the M1 clip runner.

The reviewed source fixtures use hkxc null track-name placeholders. This module
writes an isolated Skyrim source with the reviewed first-97 names. Admission
remains external through Reviewed97Profile.admits_source.

Finite sources keep their original spline and timing. A one-frame source may
use static_hold_duplicate_v1; its generated spline and finite timing are placed
inside the original Skyrim packfile structure, then packed and unpacked with
pinned hkxc before the source is exposed to M1.
"""

from __future__ import annotations

import hashlib
import math
import os
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, Optional, Sequence, Tuple

from .profile import ConversionProfile, sha256_file
from .subprocess_helpers import hidden_console_kwargs
from .static_policy import (
    NormalizationPlan,
    StaticTimingPolicy,
    assess_one_frame_timing,
    derive_two_frame_source,
)


TRACK_COUNT = 97
OUTPUT_DIRECTORY = "prepared_source"
TIMING_TOLERANCE = 1e-6
STATIC_TOLERANCE = 1e-6

SPLINE_FIELDS = (
    "duration",
    "numFrames",
    "numBlocks",
    "maxFramesPerBlock",
    "maskAndQuantizationSize",
    "blockDuration",
    "blockInverseDuration",
    "frameDuration",
    "blockOffsets",
    "floatBlockOffsets",
    "transformOffsets",
    "floatOffsets",
    "data",
)
INTEGER_FIELDS = {
    "numFrames",
    "numBlocks",
    "maxFramesPerBlock",
    "maskAndQuantizationSize",
    "blockOffsets",
    "floatBlockOffsets",
    "transformOffsets",
    "floatOffsets",
    "data",
}


def _param(parent: ET.Element, name: str) -> ET.Element:
    value = parent.find("hkparam[@name='" + name + "']")
    if value is None:
        raise ValueError("Missing required hkparam: " + name)
    return value


def _animation(root: ET.Element) -> ET.Element:
    found = [
        item
        for item in root.iter("hkobject")
        if item.get("class") == "hkaSplineCompressedAnimation"
    ]
    if len(found) != 1:
        raise ValueError("Expected one spline animation, found " + str(len(found)))
    return found[0]


def _text(value: ET.Element) -> str:
    return " ".join((value.text or "").split())


def _number(value: ET.Element) -> float:
    result = float(_text(value))
    if not math.isfinite(result):
        raise ValueError("Non-finite hkparam: " + str(value.get("name")))
    return result


def _integers(value: ET.Element) -> Tuple[int, ...]:
    try:
        return tuple(int(token) for token in _text(value).split())
    except ValueError as exc:
        raise ValueError("Expected integer hkparam: " + str(value.get("name"))) from exc


def _inspection_xml(inspection: Any) -> Path:
    value = inspection.evidence.xml_path
    if value is None:
        raise ValueError("Inspection has no decoded source XML")
    path = Path(value).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError("Inspection XML missing: " + str(path))
    return path


def _checked_names(names: Sequence[str], base: ConversionProfile) -> Tuple[str, ...]:
    if len(names) != TRACK_COUNT:
        raise ValueError("Expected exactly 97 reviewed names")
    result = tuple(names)
    if any(
        not isinstance(name, str)
        or not name.strip()
        or "\u2400" in name
        for name in result
    ):
        raise ValueError("Reviewed names must be non-empty usable strings")
    if len({name.casefold() for name in result}) != TRACK_COUNT:
        raise ValueError("Reviewed names must be unique ignoring case")

    skeleton = [name.strip().casefold() for name in base.source_skeleton_bones[:TRACK_COUNT]]
    if len(skeleton) != TRACK_COUNT:
        raise ValueError("Pinned skeleton has fewer than 97 tracks")
    actual = [name.strip().casefold() for name in result]
    mismatch = [index for index, pair in enumerate(zip(actual, skeleton)) if pair[0] != pair[1]]
    if mismatch:
        raise ValueError(
            "Reviewed names do not casefold-match skeleton order: "
            + ", ".join(str(index) for index in mismatch[:8])
        )
    return result


def _checked_source(inspection: Any, base: ConversionProfile):
    path = _inspection_xml(inspection)
    root = ET.parse(path).getroot()
    evidence = inspection.evidence
    if root.get("contentsversion") != "hk_2010.2.0-r1":
        raise ValueError("Expected hk_2010.2.0-r1 Skyrim XML")
    if evidence.num_tracks != TRACK_COUNT:
        raise ValueError("Expected exactly 97 transform tracks")
    if evidence.binding_indices:
        raise ValueError("Refusing an explicit bone binding")
    if evidence.float_tracks not in (0, None):
        raise ValueError("Refusing float tracks")
    if evidence.all_finite is not True or evidence.static_evidence is not True:
        raise ValueError("Finite static transform evidence is required")
    if evidence.extracted_motion.get("meaningful", False):
        raise ValueError("Refusing meaningful extracted motion")

    animation = _animation(root)
    if _text(_param(animation, "numberOfTransformTracks")) != "97":
        raise ValueError("Animation does not declare 97 tracks")
    if _text(_param(animation, "numberOfFloatTracks")) != "0":
        raise ValueError("Animation does not declare zero float tracks")
    tracks = _param(animation, "annotationTracks").findall("hkobject")
    if len(tracks) != TRACK_COUNT:
        raise ValueError("Expected 97 annotation-track objects")
    for track in tracks:
        _param(track, "trackName")
    return path, root, animation


def _bound_normalization(
    inspection: Any, supplied: Optional[NormalizationPlan]
) -> NormalizationPlan:
    if supplied is None or not supplied.applicable:
        raise ValueError("One-frame pose requires an applicable normalization plan")
    source_hash = inspection.evidence.source_fingerprint_sha256
    if (
        not isinstance(source_hash, str)
        or len(source_hash) != 64
        or any(character not in "0123456789abcdefABCDEF" for character in source_hash)
    ):
        raise ValueError("One-frame normalization requires a source fingerprint")
    interval = inspection.evidence.frame_interval
    if (
        not isinstance(interval, (int, float))
        or not math.isinf(float(interval))
        or float(interval) <= 0
    ):
        raise ValueError("One-frame normalization requires a positive infinite interval")
    expected = assess_one_frame_timing(
        inspection,
        StaticTimingPolicy(),
        source_hash,
    )
    if not expected.applicable:
        raise ValueError("Hash-bound one-frame gate failed: " + expected.reason)
    for field in ("source_frames", "normalized_frames", "source_interval_text"):
        if getattr(supplied, field) != getattr(expected, field):
            raise ValueError("Normalization plan changed " + field)
    for field in ("source_duration", "normalized_duration", "normalized_interval"):
        left, right = getattr(supplied, field), getattr(expected, field)
        if left is None or right is None or not math.isclose(
            float(left), float(right), rel_tol=0.0, abs_tol=TIMING_TOLERANCE
        ):
            raise ValueError("Normalization plan changed " + field)
    return expected


def _inject_names(root: ET.Element, names: Tuple[str, ...]) -> str:
    tracks = _param(_animation(root), "annotationTracks").findall("hkobject")
    for track, name in zip(tracks, names):
        _param(track, "trackName").text = name
    if tuple(track.findtext("hkparam[@name='trackName']") or "" for track in tracks) != names:
        raise RuntimeError("Annotation-name insertion failed")
    return hashlib.sha256("\n".join(names).encode("utf-8")).hexdigest()


def _copy_payload(source: ET.Element, generated: ET.Element) -> None:
    if _text(_param(generated, "numberOfTransformTracks")) != "97":
        raise ValueError("Normalization changed the track count")
    if _text(_param(generated, "numberOfFloatTracks")) != "0":
        raise ValueError("Normalization introduced float tracks")
    for field in SPLINE_FIELDS:
        target = _param(source, field)
        value = _param(generated, field)
        target.attrib.clear()
        target.attrib.update(value.attrib)
        target.text = value.text


def _run_hkxc(
    executable: Path,
    arguments: Sequence[str],
    log: Path,
    private_temp: Path,
    timeout: float,
) -> None:
    command = [str(executable), *[str(item) for item in arguments]]
    environment = os.environ.copy()
    environment["TEMP"] = str(private_temp)
    environment["TMP"] = str(private_temp)
    completed = subprocess.run(
        command,
        capture_output=True,
        text=True,
        env=environment,
        timeout=timeout,
        check=False,
        **hidden_console_kwargs(),
    )
    with log.open("a", encoding="utf-8") as handle:
        handle.write("COMMAND " + subprocess.list2cmdline(command) + "\n")
        handle.write(completed.stdout or "")
        handle.write(completed.stderr or "")
        handle.write("\n")
    if completed.returncode:
        detail = (completed.stderr or completed.stdout or "no diagnostics").strip()
        raise RuntimeError("hkxc failed: " + detail[-1000:])


def _canonical(element: ET.Element) -> Any:
    text = _text(element)
    if element.tag == "hkparam" and element.get("name") in SPLINE_FIELDS:
        text = "<spline>"
    return (
        element.tag,
        tuple(sorted(element.attrib.items())),
        text,
        tuple(_canonical(child) for child in element),
    )


def _compare_roundtrip(source: ET.Element, unpacked: ET.Element) -> None:
    if _canonical(source) != _canonical(unpacked):
        raise RuntimeError("Pack/unpack changed packfile structure")
    left = _animation(source)
    right = _animation(unpacked)
    for field in SPLINE_FIELDS:
        left_value = _param(left, field)
        right_value = _param(right, field)
        if left_value.attrib != right_value.attrib:
            raise RuntimeError("Pack/unpack changed attributes for " + field)
        if field in INTEGER_FIELDS:
            if _integers(left_value) != _integers(right_value):
                raise RuntimeError("Pack/unpack changed exact data for " + field)
        elif not math.isclose(
            _number(left_value),
            _number(right_value),
            rel_tol=0.0,
            abs_tol=TIMING_TOLERANCE,
        ):
            raise RuntimeError("Pack/unpack changed timing for " + field)


def _decode(converter: Any, path: Path):
    info = converter.parse_fo4_packfile_animation(str(path))
    tracks = converter.decompress_spline_animation(
        bytes(info["data"]),
        info["num_tracks"],
        info["num_frames"],
        info["num_blocks"],
        info["max_frames_per_block"],
        info["mask_and_quant_size"],
        info["block_offsets"],
        info["frame_duration"],
    )
    return info, tracks


def _maximum_delta(
    left_tracks: Sequence[Any],
    right_tracks: Sequence[Any],
    left_frame: Optional[int] = None,
) -> float:
    maximum = 0.0
    for left, right in zip(left_tracks, right_tracks):
        for attribute in ("translations", "rotations", "scales"):
            for index, left_values in enumerate(getattr(left, attribute)):
                if left_frame is not None and index != left_frame:
                    continue
                for right_values in getattr(right, attribute):
                    for left_value, right_value in zip(left_values, right_values):
                        maximum = max(maximum, abs(float(left_value) - float(right_value)))
    return maximum


def _pose_checks(
    inspection: Any,
    converter: Any,
    prepared_xml: Path,
    verified_xml: Path,
    normalization: Optional[NormalizationPlan],
):
    input_info, input_tracks = _decode(converter, prepared_xml)
    output_info, output_tracks = _decode(converter, verified_xml)
    if len(input_tracks) != TRACK_COUNT or len(output_tracks) != TRACK_COUNT:
        raise RuntimeError("Decoded track count is not 97")

    if normalization is None:
        if input_info["num_frames"] != output_info["num_frames"]:
            raise RuntimeError("Finite frame count changed")
        if _maximum_delta(input_tracks, output_tracks) != 0.0:
            raise RuntimeError("Finite decoded transforms changed")
        return {"finite_tracks_preserved_exactly": True}, output_info

    _, source_tracks = _decode(converter, _inspection_xml(inspection))
    if len(source_tracks) != TRACK_COUNT or output_info["num_frames"] != 2:
        raise RuntimeError("Normalized decode is not 97 tracks by two frames")
    for field in ("duration", "frame_duration", "block_duration"):
        value = float(output_info[field])
        if not math.isfinite(value) or value <= 0:
            raise RuntimeError("Normalized output has invalid " + field)
    for actual, expected in (
        (output_info["duration"], normalization.normalized_duration),
        (output_info["frame_duration"], normalization.normalized_interval),
    ):
        if not math.isclose(
            float(actual), float(expected), rel_tol=0.0, abs_tol=TIMING_TOLERANCE
        ):
            raise RuntimeError("Normalized timing differs from the approved plan")

    pose_delta = _maximum_delta(source_tracks, output_tracks)
    frame_delta = _maximum_delta(output_tracks, output_tracks, left_frame=0)
    if pose_delta > StaticTimingPolicy().max_static_component_delta:
        raise RuntimeError("Normalized pose exceeds serialization tolerance")
    if frame_delta > STATIC_TOLERANCE:
        raise RuntimeError("Normalized frames are not static within 1e-6")
    return (
        {
            "normalized_two_frames_identical_within_1e-6": True,
            "normalized_frame_delta": frame_delta,
            "normalized_pose_max_component_delta": pose_delta,
        },
        output_info,
    )


def prepare_reviewed_source(
    inspection: Any,
    names: Sequence[str],
    work_dir: Path,
    base: ConversionProfile,
    normalization: Optional[NormalizationPlan],
) -> Tuple[Path, Dict[str, Any]]:
    """Return work_dir/prepared_source/source.hkx and its provenance.

    The caller must first pass Reviewed97Profile.admits_source. M1 must inspect
    the prepared file with a private inspection directory outside prepared_source.
    """
    source_xml, root, source_animation = _checked_source(inspection, base)
    reviewed_names = _checked_names(names, base)
    tool_report = base.verify()

    work = Path(work_dir).expanduser().resolve()
    work.mkdir(parents=True, exist_ok=True)
    final_directory = work / OUTPUT_DIRECTORY
    if final_directory.exists():
        raise FileExistsError("Refusing to overwrite " + str(final_directory))

    normalization_used = None
    generated_hkx = None
    if inspection.evidence.num_frames == 1:
        approved = _bound_normalization(inspection, normalization)
        normalization_work = Path(tempfile.mkdtemp(prefix=".normalization_", dir=work))
        normalization_used = derive_two_frame_source(
            inspection, approved, normalization_work, base
        )
        if not normalization_used.applicable or not all(
            check.passed for check in normalization_used.transform_checks
        ):
            raise RuntimeError("Normalization failed: " + normalization_used.reason)
        generated_hkx = Path(normalization_used.derived_source_path or "")
        generated_xml = generated_hkx.with_suffix(".xml")
        if not generated_hkx.is_file() or not generated_xml.is_file():
            raise FileNotFoundError("Normalization artifacts are incomplete")
        _copy_payload(source_animation, _animation(ET.parse(generated_xml).getroot()))
    elif normalization is not None:
        raise ValueError("Normalization may only be used for a one-frame source")

    names_hash = _inject_names(root, reviewed_names)
    private_temp = work / "private_temp"
    private_temp.mkdir(exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".pose_preparation_", dir=work))
    try:
        xml_path = staging / "source.xml"
        hkx_path = staging / "source.hkx"
        verification = staging / "verification.xml"
        log = staging / "hkxc.log"
        ET.ElementTree(root).write(xml_path, encoding="ascii", xml_declaration=True)

        hkxc = base.tool_dir / "hkxc.exe"
        timeout = float(getattr(base, "hkxc_timeout_seconds", 300))
        _run_hkxc(
            hkxc,
            ("convert", "-i", str(xml_path), "-o", str(hkx_path), "-v", "amd64"),
            log,
            private_temp,
            timeout,
        )
        _run_hkxc(
            hkxc,
            ("convert", "-i", str(hkx_path), "--format", "xml", "-o", str(verification)),
            log,
            private_temp,
            timeout,
        )
        if not hkx_path.is_file() or not verification.is_file():
            raise RuntimeError("hkxc produced incomplete artifacts")

        unpacked = ET.parse(verification).getroot()
        _compare_roundtrip(root, unpacked)
        packed_names = tuple(
            track.findtext("hkparam[@name='trackName']") or ""
            for track in _param(_animation(unpacked), "annotationTracks").findall("hkobject")
        )
        if packed_names != reviewed_names:
            raise RuntimeError("Pack/unpack changed ordered annotation names")
        pose_evidence, output_info = _pose_checks(
            inspection, base.converter, xml_path, verification, normalization_used
        )
        os.replace(staging, final_directory)
    finally:
        if staging.exists():
            shutil.rmtree(staging)

    output_hkx = final_directory / "source.hkx"
    output_xml = final_directory / "source.xml"
    provenance: Dict[str, Any] = {
        "module": "Generalized.pose_preparation",
        "source_profile": "m2_reviewed_skyrim_pose97_static_v1",
        "admission": "external Reviewed97Profile gate required",
        "base_profile_identity": base.identity,
        "pinned_tool_sha256": {
            name: item.get("sha256")
            for name, item in tool_report.items()
            if isinstance(item, dict) and "sha256" in item
        },
        "source_fingerprint_sha256": inspection.evidence.source_fingerprint_sha256,
        "inspection_xml": {"path": str(source_xml), "sha256": sha256_file(source_xml)},
        "annotation_names": {
            "count": TRACK_COUNT,
            "casefold_matches_skeleton": True,
            "ordered_sha256": names_hash,
        },
        "prepared_source": {
            "path": str(output_hkx),
            "relative_path": "source.hkx",
            "sha256": sha256_file(output_hkx),
            "xml_path": str(output_xml),
            "xml_sha256": sha256_file(output_xml),
            "verification_xml": str(final_directory / "verification.xml"),
            "packing_version": "amd64",
        },
        "output_timing": {
            "duration": output_info["duration"],
            "frame_interval": output_info["frame_duration"],
            "block_duration": output_info["block_duration"],
        },
        "checks": {
            "pack_unpack_structure_equal": True,
            "pack_unpack_spline_and_timing_equal": True,
            "ordered_annotation_names_preserved": True,
            **pose_evidence,
        },
        "normalization": None if normalization_used is None else {
            "policy": "static_hold_duplicate_v1",
            "runtime_status": "offline-qualified / runtime-pending",
            "source_hash_bound": True,
            "source_frames": normalization_used.source_frames,
            "source_duration": normalization_used.source_duration,
            "source_interval_text": normalization_used.source_interval_text,
            "normalized_frames": normalization_used.normalized_frames,
            "normalized_duration": normalization_used.normalized_duration,
            "normalized_interval": normalization_used.normalized_interval,
            "generated_source_path": str(generated_hkx),
            "generated_source_sha256": sha256_file(generated_hkx),
            "transform_checks": [
                {"name": check.name, "passed": check.passed, "detail": check.detail}
                for check in normalization_used.transform_checks
            ],
        },
        "m1_boundary_note": (
            "M1 must still inspect the prepared file with an inspection directory "
            "outside prepared_source."
        ),
    }
    return output_hkx, provenance
