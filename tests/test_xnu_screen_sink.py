"""Firmware-free SL1 probes exercise the same ARM code as the final image."""
from pathlib import Path
import struct
import sys
import unittest

from unicorn import Uc, UC_ARCH_ARM, UC_MODE_ARM, UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from unicorn import arm_const as a

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/"tools"))
from test_xnu_exception import clang_path
from test_xnu_printf_readiness import ControllerFixture
import audit_xnu_printf_readiness as rf
import early_log as log
import fiq_window as fw
import printf_log as plog
import printf_readiness as rd
import screen_sink as sl


class SinkFixture(ControllerFixture):
    """The CPU/FP and VM samples are fixed model inputs. Framebuffer starts dirty."""
    def __init__(self, pages, fault=None):
        super().__init__(pages[2])
        self.fault = fault
        self.meta = sl.manifest(*pages)
        self.uc.mem_write(log.VA, pages[1])
        self.uc.mem_map(0x90000000, 0x2A2000)
        self.uc.mem_write(0x90000000, b"\xA7"*0x2A2000)
        self.uc.mem_write(plog.VERSION, plog.VERSION_BYTES)
        self.put(fw.GATE, fw.ARMED)
        self.chars = []
        self.calls = []
        self.touched = False
        if fault == "dirty":
            self.put(sl.DATA+4092, 42)
        if fault == "stale":
            self.put(sl.RESULT+16, sl.DONE)
        if fault == "input":
            self.uc.mem_write(plog.VERSION+4, b"\n")
        if fault == "nul":
            self.uc.mem_write(plog.VERSION+103, b"X")

    def _code(self, m, pc, size, data):
        if pc in sl.MPIDR_PCS:
            m.reg_write(a.UC_ARM_REG_R1 if pc == sl.MPIDR_PCS[1] else a.UC_ARM_REG_R0, 0x80000000)
            m.reg_write(a.UC_ARM_REG_PC, pc+4)
            return
        if pc in (log.INIT, log.PUTC, log.FLUSH):
            self.calls.append(pc)
            if pc == log.PUTC:
                self.chars.append(m.reg_read(a.UC_ARM_REG_R0))
            if pc == self.fault:
                m.reg_write(a.UC_ARM_REG_PC, m.reg_read(a.UC_ARM_REG_LR))
                self.touched = True
                return
        if pc == self.meta["calls"][2]:
            if self.fault == "text":
                m.mem_write(sl.DATA+0x100+73, b"\x00")
            if self.fault == "newline":
                m.mem_write(sl.DATA+0x100+72, b"X")
            if self.fault == "snapshot":
                self.put(rd.STATE+12, 1)
            if self.fault == "canary":
                self.put(self.SP-68, 7)
            if self.fault == "sent":
                self.put(sl.RESULT+4, 102)
        if self.fault == "predraw" and pc == self.meta["calls"][2]-40:
            self.put(sl.DATA+0x18, 2)
        if pc == self.meta["calls"][0]+4 and self.fault == "gate":
            self.put(sl.GATE, 0)
        if pc == self.meta["calls"][2]+4 and self.fault == "magic":
            self.put(sl.DATA, 0)
        super()._code(m, pc, size, data)

    def execute(self):
        self.uc.emu_start(rd.ENTRY, 0, count=600000)
        if not self.stopped:
            raise AssertionError("SL1 failed to return")
        return struct.unpack("<5I", self.uc.mem_read(sl.RESULT, 20))


class ScreenSinkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not clang_path():
            raise unittest.SkipTest("clang required")
        cls.pages = sl.assemble_pages(clang_path())
        cls.details = sl.manifest(*cls.pages)

    def test_templates_fit_and_contain_no_version_or_old_marker(self):
        observer, logger, page = self.pages
        self.assertEqual(page[:0x800], sl.templates())
        self.assertEqual([len(v) for v in sl.BODY], [72, 31])
        self.assertNotIn(sl.VERSION, b"".join(self.pages))
        self.assertNotIn(rd.MARKER.encode(), b"".join(self.pages))
        self.assertEqual(len(sl.FIELDS), 39)
        self.assertEqual(sl.FIELDS[-1], ("COMMIT", fw.RECORD+8))
        self.assertEqual([sl.row_y(i) for i in (0, 1, 39)], [0, 96, 704])
        for i, (key, va) in enumerate(sl.FIELDS, 1):
            self.assertEqual(struct.unpack_from("<3I", page, 0x500+12*i), (rd.VA+32*i, va, 8))
            self.assertTrue(page[32*i:].startswith((key+":").encode()))
        self.assertEqual(self.details["page_hashes"][hex(log.VA)], sl.sha(logger))

    def test_damaged_titles_table_metadata_and_abi_are_rejected(self):
        for index, pos in ((0, 0xF04), (0, 0xF60), (1, 0xF0C), (1, 0x900),
                           (2, 0), (2, 0x500), (2, 0x6D4), (2, 0x700), (2, 0xEA4), (2, 0xB00)):
            with self.subTest(index=index, pos=hex(pos)):
                pages = list(self.pages)
                blob = bytearray(pages[index])
                blob[pos] ^= 1
                pages[index] = bytes(blob)
                with self.assertRaises(ValueError):
                    sl.manifest(*pages)

    def test_all_22_old_guard_failures_return_without_touching_sink(self):
        meta = rd.manifest(rd.build(clang_path()))
        for error in range(1, 23):
            with self.subTest(error=error):
                f = ControllerFixture(self.pages[2], error)
                state = f.run()
                self.assertTrue(f.stopped)
                expected = rf.expected_state(f.inputs, error, meta)
                self.assertEqual(state, expected)
                self.assertEqual(f.writes, f.stack_writes()+rf.expected_data_writes(expected, error))
                self.assertNotIn(sl.SINK, f.trace)
                self.assertEqual(rf.comparable(f.before), rf.comparable(rf.context(f.uc, f.RETURN)))

    def test_isolated_transcript_draw_and_exact_initialized_page(self):
        f = SinkFixture(self.pages)
        self.assertEqual(f.execute(), (6, 103, 103, 0, sl.DONE))
        self.assertEqual(bytes(f.chars), sl.VERSION)
        self.assertEqual(f.calls, [log.INIT]+[log.PUTC]*103+[log.FLUSH])
        self.assertEqual(rf.comparable(f.before), rf.comparable(rf.context(f.uc, f.RETURN)))
        self.assertEqual(rf.word(f.uc, sl.GATE), fw.ARMED)
        self.assertEqual(rf.word(f.uc, rd.STATE+0x38), rd.DONE)
        body = sl.BODY[0]+b"\0"+sl.BODY[1]
        page = bytearray(4096)
        page[:40] = struct.pack("<10I", sl.MAGIC, 0, 1, 31, 103, 1, 2, 0, 0, 0)
        page[0x100:0x100+len(body)] = body
        self.assertEqual(f.uc.mem_read(sl.DATA, 4096), page)
        writes = [(p, s, v) for p, s, v in f.writes if sl.DATA <= p < sl.DATA+4096]
        self.assertEqual(writes[:1025], [(sl.DATA+4*i, 4, 0) for i in range(1024)]+[(sl.DATA, 4, sl.MAGIC)])
        pixels = [p for p, s, v in f.writes if p >= 0x90000000]
        # The renderer writes a complete 10x16 glyph before moving right.
        addresses = [0x90000000+2160*(y+row)+col*30+off for y in (32, 56)
                     for col in range(72) for row in range(16) for off in range(30)]
        self.assertEqual(pixels, addresses)
        self.assertEqual(len(set(pixels)), 2*2160*16)
        self.assertEqual(min(p for p, s, v in f.writes), f.SP-296)
        self.assertFalse(any(p < f.SP-296 or f.SP <= p < rd.STATE for p, s, v in f.writes))

    def test_rejections_for_all_nine_sink_errors_and_corruptions(self):
        for variant, expected in (("stale", 1), ("dirty", 2), (log.INIT, 3), ("gate", 3),
                                  ("input", 4), ("nul", 4), (log.PUTC, 5), ("predraw", 6),
                                  (log.FLUSH, 7), ("magic", 7), ("text", 8), ("newline", 8),
                                  ("snapshot", 9), ("canary", 9), ("sent", 9)):
            with self.subTest(variant=variant):
                f = SinkFixture(self.pages, variant)
                step, sent, match, error, done = f.execute()
                self.assertEqual((error, done), (expected, 0))
                self.assertLess(step, 6)
                self.assertEqual(rf.comparable(f.before), rf.comparable(rf.context(f.uc, f.RETURN)))
                if isinstance(variant, int):
                    self.assertTrue(f.touched)
                if variant in ("dirty", "stale"):
                    self.assertEqual(f.calls, [])
                if variant in ("text", "newline"):
                    self.assertEqual((sent, match), (103, 72 if variant == "text" else 71))

    def test_sink_rejects_unarmed_cpu1_f1_and_out_of_bounds_cursor(self):
        for pc in (log.INIT, log.PUTC, log.FLUSH):
            for fault in ("unarmed", "CPU1", "F1", "bad_row", "bad_col", "redraw"):
                if pc == log.INIT and fault in ("bad_row", "bad_col", "redraw"):
                    continue
                with self.subTest(pc=hex(pc), fault=fault):
                    u = Uc(UC_ARCH_ARM, UC_MODE_ARM)
                    u.mem_map(sl.LOGGER, 0x4000)
                    u.mem_map(0x803E0000, 0x10000)
                    u.mem_write(sl.LOGGER, self.pages[1])
                    u.mem_write(sl.GATE, sl.u32(0 if fault == "unarmed" else fw.ARMED))
                    u.mem_write(sl.DATA, struct.pack("<10I", sl.MAGIC, 0, 2 if fault == "bad_row" else 0,
                        72 if fault == "bad_col" else 0, 0, 0, 0, 0, int(fault == "redraw"), 1))
                    u.reg_write(a.UC_ARM_REG_CPSR, 0x600001D3 if fault == "F1" else 0x60000193)
                    u.reg_write(a.UC_ARM_REG_SP, 0x803E6F00)
                    u.reg_write(a.UC_ARM_REG_LR, sl.LOGGER+0x800)
                    u.reg_write(a.UC_ARM_REG_R0, 65)
                    def code(m, where, size, unused):
                        if where in sl.MPIDR_PCS:
                            m.reg_write(a.UC_ARM_REG_R1 if where == sl.MPIDR_PCS[1] else a.UC_ARM_REG_R0,
                                        int(fault == "CPU1"))
                            m.reg_write(a.UC_ARM_REG_PC, where+4)
                    writes = []
                    u.hook_add(UC_HOOK_CODE, code)
                    u.hook_add(UC_HOOK_MEM_WRITE, lambda m, acc, addr, sz, val, d: writes.append(addr))
                    u.emu_start(pc, sl.LOGGER+0x800, count=5000)
                    self.assertEqual(u.reg_read(a.UC_ARM_REG_PC), sl.LOGGER+0x800)
                    self.assertTrue(writes and all(0x803E6EC0 <= addr < 0x803E6F00 for addr in writes))
