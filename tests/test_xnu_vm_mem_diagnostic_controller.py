"""Execute MB2's comparison, capture and raw-sampling instructions without firmware."""
from pathlib import Path
import hashlib
import struct
import sys
import unittest

from capstone import CS_ARCH_ARM, CS_MODE_ARM, Cs
from unicorn import Uc, UC_ARCH_ARM, UC_MODE_ARM, UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE
from unicorn import arm_const as arm

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import arm_init as ai
from build_kernel_entry_probe import assemble
import vm_mem_bootstrap as mb
from test_xnu_exception import clang_path


PAGE = ai.REPORT
SAMPLE = PAGE + 0x110
ERROR_REPORT = PAGE + 0xF00
COMPARE = {0: PAGE + 0xE00, 4: PAGE + 0xE1C}
GLOBALS = (0x804351AC, 0x80436098, 0x804351B0)
SNAP_DONE, FAIL_DONE = 0x32504D53, 0x32444D56
BASELINE_SHA = "3afc1b5283b4a590c5d0aa91f397fc471bb63fc01b28799e899cb787e6027633"


def put(machine, address, value):
    machine.mem_write(address, struct.pack("<I", value))


def words(machine):
    return struct.unpack("<41I", machine.mem_read(mb.STATE, 164))


class MemoryDiagnosticControllerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        clang = clang_path()
        if not clang:
            raise unittest.SkipTest("clang required")
        source = ai.SOURCE / "aries_xnu_vm_mem.S"
        section = b".text.aries_xnu_vm_mem"
        cls.original = assemble(clang, {}, source, section)
        cls.diagnostic = assemble(clang, {"XNU_VM_MEM_DIAG": 1}, source, section)
        cls.decoder = Cs(CS_ARCH_ARM, CS_MODE_ARM)

    def machine(self, code=None):
        m = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        m.mem_map(PAGE, 4096)
        m.mem_map(ai.TREE, 4096)
        m.mem_write(PAGE, self.diagnostic if code is None else code)
        for i in range(13):
            m.reg_write(getattr(arm, f"UC_ARM_REG_R{i}"), 0x11223000+i)
        m.reg_write(arm.UC_ARM_REG_CPSR, 0xA80F0193)
        m.reg_write(arm.UC_ARM_REG_SP, 0x803E6E80)  # Deliberately unmapped: no hidden stack accesses.
        m.reg_write(arm.UC_ARM_REG_R4, mb.STATE)
        return m

    def instruction(self, code, pc):
        return next(self.decoder.disasm(code[pc-PAGE:pc-PAGE+4], pc))

    def test_mb1_bytes_and_comparison_pcs_are_pinned(self):
        self.assertEqual(hashlib.sha256(self.original).hexdigest(), BASELINE_SHA)
        self.assertEqual(len(self.diagnostic), 4096)
        self.assertFalse(any(self.diagnostic[:0x110]))
        self.assertFalse(any(self.diagnostic[0x1A4:0x200]))
        for offset, pc in COMPARE.items():
            self.assertEqual(self.diagnostic[pc-PAGE-4:pc-PAGE+4],
                             self.original[pc-PAGE-4:pc-PAGE+4])
            item = self.instruction(self.diagnostic, pc)
            self.assertEqual((item.mnemonic, item.op_str), ("cmp", "r0, r2"))
            branch = self.instruction(self.diagnostic, pc+4)
            self.assertEqual((branch.mnemonic, branch.op_str),
                             ("bne", f"#{PAGE+(0x154 if offset == 0 else 0x168):#x}"))
            self.assertEqual(self.instruction(self.diagnostic, pc+8).mnemonic, "nop")

    def test_mb2_adds_no_cp15_accesses(self):
        def accesses(code):
            result = {}
            for off in range(0, 4096, 4):
                item = self.instruction(code, PAGE+off)
                if item.mnemonic.startswith(("mrc", "mcr", "mrrc", "mcrr")):
                    result[PAGE+off] = (item.mnemonic, item.op_str)
            return result
        self.assertEqual(accesses(self.diagnostic), accesses(self.original))
        self.assertEqual(len(accesses(self.diagnostic)), 3)

    def test_initialization_clears_all_fields_but_preserves_both_canaries(self):
        m = self.machine()
        m.mem_write(mb.STATE-4, bytes([0xA5])*172)
        stores = []
        m.hook_add(UC_HOOK_MEM_WRITE, lambda _m, _a, va, size, val, _d: stores.append((va, size, val)))
        m.emu_start(mb.ENTER, mb.ENTER+0x20, count=200)
        self.assertEqual(words(m), (0,)*41)
        self.assertEqual(stores, [(mb.STATE+4*i, 4, 0) for i in range(41)])
        self.assertEqual(m.mem_read(mb.STATE-4, 4), bytes([0xA5])*4)
        self.assertEqual(m.mem_read(mb.STATE+164, 4), bytes([0xA5])*4)

    def test_early_failure_clears_diagnostic_fields_without_claiming_a_sample(self):
        m = self.machine()
        m.mem_write(mb.STATE, bytes([0xFF])*164)
        put(m, ai.STATE+4, 7)  # Reject the original required INIT stage before sampling.
        m.emu_start(mb.ENTER, ERROR_REPORT, count=300)
        state = words(m)
        self.assertEqual((state[0], state[1], state[30]), (42, 0, 0))
        self.assertEqual(state[31:], (0,)*10)

    def test_sampler_preserves_raw_globals_and_completes_after_all_three_writes(self):
        for raw in ((2, 1, 8), (128, 127, 512), (0, 0xFEDCBA98, 0x76543210)):
            with self.subTest(raw=raw):
                m = self.machine()
                m.mem_map(0x80435000, 8192)
                m.mem_write(mb.STATE, bytes([0xA5])*164)
                for address, value in zip(GLOBALS, raw):
                    put(m, address, value)
                stop = PAGE+0x1FC
                m.reg_write(arm.UC_ARM_REG_LR, stop)
                before = [m.reg_read(getattr(arm, f"UC_ARM_REG_R{i}")) for i in range(1, 13)]
                flags = m.reg_read(arm.UC_ARM_REG_CPSR)
                stores, reads = [], []
                m.hook_add(UC_HOOK_MEM_WRITE,
                           lambda _m, _a, va, n, value, _d: stores.append((va, n, value)))
                m.hook_add(UC_HOOK_MEM_READ, lambda _m, _a, va, n, _v, _d: reads.append((va, n)))
                m.emu_start(SAMPLE, stop, count=40)
                self.assertEqual(reads, [(address, 4) for address in GLOBALS])
                self.assertEqual(stores, [(mb.STATE+124+4*i, 4, value)
                                          for i, value in enumerate((*raw, SNAP_DONE))])
                self.assertEqual(words(m)[31:35], (*raw, SNAP_DONE))
                self.assertEqual(words(m)[:31], (0xA5A5A5A5,)*31)
                self.assertEqual(words(m)[35:], (0xA5A5A5A5,)*6)
                self.assertEqual([m.reg_read(getattr(arm, f"UC_ARM_REG_R{i}")) for i in range(1, 13)], before)
                self.assertEqual(m.reg_read(arm.UC_ARM_REG_CPSR), flags)

    def compare(self, offset, actual, expected, slot=1, stage=3, original=False, f_mask=False):
        m = self.machine(self.original if original else self.diagnostic)
        descriptor = mb.ARRAY+(slot-1)*40
        m.mem_map(descriptor & ~4095, 4096)
        put(m, descriptor+offset, actual)
        for register, value in ((2, expected), (3, slot), (5, descriptor)):
            m.reg_write(getattr(arm, f"UC_ARM_REG_R{register}"), value)
        m.reg_write(arm.UC_ARM_REG_CPSR, 0xA80F0193 | (64 if f_mask else 0))
        put(m, mb.STATE+4, stage)
        put(m, mb.STATE+0x74, slot)
        put(m, mb.STATE+0x78, mb.COOKIE)
        stores, reads, irq_mask = [], [], []
        m.hook_add(UC_HOOK_MEM_WRITE, lambda _m, _a, va, n, value, _d: stores.append((va, n, value)))
        m.hook_add(UC_HOOK_MEM_READ, lambda _m, _a, va, n, _v, _d: reads.append((va, n)))
        m.hook_add(UC_HOOK_CODE, lambda machine, _p, _n, _d:
                   irq_mask.append(bool(machine.reg_read(arm.UC_ARM_REG_CPSR) & 128)))
        target = COMPARE[offset]+12 if actual == expected else ERROR_REPORT
        m.emu_start(COMPARE[offset]-4, target, count=100)
        self.assertEqual(m.reg_read(arm.UC_ARM_REG_PC), target)
        self.assertTrue(all(irq_mask))
        self.assertEqual(reads, [(descriptor+offset, 4)])
        return m, words(m), stores

    def test_successful_comparisons_match_mb1_and_leave_capture_empty(self):
        for offset in (0, 4):
            for f_mask in (False, True):
                with self.subTest(offset=offset, f_mask=f_mask):
                    before, state, stores = self.compare(offset, 0xC0016050, 0xC0016050, f_mask=f_mask)
                    old, original, old_stores = self.compare(offset, 0xC0016050, 0xC0016050,
                                                            original=True, f_mask=f_mask)
                    self.assertEqual(state, original)
                    self.assertEqual(stores, old_stores)
                    self.assertFalse(stores)
                    self.assertEqual(state[31:], (0,)*10)
                    for reg in (*range(arm.UC_ARM_REG_R0, arm.UC_ARM_REG_R12+1),
                                arm.UC_ARM_REG_SP, arm.UC_ARM_REG_LR, arm.UC_ARM_REG_CPSR):
                        self.assertEqual(before.reg_read(reg), old.reg_read(reg))

    def test_failure_captures_loaded_operands_once_then_preserves_original_stop(self):
        for offset in (0, 4):
            for slot, stage in ((1, 3), (3501, 3), (7000, 5)):
                for f_mask in (False, True):
                    with self.subTest(offset=offset, slot=slot, stage=stage, f_mask=f_mask):
                        actual, expected = 0xDEADBEEF, 0x80435A74
                        _, state, stores = self.compare(offset, actual, expected, slot, stage,
                                                        f_mask=f_mask)
                        _, legacy, _ = self.compare(offset, actual, expected, slot, stage,
                                                     original=True, f_mask=f_mask)
                        expected_tuple = (COMPARE[offset], mb.ARRAY+(slot-1)*40+offset,
                                          actual, expected, slot, FAIL_DONE)
                        self.assertEqual(state[35:], expected_tuple)
                        self.assertEqual(state[:31], legacy[:31])
                        self.assertEqual((state[0], state[1], state[29], state[30]),
                                         (79 if offset == 0 else 80, stage, slot, 0))
                        self.assertEqual(stores, [(mb.STATE+140+4*i, 4, value)
                                                  for i, value in enumerate(expected_tuple)]
                                         + [(mb.STATE, 4, state[0]), (mb.STATE+120, 4, 0)])


if __name__ == "__main__":
    unittest.main()
