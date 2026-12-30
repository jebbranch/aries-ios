"""Exercise the independent terminal verdict, renderer and preserved body."""
from pathlib import Path
import struct
import sys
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
        cls.high = assemble(compiler, {"XNU_DGT_PROVIDER": 1, "XNU_EXCEPTION_REGISTERS": 1,
                                      "XNU_PRINTF_LOG": 1}, EXCEPTION_SOURCE,
                            section=b".text.aries_xnu_exception")
        insns = list(Cs(CS_ARCH_ARM, CS_MODE_ARM).disasm(cls.page[:0x300], report.VA))
        cls.halt = next(i.address for i in insns if i.mnemonic == "b" and i.op_str == f"#0x{i.address:x}")
        cls.hold = next(i.address for i in insns if i.mnemonic == "mov" and i.op_str == "r3, #0x1000000")

    def machine(self, changed=None, verdict_only=False):
        uc = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        for a, n in ((report.VA, 0x1000), (report.STATE & ~0xFFF, 0x2000),
                     (0x90000000, 0x2A3000), (0xFFFF0000, 0x1000),
                     (0x05100000, 0x1000), (0x04700000, 0x1000)):
            uc.mem_map(a, n)
        uc.mem_write(report.VA, self.page)
        uc.mem_write(0xFFFF0000, self.high)
        uc.mem_write(0x90000000, bytes([0x5A])*0x2A3000)
        for a, v in report.GUARDS:
            uc.mem_write(a, struct.pack("<I", v))
        uc.mem_write(report.VM+0x68, struct.pack("<I", 0x800D8710))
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

    def test_each_success_guard_can_fail_and_disabled_controller_cannot_pass(self):
        for a, v in report.GUARDS:
            with self.subTest(address=hex(a)):
                uc, writes = self.machine((a, v ^ 1), verdict_only=True)
                uc.emu_start(report.VA, 0, count=10000)
                self.assertEqual(struct.unpack("<I", uc.mem_read(report.VM+0xC0, 4))[0], 0)
                self.assertFalse(any(a in (0x0510000C, 0x04700090) for a, _, _ in writes))
        uc, _ = self.machine(verdict_only=True)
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
        strings = [report.LABEL]
        for i, (label, _, value) in enumerate(report.FIELDS):
            text = (label+":").ljust(8)+f"{value:08X}"+" "*15
            self.assertEqual(bytes(uc.mem_read(report.VM+0x100+i*32, 32)), text.encode()+b"\0")
            strings.append(text)
        for i, text in enumerate(strings):
            y = 0 if i == 0 else report.FIRST_Y+(i-1)*report.LINE_HEIGHT
            for row in range(16):
                expected = bytearray()
                for char in text:
                    glyph = self.high[0x800+ord(char)-32]
                    bits = self.high[0x840+glyph*8+row//2]
                    for x in range(8):
                        expected.extend(bytes([255 if bits & (0x80 >> x) else 0])*6)
                    expected.extend(bytes(6))
                self.assertEqual(bytes(uc.mem_read(0x90000030+(y+row)*2160, len(expected))), expected)


if __name__ == "__main__":
    unittest.main()
