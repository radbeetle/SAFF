"""Explicit structural profile for body-only 97-track Skyrim human clips.

This is a general layout profile, independent of file names, folders or
source-mod identity.  It admits clips whose 97 transform tracks follow the
first 97 bones of the pinned Skyrim human order (the two camera tracks at
indices 97 and 98 omitted) when structural evidence, frame-0 rest-pose
fingerprint and timing all validate.

Multi-frame clips keep every authored frame and its timing.  Only a proven
single-frame finite static pose may use the reviewed static-hold duplication
policy.  More than one frame is never flattened to frame zero here.
"""

from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .inspect_clip import (
    ClipInspection,
    CompatibilityStatus,
    InspectionEvidence,
    _is_usable_track_name,
    _param_element,
    _param_text,
)
from .motion_metrics import summarize_tracks
from .pose_preparation import (
    _animation,
    _checked_names,
    _decode,
    _inject_names,
    _run_hkxc,
    _text,
    _param,
)
from .profile import POSE_DATA, default_profile, sha256_file
from .subprocess_helpers import hidden_console_kwargs

LAYOUT_PROFILE = "body_only_97"
LAYOUT_IDENTITY = "m6_skyrim_body_only_97_v1"
TRACK_COUNT = 97
CODEC_MASK_QUANT = 388
EXPECTED_HAVOK_VERSION = "hk_2010.2.0-r1"
ORIGINAL_SKELETON_NAME = "NPC Root [Root]"
ALLOWED_CLASSES = {
    "hkaSplineCompressedAnimation",
    "hkaAnimationBinding",
    "hkaAnimationContainer",
    "hkRootLevelContainer",
}
MIN_PLAUSIBLE_DURATION = 1e-6
MAX_PLAUSIBLE_DURATION = 1e3
TIMING_TOLERANCE = 1e-6
ALIGNED_TRANSFORM_TOLERANCE = 1e-6
REFERENCE_FILE = POSE_DATA / "body97_reference_frame0.json"


def reviewed_names() -> Tuple[str, ...]:
    try:
        data = json.loads((POSE_DATA / "97_track_fingerprint.json").read_text(encoding="utf-8"))
        names = data["reference"]["track_names_first97"]
    except (OSError, ValueError, KeyError) as exc:
        raise FileNotFoundError(f"Reviewed 97-track name reference unavailable: {exc}") from exc
    if len(names) != TRACK_COUNT:
        raise ValueError("Reviewed 97-track name reference is not 97 entries")
    return tuple(names)


