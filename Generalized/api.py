"""Framework-neutral programmatic conversion boundary.

The ordinary human operation is ``convert_human(source, destination)``.  It
inspects the input, selects the pinned vanilla Fallout 4 Standard95 profile,
writes the converted HKX into a fresh output directory, validates the packed
result, and returns a structured ``ConvertedClip`` record.
"""

from __future__ import annotations

from pathlib import Path

from .clip_job import run_clip, write_result
from .inspect_clip import inspect_clip
from .models import ConvertedClip
from .profile import CANONICAL_HUMAN_TARGET, TARGET_CHOICES, default_profile


def _profile(target, source_kind, profile):
    if profile is not None:
        if target is not None or source_kind != "human":
            raise ValueError("Pass either profile or target/source_kind, not both")
        return profile
    if target is not None and target not in TARGET_CHOICES:
        raise ValueError(f"Unknown target profile: {target!r}")
    return default_profile(
        CANONICAL_HUMAN_TARGET if target is None else target,
        source=source_kind,
    )


def inspect_source(source, inspection_dir, *, target=None, source_kind="human", profile=None):
    """Inspect one source HKX with the selected pinned profile."""

    selected = _profile(target, source_kind, profile)
    inspection = inspect_clip(Path(source), Path(inspection_dir), selected)
    if selected.source_kind == "human" and inspection.status.value != "COMPATIBLE":
        if getattr(inspection.evidence, "num_tracks", None) == 97:
            from .body97 import admit_body97, admit_inspection, annotate_specialized_rejection
            candidate = admit_inspection(inspection, Path(source), selected)
            if candidate is not inspection:
                inspection = candidate
            else:
                _, reason, info = admit_body97(inspection, Path(source), selected)
                inspection = annotate_specialized_rejection(inspection, reason, info)
    return inspection


def convert_human(
    source,
    destination,
    *,
    target=None,
    source_kind="human",
    work_root=None,
    allow_unapproved=False,
    manifest_path=None,
    profile=None,
    allow_reviewed_pose97=False,
    output_filename=None,
    annotation_edit=None,
) -> ConvertedClip:
    """Inspect, convert, pack, validate and record one human source.

    ``destination`` is a fresh output directory.  ``result.status`` is one of
    ``converted``, ``rejected_preflight``, ``failed_conversion``,
    ``failed_pack``, ``failed_output`` or ``failed_validation``.
    ``result.extended_tracks`` is the structured extended-track account, and
    ``result.provenance["retarget"]`` is the complete backend manifest.
    """

    selected = _profile(target, source_kind, profile)
    if allow_reviewed_pose97:
        from dataclasses import replace
        # Used only by the GUI pose97 adapter after evidence-based structural
        # and frame-0 fingerprint admission.  The profile still runs the full
        # hkxc preflight, M3 conversion, pack/unpack and validation checks.
        selected = replace(
            selected,
            accepted_source_track_counts=(*selected.accepted_source_track_counts, 97),
        )
    if work_root is not None:
        work_root = Path(work_root)
    result = run_clip(
        source,
        destination,
        selected,
        work_root=work_root,
        allow_unapproved=allow_unapproved,
        allow_body97_admission=True,
        output_filename=output_filename,
        annotation_edit=annotation_edit,
    )
    if manifest_path is not None:
        manifest_resolved = Path(manifest_path).resolve()
        forbidden = {Path(source).resolve()}
        if result.output_path is not None:
            forbidden.add(Path(result.output_path).resolve())
        if manifest_resolved in forbidden:
            raise ValueError(
                "manifest_path must not overwrite the source HKX or converted output"
            )
        result.provenance["manifest_path"] = str(manifest_resolved)
        write_result(result, manifest_path)
    return result


# Short alias for callers that treat the backend as a single conversion hook.
convert = convert_human


__all__ = ["convert", "convert_human", "inspect_source"]
