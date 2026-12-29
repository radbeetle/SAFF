"""Plain HKX directory adapter for ESP-less, one-actor static NAF poses."""

from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath

from .clip_job import run_clip
from .emit_pose_naf import NafPose, emit_naf, validate_package
from .inspect_clip import CompatibilityStatus, inspect_clip
from .models import as_dict
from .pose_naming import is_reparse, name_collisions, plan_name, sanitize
from .pose_preparation import prepare_reviewed_source
from .profile import Reviewed97Profile, StaticTimingPolicy, default_profile, sha256_file
from .static_policy import assess_one_frame_timing
from .validate import finite_decode_checks

REVIEWED_PROFILE = "m2_reviewed_skyrim_pose97_static_v1"
NAMED_PROFILE = "m1_skyrim_human_to_fo4_human_v1"
# M7.3A candidate fingerprint artifact.  Historical M6.1 value:
# 621240bc0375ae1980c71461dd60e518d840e7670218872b0a28d75f727d2ec7.
# This pin tracks the shipped artifact; it is not a calibration promotion.
FINGERPRINT_SHA256 = "97102dfb596987b93c296a0c1ecde643457181124b0b23d9ca915d5e1426f04f"
STATIC_EPSILON = 1e-6
ACCEPTED = {"ACCEPTED", "ACCEPTED_WITH_STATIC_NORMALIZATION"}
RUNTIME_PENDING = "offline-qualified / runtime-pending"

# Map the prerequisite profile's ordered fixture names to the saved fingerprint
# keys. Admission follows the corresponding profile hash, even after renaming.
REVIEWED_KEYS = {
    "pose_hedy01": "hedy01", "pose_fuwa01": "fuwa01", "pose_knox06": "knox06",
    "pose_10gom10": "10GOM10", "pose_negative_alo01": "ALO01",
    "pose_negative_collya06": "COLLYA06",
}
ANIMATION_CLASSES = {
    "hkaSplineCompressedAnimation", "hkaAnimationBinding", "hkaAnimationContainer",
    "hkRootLevelContainer", "hkaDefaultAnimatedReferenceFrame",
}


@dataclass(frozen=True)
class PoseDirectoryConfig:
    source: Path
    output: Path
    prefix: str
    profile: str = REVIEWED_PROFILE
    recursive: bool = False
    tags: tuple[str, ...] = ()
    folder_tags: bool = False
    folder_qualified: bool = False
    aliases: tuple[tuple[str, str], ...] = ()
    normalize_one_frame: bool = False
    dry_run: bool = False
    work: Path | None = None


def _inside(path: Path, root: Path) -> bool:
    return path == root or root in path.parents


def _regular(path: Path, root: Path) -> bool:
    relative = path.relative_to(root)
    return (
        all(not is_reparse(root / part) for part in (relative, *relative.parents))
        and _inside(path.resolve(strict=True), root)
        and path.is_file()
    )


def discover(root: Path, recursive: bool) -> list[tuple[Path, str | None]]:
    """Discover .hkx paths. Report linked HKXs without inspecting their targets."""
    found = []
    pending = [root]
    while pending:
        directory = pending.pop()
        for path in directory.iterdir():
            linked = is_reparse(path)
            if linked:
                if path.suffix.lower() == ".hkx":
                    found.append((path, "Source link or reparse point is outside adapter scope"))
                continue
            if path.is_dir():
                if recursive:
                    pending.append(path)
                continue
            if path.suffix.lower() == ".hkx":
                reason = None if _regular(path, root) else "Source is not a contained regular file"
                found.append((path, reason))
    return sorted(found, key=lambda pair: (pair[0].as_posix().casefold(), pair[0].as_posix()))


def _signature(path: Path) -> dict:
    stat = path.stat()
    return {"sha256": sha256_file(path), "size": stat.st_size, "mtime_ns": stat.st_mtime_ns}


