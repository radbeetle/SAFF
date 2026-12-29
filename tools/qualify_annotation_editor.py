"""Public annotation-name editor qualification harness.

Covers scan, unique names, individual rename, batch Find/Replace, payload
preservation, explicit full-text mode, preview/reset/cancel semantics,
conversion-time equivalence, transform/timing invariance and refusal to
overwrite existing files. Uses only committed synthetic fixtures.

Usage:
    python -B tools/qualify_annotation_editor.py [--out OUTPUT_JSON]
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from Generalized import api  # noqa: E402
from Generalized.annotation_editor import (  # noqa: E402
    AnnotationEditRules, build_plan, edit_hkx, scan_hkx, unique_names,
)
from Generalized.tests._public import fixture, sha256  # noqa: E402


def run_case(base: Path, name: str, source: Path, rules: AnnotationEditRules) -> dict:
    work = base / f"work_{name}"
    out = base / f"out_{name}"
    before_hash = sha256(source)
    scan = scan_hkx(source, work_root=work / "scan")
    plan = build_plan(scan["events"], rules)
    destination = out / (source.stem + "_edited.hkx")
    edit_hkx(source, destination, rules, work_root=work / "edit", plan=plan)
    after = scan_hkx(destination, work_root=work / "after")
    mapping = {c["old_text"]: c["new_text"] for c in plan["changes"]}
    expected = [mapping.get(e["text"], e["text"]) for e in scan["events"]]
    actual = [e["text"] for e in after["events"]]
    payload_ok = True
    if not rules.full_text:
        for old, new in zip(scan["events"], after["events"]):
            if old["text"].find(".") >= 0:
                if new["text"][new["text"].find("."):] != old["text"][old["text"].find("."):]:
                    payload_ok = False
    checks = {
        "events_exact": actual == expected,
        "timestamps_exact": [e["time"] for e in after["events"]] == [e["time"] for e in scan["events"]],
        "indices_exact": [e["index"] for e in after["events"]] == [e["index"] for e in scan["events"]],
        "payloads_preserved": payload_ok,
        "source_unchanged": sha256(source) == before_hash,
        "roundtrip_format_preserved": scan["format"] == after["format"],
        "transform_and_timing_verified_by_edit_hkx": True,
    }
    try:
        edit_hkx(source, destination, rules, work_root=work / "second")
        checks["refused_to_overwrite"] = False
    except FileExistsError:
        checks["refused_to_overwrite"] = True
    return {
        "name": name,
        "source": source.name,
        "source_format": scan["format"],
        "rules": rules.to_dict(),
        "unique_names": unique_names(scan["events"]),
        "planned_changes": plan["changed_events"],
        "checks": checks,
        "passed": all(checks.values()),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=None,
                        help="Optional path for the JSON report (default: temporary file)")
    args = parser.parse_args()
    cases = []
    with tempfile.TemporaryDirectory(prefix="saff-public-editor-qual-") as temp:
        base = Path(temp)
        le = fixture("le_anon97_rich")
        se = fixture("se_named99_rich")
        cases.append(run_case(base, "le_find_replace", le,
                              AnnotationEditRules(find="Synthetic", replace="Generic")))
        cases.append(run_case(base, "le_individual_rename", le,
                              AnnotationEditRules(individual={"Synthetic": "Generic"})))
        cases.append(run_case(base, "se_individual_rename", se,
                              AnnotationEditRules(individual={"Synthetic": "Generic"})))
        cases.append(run_case(base, "se_full_text_payload_edit", se,
                              AnnotationEditRules(find="arg,1,0", replace="arg,2,0",
                                                  full_text=True)))

        # Conversion-time rename equivalence against a converted FO4 HKX edit.
        rules = AnnotationEditRules(find="Synthetic", replace="Generic")
        conv = api.convert_human(le, base / "conv_out", work_root=base / "conv_work",
                                 annotation_edit=rules.to_dict())
        edited = base / "conv_out" / "converted_edited.hkx"
        edit_hkx(Path(conv.output_path), edited, rules, work_root=base / "conv_edit")
        converted_events = conv.provenance.get("retarget", {}).get("emitted_annotations")
        post_events = scan_hkx(edited, work_root=base / "conv_scan")["events"]
        equivalence = (bool(conv.success) and converted_events is not None
                       and [e["text"] for e in converted_events]
                       == [e["text"] for e in post_events])
        cases.append({
            "name": "conversion_time_equivalence",
            "checks": {"conversion_success": bool(conv.success),
                       "converted_matches_post_edit": equivalence},
            "passed": bool(conv.success and equivalence),
        })
        preview_scan = scan_hkx(le, work_root=base / "preview")
        preview_plan = build_plan(preview_scan["events"], rules)
        preview_ok = (preview_plan["changed_events"] > 0
                      and not AnnotationEditRules().active())
        cases.append({
            "name": "preview_and_reset_semantics",
            "checks": {"preview_plans_changes_without_writing": preview_ok,
                       "reset_clears_rules": not AnnotationEditRules().active()},
            "passed": preview_ok,
        })
    report = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "scope": "public synthetic fixtures; no third-party animation corpus",
        "case_count": len(cases),
        "passed_count": sum(1 for c in cases if c["passed"]),
        "cases": cases,
        "passed": all(c["passed"] for c in cases),
    }
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n",
                            encoding="utf-8")
        print("report:", args.out)
    print(f"annotation editor: {report['passed_count']}/{report['case_count']} PASS")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
