"""Framework-neutral timed annotation handling for SAFF.

Annotation text in HKX is an opaque string attached to a timestamp in an
``hkaAnnotationTrack``.  The same ``time``/``text`` representation is used by
Skyrim LE/SE and Fallout 4 packfiles, by ``hkxc.exe`` and ``hkxpack-cli.jar``.

This module deliberately contains no framework-specific event names, no
OStim-to-4Stim translation, and no timeline editing.
"""
from __future__ import annotations

import math
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

ANIMATION_XPATH = ".//hkobject[@class='hkaSplineCompressedAnimation']"
ANNOTATION_TRACKS_PARAM = "annotationTracks"
EVENTS_PARAM = "annotations"
PRESERVATION_POLICY = "preserve_all_timed_events_on_root_track_v1"


def animation_element(root: ET.Element) -> Optional[ET.Element]:
    return root.find(ANIMATION_XPATH)


def annotation_track_elements(root: ET.Element) -> List[ET.Element]:
    animation = animation_element(root)
    if animation is None:
        return []
    tracks = animation.find(f"hkparam[@name='{ANNOTATION_TRACKS_PARAM}']")
    if tracks is None:
        return []
    return tracks.findall("hkobject")


def read_events(root: ET.Element) -> List[Dict[str, Any]]:
    """Return every timed annotation event in source document order.

    Each record keeps its original ``time`` and ``text`` verbatim plus
    provenance (``source_track_index``, ``source_track_name``, ``source_order``).
    Empty annotation tracks contribute no events.
    """
    events: List[Dict[str, Any]] = []
    order = 0
    for track_index, track in enumerate(annotation_track_elements(root)):
        track_name = track.findtext("hkparam[@name='trackName']") or ""
        entries = track.find(f"hkparam[@name='{EVENTS_PARAM}']")
        if entries is None:
            continue
        for event in entries.findall("hkobject"):
            raw_time = event.findtext("hkparam[@name='time']")
            raw_text = event.findtext("hkparam[@name='text']")
            events.append({
                "index": track_index,
                "source_track_index": track_index,
                "source_track_name": track_name,
                "source_order": order,
                "time_raw": raw_time,
                "text": raw_text,
                "time": _parse_time(raw_time),
            })
            order += 1
    return events


def read_events_from_xml(path: Path) -> List[Dict[str, Any]]:
    return read_events(ET.parse(path).getroot())


def _parse_time(raw: Optional[str]) -> Optional[float]:
    if raw is None:
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def plan_preserved_events(events: Sequence[Dict[str, Any]], duration: Optional[float] = None) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], Dict[str, Any]]:
    """Select all safe-to-emit events, preserving text, order and duplicates.

    Events are stable-sorted by ``time`` so the emitted annotation track is
    chronologically ordered (required for a well-formed Havok annotation
    track) while equal-timestamp events keep their exact source order.  All
    events are placed on target track 0; Skyrim ``trackName`` strings are never
    copied into Fallout 4 output.  Events outside ``[0, duration]`` are kept
    and counted explicitly rather than silently discarded.
    """
    valid: List[Dict[str, Any]] = []
    dropped: List[Dict[str, Any]] = []
    for event in events:
        time_value = event.get("time") if "time" in event else _parse_time(event.get("time_raw"))
        text = event.get("text")
        if time_value is None or not math.isfinite(time_value):
            dropped.append({"source_order": event.get("source_order"), "text": text,
                            "reason": "non_finite_or_missing_time"})
            continue
        if text is None:
            dropped.append({"source_order": event.get("source_order"), "time": time_value,
                            "reason": "missing_text"})
            continue
        valid.append(dict(event, time=float(time_value), text=str(text)))
    valid.sort(key=lambda item: item["time"])
    emitted = [
        {"index": 0, "time": item["time"], "text": item["text"],
         "source_track_index": item.get("source_track_index", item.get("index")),
         "source_order": item.get("source_order")}
        for item in valid
    ]
    outside = sum(1 for item in emitted
                  if duration is not None and not (0.0 <= item["time"] <= duration + 1e-5))
    unmapped_track_events = 0
    summary = {
        "policy": PRESERVATION_POLICY,
        "source_event_count": len(events),
        "emitted_event_count": len(emitted),
        "dropped_invalid_count": len(dropped),
        "outside_duration_count": outside,
        "target_track_index": 0,
        "distinct_source_tracks_with_events": len({item.get("source_track_index", item.get("index")) for item in valid}),
        "same_timestamp_groups": _same_timestamp_groups(emitted),
        "duplicate_text_count": _duplicate_text_count(emitted),
        "source_track_indices": sorted({item.get("source_track_index", item.get("index")) for item in valid}),
    }
    return emitted, dropped, summary


def _same_timestamp_groups(events: Sequence[Dict[str, Any]]) -> int:
    counts: Dict[float, int] = {}
    for item in events:
        key = round(item["time"], 5)
        counts[key] = counts.get(key, 0) + 1
    return sum(1 for count in counts.values() if count > 1)


def _duplicate_text_count(events: Sequence[Dict[str, Any]]) -> int:
    seen: Dict[Tuple[float, str], int] = {}
    for item in events:
        key = (round(item["time"], 5), item["text"])
        seen[key] = seen.get(key, 0) + 1
    return sum(count - 1 for count in seen.values() if count > 1)


def write_events(track: ET.Element, events: Iterable[Dict[str, Any]]) -> None:
    """Replace one annotation track's timed events with ``events``."""
    existing = track.find(f"hkparam[@name='{EVENTS_PARAM}']")
    if existing is not None:
        track.remove(existing)
    items = list(events)
    entries = ET.SubElement(track, "hkparam", name=EVENTS_PARAM, numelements=str(len(items)))
    for event in items:
        record = ET.SubElement(entries, "hkobject")
        ET.SubElement(record, "hkparam", name="time").text = str(event["time"])
        ET.SubElement(record, "hkparam", name="text").text = str(event["text"])


def compact_emitted(events: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Manifest form of emitted events (the fields verified on unpack)."""
    return [{"index": 0, "time": item["time"], "text": item["text"]} for item in events]