def _stable(path: Path, root: Path, signature: dict) -> bool:
    try:
        return _regular(path, root) and _signature(path) == signature
    except OSError:
        return False


def _param(obj: ET.Element, name: str) -> str | None:
    value = obj.find(f"hkparam[@name='{name}']")
    return None if value is None else (value.text or "").strip()


def _empty_array(obj: ET.Element, name: str) -> bool:
    value = obj.find(f"hkparam[@name='{name}']")
    return value is not None and value.get("numelements") == "0" and not (
        (value.text or "").strip() or len(value)
    )


def _structural_rejection(inspection) -> str | None:
    """M2 requires a single, body-only, ordinal-bound spline animation."""
    ev = inspection.evidence
    if ev.hkx_class != "hkaSplineCompressedAnimation":
        return "Not a standalone spline-compressed animation"
    if set(ev.classes) - ANIMATION_CLASSES:
        return "Contains unsupported skeleton, behavior, object or animation classes"
    root = ET.parse(ev.xml_path).getroot()
    objects = {name: root.findall(f".//hkobject[@class='{name}']") for name in ANIMATION_CLASSES}
    animations = objects["hkaSplineCompressedAnimation"]
    bindings = objects["hkaAnimationBinding"]
    containers = objects["hkaAnimationContainer"]
    roots = objects["hkRootLevelContainer"]
    if root.tag != "hkpackfile" or any(len(group) != 1 for group in (
        animations, bindings, containers, roots,
    )):
        return "Expected exactly one packfile root container, spline, binding and animation container"
    animation, binding, container = animations[0], bindings[0], containers[0]
    variant = roots[0].find("hkparam[@name='namedVariants']")
    if (
        roots[0].get("name") != root.get("toplevelobject")
        or variant is None
        or variant.get("numelements") != "1"
        or len(variant) != 1
        or _param(variant[0], "variant") != container.get("name")
        or _param(binding, "animation") != animation.get("name")
        or _param(container, "animations") != animation.get("name")
        or _param(container, "bindings") != binding.get("name")
        or not all(_empty_array(container, name) for name in ("skeletons", "attachments", "skins"))
        or _param(binding, "originalSkeletonName") != "NPC Root [Root]"
        or _param(binding, "blendHint") != "NORMAL"
        or not all(_empty_array(binding, name) for name in (
            "transformTrackToBoneIndices", "floatTrackToFloatSlotIndices",
        ))
    ):
        return "Missing, non-ordinal, non-human or non-normal animation binding"
    if ev.float_tracks != 0:
        return "Zero float tracks were not verified"
    extracted = _param(animation, "extractedMotion")
    if extracted != "null":
        motion = ev.extracted_motion
        if (
            motion.get("resolved_class") != "hkaDefaultAnimatedReferenceFrame"
            or not motion.get("sample_count")
            or motion.get("max_abs_component") != 0
            or any("motion" in warning.lower() for warning in inspection.warnings)
        ):
            return "Extracted motion is present or could not be verified as zero"
        frames = objects["hkaDefaultAnimatedReferenceFrame"]
        if len(frames) != 1 or frames[0].get("name") != extracted:
            return "Ambiguous extracted-motion reference"
        samples = _param(frames[0], "referenceFrameSamples") or ""
        values = samples.replace("(", " ").replace(")", " ").split()
        if len(values) != 4 * motion["sample_count"] or any(float(value) != 0 for value in values):
            return "Extracted-motion samples are malformed or nonzero"
    if ev.annotation_count:
        return "Source carries animation events outside the standalone pose policy"
    return None


def _full_decode(xml: Path, profile) -> float:
    info = profile.converter.parse_fo4_packfile_animation(str(xml))
    checks, tracks = finite_decode_checks(profile.converter, info, "static")
    if not tracks or not all(check.passed for check in checks):
        raise ValueError("Full finite frame counts could not be verified")
    return max(
        (abs(component - first) for track in tracks
         for samples in (track.translations, track.rotations, track.scales)
         for frame in samples[1:] for component, first in zip(frame, samples[0])),
        default=0.0,
    )


