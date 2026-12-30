"""Execute VM veneers and validator against explicit synthetic page tables.

These tests check instruction-level state preservation and reject corrupted
fixtures; Krait translations/cache and fixed-firmware VM execution are outside
this model and require the separate pinned-firmware audit and device report.
"""
from pathlib import Path
import struct
import sys
import unittest

from capstone import Cs, CS_ARCH_ARM, CS_MODE_ARM
from unicorn import Uc, UC_ARCH_ARM, UC_MODE_ARM, UC_HOOK_CODE
from unicorn.arm_const import *

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from build_kernel_entry_probe import assemble
from test_xnu_exception import clang_path
from build_kernel_mmu_probe import thumb_branch_w
import vm_bootstrap as vm

GPRS = (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3,
        UC_ARM_REG_R4, UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_R7,
        UC_ARM_REG_R8, UC_ARM_REG_R9, UC_ARM_REG_R10, UC_ARM_REG_R11,
        UC_ARM_REG_R12, UC_ARM_REG_LR)
THREAD, CPU = 0x82100000, 0x82101000
TABLE, L2 = 0x81404000, 0x81431000


class VmBootstrapTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        clang = clang_path()
        if not clang:
            raise unittest.SkipTest("Clang is not installed")
        cls.page = assemble(clang, {}, vm.SOURCE, section=vm.SECTION)
        cls.instructions = list(Cs(CS_ARCH_ARM, CS_MODE_ARM).disasm(cls.page[:0xa00], vm.VA))

    def word(self, uc, a):
        return struct.unpack("<I", uc.mem_read(a, 4))[0]

    def put(self, uc, a, v):
        uc.mem_write(a, struct.pack("<I", v & 0xffffffff))

    def machine(self):
        uc = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        uc.mem_map(0x80000000, 0x3000000)
        uc.mem_map(vm.DATA, 0x1000)
        uc.mem_write(vm.VA, self.page)
        uc.reg_write(UC_ARM_REG_CPSR, 0xa80f0193)
        uc.reg_write(UC_ARM_REG_SP, 0x82010000)
        uc.reg_write(UC_ARM_REG_C1_C0_2, 0xf << 20)
        uc.reg_write(UC_ARM_REG_FPEXC, 1 << 30)
        return uc

    def run_to(self, uc, start, stop):
        reached = []
        def hook(machine, address, size, data):
            reached.append(address)
            machine.emu_stop()
        h = uc.hook_add(UC_HOOK_CODE, hook, begin=stop, end=stop)
        uc.emu_start(start, 0, count=10000)
        uc.hook_del(h)
        self.assertEqual(reached, [stop])

    def test_prebuild_preserves_full_cpsr_gprs_sp_and_replays_movw(self):
        uc = self.machine()
        original = [0x12340000 + 0x102 * i for i in range(14)]
        for reg, value in zip(GPRS, original):
            uc.reg_write(reg, value)
        simd_regs = (UC_ARM_REG_D0, UC_ARM_REG_D1, UC_ARM_REG_D2, UC_ARM_REG_D3)
        simd_values = [0x0123456789abcdef + i for i in range(4)]
        for reg, value in zip(simd_regs, simd_values):
            uc.reg_write(reg, value)
        old_sp, old_cpsr = uc.reg_read(UC_ARM_REG_SP), uc.reg_read(UC_ARM_REG_CPSR)
        called = []
        def helper(machine, address, size, data):
            args = [machine.reg_read(r) for r in GPRS[:4]]
            self.assertEqual(args, [0x813f4000, 0x813f6000, 0x813f4000, 2])
            sp = machine.reg_read(UC_ARM_REG_SP)
            self.assertEqual(sp % 8, 0)
            self.assertEqual(self.word(machine, sp), 0)
            self.assertEqual(sp, old_sp - 104)
            return_pc = machine.reg_read(UC_ARM_REG_LR)
            # The exact bzero reached by the original protection helper uses q0/q1.
            for reg in simd_regs:
                machine.reg_write(reg, 0)
            for r in GPRS[:4] + (UC_ARM_REG_R12,):
                machine.reg_write(r, 0xdddddddd)
            machine.reg_write(UC_ARM_REG_CPSR, 0x580a01d3)
            machine.reg_write(UC_ARM_REG_PC, return_pc)
            called.append(address)
        uc.hook_add(UC_HOOK_CODE, helper, begin=0x800d8a26, end=0x800d8a26)
        self.run_to(uc, vm.VA, 0x800d73f8)
        self.assertEqual(called, [0x800d8a26])
        self.assertEqual([uc.reg_read(r) for r in GPRS], [0xed14] + original[1:])
        self.assertEqual(uc.reg_read(UC_ARM_REG_SP), old_sp)
        self.assertEqual([uc.reg_read(r) for r in simd_regs], simd_values)
        self.assertEqual(uc.reg_read(UC_ARM_REG_CPSR), old_cpsr | 0x20)

    def test_tail_replays_only_r8_and_keeps_all_flags_and_registers(self):
        uc = self.machine()
        uc.reg_write(UC_ARM_REG_R0, 0x80437e20)
        self.put(uc, 0x80437e20, 0x813f4000)
        for i, reg in enumerate(GPRS[1:]):
            uc.reg_write(reg, 0x7ffff000 + i * 4)
        old = [uc.reg_read(r) for r in GPRS]
        old_cpsr = uc.reg_read(UC_ARM_REG_CPSR)
        self.run_to(uc, vm.VA + 0x100, 0x800d7aec)
        old[8] = 0x813f6000
        self.assertEqual([uc.reg_read(r) for r in GPRS], old)
        self.assertEqual(uc.reg_read(UC_ARM_REG_CPSR), old_cpsr | 0x20)
        self.assertEqual(self.word(uc, 0x80437e20), 0x813f4000)

    def validator_fixture(self, changes=(), cp_changes=None):
        uc = self.machine()
        values = {
            vm.DATA: 6, vm.DATA + 4: 0,
            TABLE + 0x813 * 4: 0x85431001,
            L2 + 0xf4 * 4: 0x853f4612, L2 + 0xf5 * 4: 0x853f5612,
            TABLE + 0x20 * 4: 0x0201041e, TABLE + 0x47 * 4: 0x0471041e,
            TABLE + 0x51 * 4: 0x0511041e, TABLE + 0x900 * 4: 0x89110416,
            TABLE + 0x901 * 4: 0x89210416, TABLE + 0x902 * 4: 0x89310416,
            TABLE + 0xfff * 4: 0x85409001, 0x814093c0: 0x84004612,
            0x80456114: 0x80000000, 0x80456118: 0x84000000,
            0x80456120: 0x03000000, 0x80000810: 0x85400000,
            0x80437e20: 0x813f4000, 0x80437e28: 0x8544d000,
            THREAD + 0x59c: CPU, CPU + 0x80: 0x813f4700,
        }
        values.update(changes)
        for a, v in values.items():
            self.put(uc, a, v)
        cp = {'c2, c0, #0': 0x8540406a, 'c2, c0, #1': 0x8540406a,
              'c2, c0, #2': 2, 'c13, c0, #4': THREAD}
        cp.update(cp_changes or {})
        for ins in self.instructions:
            if ins.mnemonic != 'mrc':
                continue
            target = UC_ARM_REG_R5 if ', r5,' in ins.op_str else UC_ARM_REG_R0
            value = next(v for k, v in cp.items() if k in ins.op_str)
            def supply(machine, a, size, data):
                reg, value = data
                machine.reg_write(reg, value)
                machine.reg_write(UC_ARM_REG_PC, a + size)
            uc.hook_add(UC_HOOK_CODE, supply, (target, value), begin=ins.address, end=ins.address)
        return uc

    def test_validator_accepts_exact_mappings_and_preserves_original_dgt_record(self):
        uc = self.validator_fixture()
        before = bytes(uc.mem_read(vm.DATA, 0x60))
        self.run_to(uc, vm.VA + 0x400, vm.VA + 0xa00)
        self.assertEqual(self.word(uc, vm.DATA + 0x60), 0)
        self.assertEqual(self.word(uc, vm.DATA + 0x64), 8)
        self.assertEqual(bytes(uc.mem_read(vm.DATA, 0x60)), before)
        self.assertEqual(self.word(uc, vm.DATA + 0xa8), 0x813f4700)
        self.assertEqual(self.word(uc, vm.DATA + 0x70), 0x853f4612)
        self.assertEqual(self.word(uc, vm.DATA + 0x74), 0x853f5612)

    def test_validator_rejects_each_failed_contract(self):
        cases = [
            (1, [(vm.DATA, 5)], {}), (1, [(vm.DATA + 4, 1)], {}),
            (2, [], {'c2, c0, #0': 0x8540006a}),
            (2, [], {'c2, c0, #1': 0x8540006a}), (2, [], {'c2, c0, #2': 1}),
            (3, [(TABLE + 0x813 * 4, 0x85310402)], {}),
            (3, [(TABLE + 0x813 * 4, 0x853ff001)], {}),
            (3, [(TABLE + 0x813 * 4, 0x87000001)], {}),
            (4, [(L2 + 0xf4 * 4, 0x853f4613)], {}),
            (4, [(L2 + 0xf5 * 4, 0x853f6612)], {}),
            *[(5, [(TABLE + slot * 4, 0)], {}) for slot in [0x20, 0x47, 0x51, 0x900, 0x901, 0x902]],
            (6, [(TABLE + 0xfff * 4, 0)], {}), (6, [(0x814093c0, 0x84004613)], {}),
            (6, [(0x814093c0, 0x84004412)], {}),
            *[(7, [(a, 0)], {}) for a in [0x80456114, 0x80456118, 0x80456120, 0x80000810, 0x80437e20]],
            *[(8, [(0x80437e28, v)], {}) for v in [0x85409000, 0x87000000, 0x8544d001]],
            (9, [(CPU + 0x80, 0x80007ff8)], {}), (9, [(THREAD + 0x59c, 0)], {}),
            (9, [], {'c13, c0, #4': 0}), (9, [], {'c13, c0, #4': THREAD + 1}),
        ]
        for error, changes, cp in cases:
            with self.subTest(error=error, changes=changes, cp=cp):
                uc = self.validator_fixture(changes, cp)
                self.run_to(uc, vm.VA + 0x400, vm.VA + 0xa00)
                self.assertEqual(self.word(uc, vm.DATA + 0x60), error)
                self.assertEqual(self.word(uc, vm.DATA + 0x64), 7)

    def test_patch_guards_exact_layout_and_does_not_change_globals(self):
        payload = bytearray(vm.VA - 0x80001000)
        for a, expected, _, _ in vm.PATCHES:
            payload[a - 0x80001000:a - 0x80001000 + 4] = expected
        patched, plan = vm.patch_payload(bytes(payload), self.page, thumb_branch_w)
        self.assertEqual(len(plan), 4)
        self.assertEqual(patched[-4096:], self.page)
        changed = {i for i, (a, b) in enumerate(zip(payload, patched)) if a != b}
        allowed = {a - 0x80001000 + i for a, _, _, _ in vm.PATCHES for i in range(4)}
        self.assertLessEqual(changed, allowed)
        payload[vm.PATCHES[1][0] - 0x80001000] ^= 1
        with self.assertRaisesRegex(ValueError, 'unexpected VM hook'):
            vm.patch_payload(bytes(payload), self.page, thumb_branch_w)
        with self.assertRaisesRegex(ValueError, 'immediately follow'):
            vm.patch_payload(bytes(payload[:-1]), self.page, thumb_branch_w)
        self.assertEqual(vm.manifest(self.page)['success']['STATE'], 8)
        damaged = bytearray(self.page)
        damaged[0xf00] ^= 1
        with self.assertRaisesRegex(ValueError, 'frozen field'):
            vm.manifest(bytes(damaged))


if __name__ == '__main__':
    unittest.main()
