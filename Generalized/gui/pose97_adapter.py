"""Evidence-based normalization for reviewed 97-track static pose layouts."""
from __future__ import annotations
import json, math, shutil, subprocess, tempfile, xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, Tuple
from ..api import inspect_source
from ..m3 import codec
from ..pose_preparation import _animation, _compare_roundtrip, _copy_payload, _decode, _maximum_delta, _run_hkxc
from ..profile import POSE_DATA, Reviewed97Profile, StaticTimingPolicy, default_profile, sha256_file
from ..static_policy import NormalizationPlan, derive_two_frame_source

STATIC_POSE_CLASSES = {
    "hkaSplineCompressedAnimation", "hkaAnimationBinding",
    "hkaAnimationContainer", "hkRootLevelContainer",
}

def _param(obj, name):
    el = obj.find(f"hkparam[@name='{name}']")
    return None if el is None else (el.text or "").strip()

def reviewed_names():
    return list(json.loads((POSE_DATA / "97_track_fingerprint.json").read_text(encoding="utf-8"))["reference"]["track_names_first97"])

def _reference_frame0():
    """Frame-0 translations from the shared clean 97-track reference data."""
    from ..body97 import reference_translations
    return reference_translations()

def classify_pose97(inspection, source):
    evidence = getattr(inspection, "evidence", None)
    info = {"layout": "body_only_97_static"}
    if evidence is None or getattr(evidence, "num_tracks", None) != 97:
        return False, "Not a 97-track animation", info
    if getattr(evidence, "havok_version", None) != "hk_2010.2.0-r1":
        return False, "Unexpected Havok contentsversion", info
    if set(getattr(evidence, "classes", []) or []) - STATIC_POSE_CLASSES:
        return False, "Contains classes outside the standalone pose layout", info
    if getattr(evidence, "codec_mask_quant", None) != 388:
        return False, "Unexpected spline codec mask", info
    if getattr(evidence, "float_tracks", None) not in (0, None):
        return False, "Source has float tracks", info
    if getattr(evidence, "frame_interval", None) not in (None, math.inf):
        return False, "Source is not a single-frame static pose", info
    if getattr(evidence, "all_finite", None) is not True or getattr(evidence, "static_evidence", None) is not True:
        return False, "Finite static transform evidence is required", info
    if getattr(evidence, "extracted_motion", {}).get("meaningful", False):
        return False, "Meaningful extracted motion is not a static pose", info
    xml_path = getattr(evidence, "xml_path", None)
    if not xml_path or not Path(xml_path).is_file():
        return False, "Inspection XML unavailable", info
    root = ET.parse(xml_path).getroot()
    anims = root.findall(".//hkobject[@class='hkaSplineCompressedAnimation']")
    bindings = root.findall(".//hkobject[@class='hkaAnimationBinding']")
    containers = root.findall(".//hkobject[@class='hkaAnimationContainer']")
    roots = root.findall(".//hkobject[@class='hkRootLevelContainer']")
    if any(len(group) != 1 for group in (anims, bindings, containers, roots)):
        return False, "Expected one spline, binding, container and packfile root", info
    binding = bindings[0]
    if _param(binding, "originalSkeletonName") != "NPC Root [Root]" or _param(binding, "blendHint") != "NORMAL":
        return False, "Unexpected skeleton or blend hint", info
    if (_param(binding, "transformTrackToBoneIndices") or "").strip():
        return False, "Explicit binding indices are not supported", info
    names = [(_param(t, "trackName") or "").strip() for t in anims[0].findall("hkparam[@name='annotationTracks']/hkobject")]
    if len(names) != 97:
        return False, "Expected 97 annotation tracks", info
    usable = [n for n in names if n and n.replace("\u2400", "").strip()]
    if usable and any(a.casefold() != b.casefold() for a, b in zip(usable, reviewed_names())):
        return False, "Named tracks differ from the reviewed 97-track order", info
    reference_translations = _reference_frame0()
    parsed = codec.parse_fo4_packfile_animation(xml_path)
    tracks = codec.decompress_spline_animation(
        bytes(parsed["data"]), 97, parsed["num_frames"], parsed["num_blocks"],
        parsed["max_frames_per_block"], parsed["mask_and_quant_size"],
        parsed["block_offsets"], 0.0,
    )
    if len(tracks) != 97 or parsed["num_frames"] != 1:
        return False, "Could not decode a single-frame 97-track pose", info
    tol = float(json.loads((POSE_DATA / "97_track_fingerprint.json").read_text(encoding="utf-8")).get("tolerance", 5e-4))
    review = Reviewed97Profile(default_profile("standard"))
    matches = sum(math.dist(track.translations[0], ref) <= tol for track, ref in zip(tracks, reference_translations))
    info.update({"frame0_matches": matches, "threshold": review.min_fingerprint_matches, "tolerance": tol})
    if matches < review.min_fingerprint_matches:
        return False, f"Rest-pose fingerprint {matches}/97 is below reviewed threshold {review.min_fingerprint_matches}", info
    return True, f"Reviewed 97-track static pose; frame-0 fingerprint {matches}/97", info

