"""fiq1 executes a CPS synthetic entry, not a delivered hardware FIQ."""
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest

from capstone import Cs, CS_ARCH_ARM, CS_MODE_ARM
from unicorn import UcError, UC_PROT_READ, UC_PROT_EXEC
from unicorn import arm_const as arm

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import fiq_selftest as fiq
from build_kernel_entry_probe import assemble
from test_xnu_exception import clang_path


class FiqSelfTestTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.clang = clang_path()
        if not cls.clang:
            raise unittest.SkipTest("Clang is not installed")
        cls.page = fiq.build(cls.clang)
        cls.vectors = assemble(cls.clang, {"XNU_FIQ_SELF_TEST": 1, "XNU_EXCEPTION_REGISTERS": 1},
                               ROOT / "shim/aries_xnu_exception_report.S",
                               section=b".text.aries_xnu_exception")
        cls.manifest = fiq.manifest(cls.page)

    def fixture(self, page=None, **kwargs):
        return fiq.Fixture(self.page if page is None else page, self.vectors, **kwargs)

    def test_injector_vector_capture_actual_helpers_and_terminal_report(self):
        for cpsr in (0x60000193, 0xA00001D3, 0x20000093):
            with self.subTest(cpsr=hex(cpsr)):
                fixture = self.fixture()
                record = fixture.run(cpsr=cpsr)
                self.assertTrue(fiq.complete(record), fiq.decode(record))
                self.assertEqual(fixture.stopped_at, fiq.VA + fiq.HALT_OFFSET)
                self.assertEqual(fixture.uc.reg_read(arm.UC_ARM_REG_SP), fiq.STACK_TOP)
                for pc in (fiq.INJECTOR, 0xFFFF001C, 0xFFFF01C0, fiq.ENTRY, fiq.DRAW_LINE):
                    self.assertIn(pc, fixture.trace)
                self.assertEqual(fixture.draws, [(0x90008730 + i * 0x8700, line)
                                                 for i, line in enumerate(fiq.expected_lines(record))])
                self.assertEqual(fixture.mmio, [(0x0510000C, 4, 1), (0x04700090, 4, 1)])
                self.assertEqual(struct.unpack("<6I", fixture.uc.mem_read(fiq.STACK_BOTTOM, 24)),
                                 (fiq.CANARY_A,) * 6)
                # SVC SP was read as data, never used as a pointer or a frame.
                self.assertEqual(fiq.decode(record)["pre_svc_sp"], 0x81238000)

    def test_independent_full_raster_reference_and_no_unrelated_framebuffer_writes(self):
        fixture = self.fixture()
        record = fixture.run()
        expected = bytearray([0x55]) * 0x300000
        font_map = self.vectors[0x800:0x840]
        glyphs = self.vectors[0x840:0x980]
        for index, line in enumerate(fiq.expected_lines(record)):
            base = 0x8730 + index * 0x8700
            for y in range(16):
                raster = bytearray()
                for char in line:
                    glyph = font_map[ord(char) - 32]
                    bits = glyphs[glyph * 8 + y // 2]
                    for x in range(8):
                        raster.extend(bytes([255 if bits & (0x80 >> x) else 0]) * 6)
                    raster.extend(bytes(6))
                start = base + y * 2160
                expected[start:start + len(raster)] = raster
        actual = bytes(fixture.uc.mem_read(0x90000000, 0x300000))
        self.assertEqual(actual[:0x2A2000], expected[:0x2A2000])
        self.assertEqual(actual[0x2A3000:], expected[0x2A3000:])
        self.assertNotEqual(font_map[ord("Q") - 32], 0)
        self.assertNotEqual(glyphs[36 * 8:37 * 8], bytes(8))
        # Every printed character, including the extra Q, has an actual glyph.
        for line in fiq.expected_lines(record):
            for char in line.replace(" ", ""):
                self.assertNotEqual(font_map[ord(char) - 32], 0, char)

    def test_initialization_owns_exact_160_bytes_without_zero_framebuffer_assumption(self):
        fixture = self.fixture(initial=0xA7)
        fixture.run(stop_before=fiq.ENTRY)
        f = fiq.decode(fixture.record())
        self.assertEqual((f["cookie"], f["state"], f["commit"], f["fixture"]),
                         (fiq.ARMED, 0, 0, fiq.FIXTURE))
        self.assertEqual(tuple(f[name] for name in fiq.FIELDS[3:9]), (0,) * 6)
        self.assertEqual(bytes(fixture.uc.mem_read(fiq.BUFFER, 32)), bytes(32))
        self.assertEqual(struct.unpack("<16I", fixture.uc.mem_read(fiq.STACK_BOTTOM, 64)),
                         (fiq.CANARY_A,) * 16)
        writes = {address for address, size, _ in fixture.writes for address in range(address, address + size)}
        self.assertEqual(writes, set(range(fiq.RECORD, fiq.STACK_TOP)))
        self.assertEqual(bytes(fixture.uc.mem_read(fiq.RECORD - 16, 16)), bytes([0xA7]) * 16)
        self.assertEqual(bytes(fixture.uc.mem_read(fiq.STACK_TOP, 16)), bytes([0xA7]) * 16)

    def test_each_omitted_raw_store_is_rejected_even_when_live_register_is_correct(self):
        size = self.manifest["code_ranges"]["capture"][1]
        decoder = Cs(CS_ARCH_ARM, CS_MODE_ARM)
        decoder.detail = True
        stores = [i for i in decoder.disasm(self.page[:size], fiq.VA)
                  if i.mnemonic == "str" and 12 <= i.operands[1].mem.disp <= 32]
        self.assertEqual(len(stores), 6)
        for instruction in stores:
            with self.subTest(instruction=instruction.op_str):
                damaged = bytearray(self.page)
                offset = instruction.address - fiq.VA
                damaged[offset:offset + 4] = bytes.fromhex("0000a0e1")
                fixture = self.fixture(page=bytes(damaged))
                record = fixture.run()
                f = fiq.decode(record)
                self.assertFalse(fiq.complete(record))
                self.assertEqual((f["state"], f["commit"], f["passed"]), (3, 0, 0))
                self.assertNotEqual(f["error"], 0)
                self.assertIn("PASS: 00000000".ljust(31), [text for _, text in fixture.draws])

    def test_capture_guard_faults_and_incomplete_record_are_explicit_failures(self):
        faults = ((0, 0, 1), (4, 2, 2), (8, fiq.COMMITTED, 3),
                  (0x24, 0x60000192, 4), (0x24, 0x60000113, 5),
                  (0x2C, 0, 13), (0x38, 0, 14), (0x3C, 0, 14))
        for offset, value, error in faults:
            with self.subTest(offset=offset):
                def corrupt(fixture, pc):
                    if pc == fiq.ENTRY:
                        fixture.uc.mem_write(fiq.RECORD + offset, struct.pack("<I", value))
                fixture = self.fixture()
                record = fixture.run(on_code=corrupt)
                f = fiq.decode(record)
                self.assertEqual((f["state"], f["commit"], f["passed"], f["error"]), (3, 0, 0, error))
                self.assertFalse(fiq.complete(record))
                self.assertEqual(fixture.stopped_at, fiq.VA + fiq.HALT_OFFSET)

    def test_modified_synthetic_registers_are_detected_in_stored_record(self):
        faults = ((arm.UC_ARM_REG_SPSR, 0x20000193, 7),
                  (arm.UC_ARM_REG_LR, fiq.RAW_LR + 4, 9),
                  (arm.UC_ARM_REG_R0, 0, 10), (arm.UC_ARM_REG_R1, 0, 11),
                  (arm.UC_ARM_REG_R2, 0, 12))
        for register, value, error in faults:
            with self.subTest(register=register):
                def corrupt(fixture, pc):
                    if pc == fiq.ENTRY:
                        fixture.uc.reg_write(register, value)
                fixture = self.fixture()
                record = fixture.run(on_code=corrupt)
                self.assertEqual(fiq.decode(record)["error"], error)
                self.assertFalse(fiq.complete(record))

    def test_actual_fiq_mask_is_preserved_instead_of_normalized(self):
        for cpsr in (0x60000193, 0x600001D3):
            fixture = self.fixture()
            record = fixture.run(cpsr=cpsr)
            f = fiq.decode(record)
            self.assertEqual((f["entry_cpsr"] & 0x40, f["spsr_fiq"] & 0x40),
                             (cpsr & 0x40, cpsr & 0x40))
            self.assertTrue(fiq.complete(record))

    def test_non_svc_or_irq_unmasked_input_refused_before_vector_entry(self):
        for cpsr, error in ((0x60000192, 4), (0x600001D7, 4), (0x60000113, 5)):
            fixture = self.fixture()
            record = fixture.run(cpsr=cpsr)
            f = fiq.decode(record)
            self.assertEqual((f["state"], f["commit"], f["passed"], f["error"]), (3, 0, 0, error))
            self.assertNotIn(0xFFFF001C, fixture.trace)

    def test_stack_canary_fault_before_capture_and_after_final_draw_invalidates_pass(self):
        def early(fixture, pc):
            if pc == fiq.ENTRY:
                fixture.uc.mem_write(fiq.STACK_BOTTOM + 60, bytes(4))
        fixture = self.fixture()
        self.assertEqual(fiq.decode(fixture.run(on_code=early))["error"], 15)
        # Poison on the last draw, after PASS has been selected for display.
        def late(fixture, pc):
            if pc == fiq.DRAW_LINE and len(fixture.draws) == 17:
                fixture.uc.mem_write(fiq.STACK_BOTTOM + 20, bytes(4))
        fixture = self.fixture()
        record = fixture.run(on_code=late)
        f = fiq.decode(record)
        self.assertEqual((f["state"], f["commit"], f["passed"], f["error"]), (3, 0, 0, 16))
        self.assertEqual(fixture.draws[-1], (0x90008730, "FIQ FAIL".ljust(31)))
        self.assertEqual(fixture.stopped_at, fiq.VA + fiq.HALT_OFFSET)

    def test_recapture_invalidates_completed_record_and_keeps_original_six_payloads(self):
        fixture = self.fixture()
        first = fixture.run()
        uc = fixture.uc
        uc.reg_write(arm.UC_ARM_REG_CPSR, 0x60000191)
        uc.reg_write(arm.UC_ARM_REG_SPSR, 0x60000193)
        uc.reg_write(arm.UC_ARM_REG_LR, fiq.RAW_LR + 4)
        uc.emu_start(fiq.ENTRY, fiq.VA + fiq.PAGE, count=10_000_000)
        second = fixture.record()
        self.assertEqual(second[12:36], first[12:36])
        f = fiq.decode(second)
        self.assertEqual((f["state"], f["commit"], f["passed"], f["error"]), (3, 0, 0, 2))

    def test_permissions_unmapped_old_sp_and_opt_in_compile_gate(self):
        fixture = self.fixture()
        fixture.run(sp=0xDEAD0000)
        self.assertTrue(fiq.complete(fixture.record()))
        self.assertIn((fiq.VA, fiq.VA + 4095, UC_PROT_READ | UC_PROT_EXEC), list(fixture.uc.mem_regions()))
        with self.assertRaises(UcError):
            fixture.uc.emu_start(fiq.RECORD, fiq.RECORD + 4, count=1)
        with tempfile.TemporaryDirectory() as temporary:
            result = subprocess.run([self.clang, "-target", "armv7-none-eabi", "-mcpu=krait",
                                     "-c", str(fiq.SOURCE), "-o", str(Path(temporary) / "reject.o")],
                                    capture_output=True)
            self.assertNotEqual(result.returncode, 0)

    def test_manifest_source_table_and_no_forbidden_privileged_peripherals(self):
        self.assertEqual(len(self.page), 4096)
        self.assertEqual(self.manifest["screen_lines"], 17)
        self.assertEqual(self.page[fiq.HALT_OFFSET:fiq.HALT_OFFSET + 4], bytes.fromhex("feffffea"))
        decoder = Cs(CS_ARCH_ARM, CS_MODE_ARM)
        for lower, upper in self.manifest["code_ranges"].values():
            for instruction in decoder.disasm(self.page[lower:upper], fiq.VA + lower):
                self.assertNotIn(instruction.mnemonic, {"mcr", "mrc", "mcrr", "mrrc", "wfi", "wfe", "rfe"})
        for offset in (0xE80, 0xF00, 0xD00):
            corrupt = bytearray(self.page)
            corrupt[offset] ^= 1
            with self.assertRaises(ValueError):
                fiq.manifest(bytes(corrupt))
