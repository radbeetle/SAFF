"""Preflight with an isolated hkxc export and the M3 spline reader."""

from __future__ import annotations

import argparse
import enum
import hashlib
import math
import os
import pathlib
import subprocess
import sys
import types
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

sys.dont_write_bytecode = True

from . import m3 as converter
from .hkx_format import detect_hkx_format
from .subprocess_helpers import hidden_console_kwargs
DEFAULT_HKXC_PATH = pathlib.Path(__file__).resolve().parent / "m3/tools/hkxc.exe"

FAILURE_SUMMARIES = {
    "unreadable_file": "Source file unavailable or unreadable",
    "malformed_hkx": "Unreadable or malformed HKX file",
    "unsupported_hkx_format": "Unsupported HKX format or version",
    "unsupported_animation_structure": "Unsupported animation structure",
    "unrecognized_skeleton_or_track_layout": "Unrecognized skeleton or track layout",
    "specialized_admission_failed": "Specialized profile admission criteria not met",
    "invalid_timing": "Invalid animation timing",
    "unsupported_motion": "Unsupported animation motion",
}

NULL_TRACK_NAME = "\u2400"
MEANINGFUL_SAMPLE_EPSILON = 1e-6
STATIC_DELTA_EPSILON = 1e-6
MIN_PLAUSIBLE_DURATION = 1e-6
MAX_PLAUSIBLE_DURATION = 1e3



class CompatibilityStatus(str, enum.Enum):
    COMPATIBLE = "COMPATIBLE"
    INCOMPATIBLE = "INCOMPATIBLE"
    REQUIRES_REVIEW = "REQUIRES_REVIEW"
    UNSUPPORTED_CODEC = "UNSUPPORTED_CODEC"
    INVALID_TIMING = "INVALID_TIMING"
    UNSUPPORTED_MOTION = "UNSUPPORTED_MOTION"

    def __str__(self) -> str:
        return self.value


_STATUS_PRIORITY = {
    CompatibilityStatus.COMPATIBLE: 0,
    CompatibilityStatus.REQUIRES_REVIEW: 1,
    CompatibilityStatus.INVALID_TIMING: 2,
    CompatibilityStatus.UNSUPPORTED_MOTION: 3,
    CompatibilityStatus.UNSUPPORTED_CODEC: 4,
    CompatibilityStatus.INCOMPATIBLE: 5,
}


@dataclass
class InspectionEvidence:
    hkx_class: Optional[str] = None
    classes: List[str] = field(default_factory=list)
    havok_version: Optional[str] = None
    num_tracks: Optional[int] = None
    num_frames: Optional[int] = None
    duration: Optional[float] = None
    frame_interval: Optional[float] = None
    block_duration: Optional[float] = None
    blend_hint: Optional[str] = None
    binding_indices: List[int] = field(default_factory=list)
    track_names: List[str] = field(default_factory=list)
    annotation_names: List[str] = field(default_factory=list)
    annotation_count: int = 0
    float_tracks: Optional[int] = None
    extracted_motion: Dict[str, Any] = field(default_factory=dict)
    codec_mask_quant: Optional[int] = None
    max_transform_delta: Optional[float] = None
    all_finite: Optional[bool] = None
    static_evidence: bool = False
    extended_anatomy: dict = field(default_factory=dict)
    channel_activity: dict = field(default_factory=dict)
    motion_class: Optional[str] = None
    motion_summary: Dict[str, Any] = field(default_factory=dict)
    layout_profile: Optional[str] = None
    layout_reason: str = ""
    raw_status: Optional[str] = None
    raw_reasons: List[str] = field(default_factory=list)
    source_fingerprint_sha256: Optional[str] = None
    xml_path: Optional[str] = None
    # Binary packfile format identification (LE win32 vs SE amd64 vs FO4).
    source_format: Optional[str] = None
    source_format_label: Optional[str] = None
    source_pointer_size: Optional[int] = None
    source_endianness: Optional[str] = None
    source_file_version: Optional[int] = None
    source_contents_version: Optional[str] = None
    source_layout_rules: List[int] = field(default_factory=list)
    source_magic: Optional[str] = None
    source_magic_valid: Optional[bool] = None
    # User-facing failure category plus specialized-profile diagnostics.
    failure_category: Optional[str] = None
    failure_summary: Optional[str] = None
    failure_detail: Optional[str] = None
    specialized_profile: Optional[str] = None
    specialized_rejection_reason: Optional[str] = None
    specialized_rejection_detail: Dict[str, Any] = field(default_factory=dict)


@dataclass
class ClipInspection:
    status: CompatibilityStatus
    reasons: List[str]
    evidence: InspectionEvidence
    warnings: List[str]
    profile_identity: Optional[str] = None
    target_layout: Optional[str] = None