def stage_named_pose(inspection, source, work_dir):
    base = default_profile("standard")
    evidence = inspection.evidence
    duration = float(evidence.duration) if evidence.duration is not None else 0.0
    interval_text = "inf" if evidence.frame_interval is None else str(evidence.frame_interval)
    source_hash = getattr(evidence, "source_fingerprint_sha256", None)
    work = Path(work_dir).resolve()
    work.mkdir(parents=True, exist_ok=True)
    final_directory = work / "prepared_source"
    if final_directory.exists():
        raise FileExistsError("Refusing to overwrite " + str(final_directory))
    plan = NormalizationPlan(
        applicable=True,
        reason=f"Evidence-bound reviewed 97-track static pose {source_hash}",
        source_frames=1,
        source_duration=duration,
        source_interval_text=interval_text,
        normalized_frames=2,
        normalized_duration=duration,
        normalized_interval=duration,
    )
    norm = derive_two_frame_source(inspection, plan, work / "normalization", base)
    if not norm.applicable or not all(c.passed for c in norm.transform_checks):
        raise RuntimeError("Static normalization failed: " + norm.reason)
    generated_hkx = Path(norm.derived_source_path or "")
    generated_xml = generated_hkx.with_suffix(".xml")
    if not generated_hkx.is_file() or not generated_xml.is_file():
        raise FileNotFoundError("Normalization artifacts are incomplete")
    tree = ET.parse(inspection.evidence.xml_path)
    root = tree.getroot()
    _copy_payload(_animation(root), _animation(ET.parse(generated_xml).getroot()))
    params = _animation(root).findall("hkparam[@name='annotationTracks']/hkobject")
    if len(params) != 97:
        raise ValueError("Staged pose does not have 97 annotation tracks")
    for param, name in zip(params, reviewed_names()):
        field = param.find("hkparam[@name='trackName']")
        if field is None:
            field = ET.SubElement(param, "hkparam", {"name": "trackName"})
        field.text = name
    staging = work / "staging"
    staging.mkdir(exist_ok=True)
    xml_path = staging / "source.xml"
    hkx_path = final_directory / "source.hkx"
    final_directory.mkdir(exist_ok=True)
    verification = staging / "verification.xml"
    log = staging / "hkxc.log"
    private_temp = work / "private_temp"
    private_temp.mkdir(exist_ok=True)
    for obj in root.iter("hkobject"):
        if "class" in obj.attrib and "name" in obj.attrib:
            attributes = [("name", obj.attrib["name"]), ("class", obj.attrib["class"])]
            attributes.extend((k, v) for k, v in obj.attrib.items() if k not in ("class", "name"))
            obj.attrib.clear()
            for k, v in attributes:
                obj.set(k, v)
    tree.write(xml_path, encoding="ascii", xml_declaration=True)
    hkxc = base.tool_dir / "hkxc.exe"
    _run_hkxc(hkxc, ("convert", "-i", str(xml_path), "-o", str(hkx_path), "-v", "amd64"), log, private_temp, 300.0)
    _run_hkxc(hkxc, ("convert", "-i", str(hkx_path), "--format", "xml", "-o", str(verification)), log, private_temp, 300.0)
    _compare_roundtrip(root, ET.parse(verification).getroot())
    packed_names = tuple(
        t.findtext("hkparam[@name='trackName']") or ""
        for t in ET.parse(verification).getroot().findall(".//hkobject[@class='hkaSplineCompressedAnimation']/hkparam[@name='annotationTracks']/hkobject")
    )
    if packed_names != tuple(reviewed_names()):
        raise RuntimeError("Pack/unpack changed ordered annotation names")
    _, source_tracks = _decode(base.converter, inspection.evidence.xml_path)
    _, output_tracks = _decode(base.converter, verification)
    delta = _maximum_delta(source_tracks, output_tracks)
    if delta > StaticTimingPolicy().max_static_component_delta:
        raise RuntimeError(f"Normalized pose exceeded serialization tolerance: {delta}")
    # hkxpack amortizes quantized spline data differently from hkxc's amd64
    # writer, and the qualified backend preflight expects the hkxc round-trip
    # XML form.  Normalize the staged packfile through hkxc once more.
    normalized_export = staging / "normalized_export.xml"
    normalized_packed = final_directory / "source.hkx"
    final_check = staging / "final_check.xml"
    _run_hkxc(hkxc, ("convert", "-i", str(hkx_path), "--format", "xml", "-o", str(normalized_export)), log, private_temp, 300.0)
    _run_hkxc(hkxc, ("convert", "-i", str(normalized_export), "-o", str(normalized_packed), "-v", "amd64"), log, private_temp, 300.0)
    _run_hkxc(hkxc, ("convert", "-i", str(normalized_packed), "--format", "xml", "-o", str(final_check)), log, private_temp, 300.0)
    _compare_roundtrip(ET.parse(normalized_export).getroot(), ET.parse(final_check).getroot())
    return hkx_path, {
        "module": "Generalized.gui.pose97_adapter",
        "source_sha256": sha256_file(source),
        "staged_sha256": sha256_file(hkx_path),
        "frame0_fingerprint": "reviewed 97-track Kiss reference",
        "normalization": "static_hold_duplicate_v1",
        "max_pose_delta": delta,
    }


