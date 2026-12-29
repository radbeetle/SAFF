"""Generic, framework-neutral annotation-name editor for SAFF.

HKX annotation events are stored as ``<hkparam name="text">`` strings with an
event name and optional dot-separated payload (``Name.payload``).  This module
performs ordinary text replacement on the event-name portion by default,
preserving payloads, timestamps, ordering, duplicates and all animation data.

No framework-specific event names or semantic translations are built in.
Original files are never overwritten implicitly.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple
from xml.sax.saxutils import escape as xml_escape

from . import annotations
from .hkx_format import detect_hkx_format
from .profile import resolve_java
from .subprocess_helpers import hidden_console_kwargs

TEXT_PARAM_RE = re.compile(r'(<hkparam name="text">)(.*?)(</hkparam>)', re.S)


@dataclass
class AnnotationEditRules:
    """Plain-text editing rules; empty means no edits."""

    individual: Dict[str, str] = field(default_factory=dict)  # exact event name -> new name
    find: str = ""
    replace: str = ""
    full_text: bool = False  # apply find/replace to complete annotation text

    def active(self) -> bool:
        return bool(self.individual or self.find)

    def to_dict(self) -> Dict[str, Any]:
        return {"individual": dict(self.individual), "find": self.find,
                "replace": self.replace, "full_text": bool(self.full_text)}

    @classmethod
    def from_dict(cls, data: Optional[Dict[str, Any]]) -> "AnnotationEditRules":
        if not data:
            return cls()
        return cls(individual=dict(data.get("individual") or {}),
                   find=str(data.get("find") or ""),
                   replace=str(data.get("replace") or ""),
                   full_text=bool(data.get("full_text", False)))


def split_name_payload(text: str) -> Tuple[str, str]:
    """Split ``EventName.payload`` into ``(EventName, '.payload')``."""
    dot = text.find(".")
    if dot < 0:
        return text, ""
    return text[:dot], text[dot:]


def unique_names(events: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Unique event names with occurrence counts and observed payload variants."""
    counts: Counter = Counter()
    payloads: Dict[str, set] = {}
    for event in events:
        name, payload = split_name_payload(event["text"])
        counts[name] += 1
        payloads.setdefault(name, set()).add(payload)
    return [{"name": name, "count": count,
             "payloads": sorted(payloads[name])}
            for name, count in sorted(counts.items(), key=lambda row: (-row[1], row[0]))]


def transform_text(text: str, rules: AnnotationEditRules) -> str:
    if not rules.active():
        return text
    if rules.full_text:
        return text.replace(rules.find, rules.replace) if rules.find else text
    name, payload = split_name_payload(text)
    new_name = rules.individual.get(name, name)
    if rules.find:
        new_name = new_name.replace(rules.find, rules.replace)
    return new_name + payload


def build_plan(events: Sequence[Dict[str, Any]], rules: AnnotationEditRules) -> Dict[str, Any]:
    """Preview every text change without touching any file."""
    changes = []
    for order, event in enumerate(events):
        old = str(event["text"])
        new = transform_text(old, rules)
        if new != old:
            changes.append({
                "source_order": order,
                "time": event.get("time"),
                "old_text": old,
                "new_text": new,
            })
    return {
        "rules": rules.to_dict(),
        "total_events": len(events),
        "changed_events": len(changes),
        "changes": changes,
    }


def apply_plan_to_xml(xml_path: Path, plan: Dict[str, Any], output_xml: Path) -> Dict[str, Any]:
    """Apply a previewed plan to annotation ``text`` nodes only.

    Uses a targeted regex substitution so all other bytes of the XML (including
    codec-specific formatting) remain unchanged.
    """
    mapping = {change["old_text"]: change["new_text"] for change in plan["changes"]}
    if len(mapping) != len({c["old_text"] for c in plan["changes"]}):
        # Conflicting plans for the same old text are not safe to apply.
        raise ValueError("Conflicting rename rules for identical annotation text")
    source = xml_path.read_text(encoding="ascii")
    applied = [0]

    def substitute(match: re.Match) -> str:
        old = match.group(2)
        new = mapping.get(old, old)
        if new != old:
            applied[0] += 1
        return match.group(1) + new + match.group(3)

    updated = TEXT_PARAM_RE.sub(substitute, source)
    if applied[0] != len(plan["changes"]):
        raise RuntimeError(
            f"Annotation text edit count mismatch: planned {len(plan['changes'])}, applied {applied[0]}"
        )
    output_xml.parent.mkdir(parents=True, exist_ok=True)
    output_xml.write_text(updated, encoding="ascii")
    return {"planned": len(plan["changes"]), "applied": applied[0]}


