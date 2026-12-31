"""Independent MB2 audit rejects missing stores, false operands and rereads."""
from collections import Counter
from pathlib import Path
import struct
import sys
import unittest

from unicorn import Uc, UC_ARCH_ARM, UC_MODE_ARM, UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE
from unicorn import arm_const as arm

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import arm_init as ai
import audit_xnu_arm_init as audit
import audit_xnu_vm_mem as host
import build_kernel_mmu_probe as mm
import vm_mem_diagnostic as md
from test_xnu_exception import clang_path


class DiagnosticAuditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.page = md.assemble_pages(clang_path())[2]

    def observed_failure(self):
        trace = host.Trace("cache colors 64", diagnostic=md)
        m = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        for va in (ai.REPORT, md.STATE & ~4095, 0x80435000, 0x80436000):
            m.mem_map(va, 4096)
        m.mem_write(ai.REPORT, self.page)
        for va, val in ((md.GEOMETRY, 64), (md.COLOR_MASK, 63), (md.REFILL, 256)):
            m.mem_write(va, struct.pack("<I", val))
        pc_now = [0]
        counts = Counter()
        names = {f"r{i}": getattr(arm, f"UC_ARM_REG_R{i}") for i in range(13)}
        reg = lambda key: m.reg_read(names[key])

        def code(uc, pc, size, data):
            pc_now[0] = pc
            counts[pc] += 1
            if pc in md.LINK_COMPARE:
                trace.on_pc(uc, pc, reg, None, None, None, None)

        m.hook_add(UC_HOOK_CODE, code)
        m.hook_add(UC_HOOK_MEM_WRITE,
                   lambda uc, access, va, size, value, data: trace.write(pc_now[0], va, size, value))
        m.hook_add(UC_HOOK_MEM_READ,
                   lambda uc, access, va, size, value, data: trace.read(pc_now[0], va, size))
        m.reg_write(arm.UC_ARM_REG_CPSR, 0x193)
        # Execute the real 41-word clear, stopping before its input checks.
        m.emu_start(md.ENTER, md.ENTER+0x20)
        legacy = list(md.FIXED[:31])
        legacy[0:2] = [79, 3]
        legacy[3:5], legacy[28:31] = [0x803E6F40, 0x803E6E80], [0, 1, 0]
        legacy[17:25], legacy[26:28] = [0]*8, [0, 0]
        m.mem_write(md.STATE, struct.pack("<31I", *legacy))
        trace.cache_snapshot = dict(geometry=64, mask=63, refill=256)
        m.reg_write(arm.UC_ARM_REG_LR, ai.REPORT+0xFF0)
        m.emu_start(ai.REPORT+0x110, ai.REPORT+0xFF0)
        for register, val in ((arm.UC_ARM_REG_R0, 0x80435B74),
                              (arm.UC_ARM_REG_R2, md.QUEUE),
                              (arm.UC_ARM_REG_R3, 1),
                              (arm.UC_ARM_REG_R5, md.ARRAY)):
            m.reg_write(register, val)
        m.emu_start(next(pc for pc, off in md.LINK_COMPARE.items() if off == 0),
                    ai.REPORT+0xF00)
        words = struct.unpack("<41I", m.mem_read(md.STATE, 164))
        return trace, counts, words

    def test_actual_capture_is_checked_against_live_operands_and_each_store(self):
        trace, counts, words = self.observed_failure()
        self.assertTrue(all(trace.diagnostic_checks(counts, words, [0, 1, 2, 3]).values()))
        for index in range(31, 41):
            with self.subTest(index=index):
                bad = list(words)
                bad[index] ^= 1
                self.assertFalse(trace.diagnostic_checks(counts, bad, [0, 1, 2, 3])[
                    "diagnostic_words_match_live"])
        original = trace.diagnostic_stores.copy()
        for i in range(len(original)):
            trace.diagnostic_stores = original[:i]+original[i+1:]
            self.assertFalse(trace.diagnostic_checks(counts, words, [0, 1, 2, 3])[
                "diagnostic_exact_write_sequence"])
        trace.diagnostic_stores = original
        trace.diagnostic_stores[-2:] = trace.diagnostic_stores[-2:][::-1]
        self.assertFalse(trace.diagnostic_checks(counts, words, [0, 1, 2, 3])[
            "diagnostic_exact_write_sequence"])

    def test_descriptor_reread_and_continuation_fail_the_independent_audit(self):
        trace, counts, words = self.observed_failure()
        trace.read(ai.REPORT+0x180, md.ARRAY, 4)
        self.assertFalse(trace.diagnostic_checks(counts, words, [0, 1, 2, 3])[
            "diagnostic_only_three_original_global_reads"])
        counts[md.PAGES+4] = 1
        self.assertFalse(trace.diagnostic_checks(counts, words, [0, 1, 2, 3])[
            "diagnostic_failure_stays_rejected"])

    def test_raster_draws_the_last_diagnostic_row_without_extending_the_clear(self):
        vectors = bytearray(ai.PAGE)
        vectors[0x800+ord("A")-32] = 1
        vectors[0x848] = 0x80
        lines = [""]*41+["A"]
        pixels = audit.raster(lines, vectors, diagnostic=True)
        self.assertEqual(len(pixels), 832*2160)
        for dy in (0, 1):
            start = (16+41*19+dy)*2160+48
            self.assertEqual(pixels[start:start+6], b"\xff"*6)
        for wrong in (lines[:-1], lines+[""], ["A"]*32):
            with self.assertRaises(ValueError):
                audit.raster(wrong, vectors, diagnostic=True)
        with self.assertRaises(ValueError):
            audit.raster(lines, vectors)

    def test_diagnostic_font_covers_all_rows_and_preserves_the_legacy_vector(self):
        defs = {"XNU_ARM_INIT": 1, "XNU_DGT_PROVIDER": 1}
        baseline = mm.assemble(clang_path(), defs, mm.EXCEPTION_SOURCE, b".text.aries_xnu_exception")
        vectors = mm.assemble(clang_path(), {**defs, "XNU_VM_MEM_DIAG": 1},
                              mm.EXCEPTION_SOURCE, b".text.aries_xnu_exception")
        expected = bytearray(baseline)
        expected[0x800+ord("Y")-32] = 37
        expected[0x840+37*8:0x848+37*8] = bytes.fromhex("4242241818181800")
        self.assertEqual(vectors, expected)
        for char in set(md.TITLE+"".join(md.FIELDS)+"0123456789ABCDEF:") - {" "}:
            glyph = vectors[0x800+ord(char)-32]
            self.assertTrue(0 < glyph < 40, char)
            self.assertTrue(any(vectors[0x840+8*glyph:0x848+8*glyph]), char)
