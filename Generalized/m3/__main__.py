"""Convert an admitted HKX and write the asset plus a framework-neutral manifest."""
import argparse
from pathlib import Path
from ..clip_job import run_clip, write_result
from ..profile import INTERNAL_STANDARD_TARGET, TARGET_CHOICES, default_profile


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input",type=Path)
    parser.add_argument("output_directory",type=Path)
    parser.add_argument(
        "--target",
        choices=TARGET_CHOICES,
        default=INTERNAL_STANDARD_TARGET,
        help="Output layout: vanilla Fallout 4 Standard95 (the only public target).",
    )
    args=parser.parse_args()
    profile=default_profile(args.target)
    manifest=args.output_directory/(args.input.stem+".json")
    if manifest.exists() or manifest.with_suffix(".hkx").exists():
        parser.error("Choose a fresh output directory")
    result=run_clip(args.input,args.output_directory,profile)
    write_result(result,manifest)
    print(manifest)
    for msg in result.warnings+result.errors:
        print(msg)
    return 0 if result.success else 1


if __name__=="__main__":
    raise SystemExit(main())
