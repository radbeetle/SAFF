"""Isolated single-clip conversion runner for M1."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import uuid
import xml.etree.ElementTree as ET
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

from . import inspect_clip as clip_inspection
from .models import ClipJob, ConvertedClip, SourceAsset, as_dict, check
from .profile import ConversionProfile, default_profile, sha256_file
from .validate import finite_decode_checks, output_file_checks, preservation_checks, unpacked_file_checks
from .subprocess_helpers import hidden_console_kwargs

NL = chr(10)

# Reporting-only tolerance for omitted source translation variation.  Skyrim
# spline quantization and float round-off produce constant/rest-offset noise
# far below any visible motion.  This matches the existing reviewed
# serialization/rest tolerances (StaticTimingPolicy.max_static_component_delta
# and body97_reference_frame0 tolerance = 5e-4) and sits well below meaningful
# omitted translation observed in genuine LE/SE fixtures (0.108+ units).
# This value affects warning classification only, never conversion data.
OMITTED_TRANSLATION_REPORTING_TOLERANCE = 5e-4

OMITTED_FEATURES = [
    "float_tracks_not_converted",
    "extracted_motion_not_converted",
    "unmapped_channels_listed_in_manifest",
    "facial_morph_equipment_physics_and_runtime_state_not_converted",
]


def _source_asset(source_path: Path) -> SourceAsset:
    resolved = source_path.resolve()
    return SourceAsset(
        path=str(resolved),
        sha256=sha256_file(resolved),
        size=resolved.stat().st_size,
        mtime_ns=resolved.stat().st_mtime_ns,
        original_filename=resolved.name,
        identity=resolved.stem,
    )


def _hash_tree(root: Path) -> Dict[str, str]:
    if not root.exists():
        return {}
    return {
        str(p.relative_to(root)).replace(chr(92), "/"): sha256_file(p)
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


def _append_log(log_path: Path, text: str) -> None:
    with log_path.open("a", encoding="utf-8") as handle:
        handle.write(text)


def _run_tool(args, log_path: Path, env: Dict[str, str]) -> None:
    completed = subprocess.run(
        [str(a) for a in args],
        capture_output=True,
        text=True,
        env=env,
        check=False,
        **hidden_console_kwargs(),
    )
    command = "COMMAND " + subprocess.list2cmdline([str(a) for a in args]) + NL
    _append_log(log_path, NL + command)
    _append_log(log_path, (completed.stdout or "") + NL)
    _append_log(log_path, (completed.stderr or "") + NL)
    if completed.returncode != 0:
        raise RuntimeError(f"Tool failed with exit {completed.returncode}: {args[0]}; see {log_path}")


def _run_child_worker(
    worker_script: Path, job_file: Path, log_path: Path, env: Dict[str, str]
) -> Dict[str, Any]:
    if getattr(sys, "frozen", False):
        command = [sys.executable, "--conversion-worker", str(job_file)]
    else:
        command = [sys.executable, "-B", str(worker_script), str(job_file)]
    completed = subprocess.run(
        command,
        capture_output=True,
        text=True,
        env=env,
        check=False,
        **hidden_console_kwargs(),
    )
    _append_log(log_path, (completed.stdout or "") + NL)
    _append_log(log_path, (completed.stderr or "") + NL)
    if completed.returncode != 0:
        raise RuntimeError(f"Converter child process failed; see {log_path}")
    result_path = job_file.parent / "converter_result.json"
    if not result_path.is_file():
        raise RuntimeError(f"Converter child produced no result record: {result_path}")
    return json.loads(result_path.read_text(encoding="utf-8"))


def _build_job(source: SourceAsset, profile: ConversionProfile, destination: Path, work_root: Optional[Path], output_filename: Optional[str] = None) -> ClipJob:
    destination = destination.resolve()
    if output_filename is None:
        output_filename = source.identity + ".hkx"
    output_name = str(output_filename)
    if Path(output_name).name != output_name or output_name in (".", ".."):
        raise ValueError("output_filename must be a plain filename")
    if not output_name.lower().endswith(".hkx"):
        raise ValueError("output_filename must end with .hkx")
    if work_root is None:
        work_root = destination / "work"
    job_id = (source.identity + "_" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
              + "_" + uuid.uuid4().hex[:8])
    work_dir = work_root.resolve() / job_id
    return ClipJob(
        source=source,
        profile_identity=profile.identity,
        work_dir=str(work_dir),
        inspection_dir=str(work_dir / "inspection"),
        inputs_dir=str(work_dir / "inputs"),
        intermediate_dir=str(work_dir / "intermediate"),
        validation_dir=str(work_dir / "validation"),
        temp_dir=str(work_dir / "private_temp"),
        output_path=str(destination / output_name),
        staged_source_path=str(work_dir / "inputs" / (source.identity + ".hkx")),
        annotation_policy=profile.annotation_policy,
        timing_policy=profile.timing_policy,
    )


def _clean_new_dirs(job: ClipJob) -> None:
    work_dir = Path(job.work_dir)
    for name in ("inspection", "inputs", "intermediate", "validation", "private_temp", "logs"):
        path = work_dir / name
        if path.exists():
            raise FileExistsError(f"Refusing to overwrite existing job directory: {path}")
    for name in ("inspection", "inputs", "intermediate", "validation", "private_temp", "logs"):
        (work_dir / name).mkdir(parents=True)


def run_clip(source_path, destination, profile: Optional[ConversionProfile] = None, *, work_root=None, allow_unapproved: bool = False, output_filename=None, allow_body97_admission: bool = False, annotation_edit=None) -> ConvertedClip:
    """Inspect, convert, pack, unpack, validate and record one source HKX."""
    profile = profile or default_profile()
    source_path = Path(source_path).resolve()
    destination = Path(destination).resolve()
    result = ConvertedClip(success=False, status="running")

    tool_report = profile.verify()
    result.tool_identities = {name: item["sha256"] for name, item in tool_report.items() if "sha256" in item}
    result.effective_settings = dict(profile.expected_settings)
    result.profile_identity = profile.identity
    result.provenance["runtime"] = {
        "python_version": sys.version,
        "python_executable": sys.executable,
        "java_path": str(profile.java),
        "java_sha256": tool_report.get("java", {}).get("sha256"),
    }

    source_before = _source_asset(source_path)
    result.source = source_before
    job = _build_job(source_before, profile, destination, work_root, output_filename=output_filename)
    result.work_paths = {
        "work_dir": job.work_dir,
        "inspection_dir": job.inspection_dir,
        "inputs_dir": job.inputs_dir,
        "intermediate_dir": job.intermediate_dir,
        "validation_dir": job.validation_dir,
        "private_temp": job.temp_dir,
        "output_path": job.output_path,
        "staged_source_path": job.staged_source_path,
    }
    result.output_path = job.output_path
    _clean_new_dirs(job)

    inspector = clip_inspection.inspect_clip(source_path, job.inspection_dir, profile)
    admitted_body97 = None
    if (
        inspector.status.value != "COMPATIBLE"
        and allow_body97_admission
        and getattr(profile, "source_kind", "human") == "human"
        and getattr(inspector.evidence, "num_tracks", None) == 97
    ):
        from .body97 import admit_body97, admit_inspection, annotate_specialized_rejection
        candidate = admit_inspection(inspector, source_path, profile)
        if candidate is not inspector:
            result.provenance["preflight_raw"] = as_dict(inspector)
            admitted_body97 = candidate
            inspector = candidate
        else:
            _, rejection_reason, rejection_info = admit_body97(
                inspector, source_path, profile
            )
            inspector = annotate_specialized_rejection(
                inspector, rejection_reason, rejection_info
            )
    result.source_timing = {
        "frames": inspector.evidence.num_frames,
        "duration": inspector.evidence.duration,
        "frame_interval": inspector.evidence.frame_interval,
        "tracks": inspector.evidence.num_tracks,
        "havok_version": inspector.evidence.havok_version,
        "static_evidence": inspector.evidence.static_evidence,
        "max_transform_delta": inspector.evidence.max_transform_delta,
        "source_format": inspector.evidence.source_format,
        "source_format_label": inspector.evidence.source_format_label,
        "source_pointer_size": inspector.evidence.source_pointer_size,
        "source_endianness": inspector.evidence.source_endianness,
    }
    result.provenance["source_format"] = {
        "format": inspector.evidence.source_format,
        "label": inspector.evidence.source_format_label,
        "pointer_size": inspector.evidence.source_pointer_size,
        "endianness": inspector.evidence.source_endianness,
        "file_version": inspector.evidence.source_file_version,
        "contents_version": inspector.evidence.source_contents_version,
        "layout_rules": list(inspector.evidence.source_layout_rules),
        "magic": inspector.evidence.source_magic,
        "magic_valid": inspector.evidence.source_magic_valid,
    }
    result.provenance["preflight"] = as_dict(inspector)
    result.validation.append(
        check("preflight.status",
              inspector.status.value == "COMPATIBLE" or allow_unapproved,
              inspector.status.value + ": " + "; ".join(inspector.reasons[:4]))
    )
    if inspector.status.value != "COMPATIBLE" and not allow_unapproved:
        result.errors.append("Preflight did not approve clip")
        result.warnings.extend(inspector.warnings)
        result.status = "rejected_preflight"
        if inspector.evidence.extended_anatomy:
            result.extended_tracks = {
                "status": "inspection_only_not_converted",
                "detected_source_tracks": list(inspector.evidence.extended_anatomy),
                "source_track_diagnostics": inspector.evidence.extended_anatomy,
                "mapped_extended_tracks": [],
            }
        return result
    if inspector.status.value != "COMPATIBLE":
        result.warnings.append("Preflight override used for status " + inspector.status.value)

    prepared_hkx = None
    body97_provenance = None
    if admitted_body97 is not None:
        from .body97 import prepare_body97_source
        try:
            prepared_hkx, body97_provenance = prepare_body97_source(
                admitted_body97,
                source_path,
                Path(job.work_dir) / "body97",
                profile,
            )
        except Exception as exc:
            result.errors.append(f"Body-only 97-track source preparation failed: {type(exc).__name__}: {exc}")
            result.status = "failed_conversion"
            return result
        result.provenance["body97"] = body97_provenance
        result.normalization_policy = body97_provenance.get("policy")
        prepared_profile = replace(
            profile,
            accepted_source_track_counts=(*profile.accepted_source_track_counts, 97),
        )
        staged_inspector = clip_inspection.inspect_clip(
            prepared_hkx,
            Path(job.work_dir) / "inspection_prepared",
            prepared_profile,
        )
        if staged_inspector.status.value != "COMPATIBLE":
            result.errors.append(
                "Prepared body-only 97-track source did not pass preflight: "
                + "; ".join(staged_inspector.reasons[:4])
            )
            result.status = "rejected_preflight"
            return result
        result.provenance["prepared_preflight"] = as_dict(staged_inspector)
        result.validation.append(
            check("body97.admission", True, getattr(admitted_body97.evidence, "layout_reason", ""))
        )
        for name, passed in (body97_provenance.get("checks") or {}).items():
            result.validation.append(check("body97." + str(name), bool(passed), str(passed)))
        result.validation.append(
            check(
                "body97.prepared_source_sha256",
                sha256_file(prepared_hkx) == body97_provenance.get("prepared_sha256"),
                str(body97_provenance.get("prepared_sha256", "")),
            )
        )
        result.validation.append(
            check(
                "body97.original_source_sha256",
                sha256_file(source_path) == body97_provenance.get("source_sha256"),
                str(body97_provenance.get("source_sha256", "")),
            )
        )
        original_format = {
            "source_format": result.source_timing.get("source_format"),
            "source_format_label": result.source_timing.get("source_format_label"),
            "source_pointer_size": result.source_timing.get("source_pointer_size"),
            "source_endianness": result.source_timing.get("source_endianness"),
        }
        inspector = staged_inspector
        result.source_timing = {
            "frames": inspector.evidence.num_frames,
            "duration": inspector.evidence.duration,
            "frame_interval": inspector.evidence.frame_interval,
            "tracks": inspector.evidence.num_tracks,
            "havok_version": inspector.evidence.havok_version,
            "static_evidence": inspector.evidence.static_evidence,
            "max_transform_delta": inspector.evidence.max_transform_delta,
            **original_format,
            "prepared_source_format": inspector.evidence.source_format,
        }

    staged = Path(job.staged_source_path)
    shutil.copy2(source_path, staged)
    staged_hash = sha256_file(staged)
    result.validation.append(
        check("source.copy_verified", staged_hash == source_before.sha256,
              "source " + source_before.sha256 + ", staged " + staged_hash)
    )

    log_path = Path(job.work_dir) / "logs" / "clip_job.log"
    env = os.environ.copy()
    env["TEMP"] = job.temp_dir
    env["TMP"] = job.temp_dir
    env["JAVA_TOOL_OPTIONS"] = profile.java_tool_options
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PATH"] = str(profile.java.parent) + os.pathsep + env.get("PATH", "")
    sys.dont_write_bytecode = True

    worker_script = Path(__file__).with_name("_converter_worker.py")
    job_file = Path(job.work_dir) / "logs" / "converter_job.json"
    config = dict(profile.expected_settings)
    converter_input = prepared_hkx if prepared_hkx is not None else staged
    converter_input_hash = sha256_file(converter_input)
    job_file.write_text(
        json.dumps(
            {
                "tool_dir": str(profile.tool_dir),
                "temp_dir": job.temp_dir,
                "source_hash": converter_input_hash,
                "input": str(converter_input),
                "output": str(Path(job.intermediate_dir) / (source_before.identity + ".xml")),
                "config": config,
                "annotation_edit": dict(annotation_edit or {}),
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    tools_before = _hash_tree(profile.tool_dir)
    try:
        conversion = _run_child_worker(worker_script, job_file, log_path, env)
    except Exception as exc:
        result.errors.append(f"Conversion failed: {exc}")
        result.provenance["conversion_log"] = str(log_path)
        result.status = "failed_conversion"
        return result

    result.validation.append(check("converter.success", bool(conversion.get("success")), str(conversion.get("error", ""))))
    if not conversion.get("success"):
        result.errors.append("M3 reported failure: " + conversion.get("error", "unknown"))
        result.provenance["conversion_log"] = str(log_path)
        result.status = "failed_conversion"
        return result

    manifest = conversion["manifest"]
    result.provenance["retarget"] = manifest
    result.extended_tracks = manifest.get("extended_report", {})
    spec = json.loads((profile.tool_dir/config["mapping"]).read_text())
    if getattr(profile, "vanilla95_only", False):
        from .profile import VANILLA95_SKELETON
        target_skeleton = VANILLA95_SKELETON
    else:
        target_skeleton = profile.tool_dir / spec["target"]
    if spec.get("calibration", "vanilla_rest") == "vanilla_rest":
        expected_calibrated = 0
    else:
        expected_calibrated = len(profile.converter.parse_packfile_skeleton(
            target_skeleton).bones) - len(spec["retain_reference"])
    result.validation.append(check("calibration_loaded", manifest["calibrated_bones"] == expected_calibrated,
                                   str(manifest["calibrated_bones"])))
    result.warnings.extend(manifest["warnings"])
    report_channel_policy(manifest, inspector.evidence.channel_activity, spec, result.warnings)

    converted_frames = conversion.get("num_frames")
    converted_duration = conversion.get("duration")
    converted_interval = conversion.get("frame_duration")
    expected_frames = inspector.evidence.num_frames
    expected_duration = inspector.evidence.duration
    expected_interval = inspector.evidence.frame_interval
    if not (isinstance(expected_interval, (int, float)) and 0 < expected_interval < float("inf")):
        result.errors.append("Preflight approved clip without finite interval; cannot validate timing")
        result.status = "failed_validation"
        return result
    result.validation.extend([
        check("converter.frames_preserved", converted_frames == expected_frames,
              f"source {expected_frames}, converter {converted_frames}"),
        check("converter.duration_preserved",
              abs(float(converted_duration) - float(expected_duration)) <= 1e-6,
              f"source {expected_duration}, converter {converted_duration}"),
        check("converter.interval_preserved",
              abs(float(converted_interval) - float(expected_interval)) <= 1e-6,
              f"source {expected_interval}, converter {converted_interval}"),
    ])

    intermediate_xml = Path(job.intermediate_dir) / (source_before.identity + ".xml")
    try:
        intermediate_info = profile.converter.parse_fo4_packfile_animation(str(intermediate_xml))
        expected_spline = bytes(intermediate_info["data"])
    except Exception as exc:
        result.errors.append(f"Cannot parse intermediate conversion XML: {exc}")
        result.status = "failed_conversion"
        return result
    result.validation.extend(finite_decode_checks(profile.converter, intermediate_info, "intermediate")[0])

    hkxpack = profile.tool_dir / "hkxpack-cli.jar"
    try:
        _run_tool([profile.java, "-jar", hkxpack, "pack", intermediate_xml], log_path, env)
    except Exception as exc:
        result.errors.append(f"hkxpack pack failed: {exc}")
        result.status = "failed_pack"
        return result

    packed_hkx = intermediate_xml.with_suffix(".hkx")
    unpacked_xml = Path(job.validation_dir) / (source_before.identity + ".xml")
    try:
        _run_tool([profile.java, "-jar", hkxpack, "unpack", packed_hkx, "-o", unpacked_xml], log_path, env)
    except Exception as exc:
        result.errors.append(f"hkxpack unpack failed: {exc}")
        result.status = "failed_pack"
        return result

    output_checks, output_timing = unpacked_file_checks(
        unpacked_xml, profile.converter, profile,
        int(expected_frames), float(expected_duration), float(expected_interval), expected_spline,
    )
    result.validation.extend(output_checks)
    result.output_timing = output_timing
    annotation_nodes = ET.parse(unpacked_xml).findall(".//hkparam[@name='annotationTracks']/hkobject")
    actual_events = [(i, float(event.findtext("hkparam[@name='time']")),event.findtext("hkparam[@name='text']"))
                     for i,track in enumerate(annotation_nodes)
                     for event in track.findall("hkparam[@name='annotations']/hkobject")]
    expected_events = manifest["emitted_annotations"]
    # HKX stores annotation times as IEEE-754 float32; relative precision
    # (~1.19e-7) exceeds the absolute 1e-6 floor on longer clips.
    result.validation.append(check("output.verified_annotations",
        len(expected_events)==len(actual_events) and all(
            i==e["index"]
            and abs(t-float(e["time"]))<=max(1e-6, abs(float(e["time"]))*2e-7)
            and text==e["text"]
            for (i,t,text),e in zip(actual_events,expected_events)),str(actual_events)))

    # Validate the packed candidate before publishing anything to destination.
    file_checks, output_hash = output_file_checks(packed_hkx, "")
    result.validation.extend(file_checks)
    result.output_sha256 = output_hash

    source_after = _source_asset(source_path)
    tools_after = _hash_tree(profile.tool_dir)
    result.validation.extend(
        preservation_checks(as_dict(source_before), as_dict(source_after), tools_before, tools_after)
    )
    result.warnings.extend(inspector.warnings)
    result.omitted_features = list(OMITTED_FEATURES)
    result.provenance.update({
        "worker_log": str(log_path),
        "converter_stdout": conversion.get("stdout", ""),
        "converter_stderr": conversion.get("stderr", ""),
        "private_temp_used": job.temp_dir,
        "source_basename_passed_to_converter": source_before.original_filename,
    })

    failed = result.failed_checks()
    result.success = not failed and not result.errors
    if not result.success:
        result.errors.extend(f"{c.name}: {c.detail}" for c in failed)
        result.output_sha256 = None
        result.status = "failed_validation"
        return result

    final_output = Path(job.output_path)
    if final_output.exists():
        result.errors.append(f"Refusing to overwrite existing output: {final_output}")
        result.output_sha256 = None
        result.status = "failed_output"
        return result
    final_output.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(packed_hkx, final_output)
    final_checks, final_hash = output_file_checks(final_output, "")
    result.validation.extend(final_checks)
    if final_hash != output_hash:
        try:
            final_output.unlink()
        except OSError:
            pass
        result.errors.append("Published output hash differed from validated candidate")
        result.success = False
        result.output_sha256 = None
        result.status = "failed_output"
        return result
    result.output_sha256 = final_hash
    result.status = "converted"
    return result


def report_channel_policy(manifest, activity, spec, warnings, tolerance=OMITTED_TRANSLATION_REPORTING_TOLERANCE):
    translated = {source for target,source in manifest["mapping"].items()
                  if target in spec["translation"]}
    # Include unmapped channels. The raw activity is also in preflight.
    omitted = {key: {name:values[key] for name,values in activity.items()
                     if (key=="scale" or name not in translated) and values[key]>1e-6}
               for key in ("translation","scale")}
    manifest["omitted_activity_from_frame_zero"] = omitted
    severity = {
        "translation": {
            "tolerance": tolerance,
            "classification": "zero",
            "peak": 0.0,
            "tracks": 0,
            "actionable_warning": False,
        },
        "scale": {
            "classification": "zero",
            "peak": 0.0,
            "tracks": 0,
            "actionable_warning": False,
        },
    }
    if manifest["nonunit_scale_omitted"]:
        warnings.append("Target unit scale retained. Non-unit source scales listed in manifest.")
    for key,items in omitted.items():
        if not items:
            continue
        peak = max(items.values())
        if key == "translation":
            negligible = peak <= tolerance
            severity["translation"] = {
                "tolerance": tolerance,
                "classification": "negligible" if negligible else "meaningful",
                "peak": peak,
                "tracks": len(items),
                "actionable_warning": not negligible,
            }
            if negligible:
                # Retain measured values in the manifest; do not surface a
                # user-facing warning for numerical/quantization variation.
                continue
            warnings.append(
                f"Source translation variation omitted on {len(items)} tracks, peak {peak:.6g} "
                f"(above negligible reporting tolerance {tolerance:g}; unmapped source bones "
                "keep the target skeleton rest translation)"
            )
        else:
            severity["scale"] = {
                "classification": "meaningful",
                "peak": peak,
                "tracks": len(items),
                "actionable_warning": True,
            }
            warnings.append(f"Source {key} variation omitted on {len(items)} tracks, peak {peak:.6g}")
    manifest["omitted_activity_severity"] = severity


def write_result(result: ConvertedClip, path) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(as_dict(result), indent=2), encoding="utf-8")