def _timing(ev) -> dict:
    return {
        "frames": ev.num_frames, "duration": ev.duration, "frame_interval": ev.frame_interval,
        "block_duration": ev.block_duration, "tracks": ev.num_tracks, "havok_version": ev.havok_version,
    }


def _set_disposition(row: dict, status: str, reason: str) -> None:
    row.update(disposition=status, reason=reason)


def _classify(row, inspection, config, base, reviewed, reviewed_by_hash, policy):
    ev = inspection.evidence
    row["inspection"] = as_dict(inspection)
    row["source_timing"] = _timing(ev)
    row["warnings"].extend(inspection.warnings)
    if ev.all_finite is True and ev.max_transform_delta is not None:
        row["classification"] = "STATIC" if ev.static_evidence else "MOVING"
    profile_result = row["profile"]
    fixture = reviewed_by_hash.get(row["source"]["sha256"])
    if fixture == "knox06":
        _set_disposition(row, "EXCLUDED_UNSUPPORTED",
                         "Reviewed Knox fixture depends on animated object sigp226 and has invalid timing")
        return None

    rejection = _structural_rejection(inspection)
    if rejection:
        _set_disposition(row, "EXCLUDED_UNSUPPORTED", rejection)
        return None
    if (
        ev.havok_version != base.expected_source_havok_version
        or ev.all_finite is not True or ev.num_frames is None or ev.num_frames < 1
    ):
        _set_disposition(row, "EXCLUDED_UNSUPPORTED", "Source version or finite spline evidence is invalid")
        return None
    if config.profile == REVIEWED_PROFILE:
        if ev.num_tracks != 97 or ev.codec_mask_quant != 388:
            _set_disposition(row, "EXCLUDED_UNSUPPORTED", "Reviewed layout requires 97 tracks and codec mask 388")
            return None
        if not fixture:
            _set_disposition(row, "REQUIRES_REVIEW", "Source hash has no reviewed 97-track fingerprint")
            return None
        passed, reason = reviewed.admits_source(ev.source_fingerprint_sha256, fixture)
        profile_result.update(accepted=passed, reason=reason, fingerprint_record=fixture)
        if not passed:
            _set_disposition(row, "REQUIRES_REVIEW", reason)
            return None
    else:
        names = [name.strip().casefold() for name in ev.track_names]
        reference = [name.strip().casefold() for name in base.source_skeleton_bones]
        if (
            ev.num_tracks != base.track_name_prefix_match_length
            or ev.codec_mask_quant not in base.accepted_codec_mask_sizes
            or len(names) != ev.num_tracks
            or names != reference[:ev.num_tracks]
        ):
            _set_disposition(row, "REQUIRES_REVIEW", "Named tracks do not prove exact ordinal profile order")
            return None
        profile_result.update(accepted=True, reason="Named tracks match the pinned ordinal skeleton order")

    # M1 records some malformed binding/decoder conditions as warnings.
    # The adapter checks the binding structurally and checks all decoded frame
    # counts again for anything it would publish.
    if not ev.static_evidence:
        _set_disposition(row, "EXCLUDED_MOVING", "Decoded transform samples vary")
        return None
    if _full_decode(Path(ev.xml_path), base) > STATIC_EPSILON:
        _set_disposition(row, "EXCLUDED_MOVING", "Full decode confirms varying transform samples")
        return None
    if ev.num_frames == 1:
        plan = assess_one_frame_timing(inspection, policy, row["source"]["sha256"])
        if (
            config.profile != REVIEWED_PROFILE or not plan.applicable
            or ev.frame_interval != math.inf
        ):
            _set_disposition(row, "REQUIRES_REVIEW", "One-frame timing is outside the reviewed policy: " + plan.reason)
            return None
        row["runtime_acceptance"] = RUNTIME_PENDING
        if not config.normalize_one_frame:
            _set_disposition(row, "REQUIRES_REVIEW", "Explicit --normalize-one-frame opt-in is required")
            return None
        row["warnings"].append("Experimental static hold. Fallout 4 runtime acceptance is pending.")
        _set_disposition(row, "ACCEPTED_WITH_STATIC_NORMALIZATION", plan.reason)
        return plan

    if (
        not all(value is not None and math.isfinite(value) and value > 0 for value in (
            ev.duration, ev.frame_interval, ev.block_duration,
        ))
        or not (base.min_reasonable_frame_interval <= ev.frame_interval <= base.max_reasonable_frame_interval)
        or not math.isclose(ev.duration, ev.frame_interval * (ev.num_frames - 1), abs_tol=2e-6, rel_tol=5e-4)
        or any("frameDuration missing" in warning for warning in inspection.warnings)
        or any(reason.startswith("INVALID_TIMING:") for reason in inspection.reasons)
    ):
        _set_disposition(row, "REQUIRES_REVIEW", "Authored finite duration, frame interval and block timing do not agree")
        return None
    if config.profile == NAMED_PROFILE and inspection.status != CompatibilityStatus.COMPATIBLE:
        _set_disposition(row, "REQUIRES_REVIEW", "Ordinary M1 preflight did not approve the named clip")
        return None
    row["runtime_acceptance"] = "finite static / runtime test ready"
    _set_disposition(row, "ACCEPTED", "Profile binding and finite constant body samples verified")
    return None


