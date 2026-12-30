"""Exercise the independent terminal verdict, renderer and preserved body."""
from pathlib import Path
import hashlib
import struct
import subprocess
import sys
import tempfile
import unittest

try:
    from capstone import Cs, CS_ARCH_ARM, CS_MODE_ARM
    from unicorn import Uc, UC_ARCH_ARM, UC_MODE_ARM, UC_HOOK_CODE, UC_HOOK_MEM_WRITE
    from unicorn.arm_const import UC_ARM_REG_CPSR, UC_ARM_REG_PC, UC_ARM_REG_R3, UC_ARM_REG_SP
    EMULATION = True
except ImportError:
    EMULATION = False

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import printf_report as report
from build_kernel_entry_probe import assemble
from build_kernel_mmu_probe import EXCEPTION_SOURCE
from test_xnu_exception import clang_path


@unittest.skipUnless(EMULATION, "capstone/unicorn are not installed")
class PrintfReportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        compiler = clang_path()
        if not compiler:
            raise unittest.SkipTest("Clang is not installed")
        cls.page = assemble(compiler, {}, report.SOURCE, section=report.SECTION)
        cls.diagnostic_page = assemble(
            compiler, {"XNU_PRINTF_ENTRY_DIAGNOSTICS": 1}, report.SOURCE,
            section=report.SECTION,
        )
        cls.sctlr_page = assemble(
            compiler, {"XNU_PRINTF_ENTRY_DIAGNOSTICS": 1,
                       "XNU_PRINTF_SCTLR_DIAGNOSTICS": 1}, report.SOURCE,
            section=report.SECTION,
        )
        cls.high = assemble(compiler, {"XNU_DGT_PROVIDER": 1, "XNU_EXCEPTION_REGISTERS": 1,
                                      "XNU_PRINTF_LOG": 1}, EXCEPTION_SOURCE,
                            section=b".text.aries_xnu_exception")
        cls.diagnostic_high = assemble(
            compiler, {"XNU_DGT_PROVIDER": 1, "XNU_EXCEPTION_REGISTERS": 1,
                       "XNU_PRINTF_LOG": 1, "XNU_PRINTF_ENTRY_DIAGNOSTICS": 1},
            EXCEPTION_SOURCE, section=b".text.aries_xnu_exception",
        )
        insns = list(Cs(CS_ARCH_ARM, CS_MODE_ARM).disasm(cls.page[:0x300], report.VA))
        cls.halt = next(i.address for i in insns if i.mnemonic == "b" and i.op_str == f"#0x{i.address:x}")
        cls.hold = next(i.address for i in insns if i.mnemonic == "mov" and i.op_str == "r3, #0x1000000")

    def machine(self, changed=None, verdict_only=False, entry_diagnostics=False,
                diagnostics=None, sctlr_diagnostics=False, sctlr=None):
        uc = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        for a, n in ((report.VA, 0x1000), (report.STATE & ~0xFFF, 0x2000),
                     (0x90000000, 0x2A3000), (0xFFFF0000, 0x1000),
                     (0x05100000, 0x1000), (0x04700000, 0x1000)):
            uc.mem_map(a, n)
        page = (self.sctlr_page if sctlr_diagnostics else
                self.diagnostic_page if entry_diagnostics else self.page)
        uc.mem_write(report.VA, page)
        uc.mem_write(0xFFFF0000, self.diagnostic_high if entry_diagnostics else self.high)
        uc.mem_write(0x90000000, bytes([0x5A])*0x2A3000)
        for a, v in report.GUARDS:
            uc.mem_write(a, struct.pack("<I", v))
        uc.mem_write(report.VM+0x68, struct.pack("<I", 0x800D8710))
        if diagnostics is not None:
            uc.mem_write(report.VM+0xC4, struct.pack("<4I", *diagnostics))
        if sctlr is not None:
            uc.mem_write(report.VM+0xD4, struct.pack("<2I", *sctlr))
        if changed:
            uc.mem_write(changed[0], struct.pack("<I", changed[1]))
        uc.reg_write(UC_ARM_REG_CPSR, 0x60000193)
        uc.reg_write(UC_ARM_REG_SP, report.VM+0x800)
        writes = []

        def code(m, pc, size, data):
            if pc == self.halt or (verdict_only and pc == 0xFFFF01A0):
                m.emu_stop()
            elif pc == self.hold:
                m.reg_write(UC_ARM_REG_R3, 1)
                m.reg_write(UC_ARM_REG_PC, pc+4)

        def write(m, access, a, n, v, data):
            if a < 0x90000000:
                writes.append((a, n, v))

        uc.hook_add(UC_HOOK_CODE, code)
        uc.hook_add(UC_HOOK_MEM_WRITE, write)
        return uc, writes

    def test_manifest_pins_templates_guards_and_source_label(self):
        meta = report.manifest(self.page)
        self.assertEqual(meta["logger_characters_added"], 0)
        self.assertEqual(len(meta["fields"]), 20)
        for char in set(report.LABEL+"".join(label for label, _, _ in report.FIELDS)+":0123456789ABCDEF")-{" "}:
            self.assertGreater(self.high[0x800+ord(char)-32], 0, f"missing report glyph: {char}")
        for off in (0x900, 0xA00, 0xC00, 0xF00, 0xF80):
            bad = bytearray(self.page)
            bad[off] ^= 1
            with self.subTest(offset=off), self.assertRaises(ValueError):
                report.manifest(bytes(bad))

    def test_default_page_is_identical_and_diagnostics_extend_only_report_rows(self):
        self.assertEqual(hashlib.sha256(self.page).hexdigest(),
                         "d2cebe3e6977073758e90d02aed19ff2b120e88ea4d4a8ce229c5b634c2cf458")
        self.assertEqual(hashlib.sha256(self.diagnostic_page).hexdigest(),
                         "fade46135093bb8033ad477b29ab6c126447c2b9dad7e208f240b565ea063e30")
        self.assertIs(report.fields(), report.FIELDS)
        self.assertIs(report.fields(True), report.FIELDS24)
        self.assertEqual(report.FIELDS24[:1], report.FIELDS[:1])
        self.assertEqual(report.FIELDS24[1], ("PRL2", report.STATE+8, 4))
        self.assertEqual(report.FIELDS24[2:20], report.FIELDS[2:])
        self.assertEqual(self.diagnostic_page[0xA00:0xAE0], self.page[0xA00:0xAE0])
        self.assertEqual(self.diagnostic_page[0xF00:0xF50], self.page[0xF00:0xF50])
        meta = report.manifest(self.diagnostic_page, entry_diagnostics=True)
        self.assertEqual(len(meta["fields"]), 24)
        self.assertEqual(len(meta["success_guards"]), 28)
        self.assertEqual(meta["fields"][20:], [
            {"label": "E CPSR", "address": hex(report.VM+0xC4), "expected": None},
            {"label": "MPIDR", "address": hex(report.VM+0xC8), "expected": None},
            {"label": "STAGE", "address": hex(report.VM+0xCC), "expected": "0x4"},
            {"label": "E MAGIC", "address": hex(report.VM+0xD0), "expected": "0x32474944"},
        ])
        self.assertLessEqual(report.FIRST_Y+23*report.LINE_HEIGHT+16, 1280)
        for char in set(report.LABEL+"".join(label for label, _, _ in report.FIELDS24)+":0123456789ABCDEF")-{" "}:
            self.assertGreater(self.diagnostic_high[0x800+ord(char)-32], 0, f"missing report glyph: {char}")
        for page, enabled in ((self.page, True), (self.diagnostic_page, False)):
            with self.subTest(entry_diagnostics=enabled), self.assertRaises(ValueError):
                report.manifest(page, entry_diagnostics=enabled)
        for off in (0xC00+20*32, 0xC00+23*32, 0xF50, 0xF5C):
            bad = bytearray(self.diagnostic_page)
            bad[off] ^= 1
            with self.subTest(offset=off), self.assertRaises(ValueError):
                report.manifest(bytes(bad), entry_diagnostics=True)

    def test_sctlr_manifest_relocates_templates_and_keeps_all_guards(self):
        self.assertIs(report.fields(True, True), report.FIELDS26)
        self.assertEqual(report.FIELDS26[:1], report.FIELDS24[:1])
        self.assertEqual(report.FIELDS26[1], ("PRL3", report.STATE+8, 4))
        self.assertEqual(report.FIELDS26[2:24], report.FIELDS24[2:])
        self.assertEqual(self.sctlr_page[0xA00:0xAE0], self.page[0xA00:0xAE0])
        self.assertEqual(self.sctlr_page[0xF00:0xF60], self.diagnostic_page[0xF00:0xF60])
        meta = report.manifest(self.sctlr_page, True, True)
        self.assertEqual(len(meta["fields"]), 26)
        self.assertEqual(len(meta["success_guards"]), 28)
        self.assertEqual(meta["fields"][24:], [
            {"label": "SCTLR", "address": hex(report.VM+0xD4), "expected": None},
            {"label": "S MAGIC", "address": hex(report.VM+0xD8), "expected": "0x334c5443"},
        ])
        self.assertEqual(report.FIRST_Y+25*report.LINE_HEIGHT, 712)
        self.assertLessEqual(report.FIRST_Y+25*report.LINE_HEIGHT+16, 1280)
        self.assertLessEqual(0x100+len(report.FIELDS26)*32, 0x8D8)
        for char in set(report.LABEL+"".join(label for label, _, _ in report.FIELDS26)+":0123456789ABCDEF")-{" "}:
            self.assertGreater(self.diagnostic_high[0x800+ord(char)-32], 0, f"missing report glyph: {char}")
        for off in (0xB00, 0xB00+24*32, 0xB00+25*32, 0xF60, 0xF64, 0xF80):
            bad = bytearray(self.sctlr_page)
            bad[off] ^= 1
            with self.subTest(offset=off), self.assertRaises(ValueError):
                report.manifest(bytes(bad), True, True)
        for page, entry, sctlr in (
            (self.page, True, True), (self.diagnostic_page, True, True),
            (self.sctlr_page, False, False), (self.sctlr_page, True, False),
        ):
            with self.subTest(entry=entry, sctlr=sctlr), self.assertRaises(ValueError):
                report.manifest(page, entry, sctlr)

    def test_sctlr_diagnostics_require_entry_diagnostics(self):
        with self.assertRaisesRegex(ValueError, "SCTLR diagnostics require entry diagnostics"):
            report.fields(sctlr_diagnostics=True)
        with self.assertRaisesRegex(ValueError, "SCTLR diagnostics require entry diagnostics"):
            report.manifest(self.sctlr_page, sctlr_diagnostics=True)
        with tempfile.TemporaryDirectory() as temporary:
            result = subprocess.run([
                clang_path(), "-target", "armv7-none-eabi", "-mcpu=krait", "-marm",
                "-DXNU_PRINTF_SCTLR_DIAGNOSTICS=1", "-c", str(report.SOURCE),
                "-o", str(Path(temporary)/"report.o"),
            ], capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("XNU_PRINTF_SCTLR_DIAGNOSTICS requires XNU_PRINTF_ENTRY_DIAGNOSTICS",
                      result.stderr)

    def test_each_success_guard_can_fail_and_disabled_controller_cannot_pass(self):
        for enabled, sctlr in ((False, False), (True, False), (True, True)):
            for a, v in report.GUARDS:
                with self.subTest(address=hex(a), entry_diagnostics=enabled,
                                  sctlr_diagnostics=sctlr):
                    uc, writes = self.machine((a, v ^ 1), verdict_only=True,
                                              entry_diagnostics=enabled,
                                              sctlr_diagnostics=sctlr)
                    uc.emu_start(report.VA, 0, count=10000)
                    self.assertEqual(struct.unpack("<I", uc.mem_read(report.VM+0xC0, 4))[0], 0)
                    self.assertFalse(any(a in (0x0510000C, 0x04700090) for a, _, _ in writes))
            with self.subTest(disabled_controller=True, entry_diagnostics=enabled,
                              sctlr_diagnostics=sctlr):
                uc, _ = self.machine(verdict_only=True, entry_diagnostics=enabled,
                                     sctlr_diagnostics=sctlr,
                                     diagnostics=(0x600001D3, 0, 4, 0x32474944))
                uc.mem_write(report.STATE, bytes(0x80))
                uc.emu_start(report.VA, 0, count=10000)
                self.assertEqual(struct.unpack("<I", uc.mem_read(report.VM+0xC0, 4))[0], 0)

    def test_real_high_renderer_reports_pass_without_touching_body_or_logger(self):
        uc, writes = self.machine()
        before_logger = bytes(uc.mem_read(report.STATE & ~0xFFF, 0x2000))
        before_body = bytes(uc.mem_read(0x90000000+32*2160, 48*2160))
        uc.emu_start(report.VA, 0, count=3000000)
        self.assertEqual(uc.reg_read(UC_ARM_REG_PC), self.halt)
        self.assertEqual(struct.unpack("<I", uc.mem_read(report.VM+0xC0, 4))[0], 1)
        self.assertEqual(bytes(uc.mem_read(report.STATE & ~0xFFF, 0x2000)), before_logger)
        self.assertEqual(bytes(uc.mem_read(0x90000000+32*2160, 48*2160)), before_body)
        self.assertEqual(writes, [(0x0510000C, 4, 1), (0x04700090, 4, 1)])
        self.assert_rendered_rows(uc, report.FIELDS)

    def test_diagnostic_renderer_preserves_raw_failure_fields_without_changing_pass(self):
        for diagnostics, disabled_controller in (
            ((0x60000193, 0xFFFFFFFF, 2, 0x32474944), True),
            ((0x600001D3, 0x80000001, 3, 0x32474944), True),
            ((0x12345678, 0x9ABCDEF0, 0, 0), False),
        ):
            with self.subTest(diagnostics=diagnostics, disabled_controller=disabled_controller):
                uc, writes = self.machine(entry_diagnostics=True, diagnostics=diagnostics)
                if disabled_controller:
                    uc.mem_write(report.STATE, bytes(0x80))
                before_logger = bytes(uc.mem_read(report.STATE & ~0xFFF, 0x2000))
                before_body = bytes(uc.mem_read(0x90000000+32*2160, 48*2160))
                uc.emu_start(report.VA, 0, count=3000000)
                self.assertEqual(uc.reg_read(UC_ARM_REG_PC), self.halt)
                self.assertEqual(struct.unpack("<I", uc.mem_read(report.VM+0xC0, 4))[0],
                                 int(not disabled_controller))
                self.assertEqual(bytes(uc.mem_read(report.STATE & ~0xFFF, 0x2000)), before_logger)
                self.assertEqual(bytes(uc.mem_read(0x90000000+32*2160, 48*2160)), before_body)
                self.assertEqual(bytes(uc.mem_read(report.VM+0xC4, 16)), struct.pack("<4I", *diagnostics))
                self.assertEqual(writes, [(0x0510000C, 4, 1), (0x04700090, 4, 1)])
                actual_fields = [(label, a, struct.unpack("<I", uc.mem_read(a, 4))[0])
                                 for label, a, _ in report.FIELDS24]
                self.assert_rendered_rows(uc, actual_fields)

    def test_sctlr_renderer_reports_raw_values_without_changing_pass(self):
        diagnostics = (0x60000193, 0xFFFFFFFF, 2, 0x32474944)
        for sctlr, disabled_controller in (
            ((0x12C5387D, 0x334C5443), True),
            ((0xFFFFFFFF, 0), False),
        ):
            with self.subTest(sctlr=sctlr, disabled_controller=disabled_controller):
                uc, writes = self.machine(entry_diagnostics=True, diagnostics=diagnostics,
                                          sctlr_diagnostics=True, sctlr=sctlr)
                if disabled_controller:
                    uc.mem_write(report.STATE, bytes(0x80))
                before_logger = bytes(uc.mem_read(report.STATE & ~0xFFF, 0x2000))
                before_body = bytes(uc.mem_read(0x90000000+32*2160, 48*2160))
                before_gap = bytes(uc.mem_read(report.VM+0x440, 0x8D8-0x440))
                uc.emu_start(report.VA, 0, count=3000000)
                self.assertEqual(uc.reg_read(UC_ARM_REG_PC), self.halt)
                self.assertEqual(struct.unpack("<I", uc.mem_read(report.VM+0xC0, 4))[0],
                                 int(not disabled_controller))
                self.assertEqual(bytes(uc.mem_read(report.STATE & ~0xFFF, 0x2000)), before_logger)
                self.assertEqual(bytes(uc.mem_read(0x90000000+32*2160, 48*2160)), before_body)
                self.assertEqual(bytes(uc.mem_read(report.VM+0x440, 0x8D8-0x440)), before_gap)
                self.assertEqual(bytes(uc.mem_read(report.VM+0xC4, 24)),
                                 struct.pack("<6I", *diagnostics, *sctlr))
                self.assertEqual(writes, [(0x0510000C, 4, 1), (0x04700090, 4, 1)])
                actual_fields = [(label, a, struct.unpack("<I", uc.mem_read(a, 4))[0])
                                 for label, a, _ in report.FIELDS26]
                self.assert_rendered_rows(uc, actual_fields)

    def assert_rendered_rows(self, uc, selected_fields):
        strings = [report.LABEL]
        high = bytes(uc.mem_read(0xFFFF0000, 0x1000))
        for i, (label, _, value) in enumerate(selected_fields):
            text = (label+":").ljust(8)+f"{value:08X}"+" "*15
            self.assertEqual(bytes(uc.mem_read(report.VM+0x100+i*32, 32)), text.encode()+b"\0")
            strings.append(text)
        for i, text in enumerate(strings):
            y = 0 if i == 0 else report.FIRST_Y+(i-1)*report.LINE_HEIGHT
            for row in range(16):
                expected = bytearray()
                for char in text:
                    glyph = high[0x800+ord(char)-32]
                    bits = high[0x840+glyph*8+row//2]
                    for x in range(8):
                        expected.extend(bytes([255 if bits & (0x80 >> x) else 0])*6)
                    expected.extend(bytes(6))
                self.assertEqual(bytes(uc.mem_read(0x90000030+(y+row)*2160, len(expected))), expected)


if __name__ == "__main__":
    unittest.main()
