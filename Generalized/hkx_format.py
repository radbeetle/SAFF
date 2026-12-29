"""Binary Havok packfile header identification for Skyrim LE/SE input.

The pinned hkxc decoder (serde-hkx 2.0.0) accepts both 32-bit (Skyrim LE) and
64-bit (Skyrim SE) packfiles and emits identical packfile XML for the same
animation payload.  This module reads only the fixed binary header fields so
inspection details and diagnostic manifests can record which source format was
detected.  It never guesses from filenames, file sizes, folders or hashes.

Verified header layout (all little-endian fields):

    0x00  magic[0]                 0x57E0E057 (packfile magic)
    0x04  magic[1]                 0x10C0C010 (constant second header word)
    0x08  userTag                  observed 0
    0x0C  fileVersion              8 = hk_2010.2.0-r1, 11 = hk_2014.1.0-r1
    0x10  layoutRules[4]           byte 0 = pointer width (4 or 8 bytes)
                                   byte 1 = endian flag (1 = little-endian)
                                   bytes 2..3 = padding/base-class flags (0, 1)
    0x14  numSections
    0x18  contentsSectionIndex
    0x1C  contentsSectionOffset
    0x20  contentsClassNameSectionIndex
    0x24  contentsClassNameSectionOffset
    0x28  contentsVersion[16]      NUL-terminated ASCII version string
    0x38  flags
    0x3C  maxpredicate / predicateArraySizePlusPadding

The field offsets and names match the bundled HKXPack `hkPackfileHeader`
schema and were checked against genuine Skyrim LE (32-bit) files, genuine
Skyrim SE (64-bit) files, vanilla Fallout 4 (hk_2014.1.0-r1, 64-bit) outputs
and hkxc `-v win32` / `-v amd64` round-trip conversions.  Earlier research
guessed the pointer-size field at offset 0x0C; the actual pointer-size byte is
layoutRules[0] at offset 0x10.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

PACKFILE_MAGIC = 0x57E0E057
PACKFILE_MAGIC_SECOND = 0x10C0C010
HEADER_SIZE = 0x40
LAYOUT_RULES_OFFSET = 0x10
FILE_VERSION_OFFSET = 0x0C
CONTENTS_VERSION_OFFSET = 0x28
CONTENTS_VERSION_LENGTH = 16

SKYRIM_LE_VERSION = "hk_2010.2.0-r1"
SKYRIM_SE_VERSION = "hk_2010.2.0-r1"
FO4_VERSION = "hk_2014.1.0-r1"

FORMAT_LABELS = {
    "skyrim_le": "Skyrim Legendary Edition (LE) — 32-bit HKX (win32)",
    "skyrim_se": "Skyrim Special Edition (SE) — 64-bit HKX (amd64)",
    "fallout4": "Fallout 4 — 64-bit HKX (hk_2014.1.0-r1)",
    "unsupported": "Unsupported Havok packfile format or version",
    "malformed": "Malformed or unreadable HKX file",
    "unknown": "Unknown HKX format",
}


@dataclass(frozen=True)
class HkxFormatInfo:
    """Result of binary packfile header inspection."""

    readable: bool = False
    magic: Optional[str] = None
    magic_valid: bool = False
    file_version: Optional[int] = None
    layout_rules: List[int] = None  # type: ignore[assignment]
    pointer_size: Optional[int] = None
    endianness: Optional[str] = None
    little_endian: Optional[bool] = None
    contents_version: Optional[str] = None
    format_id: str = "unknown"
    label: str = FORMAT_LABELS["unknown"]
    platform: Optional[str] = None
    error: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _empty(**kwargs: Any) -> HkxFormatInfo:
    data = dict(
        readable=False,
        magic=None,
        magic_valid=False,
        file_version=None,
        layout_rules=[],
        pointer_size=None,
        endianness=None,
        little_endian=None,
        contents_version=None,
        format_id="unknown",
        label=FORMAT_LABELS["unknown"],
        platform=None,
        error=None,
    )
    data.update(kwargs)
    return HkxFormatInfo(**data)


def parse_header(header: bytes) -> HkxFormatInfo:
    """Classify a raw HKX header (at least 0x40 bytes)."""
    if len(header) < HEADER_SIZE:
        return _empty(
            format_id="malformed",
            label=FORMAT_LABELS["malformed"],
            error=f"file shorter than {HEADER_SIZE}-byte Havok packfile header",
        )
    magic = int.from_bytes(header[0:4], "little")
    magic_second = int.from_bytes(header[4:8], "little")
    if magic != PACKFILE_MAGIC:
        return _empty(
            magic=f"0x{magic:08X}",
            format_id="malformed",
            label=FORMAT_LABELS["malformed"],
            error=f"not a Havok packfile: expected magic 0x{PACKFILE_MAGIC:08X}, found 0x{magic:08X}",
        )
    magic_valid = magic_second == PACKFILE_MAGIC_SECOND
    file_version = int.from_bytes(header[FILE_VERSION_OFFSET:FILE_VERSION_OFFSET + 4], "little")
    layout_rules = list(header[LAYOUT_RULES_OFFSET:LAYOUT_RULES_OFFSET + 4])
    pointer_size = layout_rules[0] if layout_rules[0] in (4, 8) else None
    little_flag = layout_rules[1]
    little_endian = True if little_flag == 1 else False if little_flag == 0 else None
    endianness = "little" if little_endian else "big" if little_endian is False else None
    raw_version = header[CONTENTS_VERSION_OFFSET:CONTENTS_VERSION_OFFSET + CONTENTS_VERSION_LENGTH]
    contents_version = raw_version.split(b"\x00", 1)[0].decode("ascii", errors="replace")
    base = dict(
        readable=True,
        magic=f"0x{magic:08X}",
        magic_valid=magic_valid,
        file_version=file_version,
        layout_rules=layout_rules,
        pointer_size=pointer_size,
        endianness=endianness,
        little_endian=little_endian,
        contents_version=contents_version,
    )
    if pointer_size is None or little_endian is None:
        return _empty(
            **base,
            format_id="unsupported",
            label=FORMAT_LABELS["unsupported"],
            error=(
                "unsupported packfile layout rules: "
                f"pointer_size={layout_rules[0]}, endian_flag={layout_rules[1]}"
            ),
        )
    platform = "win32" if pointer_size == 4 else "amd64"
    if contents_version == SKYRIM_LE_VERSION:
        if pointer_size == 4 and little_endian:
            return _empty(
                **base,
                format_id="skyrim_le",
                label=FORMAT_LABELS["skyrim_le"],
                platform=platform,
            )
        if pointer_size == 8 and little_endian:
            return _empty(
                **base,
                format_id="skyrim_se",
                label=FORMAT_LABELS["skyrim_se"],
                platform=platform,
            )
    if contents_version == FO4_VERSION and pointer_size == 8 and little_endian:
        return _empty(
            **base,
            format_id="fallout4",
            label=FORMAT_LABELS["fallout4"],
            platform=platform,
        )
    return _empty(
        **base,
        format_id="unsupported",
        label=FORMAT_LABELS["unsupported"],
        platform=platform,
        error=(
            f"unsupported contentsversion/layout combination: "
            f"version={contents_version!r}, pointer_size={pointer_size}, endianness={endianness}"
        ),
    )


def detect_hkx_format(path: Path | str) -> HkxFormatInfo:
    """Read only the fixed packfile header and classify the source format."""
    candidate = Path(path)
    try:
        with candidate.open("rb") as handle:
            header = handle.read(HEADER_SIZE)
    except OSError as exc:
        return _empty(
            format_id="malformed",
            label=FORMAT_LABELS["malformed"],
            error=f"cannot read file header: {exc}",
        )
    return parse_header(header)


__all__ = [
    "PACKFILE_MAGIC",
    "PACKFILE_MAGIC_SECOND",
    "HEADER_SIZE",
    "FORMAT_LABELS",
    "HkxFormatInfo",
    "parse_header",
    "detect_hkx_format",
]
