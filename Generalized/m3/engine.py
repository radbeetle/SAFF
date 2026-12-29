"""One isolated M3 conversion. No framework or oracle imports."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET

from . import codec
from .retarget import anatomy_tracks, calibrate, transfer
from .skeleton import parse_packfile_skeleton
from .. import annotations as annotation_utils
from ..annotation_editor import AnnotationEditRules, apply_rules_to_events
from ..validate import decode_all_tracks
from ..subprocess_helpers import hidden_console_kwargs


def read(path):
    info = codec.parse_fo4_packfile_animation(str(path))
    root = ET.parse(path)
    anim, = root.findall(".//hkobject[@class='hkaSplineCompressedAnimation']")
    names = [track.findtext("hkparam[@name='trackName']","").strip()
             for track in anim.find("hkparam[@name='annotationTracks']")]
    events = annotation_utils.read_events(root)
    if len(names)!=info["num_tracks"] or len(set(n.casefold() for n in names))!=len(names):
        raise ValueError("Track identities missing or ambiguous")
    return info, names, decode_all_tracks(codec,info), events


def convert_job(job):
    tools = Path(job["tool_dir"])
    config = job["config"]
    spec = json.loads((tools/config["mapping"]).read_text())
    target = config["target"]
    if target != "standard":
        raise ValueError("Only the Standard95 public target is supported")
    src = parse_packfile_skeleton(tools/spec["source"])
    from ..profile import VANILLA95_SKELETON
    dst = parse_packfile_skeleton(VANILLA95_SKELETON)
    n = dst.bones.index(spec["profiles"]["standard"]["through"]) + 1
    # Prefer the explicit job-private temp directory.  Fall back to standard
    # temp variables only for direct research calls that omit it.
    base_temp = (job.get("temp_dir") or os.environ.get("TEMP")
                 or os.environ.get("TMP") or tempfile.gettempdir())
    work = Path(base_temp)/"skyrim_convert"
    work.mkdir()
    staged = work/"input.hkx"
    shutil.copyfile(job["input"],staged)
    if hashlib.sha256(staged.read_bytes()).hexdigest()!=job["source_hash"]:
        raise RuntimeError("Job input changed")
    xml = staged.with_suffix(".xml")
    subprocess.run([tools/"hkxc.exe","convert","--input",staged,"--format","xml","--output",xml],
                   check=True,timeout=300,capture_output=True,**hidden_console_kwargs())
    info,names,tracks,events = read(xml)
    core = spec["source_core"][:len(names)]
    root = ET.parse(xml)
    binding, = root.findall(".//hkobject[@class='hkaAnimationBinding']")
    if (binding.findtext("hkparam[@name='blendHint']") != "NORMAL"
            or binding.findtext("hkparam[@name='transformTrackToBoneIndices']","").strip()):
        raise ValueError("Unsupported blend mode or explicit binding")
    if any(a.casefold()!=b.casefold() for a,b in zip(core,names)):
        raise ValueError("Source order differs from reviewed implicit binding")
    channels = dict(zip(core+names[len(core):],tracks))
    calibration = spec.get("calibration", "vanilla_rest")
    if calibration == "vanilla_rest":
        # Target skeleton rest pose is already the calibration authority.
        calibrated = []
    else:
        _,idle_names,idle,_ = read(tools/calibration)
        calibrated = calibrate(dst,idle_names,idle,spec["retain_reference"])
    mapping = dict(spec["mapping"])
    extended = anatomy_tracks(names,tracks)
    warnings = []
    out = transfer(src,dst,mapping,channels,n,spec)
    unmapped = sorted(set(channels)-set(mapping.values()))
    detected_names = list(extended)
    if detected_names:
        warnings.append("Standard95 target cannot represent extended anatomy source "
                        "tracks: " + ", ".join(detected_names))
    extended_report = dict(
        target_layout="internal_standard95",
        target_extended_start_index=None,
        target_extended_track_count=0,
        source_profile=config["source"],
        detected_source_tracks=detected_names,
        source_track_diagnostics=extended,
        mapped_extended_tracks=[],
        omitted_source_tracks=[],
        unsupported_extended_source_tracks=[],
        unmapped_extended_target_tracks=[],
        static_extended_target_policy="not_applicable",
        static_extended_target_count=0,
        runtime_qualification=dict(
            ordinary_output="runtime-qualified on vanilla Standard95 skeleton",
            extended_anatomy_motion="not-applicable-to-internal-standard95",
        ),
    )
    bound, dropped_invalid, annotation_summary = annotation_utils.plan_preserved_events(
        events, info["duration"])
    edit_rules = AnnotationEditRules.from_dict(job.get("annotation_edit"))
    if edit_rules.active():
        before_texts = [e["text"] for e in bound]
        bound = apply_rules_to_events(bound, edit_rules)
        annotation_summary["conversion_edit"] = dict(
            edit_rules.to_dict(),
            changed_events=sum(1 for a, b in zip(before_texts, [e["text"] for e in bound]) if a != b),
        )
    annotation_summary["dropped_invalid"] = dropped_invalid
    if dropped_invalid:
        warnings.append(
            f"{len(dropped_invalid)} source annotation event(s) had invalid time or text "
            "and were not emitted; see manifest.annotation_summary"
        )
    if annotation_summary["outside_duration_count"]:
        warnings.append(
            f"{annotation_summary['outside_duration_count']} source annotation event(s) "
            "fall outside [0, duration] and were preserved verbatim"
        )
    module_hashes = {p.name:hashlib.sha256(p.read_bytes()).hexdigest()
                     for p in sorted(Path(__file__).parent.glob("*.py"))}
    manifest = dict(backend_sha256=module_hashes, source_profile=config["source"],target=target,
                    target_layout=extended_report["target_layout"], source_sha256=job["source_hash"], track_order=dst.bones[:n],
                    mapping={k:v for k,v in mapping.items() if v in channels},unmapped=unmapped,
                    extended=extended, extended_report=extended_report,
                    annotations=events, emitted_annotations=annotation_utils.compact_emitted(bound),
                    annotation_policy=annotation_summary["policy"],
                    annotation_summary=annotation_summary, warnings=warnings,
                    calibrated_bones=len(calibrated), binding="implicit",
                    nonunit_scale_omitted=[name for name,t in channels.items()
                        if any(abs(a-1)>1e-5 for v in t.scales for a in v)])
    from . import generate_fo4_xml
    timing = {k:info[k] for k in ("num_frames","duration","frame_duration")}
    payload = generate_fo4_xml(out, annotations=bound, **timing)
    Path(job["output"]).write_text(payload,encoding="ascii")
    return dict(success=True, manifest=manifest, **timing)