def _tags(config, relative, experimental) -> tuple[str, ...]:
    parts = ["Pose", *(tag.strip() for tag in config.tags)]
    if config.folder_tags:
        for component in PurePosixPath(relative).parts[:-1]:
            if any(c.isascii() and c.isalnum() for c in component):
                parts.append(sanitize(component))
    if experimental:
        parts.extend(("Experimental", "RuntimePending"))
    unique = {}
    for tag in parts:
        unique.setdefault(tag.casefold(), tag)
    return tuple(unique.values())


def _new_report(config, source, output, work) -> dict:
    return {
        "schema": "m2.static_pose_directory.v1", "status": "planning",
        "source_root": str(source), "output_root": str(output), "prefix": sanitize(config.prefix),
        "profile": config.profile, "dry_run": config.dry_run, "recursive": config.recursive,
        "normalize_one_frame": config.normalize_one_frame, "common_tags": config.tags,
        "folder_tags": config.folder_tags, "folder_qualified": config.folder_qualified,
        "aliases": dict(config.aliases), "mo2_mod_root": "Data",
        "work_directory": str(work), "work_retained": config.work is not None,
        "checks": [], "errors": [], "candidates": [],
    }


def _json_safe(value):
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    if isinstance(value, dict):
        return {key: _json_safe(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_json_safe(item) for item in value]
    return value


def report_json(report: dict) -> str:
    return json.dumps(_json_safe(report), ensure_ascii=True, allow_nan=False, indent=2) + "\n"


def _workspace_paths(config):
    source = config.source.expanduser().resolve(strict=True)
    if not source.is_dir():
        raise ValueError("Source root must be a directory")
    output = config.output.expanduser().absolute()
    if os.path.lexists(output):
        raise FileExistsError(f"Refusing to overwrite existing output: {output}")
    output = output.resolve()
    work = config.work.expanduser().absolute() if config.work else None
    if work is not None:
        if os.path.lexists(work):
            raise FileExistsError(f"Refusing to overwrite existing work directory: {work}")
        work = work.resolve()
    if _inside(output, source) or _inside(source, output):
        raise ValueError("Source and output directories must be disjoint")
    if work is not None and any(
        _inside(work, path) or _inside(path, work) for path in (source, output)
    ):
        raise ValueError("Work directory must be disjoint from source and output")
    return source, output, work


def _publish(staging: Path, output: Path) -> None:
    if os.name == "nt":
        # Same-volume Windows rename is atomic and fails if the destination exists.
        staging.rename(output)
    else:
        # Reserve the destination exclusively. Make the completed payload visible last.
        output.mkdir()
        (staging / "Documentation").rename(output / "Documentation")
        (staging / "Data").rename(output / "Data")


def _run(config, source, output, work):
    report = _new_report(config, source, output, work)
    pack = report["prefix"]
    base = default_profile()
    # Pin the exact inspection binaries as well as the converter worker tools.
    verified_before = base.verify()
    report["tools"] = verified_before
    reviewed = Reviewed97Profile(base)
    policy = StaticTimingPolicy()
    fingerprint = None
    reviewed_by_hash = {
        digest: REVIEWED_KEYS[name] for name, digest in
        zip(reviewed.evidence_fixture_names, reviewed.allowed_source_sha256, strict=True)
    }
    if config.profile == REVIEWED_PROFILE:
        fingerprint_hash = sha256_file(reviewed.evidence_artifact)
        if fingerprint_hash != FINGERPRINT_SHA256:
            raise ValueError("Reviewed 97-track fingerprint artifact hash mismatch")
        fingerprint = reviewed.fingerprint_report()
        report["fingerprint"] = {"path": str(reviewed.evidence_artifact), "sha256": fingerprint_hash}
        reference_names = fingerprint["reference"]["track_names_first97"]
        if [name.casefold() for name in reference_names] != [
            name.casefold() for name in base.source_skeleton_bones[:97]
        ]:
            raise ValueError("Fingerprint track order does not match the pinned skeleton")
        job_profile = replace(base, accepted_source_track_counts=(97,), accepted_codec_mask_sizes=(388,))
    else:
        job_profile = base

    names, contexts, signatures = {}, {}, {}
    aliases = report["aliases"]
    for index, (path, exclusion) in enumerate(discover(source, config.recursive)):
        relative = path.relative_to(source).as_posix()
        row = {
            "source_relative_path": relative, "original_filename": path.name, "source": None,
            "source_timing": None, "classification": "UNDETERMINED",
            "profile": {"id": config.profile, "accepted": False}, "inspection": None,
            "normalization": {"applied": False}, "output_hkx": None, "output_sha256": None,
            "output_timing": None, "animation_id": None, "position_id": None, "tags": [],
            "warnings": [], "reason": None, "runtime_acceptance": None, "published": False,
        }
        report["candidates"].append(row)
        if exclusion:
            _set_disposition(row, "EXCLUDED_UNSUPPORTED", exclusion)
            continue
        try:
            if not _regular(path, source):
                raise ValueError("Source path changed before inspection")
            row["source"] = signatures[path] = _signature(path)
            candidate = work / f"candidate-{index:05d}"
            input_dir = candidate / "input"
            input_dir.mkdir(parents=True)
            snapshot = input_dir / "source.hkx"
            shutil.copy2(path, snapshot)
            if sha256_file(snapshot) != signatures[path]["sha256"]:
                raise ValueError("Source changed while making the private input copy")
            inspection = inspect_clip(snapshot, candidate / "inspection", base)
            if inspection.evidence.source_fingerprint_sha256 != signatures[path]["sha256"]:
                raise ValueError("M1 inspected a different input hash")
            plan = _classify(row, inspection, config, base, reviewed, reviewed_by_hash, policy)
            if row["disposition"] in ACCEPTED:
                try:
                    name = plan_name(pack, relative, alias=aliases.get(relative),
                                     folder_qualified=config.folder_qualified)
                except ValueError as exc:
                    _set_disposition(row, "ERROR", str(exc))
                    report["errors"].append(f"{relative}: {exc}")
                    continue
                names[relative] = name
                contexts[relative] = (candidate, snapshot, inspection, plan)
                row.update(
                    animation_id=name.animation_id, position_id=name.position_id,
                    planned_output_hkx=f"Meshes/Actors/Character/Animations/{pack}/{name.mesh_file}",
                    tags=_tags(config, relative, plan is not None),
                )
        except (ValueError, RuntimeError, OSError, ET.ParseError) as exc:
            _set_disposition(row, "ERROR", str(exc))

    collisions = name_collisions(names)
    for row in report["candidates"]:
        relative = row["source_relative_path"]
        if relative in collisions:
            _set_disposition(row, "COLLISION", " | ".join(collisions[relative]))
    unknown_aliases = sorted(set(aliases) - {row["source_relative_path"] for row in report["candidates"]})
    if unknown_aliases:
        report["errors"].append("Aliases refer to undiscovered paths: " + ", ".join(unknown_aliases))
    if collisions:
        report["errors"].append("Planned namespace has collisions. Use explicit aliases or --folder-qualified.")
    if any(not _stable(path, source, sig) for path, sig in signatures.items()):
        report["errors"].append("Discovered source changed during inspection")
    if report["errors"] or not names or config.dry_run:
        report["status"] = "blocked" if report["errors"] else "planned" if config.dry_run else "no_eligible_poses"
        return _json_safe(report)

    # Keep the fully validated package on the destination volume. Work and
    # intermediate files are outside this staging directory.
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".m2-stage-", dir=output.parent) as stage_dir:
        staging = Path(stage_dir)
        data = staging / "Data"
        poses = []
        for row in report["candidates"]:
            relative = row["source_relative_path"]
            if relative not in contexts:
                continue
            path = source / PurePosixPath(relative)
            try:
                if not _stable(path, source, signatures[path]):
                    raise ValueError("Source changed after inspection")
                candidate, snapshot, inspection, plan = contexts[relative]
                expected_input_hash = row["source"]["sha256"]
                if fingerprint:
                    snapshot, preparation = prepare_reviewed_source(
                        inspection, reference_names, candidate / "preparation", base, plan,
                    )
                    row["source_preparation"] = preparation
                    expected_input_hash = preparation["prepared_source"]["sha256"]
                if sha256_file(snapshot) != expected_input_hash:
                    raise ValueError("Admitted job input changed before M1 conversion")
                job_output = candidate / "converted"
                job_output.mkdir()
                clip = run_clip(snapshot, job_output, job_profile, work_root=candidate / "jobs")
                row["converted_clip"] = as_dict(clip)
                if not clip.success or not clip.output_sha256 or not clip.output_path:
                    raise ValueError("M1 conversion rejected: " + "; ".join(clip.errors))
                if clip.source.sha256 != expected_input_hash:
                    raise ValueError("M1 source hash did not match the admitted job input")
                if clip.tool_identities != {k: v["sha256"] for k, v in verified_before.items() if "sha256" in v}:
                    raise ValueError("M1 conversion tool identities do not match the verified profile")
                output_xml = Path(clip.work_paths["validation_dir"]) / (clip.source.identity + ".xml")
                output_delta = _full_decode(output_xml, base)
                if output_delta > STATIC_EPSILON:
                    raise ValueError(f"Converted pose is not static (max component delta {output_delta})")
                relative_mesh = row["planned_output_hkx"]
                mesh = data / PurePosixPath(relative_mesh)
                mesh.parent.mkdir(parents=True, exist_ok=True)
                with Path(clip.output_path).open("rb") as src, mesh.open("xb") as dst:
                    shutil.copyfileobj(src, dst)
                if sha256_file(mesh) != clip.output_sha256:
                    raise ValueError("Package mesh hash differs from the M1 result")
                row.update(output_hkx=relative_mesh, output_sha256=clip.output_sha256,
                           output_timing=clip.output_timing, output_max_transform_delta=output_delta)
                if plan is not None:
                    row["normalization"] = {
                        "applied": True, "policy": policy.identity, "hold_basis": policy.hold_basis,
                        "original_sha256": row["source"]["sha256"],
                        "source_interval_text": plan.source_interval_text,
                        "normalized_timing": clip.source_timing, "runtime_acceptance": RUNTIME_PENDING,
                    }
                    row["converted_clip"]["normalization_policy"] = policy.identity
                    row["converted_clip"]["provenance"]["pose_directory_normalization"] = row["normalization"]
                poses.append(NafPose(names[relative].animation_id, names[relative].position_id,
                                     mesh.name, clip.output_sha256, row["tags"]))
            except (ValueError, RuntimeError, OSError, ET.ParseError, subprocess.TimeoutExpired) as exc:
                _set_disposition(row, "ERROR", str(exc))
                report["errors"].append(f"{relative}: {exc}")

        if any(not _stable(path, source, sig) for path, sig in signatures.items()):
            report["errors"].append("Discovered source changed during conversion")
        else:
            report["checks"].append("All readable sources retain original SHA-256, size and modification time")
        try:
            tools_preserved = base.verify() == verified_before and (
                not fingerprint or sha256_file(reviewed.evidence_artifact) == fingerprint_hash
            )
        except (OSError, RuntimeError):
            tools_preserved = False
        if not tools_preserved:
            report["errors"].append("Pinned tools, effective settings or profile evidence changed")
        else:
            report["checks"].append("Pinned tools, effective settings and profile evidence are unchanged")
        if report["errors"]:
            report["status"] = "blocked"
            return _json_safe(report)

        try:
            emit_naf(data, pack, poses)
            report["checks"].extend(validate_package(data, pack, poses))
            documentation = staging / "Documentation"
            documentation.mkdir()
            report["status"] = "published"
            for row in report["candidates"]:
                row["published"] = row["disposition"] in ACCEPTED
            (documentation / "manifest.json").write_text(report_json(report), encoding="utf-8")
            (documentation / "README.txt").write_text(
                "Use the Data directory in this package as the MO2 mod root. Its top-level directories are "
                "Meshes and NAF. See manifest.json for source verdicts and conversion evidence.\n"
                "Experimental / RuntimePending positions use a one-frame normalization that still "
                "requires Fallout 4 testing.\n", encoding="utf-8",
            )
            _publish(staging, output)
        except (ValueError, RuntimeError, OSError, ET.ParseError) as exc:
            report["status"] = "blocked"
            report["errors"].append(f"Package validation or publication failed: {exc}")
            for row in report["candidates"]:
                row["published"] = False
    return _json_safe(report)


