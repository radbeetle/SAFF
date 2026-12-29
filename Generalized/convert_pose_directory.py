"""Command-line entry point for the standalone NAF static pose converter."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from xml.etree.ElementTree import ParseError

from .pose_directory import (
    NAMED_PROFILE,
    REVIEWED_PROFILE,
    PoseDirectoryConfig,
    convert_pose_directory,
    report_json,
)


def _alias(text: str) -> tuple[str, str]:
    source, sep, stem = text.rpartition("=")
    if not sep or not source or not stem.strip():
        raise argparse.ArgumentTypeError("Use SOURCE/FILE.hkx=AliasStem")
    return source, stem


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Convert compatible Skyrim static HKXs to one selectable NAF position each.",
    )
    parser.add_argument("--source", type=Path, required=True, help="Source pose directory")
    parser.add_argument("--output", type=Path, required=True, help="New output directory; Data is the MO2 root")
    parser.add_argument("--prefix", required=True, help="Common pack folder and NAF ID prefix")
    parser.add_argument("--profile", choices=(REVIEWED_PROFILE, NAMED_PROFILE), default=REVIEWED_PROFILE)
    parser.add_argument("--recursive", action="store_true", help="Scan subdirectories")
    parser.add_argument("--tag", dest="tags", action="append", default=[], help="Common tag; repeat as needed")
    parser.add_argument("--folder-tags", action="store_true", help="Tag poses with their sanitized parent folders")
    parser.add_argument("--folder-qualified", action="store_true", help="Include the relative parent folders in IDs")
    parser.add_argument("--alias", dest="aliases", type=_alias, action="append", default=[],
                        help="Replace a source's filename stem, e.g. Poses/Sit.hkx=ChairSit; repeat as needed")
    parser.add_argument("--normalize-one-frame", action="store_true",
                        help="Opt in to reviewed experimental one-frame static holds")
    parser.add_argument("--dry-run", action="store_true", help="Inspect and plan without conversion or publication")
    parser.add_argument("--work", type=Path, help="New directory in which to retain job files and logs")
    options = parser.parse_args(argv)
    args = vars(options)
    args["tags"] = tuple(args["tags"])
    args["aliases"] = tuple(args["aliases"])
    try:
        report = convert_pose_directory(PoseDirectoryConfig(**args))
    except (OSError, RuntimeError, ValueError, ParseError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    sys.stdout.write(report_json(report))
    return 0 if report["status"] in {"planned", "published"} else 2


if __name__ == "__main__":
    raise SystemExit(main())
