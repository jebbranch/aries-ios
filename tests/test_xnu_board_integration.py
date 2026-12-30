"""Instruction-level contracts for the board candidate's VM continuation.

Synthetic tables cannot prove hardware permissions. The separate firmware
audit must exercise the original protection helper and original installer.
"""
import struct
import unittest

from capstone import Cs, CS_ARCH_ARM, CS_MODE_ARM
from unicorn import UC_HOOK_CODE
from unicorn.arm_const import *

import test_xnu_vm_bootstrap as vf
from test_xnu_exception import clang_path
from build_kernel_entry_probe import assemble
import build_kernel_mmu_probe as mmu
import vm_bootstrap as vm


class BoardIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        clang = clang_path()
        if not clang:
            raise unittest.SkipTest("Clang is not installed")
        cls.page = assemble(clang, {"XNU_BOARD_CLOCK": 1,
                                    "XNU_SHIM_CODE_END": 0x813FA000,
                                    "XNU_SHIM_RESERVED_BYTES": 0x8000},
                            vm.SOURCE, section=vm.SECTION)

    def fixture(self):
        f = vf.VmBootstrapTests("runTest")
        f.page = self.page
        f.instructions = list(Cs(CS_ARCH_ARM, CS_MODE_ARM).disasm(self.page[:0xA00], vm.VA))
        return f

    def test_original_helper_is_called_for_code_rox_and_separate_data_rwnx(self):
        f = self.fixture()
        uc = f.machine()
        old_cpsr = uc.reg_read(UC_ARM_REG_CPSR)
        old_sp = uc.reg_read(UC_ARM_REG_SP)
        calls = []

        def helper(machine, address, size, data):
            args = [machine.reg_read(r) for r in vf.GPRS[:4]]
            sp = machine.reg_read(UC_ARM_REG_SP)
            calls.append(args + [f.word(machine, sp)])
            self.assertEqual(sp % 8, 0)
            machine.reg_write(UC_ARM_REG_PC, machine.reg_read(UC_ARM_REG_LR))

        uc.hook_add(UC_HOOK_CODE, helper, begin=0x800D8A26, end=0x800D8A26)
        f.run_to(uc, vm.VA, 0x800D73F8)
        self.assertEqual(calls, [[0x813F4000, 0x813FA000, 0x813F4000, 2, 0],
                                 [0x813FA000, 0x813FC000, 0x813FA000, 0, 1]])
        self.assertEqual(uc.reg_read(UC_ARM_REG_SP), old_sp)
        self.assertEqual(uc.reg_read(UC_ARM_REG_CPSR), old_cpsr | 0x20)

    def test_tail_skips_all_eight_reserved_pages_without_changing_end_kern(self):
        f = self.fixture()
        uc = f.machine()
        uc.reg_write(UC_ARM_REG_R0, 0x80437E20)
        f.put(uc, 0x80437E20, 0x813F4000)
        old_cpsr = uc.reg_read(UC_ARM_REG_CPSR)
        f.run_to(uc, vm.VA + 0x100, 0x800D7AEC)
        self.assertEqual(uc.reg_read(UC_ARM_REG_R8), 0x813FC000)
        self.assertEqual(f.word(uc, 0x80437E20), 0x813F4000)
        self.assertEqual(uc.reg_read(UC_ARM_REG_CPSR), old_cpsr | 0x20)

    def validator(self, changes=()):
        f = self.fixture()
        extra = {vf.L2 + n * 4: 0x85300000 + n * 0x1000 + 0x612
                 for n in range(0xF6, 0xFA)}
        extra.update({vf.L2 + 0xFA * 4: 0x853FA413,
                      vf.L2 + 0xFB * 4: 0x853FB413})
        extra.update(changes)
        uc = f.validator_fixture(extra.items())
        # Literal status EMIT has separate real-formatter tests. This fixture
        # checks that the VM continuation calls it before restoring its caller.
        def emit(machine, address, size, data):
            self.assertEqual(machine.reg_read(UC_ARM_REG_R0), 0x813F89C0)
            machine.reg_write(UC_ARM_REG_PC, machine.reg_read(UC_ARM_REG_LR))
        uc.hook_add(UC_HOOK_CODE, emit, begin=0x813F8900, end=0x813F8900)
        return f, uc

    def test_success_checks_all_pages_and_restores_original_state_before_resuming(self):
        f, uc = self.validator()
        original = [0x12340100 + i * 4 for i in range(14)]
        for reg, value in zip(vf.GPRS, original):
            uc.reg_write(reg, value)
        before_sp, before_cpsr = uc.reg_read(UC_ARM_REG_SP), uc.reg_read(UC_ARM_REG_CPSR)
        f.run_to(uc, vm.VA + 0x400, 0x800D8714)
        self.assertEqual([uc.reg_read(r) for r in vf.GPRS], [1] + original[1:])
        self.assertEqual(uc.reg_read(UC_ARM_REG_SP), before_sp)
        self.assertEqual(uc.reg_read(UC_ARM_REG_CPSR), before_cpsr | 0x20)
        self.assertEqual(f.word(uc, vm.DATA + 0x60), 0)
        self.assertEqual(f.word(uc, vm.DATA + 0x64), 8)

    def test_each_extra_page_with_wrong_permissions_is_rejected(self):
        for n in range(0xF6, 0xFC):
            with self.subTest(page=n):
                f, uc = self.validator({vf.L2 + n * 4: 0x85300000 + n * 0x1000 + 0x413
                                        if n < 0xFA else 0x85300000 + n * 0x1000 + 0x612}.items())
                f.run_to(uc, vm.VA + 0x400, vm.VA + 0xA00)
                self.assertEqual(f.word(uc, vm.DATA + 0x60), 4)
                self.assertEqual(f.word(uc, vm.DATA + 0x64), 7)

    def test_board_mode_requires_vm_and_has_one_independent_marker(self):
        with self.assertRaisesRegex(ValueError, "requires --vm-bootstrap"):
            mmu.build(b"", b"", "clang", board_clock=True)
        self.assertEqual(mmu.console_input_marker(False, False, board_clock=True),
                         "aries.xnu_clock=irq2")
        page = assemble(clang_path(), {"XNU_BOARD_CLOCK": 1, "XNU_DGT_PROVIDER": 1},
                        mmu.EXCEPTION_SOURCE, section=b".text.aries_xnu_exception")
        branch = next(Cs(CS_ARCH_ARM, CS_MODE_ARM).disasm(page[0x18:0x1C], 0xFFFF0018))
        self.assertEqual((branch.mnemonic, branch.op_str), ("b", "#0xffff01c0"))
        self.assertEqual(struct.unpack_from("<II", page, 0x1C0), (0xE51FF004, 0x813F7400))


if __name__ == "__main__":
    unittest.main()
