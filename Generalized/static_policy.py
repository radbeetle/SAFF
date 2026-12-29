"""Opt-in, static-only preparation for one-frame pose clips.

This module never edits a source HKX. It creates a job-local derived XML and
copy for the unchanged M1 runner, records the normalization, and rejects any
clip whose constancy or timing does not meet the exact policy gate.
"""

from __future__ import annotations

import hashlib
import math
import shutil
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from .models import CheckResult, check
from .profile import ConversionProfile, StaticTimingPolicy, default_profile, sha256_file


def _param(animation: ET.Element, name: str) -> Optional[ET.Element]:
    return animation.find("hkparam[@name='" + name + "']")


def _text(animation: ET.Element, name: str) -> Optional[str]:
    element = _param(animation, name)
    if element is None or element.text is None:
        return None
    return element.text.strip()


def finite_or_none(text: Optional[str]) -> Optional[float]:
    if text is None:
        return None
    try:
        value = float(text)
    except ValueError:
        return None
    return value if math.isfinite(value) else None


@dataclass(frozen=True)
class NormalizationPlan:
    applicable: bool
    reason: str
    source_frames: Optional[int]
    source_duration: Optional[float]
    source_interval_text: Optional[str]
    normalized_frames: Optional[int]
    normalized_duration: Optional[float]
    normalized_interval: Optional[float]
    derived_source_path: Optional[Path] = None
    derived_source_sha256: Optional[str] = None
    transform_checks: Tuple[CheckResult, ...] = ()


def assess_one_frame_timing(
    inspection: Any,
    policy: Optional[StaticTimingPolicy] = None,
    allowed_source_sha256: Optional[str] = None,
) -> NormalizationPlan:
    policy = policy or StaticTimingPolicy()
    evidence = inspection.evidence
    frames = evidence.num_frames
    duration = evidence.duration
    interval_text = None
    if evidence.frame_interval is None:
        interval_text = None
    elif math.isfinite(float(evidence.frame_interval)):
        interval_text = str(evidence.frame_interval)
    else:
        interval_text = str(evidence.frame_interval)

    if frames != 1:
        return NormalizationPlan(
            applicable=False,
            reason="policy applies only to exactly one decoded frame",
            source_frames=frames,
            source_duration=duration,
            source_interval_text=interval_text,
            normalized_frames=None,
            normalized_duration=None,
            normalized_interval=None,
        )
    if not evidence.static_evidence or evidence.all_finite is not True:
        return NormalizationPlan(
            applicable=False,
            reason="one-frame clip did not prove finite static transforms",
            source_frames=frames,
            source_duration=duration,
            source_interval_text=interval_text,
            normalized_frames=None,
            normalized_duration=None,
            normalized_interval=None,
        )
    if allowed_source_sha256 is not None and policy is not None:
        if allowed_source_sha256.lower() not in {
            value.lower() for value in policy.allowed_source_sha256
        }:
            return NormalizationPlan(
                applicable=False,
                reason="source hash is not in the reviewed one-frame allowlist",
                source_frames=frames,
                source_duration=duration,
                source_interval_text=interval_text,
                normalized_frames=None,
                normalized_duration=None,
                normalized_interval=None,
            )
    normalized = policy.normalized_timing(frames, float(duration) if duration is not None else 0.0)
    if normalized is None:
        return NormalizationPlan(
            applicable=False,
            reason="source duration is missing, non-finite, or non-positive",
            source_frames=frames,
            source_duration=duration,
            source_interval_text=interval_text,
            normalized_frames=None,
            normalized_duration=None,
            normalized_interval=None,
        )
    return NormalizationPlan(
        applicable=True,
        reason="explicit static-only one-frame normalization",
        source_frames=frames,
        source_duration=duration,
        source_interval_text=interval_text,
        normalized_frames=normalized["frames"],
        normalized_duration=normalized["duration"],
        normalized_interval=normalized["frame_interval"],
    )


