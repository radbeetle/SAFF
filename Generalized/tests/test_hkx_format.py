"""Binary HKX header classification tests (synthetic headers + public fixtures)."""
from __future__ import annotations

import struct
import tempfile
import unittest
from pathlib import Path

from Generalized.hkx_format import PACKFILE_MAGIC, detect_hkx_format, parse_header
from Generalized.tests._public import fixture


def _header(*, magic=PACKFILE_MAGIC, file_version=8, layout_rules=(4, 1, 0, 1),
            version=b"hk_2010.2.0-r1") -> bytes:
    header = bytearray(0x40)
    struct.pack_into("<I", header, 0x00, magic)
    struct.pack_into("<I", header, 0x04, 0x10C0C010)
    struct.pack_into("<I", header, 0x0C, file_version)
    header[0x10:0x14] = bytes(layout_rules)
    struct.pack_into("<I", header, 0x14, 3)
    struct.pack_into("<I", header, 0x18, 2)
    header[0x28:0x28 + min(16, len(version))] = version[:16]
    return bytes(header)


class HkxFormatTests(unittest.TestCase):
    def test_classifies_le_se_and_fo4_headers(self):
        le = parse_header(_header(layout_rules=(4, 1, 0, 1)))
        self.assertEqual(le.format_id, "skyrim_le")
        self.assertEqual(le.platform, "win32")
        self.assertEqual(le.pointer_size, 4)
        se = parse_header(_header(layout_rules=(8, 1, 0, 1)))
        self.assertEqual(se.format_id, "skyrim_se")
        self.assertEqual(se.platform, "amd64")
        fo4 = parse_header(_header(file_version=11, layout_rules=(8, 1, 0, 1),
                                   version=b"hk_2014.1.0-r1"))
        self.assertEqual(fo4.format_id, "fallout4")
        self.assertEqual(fo4.contents_version, "hk_2014.1.0-r1")

    def test_rejects_unsupported_and_malformed_headers(self):
        self.assertEqual(parse_header(_header(version=b"hk_9999.9.9-r9")).format_id, "unsupported")
        self.assertEqual(parse_header(_header(layout_rules=(16, 1, 0, 1))).format_id, "unsupported")
        self.assertEqual(parse_header(_header(layout_rules=(4, 0, 0, 1))).format_id, "unsupported")
        self.assertEqual(parse_header(_header(magic=0x12345678)).format_id, "malformed")
        self.assertEqual(parse_header(b"\x57\xe0\xe0\x57").format_id, "malformed")

    def test_detect_hkx_format_on_committed_fixtures(self):
        le = detect_hkx_format(fixture("le_anon97_rich"))
        se = detect_hkx_format(fixture("se_named99_rich"))
        self.assertEqual(le.format_id, "skyrim_le")
        self.assertEqual(se.format_id, "skyrim_se")

    def test_detect_hkx_format_handles_short_file(self):
        with tempfile.TemporaryDirectory(prefix="saff-format-") as temp:
            path = Path(temp) / "short.hkx"
            path.write_bytes(b"not a packfile")
            self.assertEqual(detect_hkx_format(path).format_id, "malformed")


if __name__ == "__main__":
    unittest.main()