def convert_pose_directory(config: PoseDirectoryConfig) -> dict:
    """Plan a directory and publish an isolated validated pack on a successful run."""
    if config.profile not in (REVIEWED_PROFILE, NAMED_PROFILE):
        raise ValueError(f"Unrecognized pose profile: {config.profile}")
    if config.normalize_one_frame and config.profile != REVIEWED_PROFILE:
        raise ValueError("One-frame normalization requires the reviewed pose97 profile")
    if len(sanitize(config.prefix) + "_animationData.xml") > 255:
        raise ValueError("Prefix is too long for the generated NAF XML filenames")
    if len(dict(config.aliases)) != len(config.aliases):
        raise ValueError("Each source-relative path may have only one alias")
    for tag in config.tags:
        if not tag.strip() or "," in tag or any(not char.isprintable() for char in tag):
            raise ValueError(f"Tags must be nonempty printable strings without commas: {tag!r}")
    source, output, work = _workspace_paths(config)
    if work:
        work.mkdir(parents=True)
        return _run(config, source, output, work)
    temp_root = Path(tempfile.gettempdir()).resolve()
    if _inside(temp_root, source):
        temp_root = next(parent for parent in output.parents if parent.is_dir())
    with tempfile.TemporaryDirectory(prefix="m2-pose-", dir=temp_root) as temp:
        return _run(config, source, output, Path(temp))
