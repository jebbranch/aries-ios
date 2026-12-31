"""Firmware-independent checks of the AI1 host oracle."""
from pathlib import Path
import sys
import unittest

from capstone import CS_ARCH_ARM, CS_MODE_THUMB, Cs

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import audit_xnu_arm_init as audit
import arm_init as ai


class ArmInitAuditTests(unittest.TestCase):
    def test_shadow_changes_only_signature_private_token_and_both_pointers(self):
        page = bytes(range(256))*16
        expected = audit.expected_shadow(page)
        self.assertEqual(len(expected), ai.PAGE)
        self.assertEqual(expected[:128], page[:128])
        self.assertEqual(expected[128:136], b"XSOMNNUR")
        self.assertEqual(expected[136:144], page[136:144])
        self.assertEqual(expected[144:160], bytes.fromhex("fecaa151")*4)
        self.assertEqual(expected[160:0x25c], page[160:0x25c])
        self.assertEqual(expected[0x25c:0x264], bytes.fromhex("00903e84985c3d84"))
        self.assertEqual(expected[0x264:], page[0x264:])
        with self.assertRaises(ValueError):
            audit.expected_shadow(page[:-1])

    def test_raster_offsets_and_unknown_glyph_rejection(self):
        page = bytearray(ai.PAGE)
        page[0x800+ord("A")-32] = 1
        page[0x848] = 0x80
        lines = [" A"]+[""]*30+["A"]
        actual = audit.raster(lines, page)
        expected = bytearray(640*2160)
        for row, x in [(16, 102), (16+31*19, 48)]:
            for dy in (0, 1):
                start = (row+dy)*2160+x
                expected[start:start+6] = bytes([255])*6
        self.assertEqual(actual, expected)
        for bad in (lines[:-1], lines+[""], ["A"*32]*32, ["B"]*32, ["\0"]*32):
            with self.assertRaises(ValueError):
                audit.raster(bad, page)

    def test_trace_branches_skip_exact_thumb_blocks(self):
        thumb = Cs(CS_ARCH_ARM, CS_MODE_THUMB)
        self.assertEqual(len(audit.IT_BRANCHES), 7)
        for pc, orig, replacement in audit.IT_BRANCHES:
            first = next(thumb.disasm(bytes.fromhex(orig), pc))
            branch = next(thumb.disasm(bytes.fromhex(replacement), pc))
            self.assertEqual((first.mnemonic, first.op_str, branch.mnemonic),
                             ("ittt", "lo", "bhs") if pc == 0x800d8b98 else ("itt", "ne", "beq"))
            self.assertEqual(branch.op_str, f"#{pc + (8 if pc == 0x80009034 else 10):#x}")

    def test_failures_are_explicit_and_image_identity_is_checked_first(self):
        self.assertEqual(set(audit.VARIANTS[5:]) - set(audit.ERRORS),
                         {"vm rejection", "short input", "zero input"})
        with self.assertRaisesRegex(ValueError, "unknown AI1"):
            audit.replay(b"", {}, "unknown")
        with self.assertRaisesRegex(ValueError, "identity"):
            audit.replay(b"", {"image_sha256": "changed"})