def _reference() -> Dict[str, Any]:
    try:
        data = json.loads(REFERENCE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise FileNotFoundError(f"Body-only 97-track reference fingerprint unavailable: {exc}") from exc
    translations = data.get("translations_frame0")
    if not isinstance(translations, list) or len(translations) != TRACK_COUNT:
        raise ValueError("Body-only 97-track reference fingerprint is not 97 entries")
    return data


def reference_translations() -> list:
    """Public shared loader for the 97-track frame-0 reference vectors."""
    return [tuple(value) for value in _reference()["translations_frame0"]]


def reference_track_names() -> Tuple[str, ...]:
    """Public shared loader for the reviewed first-97 track-name order."""
    return reviewed_names()


def _usable_names(names: Sequence[str]) -> Tuple[bool, str]:
    usable = [name for name in names if _is_usable_track_name(name)]
    if len(names) != TRACK_COUNT:
        return False, f"expected 97 annotation tracks, found {len(names)}"
    if not usable:
        return True, "all 97 annotation track names are placeholders"
    if len(usable) != TRACK_COUNT:
        return False, "partially named 97-track annotation table is not a reviewed layout"
    expected = reviewed_names()
    mismatches = [
        index
        for index, (actual, reference) in enumerate(zip(usable, expected))
        if actual.strip().casefold() != reference.strip().casefold()
    ]
    if mismatches:
        return False, f"named tracks differ from reviewed first-97 order at {mismatches[:5]}"
    return True, "annotation track names match reviewed first-97 order"


def _xml_structure(xml_path: Path) -> Tuple[Optional[ET.Element], str]:
    try:
        root = ET.parse(xml_path).getroot()
    except (ET.ParseError, OSError) as exc:
        return None, f"inspection XML unavailable: {exc}"
    anims = root.findall(".//hkobject[@class='hkaSplineCompressedAnimation']")
    bindings = root.findall(".//hkobject[@class='hkaAnimationBinding']")
    containers = root.findall(".//hkobject[@class='hkaAnimationContainer']")
    roots = root.findall(".//hkobject[@class='hkRootLevelContainer']")
    if any(len(group) != 1 for group in (anims, bindings, containers, roots)):
        return None, "expected one spline, binding, container and packfile root"
    binding = bindings[0]
    if _param_text(binding, "originalSkeletonName") != ORIGINAL_SKELETON_NAME:
        return None, "unexpected originalSkeletonName"
    if _param_text(binding, "blendHint") != "NORMAL":
        return None, "unexpected blendHint"
    if (_param_text(binding, "transformTrackToBoneIndices") or "").strip():
        return None, "explicit transformTrackToBoneIndices are unsupported"
    if _param_element(binding, "transformTrackToBoneIndices") is None:
        return None, "transformTrackToBoneIndices parameter missing"
    annotation_tracks = _param_element(anims[0], "annotationTracks")
    if annotation_tracks is None:
        return None, "annotationTracks missing"
    names = [
        (_param_text(track, "trackName") or "").strip()
        for track in annotation_tracks.findall("hkobject")
    ]
    ok, detail = _usable_names(names)
    if not ok:
        return None, detail
    return root, "ok"


def admit_body97(inspection: Any, source_path: Any = None, profile: Any = None) -> Tuple[bool, str, Dict[str, Any]]:
    """Return whether one inspection is a compatible body-only 97-track clip."""
    info: Dict[str, Any] = {"layout": LAYOUT_PROFILE, "admission_passed": False}
    evidence = getattr(inspection, "evidence", None)
    if evidence is None or getattr(evidence, "num_tracks", None) != TRACK_COUNT:
        return False, "not a 97-track animation", info
    expected_version = getattr(profile, "expected_source_havok_version", EXPECTED_HAVOK_VERSION) or EXPECTED_HAVOK_VERSION
    if getattr(evidence, "havok_version", None) != expected_version:
        return False, "unexpected Havok contentsversion", info
    classes = set(getattr(evidence, "classes", []) or [])
    if classes - ALLOWED_CLASSES:
        return False, "classes outside the standalone body-only layout", info
    if getattr(evidence, "codec_mask_quant", None) != CODEC_MASK_QUANT:
        return False, "unexpected spline codec mask", info
    if getattr(evidence, "float_tracks", None) not in (0, None):
        return False, "source has float tracks", info
    if getattr(evidence, "all_finite", None) is not True:
        return False, "finite transform evidence is required", info
    if getattr(evidence, "extracted_motion", {}).get("meaningful", False):
        return False, "meaningful extracted motion is not supported by this profile", info
    if getattr(evidence, "binding_indices", None):
        return False, "explicit binding indices are unsupported", info
    xml_path = getattr(evidence, "xml_path", None)
    if not xml_path or not Path(xml_path).is_file():
        return False, "inspection XML unavailable", info
    root, detail = _xml_structure(Path(xml_path))
    if root is None:
        return False, detail, info
    converter = getattr(profile, "converter", None) if profile is not None else None
    if converter is None:
        converter = default_profile("standard").converter
    try:
        parsed = _decode(converter, Path(xml_path))
    except Exception as exc:
        return False, f"97-track decode failed: {type(exc).__name__}: {exc}", info
    anim_info, tracks = parsed
    try:
        if len(tracks) != TRACK_COUNT or anim_info["num_tracks"] != TRACK_COUNT:
            return False, "decoder did not produce 97 tracks", info
        frames = int(anim_info["num_frames"])
        duration = float(anim_info["duration"])
        frame_interval = float(anim_info["frame_duration"])
        if frames < 1:
            return False, "numFrames must be at least 1", info
        if not math.isfinite(duration) or duration <= 0.0:
            return False, "duration must be finite and greater than zero", info
        if duration < MIN_PLAUSIBLE_DURATION or duration > MAX_PLAUSIBLE_DURATION:
            return False, "duration outside plausible range", info
        for track in tracks:
            for attr in ("translations", "rotations", "scales"):
                seq = getattr(track, attr)
                if len(seq) != frames:
                    return False, f"decoded {attr} frame count differs from numFrames", info
                for sample in seq:
                    if not all(isinstance(v, (int, float)) and math.isfinite(float(v)) for v in sample):
                        return False, "non-finite decoded transform sample", info
        if frames >= 2:
            if not math.isfinite(frame_interval) or frame_interval <= 0.0:
                return False, "frame interval must be finite and greater than zero", info
            expected_interval = duration / (frames - 1)
            if abs(expected_interval - frame_interval) > TIMING_TOLERANCE:
                return False, "duration and frame interval are inconsistent", info
            if getattr(evidence, "static_evidence", False) and frames > 2:
                pass
        else:
            if getattr(evidence, "static_evidence", None) is not True:
                return False, "single-frame 97-track pose requires finite static evidence", info
        reference = _reference()
        tolerance = float(reference.get("tolerance", 5e-4))
        min_matches = int(reference.get("min_matches", 76))
        ref_translations = reference["translations_frame0"]
        distances = [
            math.dist(track.translations[0], ref_value)
            for track, ref_value in zip(tracks, ref_translations)
        ]
        matches = sum(distance <= tolerance for distance in distances)
        mismatch_indices = [
            index for index, distance in enumerate(distances) if distance > tolerance
        ]
        info.update({
            "frame0_matches": matches,
            "threshold": min_matches,
            "tolerance": tolerance,
            "frame0_mismatch_indices": mismatch_indices,
            "frame0_max_mismatch_distance": max(
                (distances[index] for index in mismatch_indices), default=0.0
            ),
        })
        if matches < min_matches:
            info["failure_category"] = "unrecognized_track_layout"
            return False, f"frame-0 fingerprint {matches}/97 is below reviewed threshold {min_matches}", info
        names_in = [(_param_text(t, "trackName") or "").strip() for t in _param_element(_animation(root), "annotationTracks").findall("hkobject")]
        summary = summarize_tracks(tracks, reviewed_names() if not any(_is_usable_track_name(n) for n in names_in) else names_in)
        if frames == 1:
            motion_class = "static_pose"
            reason = f"Reviewed 97-track static pose; frame-0 fingerprint {matches}/97"
        elif summary["meaningful_motion"]:
            motion_class = "animation"
            reason = f"Reviewed 97-track body-only layout (moving animation); frame-0 fingerprint {matches}/97"
        else:
            motion_class = "held_static"
            reason = f"Reviewed 97-track body-only layout (held multi-frame pose); frame-0 fingerprint {matches}/97"
        info.update({
            "frames": frames,
            "duration": duration,
            "frame_duration": frame_interval,
            "motion_class": motion_class,
            "motion_summary": summary,
            "style": "static_pose" if frames == 1 else "preserve_all_frames",
            "reason": reason,
            "admission_passed": True,
        })
        return True, reason, info
    except Exception as exc:
        return False, f"97-track validation failed: {type(exc).__name__}: {exc}", info


def annotate_specialized_rejection(
    inspection: ClipInspection, reason: str, info: Optional[Dict[str, Any]] = None
) -> ClipInspection:
    """Preserve the exact body_only_97 rejection reason in the inspection.

    The ordinary profile accepts 99/242-track named clips, so an anonymous
    97-track file that fails the specialized gate must not fall through with
    only the generic ordinary-profile track-count message.
    """
    evidence = inspection.evidence
    evidence.specialized_profile = LAYOUT_PROFILE
    evidence.specialized_rejection_reason = reason
    detail = dict(info or {})
    evidence.specialized_rejection_detail = detail
    evidence.failure_category = "specialized_admission_failed"
    evidence.failure_summary = "Specialized body_only_97 profile admission criteria not met"
    evidence.failure_detail = reason
    rewritten = []
    replaced_generic = False
    for item in inspection.reasons:
        if item.startswith("INCOMPATIBLE: track count 97 not in profile-accepted"):
            rewritten.append(
                "INCOMPATIBLE: track count 97 is not accepted by the ordinary profile "
                f"(expects 99 or 242); body_only_97 admission failed: {reason}"
            )
            replaced_generic = True
        else:
            rewritten.append(item)
    if not replaced_generic:
        rewritten.insert(
            0,
            "INCOMPATIBLE: track count 97 is not accepted by the ordinary profile "
            f"(expects 99 or 242); body_only_97 admission failed: {reason}",
        )
    specific = f"REQUIRES_REVIEW: body_only_97 admission failed: {reason}"
    if specific not in rewritten:
        rewritten.append(specific)
    inspection.reasons = rewritten
    return inspection


def admit_inspection(inspection: ClipInspection, source_path: Any = None, profile: Any = None) -> ClipInspection:
    """Layer the explicit body-only profile over a raw conservative inspection."""
    admitted, reason, info = admit_body97(inspection, source_path, profile)
    if not admitted:
        return inspection
    evidence = inspection.evidence
    evidence.layout_profile = LAYOUT_PROFILE
    evidence.layout_reason = reason
    evidence.raw_status = inspection.status.value
    evidence.raw_reasons = list(inspection.reasons)
    evidence.failure_category = None
    evidence.failure_summary = None
    evidence.failure_detail = None
    evidence.specialized_profile = None
    evidence.specialized_rejection_reason = None
    evidence.specialized_rejection_detail = {}
    evidence.motion_class = info.get("motion_class")
    evidence.motion_summary = info.get("motion_summary") or {}
    return ClipInspection(
        status=CompatibilityStatus.COMPATIBLE,
        reasons=[reason],
        evidence=evidence,
        warnings=list(inspection.warnings),
        profile_identity=getattr(profile, "identity", inspection.profile_identity) if profile is not None else inspection.profile_identity,
        target_layout=inspection.target_layout,
    )


def _aligned_max_delta(tracks_a: Sequence[Any], tracks_b: Sequence[Any]) -> Tuple[float, float]:
    component = 0.0
    rotation_deg = 0.0
    from .motion_metrics import quaternion_angle_deg
    for left, right in zip(tracks_a, tracks_b):
        for attr in ("translations", "rotations", "scales"):
            for frame_a, frame_b in zip(getattr(left, attr), getattr(right, attr)):
                for a, b in zip(frame_a, frame_b):
                    component = max(component, abs(float(a) - float(b)))
            if attr == "rotations":
                for frame_a, frame_b in zip(getattr(left, attr), getattr(right, attr)):
                    rotation_deg = max(rotation_deg, quaternion_angle_deg(frame_a, frame_b))
    return component, rotation_deg


def prepare_body97_source(
    inspection: ClipInspection,
    source_path: Any,
    work_dir: Any,
    profile: Any,
) -> Tuple[Path, Dict[str, Any]]:
    """Create a job-local named source without changing the original file.

    Multi-frame clips retain every frame, spline payload, duration and frame
    interval.  Single-frame static poses reuse the already-qualified reviewed
    static-hold duplication path.
    """
    source = Path(source_path).expanduser().resolve()
    work = Path(work_dir).expanduser().resolve()
    work.mkdir(parents=True, exist_ok=True)
    evidence = inspection.evidence
    if evidence.layout_profile != LAYOUT_PROFILE:
        raise ValueError("Source was not admitted by the body-only 97-track profile")
    if not isinstance(evidence.num_frames, int) or evidence.num_frames < 1:
        raise ValueError("Admitted 97-track source has invalid frame count")
    if evidence.num_frames == 1:
        from .gui.pose97_adapter import stage_named_pose
        hkx, provenance = stage_named_pose(inspection, source, work)
        merged = dict(provenance)
        merged.update({
            "layout_profile": LAYOUT_PROFILE,
            "policy": "static_hold_duplicate_v1",
            "frames_preserved": False,
            "normalized_frames": 2,
            "original_frames": 1,
            "motion_class": "static_pose",
            "source_sha256": sha256_file(source),
            "prepared_sha256": sha256_file(Path(hkx)),
            "prepared_path": str(hkx),
        })
        return Path(hkx), merged

    xml_path = Path(str(evidence.xml_path))
    root = ET.parse(xml_path).getroot()
    converter = getattr(profile, "converter", None)
    if converter is None:
        converter = default_profile("standard").converter
    source_info, source_tracks = _decode(converter, xml_path)
    names = _checked_names(reviewed_names(), profile)
    _inject_names(root, names)

    final_directory = work / "prepared_source"
    if final_directory.exists():
        raise FileExistsError("Refusing to overwrite " + str(final_directory))
    staging = Path(tempfile.mkdtemp(prefix=".body97_preparation_", dir=work))
    private_temp = work / "private_temp"
    private_temp.mkdir(exist_ok=True)
    log = staging / "hkxc.log"
    timeout = float(getattr(profile, "hkxc_timeout_seconds", 300))
    hkxc = Path(profile.tool_dir) / "hkxc.exe"
    try:
        named_xml = staging / "source.xml"
        staged_hkx = staging / "source.hkx"
        verification = staging / "verification.xml"
        ET.ElementTree(root).write(named_xml, encoding="ascii", xml_declaration=True)
        _run_hkxc(hkxc, ("convert", "-i", str(named_xml), "-o", str(staged_hkx), "-v", "amd64"), log, private_temp, timeout)
        _run_hkxc(hkxc, ("convert", "-i", str(staged_hkx), "--format", "xml", "-o", str(verification)), log, private_temp, timeout)
        if not staged_hkx.is_file() or not verification.is_file():
            raise RuntimeError("hkxc produced incomplete staged body-only source artifacts")
        verification_root = ET.parse(verification).getroot()
        packed_names = tuple(
            (_param_text(track, "trackName") or "").strip()
            for track in _param_element(_animation(verification_root), "annotationTracks").findall("hkobject")
        )
        if packed_names != names:
            raise RuntimeError("Staged body-only source changed ordered annotation names")
        staged_info, staged_tracks = _decode(profile.converter, verification)
        checks = {
            "pack_unpack_structure_valid": True,
            "ordered_annotation_names_preserved": True,
            "track_count_preserved": staged_info["num_tracks"] == source_info["num_tracks"] == TRACK_COUNT,
            "frame_count_preserved": staged_info["num_frames"] == source_info["num_frames"],
            "duration_preserved": abs(float(staged_info["duration"]) - float(source_info["duration"])) <= TIMING_TOLERANCE,
            "frame_interval_preserved": abs(float(staged_info["frame_duration"]) - float(source_info["frame_duration"])) <= TIMING_TOLERANCE,
            "spline_data_preserved_exactly": bytes(staged_info["data"]) == bytes(source_info["data"]),
            "block_offsets_preserved": list(staged_info["block_offsets"]) == list(source_info["block_offsets"]),
        }
        component_delta, rotation_delta = _aligned_max_delta(source_tracks, staged_tracks)
        checks["aligned_transform_max_component_delta_within_tolerance"] = component_delta <= ALIGNED_TRANSFORM_TOLERANCE
        checks["aligned_rotation_max_degrees_within_tolerance"] = rotation_delta <= 0.01
        if not all(checks.values()):
            failed = [key for key, value in checks.items() if not value]
            raise RuntimeError("Staged body-only source preservation check failed: " + ", ".join(failed))
        os.replace(staging, final_directory)
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)

    prepared = final_directory / "source.hkx"
    provenance = {
        "module": "Generalized.body97",
        "layout_profile": LAYOUT_PROFILE,
        "policy": "preserve_all_frames_v1",
        "source_sha256": sha256_file(source),
        "prepared_sha256": sha256_file(prepared),
        "prepared_path": str(prepared),
        "motion_class": evidence.motion_class or "animation",
        "frames_preserved": True,
        "original_frames": int(source_info["num_frames"]),
        "prepared_frames": int(staged_info["num_frames"]),
        "duration_preserved": True,
        "frame_interval_preserved": True,
        "timing": {
            "frames": int(staged_info["num_frames"]),
            "duration": float(staged_info["duration"]),
            "frame_duration": float(staged_info["frame_duration"]),
            "blocks": int(staged_info["num_blocks"]),
        },
        "aligned_transform_max_component_delta": component_delta,
        "aligned_rotation_max_degrees": rotation_delta,
        "checks": checks,
    }
    return prepared, provenance