def decode_hkx(hkx: Path, work_dir: Path, java: Optional[Path] = None) -> Tuple[Path, str]:
    """Decode an LE, SE or FO4 HKX to XML using its pinned codec."""
    fmt = detect_hkx_format(hkx)
    if fmt.format_id not in ("skyrim_le", "skyrim_se", "fallout4"):
        raise ValueError(f"Unsupported HKX format for annotation editing: {fmt.format_id} ({fmt.error})")
    work_dir.mkdir(parents=True, exist_ok=True)
    xml_path = work_dir / (hkx.stem + ".xml")
    if fmt.format_id in ("skyrim_le", "skyrim_se"):
        hkxc = Path(__file__).resolve().parent / "m3" / "tools" / "hkxc.exe"
        proc = subprocess.run([str(hkxc), "convert", "--input", str(hkx),
                               "--format", "xml", "--output", str(xml_path)],
                              capture_output=True, text=True, **hidden_console_kwargs())
        if proc.returncode != 0 or not xml_path.is_file():
            raise RuntimeError(f"hkxc decode failed: {proc.stderr[:400]}")
    else:
        resolved_java = resolve_java(java)
        jar = Path(__file__).resolve().parent / "m3" / "tools" / "hkxpack-cli.jar"
        env = os.environ.copy()
        env["JAVA_TOOL_OPTIONS"] = "-Xms64m -Xmx512m"
        proc = subprocess.run([str(resolved_java), "-jar", str(jar), "unpack",
                               str(hkx), "-o", str(xml_path)],
                              capture_output=True, text=True, env=env,
                              **hidden_console_kwargs())
        if proc.returncode != 0 or not xml_path.is_file():
            raise RuntimeError(f"hkxpack unpack failed: {proc.stdout[:300]} {proc.stderr[:300]}")
    return xml_path, fmt.format_id


def encode_hkx(xml_path: Path, hkx_out: Path, format_id: str, java: Optional[Path] = None) -> None:
    hkx_out.parent.mkdir(parents=True, exist_ok=True)
    if format_id in ("skyrim_le", "skyrim_se"):
        hkxc = Path(__file__).resolve().parent / "m3" / "tools" / "hkxc.exe"
        platform = "win32" if format_id == "skyrim_le" else "amd64"
        proc = subprocess.run([str(hkxc), "convert", "-i", str(xml_path),
                               "-o", str(hkx_out), "-v", platform],
                              capture_output=True, text=True, **hidden_console_kwargs())
        if proc.returncode != 0 or not hkx_out.is_file():
            raise RuntimeError(f"hkxc encode failed: {proc.stderr[:400]}")
    elif format_id == "fallout4":
        resolved_java = resolve_java(java)
        jar = Path(__file__).resolve().parent / "m3" / "tools" / "hkxpack-cli.jar"
        env = os.environ.copy()
        env["JAVA_TOOL_OPTIONS"] = "-Xms64m -Xmx512m"
        proc = subprocess.run([str(resolved_java), "-jar", str(jar), "pack", str(xml_path)],
                              capture_output=True, text=True, env=env,
                              **hidden_console_kwargs())
        packed = xml_path.with_suffix(".hkx")
        if proc.returncode != 0 or not packed.is_file():
            raise RuntimeError(f"hkxpack pack failed: {proc.stdout[:300]} {proc.stderr[:300]}")
        shutil.copy2(packed, hkx_out)
    else:
        raise ValueError(f"Unsupported target format: {format_id}")


def _structural_signature(xml_path: Path) -> Dict[str, Any]:
    root = ET.parse(xml_path).getroot()
    anim = root.find(annotations.ANIMATION_XPATH)
    if anim is None:
        raise ValueError("No hkaSplineCompressedAnimation in XML")
    tracks = annotations.annotation_track_elements(root)
    events = annotations.read_events(root)
    return {
        "numFrames": anim.findtext("hkparam[@name='numFrames']"),
        "duration": anim.findtext("hkparam[@name='duration']"),
        "frameDuration": anim.findtext("hkparam[@name='frameDuration']"),
        "numberOfTransformTracks": anim.findtext("hkparam[@name='numberOfTransformTracks']"),
        "data": anim.findtext("hkparam[@name='data']"),
        "blockOffsets": anim.findtext("hkparam[@name='blockOffsets']"),
        "floatBlockOffsets": anim.findtext("hkparam[@name='floatBlockOffsets']"),
        "track_names": [t.findtext("hkparam[@name='trackName']") for t in tracks],
        "annotation_track_count": len(tracks),
        "events": [{"index": e["index"], "time": e["time_raw"], "text": e["text"]} for e in events],
    }


