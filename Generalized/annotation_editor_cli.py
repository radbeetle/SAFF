"""Command-line interface for the generic SAFF annotation-name editor.

Examples:
    python -m Generalized.annotation_editor_cli scan clip.hkx
    python -m Generalized.annotation_editor_cli preview clip.hkx --find OldEvent --replace NewEvent
    python -m Generalized.annotation_editor_cli apply clip.hkx --find OldEvent --replace NewEvent --out-dir edited
    python -m Generalized.annotation_editor_cli apply clip.hkx --rename OldEvent=NewEvent --full-text
    python -m Generalized.annotation_editor_cli interactive clip.hkx
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Dict, List, Optional

from .annotation_editor import (
    AnnotationEditRules,
    apply_plan_to_xml,
    build_plan,
    decode_hkx,
    edit_hkx,
    scan_hkx,
)


def _parse_individual(items: List[str]) -> Dict[str, str]:
    result: Dict[str, str] = {}
    for item in items:
        if "=" not in item:
            raise ValueError(f"--rename expects NAME=NEW, got {item!r}")
        old, new = item.split("=", 1)
        if not old:
            raise ValueError("Empty annotation name in --rename")
        result[old] = new
    return result


def _rules_from_args(args: argparse.Namespace) -> AnnotationEditRules:
    return AnnotationEditRules(individual=_parse_individual(args.rename or []),
                               find=args.find or "",
                               replace=args.replace or "",
                               full_text=bool(args.full_text))


def _unique_output_path(source: Path, out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    candidate = out_dir / (source.stem + "_edited.hkx")
    index = 1
    while candidate.exists():
        candidate = out_dir / (source.stem + f"_edited_{index}.hkx")
        index += 1
    return candidate


def _cmd_scan(args: argparse.Namespace) -> int:
    for path in args.files:
        info = scan_hkx(Path(path), java=args.java)
        print(f"FILE {info['file']} ({info['format']}, {info['total_events']} timed events)")
        for row in info["unique_names"]:
            print(f"  {row['count']:5d}  {row['name']}"
                  + (f"  payloads={row['payloads']}" if row["payloads"] else ""))
    return 0


def _cmd_preview(args: argparse.Namespace) -> int:
    rules = _rules_from_args(args)
    for path in args.files:
        info = scan_hkx(Path(path), java=args.java)
        plan = build_plan(info["events"], rules)
        print(f"FILE {info['file']} ({info['total_events']} events, {plan['changed_events']} changes)")
        for change in plan["changes"]:
            print(f"  t={change['time']}  {change['old_text']!r} -> {change['new_text']!r}")
    return 0


def _cmd_apply(args: argparse.Namespace) -> int:
    rules = _rules_from_args(args)
    if not rules.active():
        print("No rename rules supplied; nothing written.")
        return 1
    for path in args.files:
        source = Path(path).resolve()
        out_dir = Path(args.out_dir).resolve() if args.out_dir else source.parent / "saff_annotation_edits"
        destination = _unique_output_path(source, out_dir)
        result = edit_hkx(source, destination, rules, java=args.java)
        print(f"WROTE {destination} ({result['plan']['changed_events']} changes, "
              f"sha256={result['output_sha256']})")
    return 0


def _cmd_interactive(args: argparse.Namespace) -> int:
    """Interactive preview/reset/cancel workflow on one HKX."""
    source = Path(args.files[0]).resolve()
    info = scan_hkx(source, java=args.java)
    rules = AnnotationEditRules()
    print(f"Scanning {source} ({info['format']}, {info['total_events']} timed events)")
    while True:
        print("\nUnique annotation event names:")
        for i, row in enumerate(info["unique_names"], 1):
            print(f"  {i:2d}. {row['count']:5d} x {row['name']}")
        print("Commands: list, rename <NAME> <NEW>, find <TEXT> <REPLACE>, "
              "fulltext on|off, preview, apply, reset, cancel")
        try:
            line = input("> ").strip()
        except (EOFError, KeyboardInterrupt):
            print("Cancelled; no files written.")
            return 0
        if not line:
            continue
        parts = line.split()
        cmd = parts[0].lower()
        if cmd == "cancel" or cmd == "quit":
            print("Cancelled; no files written.")
            return 0
        elif cmd == "reset":
            rules = AnnotationEditRules()
            print("Rules reset.")
        elif cmd == "list":
            continue
        elif cmd == "fulltext" and len(parts) == 2:
            rules.full_text = parts[1].lower() in ("on", "true", "1", "yes")
            print(f"Full-text mode: {rules.full_text}")
        elif cmd == "rename" and len(parts) == 3:
            rules.individual[parts[1]] = parts[2]
            print(f"Staged rename: {parts[1]!r} -> {parts[2]!r}")
        elif cmd == "find" and len(parts) == 3:
            rules.find, rules.replace = parts[1], parts[2]
            print(f"Staged find/replace: {parts[1]!r} -> {parts[2]!r}")
        elif cmd == "preview":
            plan = build_plan(info["events"], rules)
            print(f"Preview: {plan['changed_events']} of {plan['total_events']} events would change")
            for change in plan["changes"]:
                print(f"  t={change['time']}  {change['old_text']!r} -> {change['new_text']!r}")
        elif cmd == "apply":
            if not rules.active():
                print("No rules staged; nothing written.")
                continue
            out_dir = Path(args.out_dir).resolve() if args.out_dir else source.parent / "saff_annotation_edits"
            destination = _unique_output_path(source, out_dir)
            result = edit_hkx(source, destination, rules)
            print(f"WROTE {destination} ({result['plan']['changed_events']} changes)")
            return 0
        else:
            print("Unknown or incomplete command.")


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Generic SAFF HKX annotation-name editor")
    sub = parser.add_subparsers(dest="command", required=True)
    for command in ("scan", "preview", "apply", "interactive"):
        p = sub.add_parser(command)
        p.add_argument("files", nargs="+", help="HKX files (LE, SE or Fallout 4)")
        p.add_argument("--rename", action="append", metavar="NAME=NEW",
                       help="individual event-name rename (repeatable)")
        p.add_argument("--find", default="", help="find text in event names")
        p.add_argument("--replace", default="", help="replacement text")
        p.add_argument("--full-text", action="store_true",
                       help="apply find/replace to complete annotation text, including payloads")
        p.add_argument("--out-dir", help="output directory for edited HKX files")
        p.add_argument("--java", help="explicit Java executable path")
    args = parser.parse_args(argv)
    return {"scan": _cmd_scan, "preview": _cmd_preview,
            "apply": _cmd_apply, "interactive": _cmd_interactive}[args.command](args)


if __name__ == "__main__":
    raise SystemExit(main())
