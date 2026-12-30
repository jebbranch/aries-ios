"""Execute IRQ3 report selection and the real high-vector hex formatter.

Synthetic fields establish the diagnostic packet's screen contract only.
Execution stops at the first raster-renderer call; the separate pinned-image
replay verifies pixels, display writes and the report's memory boundaries.
"""
from pathlib import Path
import struct
import sys
import unittest

from unicorn import Uc, UC_ARCH_ARM, UC_MODE_ARM, UC_HOOK_CODE, UC_PROT_READ, UC_PROT_EXEC
from unicorn.arm_const import UC_ARM_REG_CPSR, UC_ARM_REG_SP, UC_ARM_REG_R0, UC_ARM_REG_R1

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from build_kernel_entry_probe import assemble
from test_xnu_exception import clang_path
import build_kernel_mmu_probe as mmu
import board_irq as board

HIGH, FB = 0xFFFF0000, 0x90000000
ORIGINAL_LABELS = (
    "IRQ1", "STATE", "IRQS", "EOIS", "TOKEN A", "TOKEN B", "RAW A", "RAW B",
    "CLOCK", "GETDEC", "SETDEC", "READS", "TIMERR", "DGT1", "MASKED", "GROUP",
    "CPU CTL", "DISTCTL", "CONFIG", "PRIOR", "EXPIRED",
)
FAILURE_FIELDS = (("FAIL AT", 0x480), ("MMIO", 0x484), ("GOT", 0x488),
                  ("EXPECT", 0x48C), ("MASK", 0x490), ("PRE SGI", 0x494),
                  ("ENAB", 0x434), ("PEND", 0x438), ("ACTIVE", 0x42C))


class BoardReportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        clang = clang_path()
        if not clang:
            raise unittest.SkipTest("Clang is not installed")
        cls.page = assemble(clang, {}, board.SOURCE, section=board.SECTION)
        cls.high_page = assemble(clang, {"XNU_BOARD_CLOCK": 1, "XNU_DGT_PROVIDER": 1},
                                 mmu.EXCEPTION_SOURCE, section=b".text.aries_xnu_exception")

    def test_manifest_pins_failure_packet_and_nine_replacement_rows(self):
        manifest = board.manifest(self.page)
        self.assertEqual(tuple(label for label, _ in board.STATE_FIELDS), ORIGINAL_LABELS)
        self.assertEqual(board.SETUP_FAILURE_FIELDS, FAILURE_FIELDS)
        report = manifest["setup_failure_report"]
        self.assertEqual(report["condition"], "STATE=0 and IRQ1=4 only")
        self.assertEqual(report["replaced_rows_zero_based"], list(range(4, 13)))
        self.assertEqual(manifest["scratch_fields_va"], ["0x902a2400", "0x902a2498"])
        self.assertEqual(report["pre_sgi_read"]["address"], "0x0200040c")
        self.assertEqual(report["pre_sgi_read"]["additional_reads"], 1)
        damaged = bytearray(self.page)
        damaged[0xFB0] ^= 1
        with self.assertRaisesRegex(ValueError, "failure labels"):
            board.manifest(bytes(damaged))
        damaged = bytearray(self.page)
        damaged[0xF58] ^= 1
        with self.assertRaisesRegex(ValueError, "failure field table"):
            board.manifest(bytes(damaged))

    def formatted_report(self, error, state):
        uc = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        for address, size in ((board.VA, 0x1000), (HIGH, 0x1000), (FB, 0x300000)):
            uc.mem_map(address, size)
        for address, page in ((board.VA, self.page), (HIGH, self.high_page)):
            uc.mem_write(address, page)
            uc.mem_protect(address, 0x1000, UC_PROT_READ | UC_PROT_EXEC)
        values = {label: (index + 1) * 0x1020304
                  for index, (label, _) in enumerate(board.STATE_FIELDS)}
        values.update({"IRQ1": error, "STATE": state})
        values.update(zip((label for label, _ in FAILURE_FIELDS),
                          (2, 0x0200040C, 0x0000F0F0, 0xF0F0F0F0, 0xFFFFFFFF,
                           0x0000A0A0, 0xFFFFC003, 0x0000C000, 0)))
        for label, offset in (*board.STATE_FIELDS, *FAILURE_FIELDS):
            uc.mem_write(board.DATA + offset, struct.pack("<I", values[label]))
        uc.reg_write(UC_ARM_REG_CPSR, 0xD3)
        uc.reg_write(UC_ARM_REG_SP, 0xDEAD0000)
        formatted, renderer = [], []

        def format_entry(machine, address, size, data):
            formatted.append((machine.reg_read(UC_ARM_REG_R0), machine.reg_read(UC_ARM_REG_R1)))

        def renderer_entry(machine, address, size, data):
            renderer.append((machine.reg_read(UC_ARM_REG_R0), machine.reg_read(UC_ARM_REG_R1)))
            machine.emu_stop()

        uc.hook_add(UC_HOOK_CODE, format_entry, begin=HIGH + 0x1A0, end=HIGH + 0x1A0)
        uc.hook_add(UC_HOOK_CODE, renderer_entry, begin=HIGH + 0x1B0, end=HIGH + 0x1B0)
        uc.emu_start(board.REPORT, 0, count=1000000)
        self.assertEqual(renderer, [(board.DATA + 0x100, FB + 0x8730)])
        self.assertEqual(bytes(uc.mem_read(board.VA, 0x1000)), self.page)
        self.assertEqual(bytes(uc.mem_read(HIGH, 0x1000)), self.high_page)
        strings = [bytes(uc.mem_read(board.DATA + 0x100 + row * 32, 32)) for row in range(21)]
        return strings, formatted, values

    def test_only_initial_readback_failure_replaces_the_nine_rows(self):
        for error, state in ((0, 3), (4, 0), (4, 1), (3, 0), (0xFFFFFFFF, 0)):
            with self.subTest(error=error, state=state):
                strings, formatted, values = self.formatted_report(error, state)
                labels = list(ORIGINAL_LABELS)
                if (error, state) == (4, 0):
                    labels[4:13] = [label for label, _ in FAILURE_FIELDS]
                expected = [(f"{label}:".ljust(8) + f"{values[label]:08X}").ljust(31).encode() + b"\0"
                            for label in labels]
                self.assertEqual(strings, expected)
                self.assertEqual(formatted, [(board.DATA + 0x108 + row * 32, values[label])
                                              for row, label in enumerate(labels)])

    def test_every_report_label_and_hex_digit_has_a_visible_glyph(self):
        font_map, font_data = self.high_page[0x800:0x840], self.high_page[0x840:0xA00]

        def glyph(character):
            start = font_map[ord(character) - 32] * 8
            return font_data[start:start + 8]

        required = set("".join(ORIGINAL_LABELS) + "".join(label for label, _ in FAILURE_FIELDS)
                       + ":0123456789ABCDEF") - {" "}
        for character in sorted(required):
            with self.subTest(character=character):
                self.assertTrue(any(glyph(character)), f"missing glyph for {character}")
        self.assertEqual(len({glyph(c) for c in "0123456789ABCDEF"}), 16)
        self.assertEqual(glyph(" "), bytes(8))


if __name__ == "__main__":
    unittest.main()
