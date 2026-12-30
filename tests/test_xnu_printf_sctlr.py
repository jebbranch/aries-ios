"""Exercise the existing post-MMU SCTLR read and its optional raw snapshot.

The CP read input is synthetic. This does not emulate NMFI, F-mask writes,
the MMU, or the complete boot path.
"""
from pathlib import Path
import struct
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import build_kernel_mmu_probe as probe
from test_xnu_exception import clang_path

try:
    from capstone import Cs, CS_ARCH_ARM, CS_MODE_ARM
    from unicorn import Uc, UC_ARCH_ARM, UC_MODE_ARM, UC_HOOK_CODE, UC_HOOK_MEM_WRITE
    from unicorn import arm_const as arm
    EMULATION = True
except ImportError:
    EMULATION = False


@unittest.skipUnless(EMULATION, "capstone/unicorn are not installed")
class PrintfSctlrSnapshotTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        compiler = clang_path()
        if not compiler:
            raise unittest.SkipTest("Clang is not installed")
        defs = probe.loader_definitions(0x700000, 0x100000, 0x1400000)
        defs.update({
            "XNU_CONSOLE": 1, "XNU_EXCEPTION_REPORT": 1,
            "XNU_EXCEPTION_REGISTERS": 1, "XNU_DGT_PROVIDER": 1,
            "XNU_VM_BOOTSTRAP": 1,
            **{f"FB_LINE_{i}": address for i, address in enumerate(
                (0x90008730, 0x90010E30, 0x90019530, 0x90021C30,
                 0x9002A330, 0x90032A30))},
            "CONSOLE_TABLE_DSI": probe.CONSOLE_TABLE_ENTRIES[0x047],
            "CONSOLE_TABLE_MDP": probe.CONSOLE_TABLE_ENTRIES[0x051],
            **{f"CONSOLE_TABLE_FB{i}": probe.CONSOLE_TABLE_ENTRIES[0x851+i]
               for i in range(3)},
        })
        cls.original = probe.assemble(compiler, defs, probe.SOURCE)
        cls.page = probe.assemble(compiler, {
            **defs, "XNU_PRINTF_SCTLR_DIAGNOSTICS": 1,
        }, probe.SOURCE)

    def test_original_read_and_cp_accesses_are_preserved_within_the_prefix_budget(self):
        self.assertEqual(len(self.page), 4096)
        self.assertEqual(self.original[0x520:0x524], bytes.fromhex("104f11ee"))
        self.assertEqual(self.page[0x520:0x524], self.original[0x520:0x524])
        self.assertEqual(self.page[0x600:], self.original[0x600:])
        decoder = Cs(CS_ARCH_ARM, CS_MODE_ARM)
        def cp_accesses(page):
            return [(i.mnemonic, i.op_str) for i in decoder.disasm(
                page[0x400:0x600], 0x84000400) if i.mnemonic in ("mrc", "mcr")]
        self.assertEqual(cp_accesses(self.page), cp_accesses(self.original))
        self.assertEqual(self.page[0x53C:0x540], self.original[0x524:0x528])
        last = list(decoder.disasm(self.page[0x5FC:0x600], 0x840005FC))
        self.assertEqual([(i.mnemonic, i.op_str) for i in last], [("bx", "r5")])

    def execute(self, raw, disabled_store=None):
        base, read, end, mailbox = 0x84000000, 0x84000520, 0x8400053C, 0x902A20D4
        uc = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        uc.mem_map(base, 4096)
        uc.mem_map(0x902A2000, 4096)
        uc.mem_write(base, self.page)
        uc.mem_write(read, bytes.fromhex("0000a0e1"))  # Only model the existing MRC.
        if disabled_store is not None:
            uc.mem_write(disabled_store, bytes.fromhex("0000a0e1"))
        registers = [getattr(arm, f"UC_ARM_REG_R{i}") for i in range(13)]
        registers += [arm.UC_ARM_REG_SP, arm.UC_ARM_REG_LR]
        uc.reg_write(arm.UC_ARM_REG_CPSR, 0xA0000193)
        for i, reg in enumerate(registers):
            uc.reg_write(reg, 0x81810000+i*0x101)
        before = {reg: uc.reg_read(reg) for reg in registers}
        cpsr = uc.reg_read(arm.UC_ARM_REG_CPSR)
        writes, reads = [], []
        def code(machine, pc, size, data):
            if pc == read:
                reads.append(pc)
                machine.reg_write(arm.UC_ARM_REG_R4, raw)
        def write(machine, access, address, size, value, data):
            writes.append((address, size, value))
        uc.hook_add(UC_HOOK_CODE, code)
        uc.hook_add(UC_HOOK_MEM_WRITE, write)
        uc.emu_start(read, end, count=8)
        self.assertEqual(reads, [read])
        self.assertEqual(uc.reg_read(arm.UC_ARM_REG_PC), end)
        self.assertEqual(uc.reg_read(arm.UC_ARM_REG_CPSR), cpsr)
        for reg, value in before.items():
            if reg not in (arm.UC_ARM_REG_R4, arm.UC_ARM_REG_R6, arm.UC_ARM_REG_R7):
                self.assertEqual(uc.reg_read(reg), value)
        self.assertEqual(uc.reg_read(arm.UC_ARM_REG_R4), raw)
        words = struct.unpack("<2I", uc.mem_read(mailbox, 8))
        return words, writes

    def test_raw_values_and_nmfi_bit_survive_without_flags_or_other_writes(self):
        for raw in (0, 0x30003C05, 0x38003C05, 0xFFFFFFFF):
            with self.subTest(raw=hex(raw)):
                words, writes = self.execute(raw)
                self.assertEqual(words, (raw, 0x334C5443))
                self.assertEqual(writes, [(0x902A20D4, 4, raw),
                                          (0x902A20D8, 4, 0x334C5443)])

    def test_missing_raw_or_cookie_store_cannot_reproduce_a_complete_snapshot(self):
        for store in (0x8400052C, 0x84000538):
            with self.subTest(disabled_store=hex(store)):
                words, writes = self.execute(0x38003C05, store)
                self.assertNotEqual(words, (0x38003C05, 0x334C5443))
                self.assertEqual(len(writes), 1)


if __name__ == "__main__":
    unittest.main()