def scan_hkx(path: Path, work_root: Optional[Path] = None, java: Optional[Path] = None) -> Dict[str, Any]:
    """Scan one HKX and return unique event names, counts and all events."""
    path = Path(path)
    work = Path(work_root) if work_root else path.parent / ".saff_annotation_scan"
    xml_path, format_id = decode_hkx(path, work, java)
    events = annotations.read_events_from_xml(xml_path)
    return {
        "file": str(path),
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "format": format_id,
        "total_events": len(events),
        "unique_names": unique_names(events),
        "events": [{"index": e["index"], "time": e["time"], "text": e["text"]} for e in events],
        "decoded_xml": str(xml_path),
    }


def edit_hkx(source: Path, destination: Path, rules: AnnotationEditRules,
             *, work_root: Optional[Path] = None, java: Optional[Path] = None,
             plan: Optional[Dict[str, Any]] = None,
             verify: bool = True) -> Dict[str, Any]:
    """Create an annotation-only edited HKX at ``destination``.

    ``source`` is never overwritten.  ``destination`` must not already exist.
    """
    source = Path(source).resolve()
    destination = Path(destination).resolve()
    if source == destination:
        raise ValueError("Refusing to overwrite the original HKX")
    if destination.exists():
        raise FileExistsError(f"Refusing to overwrite existing output: {destination}")
    work = Path(work_root) if work_root else destination.parent / ".saff_annotation_edit"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    decoded_xml, format_id = decode_hkx(source, work, java)
    before = _structural_signature(decoded_xml)
    if plan is None:
        plan = build_plan(annotations.read_events_from_xml(decoded_xml), rules)
    edited_xml = work / "edited.xml"
    apply_plan_to_xml(decoded_xml, plan, edited_xml)
    after = _structural_signature(edited_xml)
    for key in ("numFrames", "duration", "frameDuration", "numberOfTransformTracks",
                "data", "blockOffsets", "floatBlockOffsets", "track_names",
                "annotation_track_count"):
        if after[key] != before[key]:
            raise RuntimeError(f"Annotation-only edit altered {key}")
    if len(after["events"]) != len(before["events"]):
        raise RuntimeError("Annotation-only edit changed event count")
    for old, new in zip(before["events"], after["events"]):
        if old["index"] != new["index"] or old["time"] != new["time"]:
            raise RuntimeError("Annotation-only edit altered event index or timestamp")
    mapping = {c["old_text"]: c["new_text"] for c in plan["changes"]}
    expected_texts = [mapping.get(e["text"], e["text"]) for e in before["events"]]
    if [e["text"] for e in after["events"]] != expected_texts:
        raise RuntimeError("Annotation-only edit produced unexpected text values")
    encode_hkx(edited_xml, destination, format_id, java)
    if verify:
        verify_xml = work / "verified.xml"
        roundtrip, verified_format = decode_hkx(destination, work / "verify", java)
        if verified_format != format_id:
            raise RuntimeError("Round-trip format changed")
        final = _structural_signature(roundtrip)
        for key in ("numFrames", "duration", "frameDuration", "numberOfTransformTracks",
                    "data", "blockOffsets", "floatBlockOffsets", "track_names",
                    "annotation_track_count"):
            if final[key] != before[key]:
                raise RuntimeError(f"Round-trip altered {key}")
        if final["events"] != after["events"]:
            raise RuntimeError("Round-trip altered annotation events")
    return {
        "source": str(source),
        "destination": str(destination),
        "format": format_id,
        "rules": rules.to_dict(),
        "plan": plan,
        "output_sha256": hashlib.sha256(destination.read_bytes()).hexdigest(),
        "verified": verify,
    }


def apply_rules_to_events(events: Sequence[Dict[str, Any]], rules: AnnotationEditRules) -> List[Dict[str, Any]]:
    """Apply conversion-time rename rules to planned emitted events."""
    if not rules.active():
        return [dict(e) for e in events]
    return [dict(e, text=transform_text(str(e["text"]), rules)) for e in events]