def derive_two_frame_source(
    inspection: Any,
    plan: NormalizationPlan,
    work_dir: Path,
    profile: ConversionProfile,
    policy: Optional[StaticTimingPolicy] = None,
) -> NormalizationPlan:
    """Create a derived two-frame XML plus HKX source copy in job storage."""
    policy = policy or StaticTimingPolicy()
    if not plan.applicable or inspection.evidence.xml_path is None:
        return plan
    work_dir = Path(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    source_xml = Path(inspection.evidence.xml_path)
    tree = ET.parse(source_xml)
    root = tree.getroot()
    animations = [
        obj for obj in root.iter("hkobject")
        if obj.get("class") == "hkaSplineCompressedAnimation"
    ]
    if len(animations) != 1:
        raise RuntimeError("Expected exactly one spline animation in inspection XML")
    animation = animations[0]
    if _text(animation, "numFrames") != "1":
        raise RuntimeError("Refusing to normalize a source that does not have exactly one frame")

    frame_duration = float(plan.normalized_duration)
    block_duration = (256 - 1) * frame_duration
    changes = {
        "numFrames": "2",
        "blockDuration": format(block_duration, ".9g"),
        "blockInverseDuration": format(1.0 / block_duration, ".9g"),
        "frameDuration": format(frame_duration, ".9g"),
    }
    for name, value in changes.items():
        element = _param(animation, name)
        if element is None:
            raise RuntimeError("Missing required timing parameter: " + name)
        element.text = value

    derived_xml = work_dir / "normalized_source.xml"
    tree.write(derived_xml, encoding="ascii", xml_declaration=True)

    # Build the derived spline blob from the M3 serializer
    # using the decoded source transforms, duplicated exactly.
    converter = getattr(profile, "converter", None)
    if converter is None:
        converter = default_profile().converter
    info = converter.parse_fo4_packfile_animation(str(source_xml))
    tracks = converter.decompress_spline_animation(
        bytes(info["data"]), info["num_tracks"], info["num_frames"],
        info["num_blocks"], info["max_frames_per_block"],
        info["mask_and_quant_size"], info["block_offsets"], 0.0,
    )
    doubled = [
        type(track)(
            translations=list(track.translations) * 2,
            rotations=list(track.rotations) * 2,
            scales=list(track.scales) * 2,
        )
        for track in tracks
    ]
    generated = converter.generate_fo4_xml(
        doubled, 2, frame_duration, frame_duration,
        annotations=[], num_anim_tracks=info["num_tracks"],
    )
    generated_xml = work_dir / "normalized_generated.xml"
    generated_xml.write_text(generated, encoding="ascii")

    # Validate exact transform preservation in the generated representation.
    generated_info = converter.parse_fo4_packfile_animation(str(generated_xml))
    generated_tracks = converter.decompress_spline_animation(
        bytes(generated_info["data"]), generated_info["num_tracks"],
        generated_info["num_frames"], generated_info["num_blocks"],
        generated_info["max_frames_per_block"], generated_info["mask_and_quant_size"],
        generated_info["block_offsets"], generated_info["frame_duration"],
    )
    checks = []
    checks.append(check(
        "normalization.frame_count",
        generated_info["num_frames"] == 2,
        "expected 2, got " + str(generated_info["num_frames"]),
    ))
    checks.append(check(
        "normalization.timing_finite",
        all(math.isfinite(float(v)) and float(v) > 0 for v in (
            generated_info["duration"], generated_info["frame_duration"],
            generated_info["block_duration"],
        )),
        "duration=" + str(generated_info["duration"]) + " interval=" + str(generated_info["frame_duration"]),
    ))
    max_delta = 0.0
    for source_track, normalized_track in zip(tracks, generated_tracks):
        for attr in ("translations", "rotations", "scales"):
            source_frame = getattr(source_track, attr)[0]
            for normalized_frame in getattr(normalized_track, attr):
                for a, b in zip(source_frame, normalized_frame):
                    max_delta = max(max_delta, abs(float(a) - float(b)))
    checks.append(check(
        "normalization.pose_transform_preserved",
        max_delta <= policy.max_static_component_delta,
        "max component delta " + repr(max_delta),
    ))
    checks.append(check(
        "normalization.two_identical_frames",
        all(
            max(
                abs(float(a) - float(b))
                for attr in ("translations", "rotations", "scales")
                for a, b in zip(
                    getattr(track, attr)[0], getattr(track, attr)[1]
                )
            ) <= policy.max_static_component_delta
            for track in generated_tracks
        ),
        "compared every generated track/channel",
    ))

    if not all(item.passed for item in checks):
        return NormalizationPlan(
            applicable=False,
            reason="normalization transform/timing checks failed",
            source_frames=plan.source_frames,
            source_duration=plan.source_duration,
            source_interval_text=plan.source_interval_text,
            normalized_frames=None,
            normalized_duration=None,
            normalized_interval=None,
            transform_checks=tuple(checks),
        )

    # The runner consumes a derived HKX; pack the generated two-frame XML so
    # the source stage receives a real HKX with finite timing.
    import os
    import subprocess
    from .subprocess_helpers import hidden_console_kwargs

    env = os.environ.copy()
    env["TEMP"] = str(work_dir / "private_temp")
    env["TMP"] = str(work_dir / "private_temp")
    base_profile = getattr(profile, "base", profile)
    env["JAVA_TOOL_OPTIONS"] = base_profile.java_tool_options
    env["PATH"] = str(base_profile.java.parent) + os.pathsep + env.get("PATH", "")
    (work_dir / "private_temp").mkdir(parents=True, exist_ok=True)
    pack = subprocess.run(
        [str(base_profile.java), "-jar", str(base_profile.tool_dir / "hkxpack-cli.jar"), "pack", str(generated_xml)],
        capture_output=True, text=True, env=env,
        **hidden_console_kwargs(),
    )
    if pack.returncode != 0:
        raise RuntimeError("Derived two-frame source pack failed: " + pack.stderr[-500:])
    derived_hkx = generated_xml.with_suffix(".hkx")
    return NormalizationPlan(
        applicable=True,
        reason=plan.reason,
        source_frames=plan.source_frames,
        source_duration=plan.source_duration,
        source_interval_text=plan.source_interval_text,
        normalized_frames=2,
        normalized_duration=frame_duration,
        normalized_interval=frame_duration,
        derived_source_path=derived_hkx,
        derived_source_sha256=sha256_file(derived_hkx),
        transform_checks=tuple(checks),
    )
