"""Synthetic ESP / IDLE generation tests (no private plugins or game data)."""
from __future__ import annotations

import struct
import tempfile
import unittest
from pathlib import Path

from Generalized.esp_tools import EspPlan, build_esp, infer_gnam, parse_esp, record_esl_flag


def _hkx(root: Path, rel: str, content: bytes = b"hkx") -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


class EspBuilderTests(unittest.TestCase):
    def test_create_update_backup_and_duplicate_skips(self):
        with tempfile.TemporaryDirectory(prefix="saff-esp-") as tmp:
            base = Path(tmp)
            a = _hkx(base, "Data/Meshes/Actors/Foo.hkx", b"foo")
            b = _hkx(base, "Data/Meshes/Actors/Bar.hkx", b"bar")
            c = _hkx(base, "Data/Meshes/Actors/Baz.hkx", b"baz")
            esp = base / "Update.esp"
            first = build_esp(EspPlan([a, b], esp, True, False))
            self.assertTrue(first.success, first.errors)
            original = esp.read_bytes()
            parsed = parse_esp(esp)
            self.assertEqual([r["form_id"] for r in parsed["idle_records"]], [0x01000800, 0x01000801])
            self.assertEqual([r["edid"] for r in parsed["idle_records"]], ["IDLE_Foo", "IDLE_Bar"])

            second = build_esp(EspPlan([c], esp, False, False))
            self.assertTrue(second.success, second.errors)
            self.assertEqual([x["form_id"] for x in second.created], ["01000802"])
            self.assertEqual(Path(second.backup_path).read_bytes(), original)
            after = parse_esp(esp)
            self.assertEqual([r["edid"] for r in after["idle_records"]],
                             ["IDLE_Foo", "IDLE_Bar", "IDLE_Baz"])

            repeat = build_esp(EspPlan([a, b, c], esp, False, False))
            self.assertTrue(repeat.success, repeat.errors)
            self.assertEqual(repeat.created, [])
            self.assertEqual(len(repeat.skipped_duplicates), 3)

    def test_staging_and_gnam_prefix(self):
        with tempfile.TemporaryDirectory(prefix="saff-esp-stage-") as tmp:
            base = Path(tmp)
            src = _hkx(base, "converted/Foo.hkx", b"foo")
            meshes = base / "Data" / "Meshes"
            esp = base / "Stage.esp"
            result = build_esp(EspPlan([src], esp, True, False, meshes, True))
            self.assertTrue(result.success, result.errors)
            staged = meshes / "Foo.hkx"
            self.assertEqual(staged.read_bytes(), b"foo")
            self.assertEqual(parse_esp(esp)["idle_records"][0]["gnam"], r"Foo.hkx")
            self.assertEqual(infer_gnam(src, meshes, "Custom", staged=True), r"Custom\Foo.hkx")

    def test_esl_flag_and_compaction_refusal(self):
        with tempfile.TemporaryDirectory(prefix="saff-esp-esl-") as tmp:
            base = Path(tmp)
            a = _hkx(base, "Data/Meshes/Actors/A.hkx")
            esp = base / "Light.esp"
            self.assertTrue(build_esp(EspPlan([a], esp, True, True)).success)
            self.assertEqual(parse_esp(esp)["header_flags"] & 0x200, 0x200)
            raw = bytearray(esp.read_bytes())
            parsed = parse_esp(esp)
            struct.pack_into("<I", raw, parsed["idle_records"][0]["offset"] + 12, 0x01001234)
            esp.write_bytes(bytes(raw))
            refused = record_esl_flag(esp, True)
            self.assertFalse(refused["ok"])
            self.assertIn("next safe local object id", refused["reason"].lower())

    def test_malformed_plugin_is_rejected(self):
        with tempfile.TemporaryDirectory(prefix="saff-esp-bad-") as tmp:
            bad = Path(tmp) / "Bad.esp"
            bad.write_bytes(b"TES4" + struct.pack("<I", 999) + b"\x00" * 40)
            with self.assertRaises(ValueError):
                parse_esp(bad)


if __name__ == "__main__":
    unittest.main()
