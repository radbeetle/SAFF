"""Strong post-conversion validation for one clip.

The checks implement the Kiss-style full finite decode, exact timing
preservation, exact packed spline equality and source/tool preservation.  They
do not impose equal-frame pairing, which belongs to a higher layer.
"""

from __future__ import annotations

import hashlib
import math
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, Iterable, List, Sequence, Tuple

from .models import CheckResult, check
from .profile import ConversionProfile, sha256_file


def decode_all_tracks(converter: Any, info: Dict[str, Any]) -> List[Any]:
    """Decode translation, rotation and scale for every track and frame."""
    return converter.decompress_spline_animation(
        bytes(info["data"]),
        info["num_tracks"],
        info["num_frames"],
        info["num_blocks"],
        info["max_frames_per_block"],
        info["mask_and_quant_size"],
        info["block_offsets"],
        info["frame_duration"],
    )


def finite_decode_checks(
    converter: Any,
    info: Dict[str, Any],
    label: str,
) -> Tuple[List[CheckResult], List[Any]]:
    results: List[CheckResult] = []
    tracks = decode_all_tracks(converter, info)
    results.append(
        check(
            f"{label}.track_count_decoded",
            len(tracks) == info["num_tracks"],
            f"decoded {len(tracks)}, expected {info['num_tracks']}",
        )
    )
    bad_channels: List[str] = []
    bad_frames: List[str] = []
    nonfinite: List[str] = []
    for index, track in enumerate(tracks):
        for attr in ("translations", "rotations", "scales"):
            values = getattr(track, attr)
            if len(values) != info["num_frames"]:
                bad_frames.append(f"track {index} {attr}: {len(values)}")
            for frame_index, frame in enumerate(values):
                for value in frame:
                    if not math.isfinite(value):
                        nonfinite.append(f"track {index} {attr} frame {frame_index}")
    results.append(check(f"{label}.all_channels_have_expected_frames", not bad_frames, "; ".join(bad_frames[:5])))
    results.append(check(f"{label}.all_values_finite", not nonfinite, "; ".join(nonfinite[:5])))
    return results, tracks


def unpacked_file_checks(
    unpacked_xml: Path,
    converter: Any,
    profile: ConversionProfile,
    expected_frames: int,
    expected_duration: float,
    expected_interval: float,
    expected_spline_data: bytes,
    duration_tolerance: float = 1e-6,
    interval_tolerance: float = 1e-6,
) -> Tuple[List[CheckResult], Dict[str, Any]]:
    """Validate unpacked FO4 HKX for one clip."""
    results: List[CheckResult] = []
    if not unpacked_xml.is_file():
        return [check("output.unpacked_xml_exists", False, str(unpacked_xml))], {}

    root = ET.parse(str(unpacked_xml)).getroot()
    results.append(
        check(
            "output.unpacked_root",
            root.tag == "hkpackfile",
            f"root tag {root.tag}",
        )
    )
    version = root.get("contentsversion", "")
    results.append(
        check(
            "output.havok_version",
            version == profile.target_havok_version,
            f"expected {profile.target_havok_version}, got {version}",
        )
    )

    info = converter.parse_fo4_packfile_animation(str(unpacked_xml))
    if not info:
        return results + [check("output.parse", False, "no animation parsed")], {}
    results.append(check("output.parse", True))

    results.append(
        check(
            "output.track_count",
            info["num_tracks"] == profile.expected_target_track_count,
            f"expected {profile.expected_target_track_count}, got {info['num_tracks']}",
        )
    )
    results.append(
        check(
            "output.frame_count",
            info["num_frames"] == expected_frames,
            f"expected {expected_frames}, got {info['num_frames']}",
        )
    )
    results.append(
        check(
            "output.duration",
            math.isfinite(info["duration"]) and abs(info["duration"] - expected_duration) <= duration_tolerance,
            f"expected {expected_duration}, got {info['duration']}",
        )
    )
    results.append(
        check(
            "output.frame_interval",
            math.isfinite(info["frame_duration"]) and abs(info["frame_duration"] - expected_interval) <= interval_tolerance,
            f"expected {expected_interval}, got {info['frame_duration']}",
        )
    )
    results.append(
        check(
            "output.interval_finite",
            math.isfinite(info["frame_duration"]) and info["frame_duration"] > 0,
            f"frame_duration={info['frame_duration']}",
        )
    )

    decode_results, _tracks = finite_decode_checks(converter, info, "output")
    results.extend(decode_results)

    actual_data = bytes(info["data"])
    results.append(
        check(
            "output.spline_data_preserved_by_pack_unpack",
            actual_data == expected_spline_data,
            f"intermediate {len(expected_spline_data)} bytes, output {len(actual_data)} bytes",
        )
    )

    # Block consistency: offsets strictly increasing within data length and
    # block count consistent with frame count and max frames per block.
    offsets = list(info["block_offsets"])
    blocks = info["num_blocks"]
    offsets_ok = len(offsets) == blocks and all(
        0 <= offsets[i] < len(actual_data) for i in range(blocks)
    ) and all(offsets[i] < offsets[i + 1] for i in range(len(offsets) - 1))
    results.append(check("output.block_offsets_consistent", offsets_ok, f"blocks={blocks}, offsets={offsets[:8]}"))
    # Contiguous spline blocks share one endpoint.
    expected_blocks = max(1, math.ceil((expected_frames - 1) / max(1, info["max_frames_per_block"] - 1)))
    results.append(
        check(
            "output.block_count_consistent",
            blocks == expected_blocks,
            f"expected {expected_blocks}, got {blocks}",
        )
    )

    timing = {
        "frames": info["num_frames"],
        "duration": info["duration"],
        "frame_interval": info["frame_duration"],
        "blocks": blocks,
        "block_offsets": offsets,
        "tracks": info["num_tracks"],
        "havok_version": version,
    }
    return results, timing


def preservation_checks(
    source_before: Dict[str, str],
    source_after: Dict[str, str],
    tool_hashes_before: Dict[str, str],
    tool_hashes_after: Dict[str, str],
) -> List[CheckResult]:
    return [
        check("source.preserved", source_before == source_after, f"before {source_before}, after {source_after}"),
        check(
            "tools.preserved",
            tool_hashes_before == tool_hashes_after,
            f"before {len(tool_hashes_before)} entries, after {len(tool_hashes_after)} entries",
        ),
    ]


def output_file_checks(packed_hkx: Path, expected_hash: str) -> Tuple[List[CheckResult], str]:
    if not packed_hkx.is_file():
        return [check("output.hkx_exists", False, str(packed_hkx))], ""
    actual = sha256_file(packed_hkx)
    return [check("output.hash_recorded", True, actual)], actual


def hash_record(path: Path) -> Dict[str, str]:
    return {"path": str(path), "sha256": sha256_file(path)} if path.is_file() else {}