def _fingerprint_sha256(path: pathlib.Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _resolve_hkxc(profile) -> pathlib.Path:
    override = getattr(profile, "hkxc_path", None)
    if override:
        candidate = pathlib.Path(override)
        if candidate.is_file():
            return candidate
        raise FileNotFoundError(f"hkxc.exe not found at configured path: {candidate}")

    if DEFAULT_HKXC_PATH.is_file():
        return DEFAULT_HKXC_PATH
    raise FileNotFoundError(
        f"Pinned hkxc.exe not found at {DEFAULT_HKXC_PATH}; no PATH fallback is used"
    )


def _param_element(obj: ET.Element, name: str) -> Optional[ET.Element]:
    return obj.find(f"hkparam[@name='{name}']")


def _param_text(obj: ET.Element, name: str) -> Optional[str]:
    element = _param_element(obj, name)
    if element is None or element.text is None:
        return None
    return element.text.strip()


def _as_float(text: Optional[str]) -> Optional[float]:
    if text is None or text == "":
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _as_int(text: Optional[str]) -> Optional[int]:
    if text is None or text == "":
        return None
    try:
        return int(text)
    except ValueError:
        return None


def _is_finite_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and math.isfinite(float(value))


def _is_usable_track_name(name: str) -> bool:
    if not name:
        return False
    return name.replace(NULL_TRACK_NAME, "").strip() != ""


def _set_failure(evidence: InspectionEvidence, category: str, detail: str) -> None:
    if evidence.failure_category is None:
        evidence.failure_category = category
        evidence.failure_summary = FAILURE_SUMMARIES.get(category, category.replace("_", " ").capitalize())
        evidence.failure_detail = detail


def _finish(evidence, findings, warnings, profile=None) -> ClipInspection:
    status = CompatibilityStatus.COMPATIBLE
    for finding_status, _ in findings:
        if _STATUS_PRIORITY[finding_status] > _STATUS_PRIORITY[status]:
            status = finding_status
    reasons = [f"{finding_status.value}: {message}" for finding_status, message in findings]
    if status != CompatibilityStatus.COMPATIBLE and evidence.failure_category is None:
        fallback = {
            CompatibilityStatus.INVALID_TIMING: "invalid_timing",
            CompatibilityStatus.UNSUPPORTED_MOTION: "unsupported_motion",
            CompatibilityStatus.UNSUPPORTED_CODEC: "unsupported_animation_structure",
            CompatibilityStatus.REQUIRES_REVIEW: "unrecognized_skeleton_or_track_layout",
            CompatibilityStatus.INCOMPATIBLE: "malformed_hkx",
        }.get(status, "unsupported_animation_structure")
        _set_failure(evidence, fallback, reasons[0] if reasons else status.value)
    return ClipInspection(
        status=status,
        reasons=reasons,
        evidence=evidence,
        warnings=warnings,
        profile_identity=getattr(profile, "identity", None),
        target_layout=getattr(profile, "layout_id", None),
    )


def _pick_binding(root: ET.Element, animation: Optional[ET.Element]) -> Optional[ET.Element]:
    bindings = [obj for obj in root.iter("hkobject") if obj.get("class") == "hkaAnimationBinding"]
    animation_name = animation.get("name") if animation is not None else None
    if animation_name:
        for binding in bindings:
            if _param_text(binding, "animation") == animation_name:
                return binding
    return bindings[0] if bindings else None


def _prepare_inspection_dir(source: pathlib.Path, inspection_dir) -> pathlib.Path:
    out_dir = pathlib.Path(inspection_dir).expanduser().resolve()
    source_parent = source.parent.resolve()
    if out_dir == source_parent or source_parent in out_dir.parents:
        raise ValueError(
            "inspection_dir must not be the source directory or a child of it; "
            "refusing to write inspection XML inside the source location"
        )
    out_dir.mkdir(parents=True, exist_ok=True)
    return out_dir


def inspect_clip(source_path, inspection_dir, profile) -> ClipInspection:
    """Inspect one source HKX clip and return a preflight verdict.

    The profile is duck-typed. It may provide:
      source_skeleton                       object with a .bones list
      expected_source_havok_version         contentsversion string
      expected_source_track_count           integer transform track count
      supported_codec_mask_range            optional (min, max) mask size range
      accepted_source_havok_versions        optional extra accepted versions
      allow_havok_version_mismatch          optional explicit override
      hkxc_path                             optional hkxc.exe override
    """

    evidence = InspectionEvidence()
    findings: List[Tuple[CompatibilityStatus, str]] = []
    warnings: List[str] = []

    source = pathlib.Path(source_path).expanduser()
    try:
        source = source.resolve()
    except OSError:
        source = pathlib.Path(os.path.abspath(str(source)))

    if not source.is_file():
        findings.append(
            (CompatibilityStatus.INCOMPATIBLE, f"source file not found: {source}")
        )
        _set_failure(evidence, "unreadable_file", f"source file not found: {source}")
        return _finish(evidence, findings, warnings, profile)

    try:
        evidence.source_fingerprint_sha256 = _fingerprint_sha256(source)
    except OSError as exc:
        findings.append(
            (CompatibilityStatus.INCOMPATIBLE, f"cannot read source file: {exc}")
        )
        _set_failure(evidence, "unreadable_file", f"cannot read source file: {exc}")
        return _finish(evidence, findings, warnings, profile)

    format_info = detect_hkx_format(source)
    evidence.source_format = format_info.format_id
    evidence.source_format_label = format_info.label
    evidence.source_pointer_size = format_info.pointer_size
    evidence.source_endianness = format_info.endianness
    evidence.source_file_version = format_info.file_version
    evidence.source_contents_version = format_info.contents_version
    evidence.source_layout_rules = list(format_info.layout_rules or [])
    evidence.source_magic = format_info.magic
    evidence.source_magic_valid = bool(format_info.magic_valid)
    if format_info.format_id == "malformed":
        message = f"Malformed or unreadable HKX: {format_info.error}"
        findings.append((CompatibilityStatus.INCOMPATIBLE, message))
        _set_failure(evidence, "malformed_hkx", format_info.error or message)
        return _finish(evidence, findings, warnings, profile)
    if format_info.format_id == "unsupported":
        message = f"Unsupported HKX format or version: {format_info.error}"
        findings.append((CompatibilityStatus.INCOMPATIBLE, message))
        _set_failure(evidence, "unsupported_hkx_format", format_info.error or message)
        return _finish(evidence, findings, warnings, profile)

    try:
        out_dir = _prepare_inspection_dir(source, inspection_dir)
    except ValueError as exc:
        findings.append((CompatibilityStatus.INCOMPATIBLE, str(exc)))
        return _finish(evidence, findings, warnings, profile)
    except OSError as exc:
        findings.append(
            (CompatibilityStatus.INCOMPATIBLE, f"cannot create inspection directory: {exc}")
        )
        return _finish(evidence, findings, warnings, profile)

    xml_path = out_dir / f"{source.stem}.{evidence.source_fingerprint_sha256[:12]}.xml"
    evidence.xml_path = str(xml_path)

    try:
        hkxc_path = _resolve_hkxc(profile)
    except FileNotFoundError as exc:
        findings.append((CompatibilityStatus.INCOMPATIBLE, str(exc)))
        return _finish(evidence, findings, warnings, profile)

    try:
        completed = subprocess.run(
            [
                str(hkxc_path),
                "convert",
                "--input",
                str(source),
                "--format",
                "xml",
                "--output",
                str(xml_path),
            ],
            capture_output=True,
            text=True,
            timeout=getattr(profile, "hkxc_timeout_seconds", 300),
            check=False,
            **hidden_console_kwargs(),
        )
    except subprocess.TimeoutExpired:
        findings.append(
            (CompatibilityStatus.INCOMPATIBLE, "hkxc conversion timed out")
        )
        _set_failure(evidence, "malformed_hkx", "hkxc conversion timed out")
        return _finish(evidence, findings, warnings, profile)
    except OSError as exc:
        findings.append(
            (CompatibilityStatus.INCOMPATIBLE, f"cannot run hkxc: {exc}")
        )
        _set_failure(evidence, "unreadable_file", f"cannot run hkxc: {exc}")
        return _finish(evidence, findings, warnings, profile)

    if completed.returncode != 0 or not xml_path.is_file():
        detail = (completed.stderr or completed.stdout or "").strip()
        detail = detail.splitlines()[-1] if detail else "no diagnostics"
        findings.append(
            (
                CompatibilityStatus.INCOMPATIBLE,
                f"hkxc conversion failed with exit {completed.returncode}: {detail}",
            )
        )
        _set_failure(
            evidence,
            "malformed_hkx",
            f"hkxc decode failed with exit {completed.returncode}: {detail}",
        )
        return _finish(evidence, findings, warnings, profile)

    try:
        root = ET.parse(xml_path).getroot()
    except (ET.ParseError, OSError) as exc:
        findings.append(
            (CompatibilityStatus.INCOMPATIBLE, f"cannot parse inspection XML: {exc}")
        )
        _set_failure(evidence, "malformed_hkx", f"cannot parse inspection XML: {exc}")
        return _finish(evidence, findings, warnings, profile)

    evidence.havok_version = root.get("contentsversion")
    class_names = []
    for obj in root.iter("hkobject"):
        class_name = obj.get("class")
        if class_name and class_name not in class_names:
            class_names.append(class_name)
    evidence.classes = sorted(class_names)

    expected_version = getattr(profile, "expected_source_havok_version", None)
    if not expected_version:
        expected_version = getattr(profile, "source_havok_version", None)
    accepted_versions = {expected_version} if expected_version else set()
    extra_versions = getattr(profile, "accepted_source_havok_versions", None)
    if extra_versions:
        if isinstance(extra_versions, str):
            accepted_versions.add(extra_versions)
        else:
            accepted_versions.update(extra_versions)

    if expected_version:
        if evidence.havok_version not in accepted_versions:
            if getattr(profile, "allow_havok_version_mismatch", False):
                warnings.append(
                    f"contentsversion {evidence.havok_version!r} differs from expected "
                    f"{expected_version!r}; override enabled"
                )
            else:
                findings.append(
                    (
                        CompatibilityStatus.INCOMPATIBLE,
                        f"contentsversion {evidence.havok_version!r} != expected "
                        f"{expected_version!r}",
                    )
                )
                _set_failure(
                    evidence,
                    "unsupported_hkx_format",
                    f"contentsversion {evidence.havok_version!r} != expected {expected_version!r}",
                )
    else:
        warnings.append("expected_source_havok_version unavailable; version not checked")

    animation_objects = [
        obj for obj in root.iter("hkobject") if obj.get("class") == "hkaSplineCompressedAnimation"
    ]
    if not animation_objects:
        findings.append(
            (
                CompatibilityStatus.UNSUPPORTED_CODEC,
                "no hkaSplineCompressedAnimation object "
                f"({len(evidence.classes)} hkobject classes present; see evidence.classes)",
            )
        )
        _set_failure(
            evidence,
            "unsupported_animation_structure",
            "no hkaSplineCompressedAnimation object; classes=" + ",".join(evidence.classes),
        )
        return _finish(evidence, findings, warnings, profile)

    animation = animation_objects[0]
    evidence.hkx_class = animation.get("class")

    try:
        anim_info = converter.parse_fo4_packfile_animation(str(xml_path))
    except Exception as exc:
        findings.append(
            (
                CompatibilityStatus.INCOMPATIBLE,
                f"converter metadata parse failed: {type(exc).__name__}: {exc}",
            )
        )
        _set_failure(
            evidence,
            "unsupported_animation_structure",
            f"converter metadata parse failed: {type(exc).__name__}: {exc}",
        )
        anim_info = {}

    evidence.num_tracks = anim_info.get("num_tracks")
    if evidence.num_tracks is None:
        evidence.num_tracks = _as_int(_param_text(animation, "numberOfTransformTracks"))

    evidence.num_frames = anim_info.get("num_frames")
    if evidence.num_frames is None:
        evidence.num_frames = _as_int(_param_text(animation, "numFrames"))

    evidence.duration = anim_info.get("duration")
    if evidence.duration is None:
        evidence.duration = _as_float(_param_text(animation, "duration"))

    evidence.block_duration = anim_info.get("block_duration")
    if evidence.block_duration is None:
        evidence.block_duration = _as_float(_param_text(animation, "blockDuration"))

    evidence.codec_mask_quant = anim_info.get("mask_and_quant_size")
    if evidence.codec_mask_quant is None:
        evidence.codec_mask_quant = _as_int(_param_text(animation, "maskAndQuantizationSize"))

    evidence.float_tracks = _as_int(_param_text(animation, "numberOfFloatTracks"))
    if evidence.float_tracks is None:
        warnings.append("numberOfFloatTracks missing; float tracks not verified")

    annotation_tracks = _param_element(animation, "annotationTracks")
    if annotation_tracks is None:
        warnings.append("annotationTracks missing; track names unavailable")
    else:
        for track in annotation_tracks.findall("hkobject"):
            track_name = _param_text(track, "trackName")
            evidence.track_names.append(track_name or "")

            annotations = _param_element(track, "annotations")
            if annotations is None:
                continue
            for entry in annotations.findall("hkobject"):
                evidence.annotation_count += 1
                evidence.annotation_names.append(_param_text(entry, "text") or "")

    binding = _pick_binding(root, animation)
    if binding is not None:
        evidence.blend_hint = _param_text(binding,"blendHint")
        expected_blend = "NORMAL"
        if evidence.blend_hint != expected_blend:
            findings.append((CompatibilityStatus.REQUIRES_REVIEW,
                             f"Unexpected blendHint {evidence.blend_hint!r}, expected {expected_blend}"))
        binding_param = _param_element(binding, "transformTrackToBoneIndices")
        if binding_param is not None and binding_param.text:
            for token in binding_param.text.split():
                index = _as_int(token)
                if index is None:
                    warnings.append(
                        f"unparseable transformTrackToBoneIndices token {token!r}; ignored"
                    )
                    continue
                evidence.binding_indices.append(index)
        declared = _as_int(binding_param.get("numelements")) if binding_param is not None else None
        if declared is not None and declared > 0 and not evidence.binding_indices:
            warnings.append(
                f"hkaAnimationBinding declares {declared} binding indices but none were parsed"
            )
    else:
        warnings.append("hkaAnimationBinding missing; binding indices unavailable")

    extracted_motion = _param_text(animation, "extractedMotion")
    motion_info: Dict[str, Any] = {}
    if extracted_motion and extracted_motion.lower() != "null":
        motion_info["reference"] = extracted_motion
        motion_info["resolved_class"] = None
        motion_info["sample_count"] = 0
        motion_info["max_abs_component"] = None
        motion_info["meaningful"] = False
        reference = next(
            (
                obj
                for obj in root.iter("hkobject")
                if obj.get("name") == extracted_motion
            ),
            None,
        )
        if reference is None:
            warnings.append(
                f"extractedMotion references {extracted_motion} but no such hkobject exists"
            )
        else:
            motion_info["resolved_class"] = reference.get("class")
            samples_param = _param_element(reference, "referenceFrameSamples")
            if samples_param is None or not samples_param.text:
                warnings.append("extractedMotion reference frame has no samples")
            else:
                tuple_count = 0
                component_max = 0.0
                for raw_tuple in samples_param.text.split(")"):
                    raw_tuple = raw_tuple.strip()
                    if not raw_tuple:
                        continue
                    if raw_tuple.startswith("("):
                        raw_tuple = raw_tuple[1:]
                    components = raw_tuple.split()
                    if not components:
                        continue
                    tuple_count += 1
                    for component in components:
                        value = _as_float(component)
                        if value is None:
                            warnings.append(
                                f"unparseable extracted motion sample {component!r}"
                            )
                            continue
                        component_max = max(component_max, abs(value))
                motion_info["sample_count"] = tuple_count
                motion_info["max_abs_component"] = component_max
                motion_info["meaningful"] = component_max > MEANINGFUL_SAMPLE_EPSILON
    evidence.extracted_motion = motion_info

    accepted_tracks = getattr(profile, "accepted_source_track_counts", None)
    if accepted_tracks is None:
        expected_tracks = getattr(profile, "expected_source_track_count", None)
        accepted_tracks = (expected_tracks,) if isinstance(expected_tracks, int) and not isinstance(expected_tracks, bool) else None
    accepted_tracks = tuple(accepted_tracks) if isinstance(accepted_tracks, (tuple, list)) else ()
    if not accepted_tracks:
        warnings.append("no accepted source track counts configured; track count not enforced")
    elif evidence.num_tracks is None:
        findings.append(
            (
                CompatibilityStatus.INCOMPATIBLE,
                "numberOfTransformTracks missing; cannot verify track count",
            )
        )
        _set_failure(
            evidence,
            "unsupported_animation_structure",
            "numberOfTransformTracks missing; cannot verify track count",
        )
    elif evidence.num_tracks not in accepted_tracks:
        findings.append(
            (
                CompatibilityStatus.INCOMPATIBLE,
                f"track count {evidence.num_tracks} not in profile-accepted {accepted_tracks}",
            )
        )
        _set_failure(
            evidence,
            "unrecognized_skeleton_or_track_layout",
            f"track count {evidence.num_tracks} not in profile-accepted {accepted_tracks}",
        )

    codec_sizes = getattr(profile, "accepted_codec_mask_sizes", None)
    if codec_sizes is None:
        codec_range = getattr(profile, "supported_codec_mask_range", None)
        if isinstance(codec_range, (tuple, list)) and len(codec_range) == 2 and all(isinstance(value, int) for value in codec_range):
            codec_sizes = tuple(range(codec_range[0], codec_range[1] + 1))
    if codec_sizes is not None:
        if isinstance(codec_sizes, (tuple, list)) and codec_sizes:
            if evidence.codec_mask_quant is None:
                warnings.append(
                    "maskAndQuantizationSize missing; codec mask not enforced"
                )
            elif evidence.codec_mask_quant not in tuple(codec_sizes):
                findings.append(
                    (
                        CompatibilityStatus.UNSUPPORTED_CODEC,
                        f"maskAndQuantizationSize {evidence.codec_mask_quant} not in "
                        f"profile-accepted {tuple(codec_sizes)}",
                    )
                )
                _set_failure(
                    evidence,
                    "unsupported_animation_structure",
                    f"maskAndQuantizationSize {evidence.codec_mask_quant} not in {tuple(codec_sizes)}",
                )
        else:
            warnings.append(
                "accepted_codec_mask_sizes must be a non-empty sequence; ignored"
            )

    if evidence.binding_indices:
        findings.append(
            (
                CompatibilityStatus.REQUIRES_REVIEW,
                f"transformTrackToBoneIndices is non-empty ({len(evidence.binding_indices)} entries)",
            )
        )
        _set_failure(
            evidence,
            "unsupported_animation_structure",
            "explicit transformTrackToBoneIndices binding is unsupported",
        )

    if binding is None or len(animation_objects)!=1:
        findings.append((CompatibilityStatus.REQUIRES_REVIEW, "Expected one bound animation"))
        _set_failure(
            evidence,
            "unsupported_animation_structure",
            "expected exactly one bound spline animation",
        )
    skeleton = getattr(profile, "source_skeleton", None)
    bones = getattr(skeleton, "bones", None) if skeleton is not None else None
    bone_names = [bone for bone in bones if isinstance(bone, str)] if bones else []

    usable_names = [name for name in evidence.track_names if _is_usable_track_name(name)]
    if not usable_names:
        findings.append(
            (CompatibilityStatus.REQUIRES_REVIEW, "no usable track names")
        )
        _set_failure(
            evidence,
            "unrecognized_skeleton_or_track_layout",
            "no usable track names; cannot match tracks against the source skeleton",
        )
    elif not bone_names:
        warnings.append(
            "source skeleton unavailable; track names were not matched against bones"
        )
    else:
        bone_lookup = {bone.strip().casefold() for bone in bone_names}
        prefix_length = getattr(profile, "track_name_prefix_match_length", len(bone_names))
        checked_names = usable_names[:prefix_length]
        unmatched = [
            name for name in checked_names if name.strip().casefold() not in bone_lookup
        ]
        if not unmatched and [n.strip().casefold() for n in checked_names] != [
                n.strip().casefold() for n in bone_names[:len(checked_names)]]:
            findings.append((CompatibilityStatus.REQUIRES_REVIEW, "Implicit track order differs from skeleton"))
        if unmatched:
            example = ", ".join(repr(name) for name in unmatched[:5])
            findings.append(
                (
                    CompatibilityStatus.REQUIRES_REVIEW,
                    f"{len(unmatched)} of {len(checked_names)} checked track name(s) not found in source skeleton: {example}",
                )
            )
            _set_failure(
                evidence,
                "unrecognized_skeleton_or_track_layout",
                f"{len(unmatched)} of {len(checked_names)} checked track name(s) not found in source skeleton: {example}",
            )
        if len(usable_names) > prefix_length:
            warnings.append(
                f"{len(usable_names) - prefix_length} extra source tracks beyond the "
                f"first {prefix_length} reference bones were not name-checked; "
                "the M3 manifest records omitted tracks"
            )

    if evidence.float_tracks is not None and evidence.float_tracks > 0:
        findings.append(
            (
                CompatibilityStatus.UNSUPPORTED_MOTION,
                f"float tracks present ({evidence.float_tracks})",
            )
        )
        _set_failure(
            evidence,
            "unsupported_motion",
            f"float tracks present ({evidence.float_tracks})",
        )
    if motion_info.get("meaningful", False):
        findings.append(
            (
                CompatibilityStatus.UNSUPPORTED_MOTION,
                "extracted motion reference contains non-zero samples "
                f"(max |component| {motion_info['max_abs_component']!r})",
            )
        )
        _set_failure(
            evidence,
            "unsupported_motion",
            "extracted motion reference contains non-zero samples "
            f"(max |component| {motion_info['max_abs_component']!r})",
        )

    duration = evidence.duration
    if duration is None:
        findings.append(
            (CompatibilityStatus.INVALID_TIMING, "duration missing from animation header")
        )
    elif not math.isfinite(duration):
        findings.append(
            (CompatibilityStatus.INVALID_TIMING, f"duration {duration!r} is not finite")
        )
    elif duration <= 0:
        findings.append(
            (
                CompatibilityStatus.INVALID_TIMING,
                f"duration {duration!r} must be greater than zero",
            )
        )
    elif duration < MIN_PLAUSIBLE_DURATION or duration > MAX_PLAUSIBLE_DURATION:
        findings.append(
            (
                CompatibilityStatus.INVALID_TIMING,
                f"duration {duration!r} outside plausible range "
                f"[{MIN_PLAUSIBLE_DURATION!r}, {MAX_PLAUSIBLE_DURATION!r}]",
            )
        )

    if evidence.num_frames is None:
        findings.append(
            (CompatibilityStatus.INVALID_TIMING, "numFrames missing from animation header")
        )
    elif evidence.num_frames < 1:
        findings.append(
            (CompatibilityStatus.INVALID_TIMING, f"numFrames {evidence.num_frames} < 1")
        )

    frame_interval = anim_info.get("frame_duration")
    if frame_interval is None:
        frame_interval = _as_float(_param_text(animation, "frameDuration"))

    if evidence.num_frames is not None and evidence.num_frames >= 2:
        if frame_interval is None:
            if _is_finite_number(duration) and duration > 0:
                frame_interval = duration / (evidence.num_frames - 1)
                warnings.append("frameDuration missing; derived interval from duration")
            else:
                findings.append(
                    (
                        CompatibilityStatus.INVALID_TIMING,
                        "frame interval missing and cannot be derived from duration",
                    )
                )
        if frame_interval is not None and (
            not _is_finite_number(frame_interval) or frame_interval <= 0
        ):
            findings.append(
                (
                    CompatibilityStatus.INVALID_TIMING,
                    f"frame interval {frame_interval!r} must be finite and greater than zero",
                )
            )
    elif evidence.num_frames == 1:
        if frame_interval is None:
            frame_interval = math.inf
        if not _is_finite_number(frame_interval) or frame_interval <= 0:
            findings.append(
                (
                    CompatibilityStatus.INVALID_TIMING,
                    "single-frame clip has no finite frame interval",
                )
            )
            warnings.append(
                "single-frame clip: transform values are static evidence only"
            )
        else:
            warnings.append(
                "single-frame clip: transform values are constant by definition"
            )
    evidence.frame_interval = frame_interval

    block_offsets = anim_info.get("block_offsets")
    data_values = anim_info.get("data")
    num_blocks = anim_info.get("num_blocks")
    max_frames_per_block = anim_info.get("max_frames_per_block")

    missing_header = []
    if evidence.num_tracks is None:
        missing_header.append("numberOfTransformTracks")
    if num_blocks is None:
        missing_header.append("numBlocks")
    if max_frames_per_block is None:
        missing_header.append("maxFramesPerBlock")
    if evidence.codec_mask_quant is None:
        missing_header.append("maskAndQuantizationSize")
    if block_offsets is None:
        missing_header.append("blockOffsets")

    if missing_header:
        findings.append(
            (
                CompatibilityStatus.INCOMPATIBLE,
                "spline header incomplete: missing " + ", ".join(missing_header),
            )
        )
        _set_failure(
            evidence,
            "unsupported_animation_structure",
            "spline header incomplete: missing " + ", ".join(missing_header),
        )
    elif not data_values:
        findings.append(
            (CompatibilityStatus.INCOMPATIBLE, "spline data blob missing or empty")
        )
        _set_failure(
            evidence,
            "unsupported_animation_structure",
            "spline data blob missing or empty",
        )
    elif evidence.num_frames is not None and evidence.num_frames >= 1:
        try:
            decoded = converter.decompress_spline_animation(
                bytes(data_values),
                evidence.num_tracks,
                evidence.num_frames,
                num_blocks,
                max_frames_per_block,
                evidence.codec_mask_quant,
                block_offsets,
                frame_interval if frame_interval is not None else 0.0,
            )
        except Exception as exc:
            findings.append(
                (
                    CompatibilityStatus.INCOMPATIBLE,
                    f"spline decode failed: {type(exc).__name__}: {exc}",
                )
            )
            _set_failure(
                evidence,
                "unsupported_animation_structure",
                f"spline decode failed: {type(exc).__name__}: {exc}",
            )
            decoded = None

        if decoded is not None:
            _evaluate_decoded_tracks(decoded, evidence, warnings, findings)
            evidence.channel_activity = channel_activity(evidence.track_names, decoded)
            from .motion_metrics import summarize_tracks
            summary = summarize_tracks(decoded, evidence.track_names or None)
            evidence.motion_summary = summary
            evidence.motion_class = summary.get("motion_class")
            extended = converter.anatomy_tracks(evidence.track_names, decoded)
            evidence.extended_anatomy = extended
            if extended:
                warnings.append("extended anatomy tracks detected; Standard95 output omits "
                                "these source tracks: " + ", ".join(extended))

    return _finish(evidence, findings, warnings, profile)


def channel_activity(names, tracks):
    """Record deviations from first sample independently of output mapping."""
    return {name: {"translation": max(math.dist(v,t.translations[0]) for v in t.translations),
                   "scale": max(math.dist(v,t.scales[0]) for v in t.scales)}
            for name,t in zip(names,tracks) if t.translations and t.scales}


def _evaluate_decoded_tracks(decoded, evidence, warnings, findings) -> None:
    if evidence.num_tracks is not None and len(decoded) != evidence.num_tracks:
        warnings.append(
            f"decoder produced {len(decoded)} tracks, expected {evidence.num_tracks}"
        )

    saw_nonfinite = False
    delta_max = 0.0
    frame_counts = set()
    channel_count = 0

    for track in decoded:
        for channel_name in ("translations", "rotations", "scales"):
            frames = getattr(track, channel_name, None)
            if not frames:
                continue
            channel_count += 1
            frame_counts.add(len(frames))
            first_frame = frames[0]
            first_finite = all(_is_finite_number(value) for value in first_frame)
            if not first_finite:
                saw_nonfinite = True

            for frame in frames:
                for value in frame:
                    if not _is_finite_number(value):
                        saw_nonfinite = True

            if first_finite:
                for frame in frames[1:]:
                    for offset, value in enumerate(frame):
                        if offset >= len(first_frame) or not _is_finite_number(value):
                            continue
                        difference = abs(float(value) - float(first_frame[offset]))
                        if difference > delta_max:
                            delta_max = difference

    if channel_count == 0:
        findings.append(
            (
                CompatibilityStatus.INCOMPATIBLE,
                "decoded spline data contains no transform samples",
            )
        )
        _set_failure(
            evidence,
            "unsupported_animation_structure",
            "decoded spline data contains no transform samples",
        )
        evidence.all_finite = None
        evidence.static_evidence = False
        return

    evidence.all_finite = not saw_nonfinite
    if saw_nonfinite:
        evidence.max_transform_delta = None
        evidence.static_evidence = False
        findings.append(
            (
                CompatibilityStatus.INCOMPATIBLE,
                "non-finite transform sample in decoded spline data",
            )
        )
        _set_failure(
            evidence,
            "unsupported_animation_structure",
            "non-finite transform sample in decoded spline data",
        )
        return

    evidence.max_transform_delta = delta_max
    evidence.static_evidence = delta_max <= STATIC_DELTA_EPSILON
    if evidence.static_evidence and evidence.num_frames != 1:
        warnings.append(
            f"static transform data: max absolute component delta {delta_max!r} "
            f"<= {STATIC_DELTA_EPSILON!r}"
        )

    if (
        frame_counts
        and evidence.num_frames is not None
        and frame_counts != {evidence.num_frames}
    ):
        warnings.append(
            "decoded frame counts "
            + ", ".join(str(count) for count in sorted(frame_counts))
            + f" differ from numFrames {evidence.num_frames}"
        )


def format_report(inspection: ClipInspection) -> str:
    lines = [f"status: {inspection.status.value}"]
    for reason in inspection.reasons:
        lines.append(f"  reason: {reason}")
    for warning in inspection.warnings:
        lines.append(f"  warning: {warning}")
    return "\n".join(lines)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Inspect a source HKX clip for M1 compatibility"
    )
    parser.add_argument("source", help="source HKX file to inspect")
    parser.add_argument("inspection_dir", help="directory for the inspection XML")
    parser.add_argument(
        "--skeleton",
        help="packfile skeleton XML used to match track names",
    )
    parser.add_argument(
        "--expected-havok-version",
        required=True,
        help="expected contentsversion, for example hk_2010.2.0-r1",
    )
    parser.add_argument(
        "--expected-tracks",
        type=int,
        help="expected numberOfTransformTracks",
    )
    parser.add_argument(
        "--codec-range",
        nargs=2,
        type=int,
        metavar=("MIN", "MAX"),
        help="supported maskAndQuantizationSize range",
    )
    parser.add_argument("--hkxc", default=None)
    args = parser.parse_args(argv)

    skeleton = None
    if args.skeleton:
        skeleton = converter.parse_packfile_skeleton(args.skeleton)

    profile = types.SimpleNamespace(
        source_skeleton=skeleton,
        expected_source_havok_version=args.expected_havok_version,
        expected_source_track_count=args.expected_tracks,
        supported_codec_mask_range=tuple(args.codec_range) if args.codec_range else None,
        hkxc_path=args.hkxc,
    )
    inspection = inspect_clip(args.source, args.inspection_dir, profile)
    print(format_report(inspection))
    return 0 if inspection.status == CompatibilityStatus.COMPATIBLE else 1


if __name__ == "__main__":
    raise SystemExit(main())
