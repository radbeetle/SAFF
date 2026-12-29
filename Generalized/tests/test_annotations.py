"""Unit tests for framework-neutral annotation planning and plain-text editing."""
from __future__ import annotations

import unittest
import xml.etree.ElementTree as ET

from Generalized import annotations
from Generalized.annotation_editor import (
    AnnotationEditRules,
    build_plan,
    split_name_payload,
    transform_text,
    unique_names,
)


def _xml(events_by_track: dict[int, list[tuple[float, str]]],
         raw_events: dict[int, list[tuple[str, str | None]]] | None = None) -> ET.Element:
    root = ET.Element("hkpackfile")
    anim = ET.SubElement(root, "hkobject", {"class": "hkaSplineCompressedAnimation"})
    tracks = ET.SubElement(anim, "hkparam", name="annotationTracks")
    for index in range(max(events_by_track, default=0) + 1):
        track = ET.SubElement(tracks, "hkobject")
        ET.SubElement(track, "hkparam", name="trackName").text = ""
        ann = ET.SubElement(track, "hkparam", name="annotations")
        raw = (raw_events or {}).get(index)
        if raw is not None:
            for t, text in raw:
                ev = ET.SubElement(ann, "hkobject")
                ET.SubElement(ev, "hkparam", name="time").text = t
                if text is not None:
                    ET.SubElement(ev, "hkparam", name="text").text = text
        else:
            for t, text in events_by_track.get(index, []):
                ev = ET.SubElement(ann, "hkobject")
                ET.SubElement(ev, "hkparam", name="time").text = str(t)
                ET.SubElement(ev, "hkparam", name="text").text = text
    return root


class AnnotationPlanningTests(unittest.TestCase):
    def test_read_events_records_track_and_source_order(self):
        root = _xml({0: [(0.0, "A.p"), (0.2, "B")], 2: [(0.1, "C")]})
        events = annotations.read_events(root)
        self.assertEqual([(e["source_track_index"], e["text"]) for e in events],
                         [(0, "A.p"), (0, "B"), (2, "C")])
        self.assertEqual([e["source_order"] for e in events], [0, 1, 2])

    def test_plan_preserves_duplicates_equal_timestamps_and_payloads(self):
        root = _xml({0: [(0.2, "Dup.arg,1"), (0.2, "Dup.arg,1"), (0.0, "Start")],
                     2: [(0.2, "Other.0x8")]})
        bound, dropped, summary = annotations.plan_preserved_events(
            annotations.read_events(root), duration=0.1)
        self.assertEqual(dropped, [])
        self.assertEqual([e["time"] for e in bound], [0.0, 0.2, 0.2, 0.2])
        self.assertEqual([e["text"] for e in bound],
                         ["Start", "Dup.arg,1", "Dup.arg,1", "Other.0x8"])
        self.assertEqual(summary["same_timestamp_groups"], 1)
        self.assertEqual(summary["duplicate_text_count"], 1)
        self.assertEqual(summary["outside_duration_count"], 3)
        self.assertEqual(summary["distinct_source_tracks_with_events"], 2)

    def test_plan_reports_invalid_records_explicitly(self):
        root = _xml({}, raw_events={0: [("nan", "BadTime"), ("0.1", None)]})
        bound, dropped, summary = annotations.plan_preserved_events(
            annotations.read_events(root), duration=1.0)
        self.assertEqual(bound, [])
        self.assertEqual(len(dropped), 2)
        self.assertEqual(summary["dropped_invalid_count"], 2)


class AnnotationEditorCoreTests(unittest.TestCase):
    def test_split_name_payload(self):
        self.assertEqual(split_name_payload("Event.arg,1"), ("Event", ".arg,1"))
        self.assertEqual(split_name_payload("FootLeft"), ("FootLeft", ""))

    def test_default_rules_preserve_payloads(self):
        rules = AnnotationEditRules(find="Old", replace="New")
        self.assertEqual(transform_text("OldEvent.0xC80000", rules), "NewEvent.0xC80000")
        self.assertEqual(transform_text("Other.Old", rules), "Other.Old")

    def test_full_text_mode_edits_payloads_explicitly(self):
        rules = AnnotationEditRules(find="0xC80000", replace="0x1", full_text=True)
        self.assertEqual(transform_text("OldEvent.0xC80000", rules), "OldEvent.0x1")

    def test_individual_and_find_replace_plan(self):
        events = [{"time": 0.0, "text": "OldOne.a"}, {"time": 0.1, "text": "OldTwo.b"}]
        rules = AnnotationEditRules(individual={"OldTwo": "Chosen"}, find="Old", replace="New")
        plan = build_plan(events, rules)
        self.assertEqual(plan["changed_events"], 2)
        self.assertEqual([c["new_text"] for c in plan["changes"]], ["NewOne.a", "Chosen.b"])

    def test_unique_names_with_counts_and_payloads(self):
        events = [{"text": "Start"}, {"text": "Cue.a"}, {"text": "Cue.b"}, {"text": "Cue.a"}]
        rows = {row["name"]: row for row in unique_names(events)}
        self.assertEqual(rows["Cue"]["count"], 3)
        self.assertEqual(rows["Cue"]["payloads"], [".a", ".b"])
        self.assertEqual(rows["Start"]["count"], 1)

    def test_empty_rules_are_inactive(self):
        self.assertFalse(AnnotationEditRules().active())
        self.assertTrue(AnnotationEditRules(find="A").active())


if __name__ == "__main__":
    unittest.main()
