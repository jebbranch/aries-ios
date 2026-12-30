"""Fail-closed integration checks for the independent synthetic FIQ mode."""
import struct
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import build_kernel_mmu_probe as mmu
from test_xnu_exception import flat_fixture, clang_path


class FiqIntegrationTests(unittest.TestCase):
    def test_mode_rejects_missing_prerequisites_before_firmware(self):
        for options in ({}, {'console': True}, {'console': True, 'exception_report': True}):
            with self.subTest(options=options), self.assertRaisesRegex(ValueError, 'FIQ self-test requires'):
                mmu.build(b'', b'', 'clang', fiq_self_test=True, **options)

    def test_mode_rejects_all_other_progress_and_diagnostics_before_firmware(self):
        for option in ('board_clock', 'vm_bootstrap', 'dgt_clock_provider',
                       'generic_timer_probe', 'exception_self_test', 'arm_init_progress',
                       'arm_init_cpu_state', 'panic_log', 'printf_log',
                       'printf_entry_diagnostics', 'printf_sctlr_diagnostics'):
            with self.subTest(option=option), self.assertRaisesRegex(ValueError, 'cannot combine'):
                mmu.build(b'', b'', 'clang', console=True, exception_report=True,
                          exception_registers=True, fiq_self_test=True, **{option: True})

    def test_only_opt_in_patches_guarded_fiq_vector_and_preserves_irq(self):
        clang = clang_path()
        if not clang:
            self.skipTest('Clang not installed')
        page = mmu.assemble(clang, {'XNU_FIQ_SELF_TEST': 1, 'XNU_EXCEPTION_REGISTERS': 1},
                            mmu.EXCEPTION_SOURCE, section=b'.text.aries_xnu_exception')
        flat = bytearray(flat_fixture())
        offset = mmu.XNU_VECTOR_PAGE - (mmu.VIRT_BASE + mmu.PAGE)
        flat[offset + 0x1c:offset + 0x20] = bytes.fromhex('6cf08fe2')
        expected_irq = bytes(flat[offset + 0x18:offset + 0x1c])
        result, plan = mmu.patch_flat(bytes(flat), console=True, exception_report=True,
                                    exception_page=page, fiq_self_test=True)
        self.assertEqual(result[offset + 0x18:offset + 0x1c], expected_irq)
        self.assertEqual(result[offset + 0x1c:offset + 0x20], page[0x1c:0x20])
        self.assertTrue(any(p['vm_address'] == 0x8000401c for p in plan))
        flat[offset + 0x1c] ^= 1
        with self.assertRaisesRegex(ValueError, 'unexpected XNU fiq vector'):
            mmu.patch_flat(bytes(flat), console=True, exception_report=True,
                           exception_page=page, fiq_self_test=True)
        self.assertEqual(struct.unpack_from('<I', page, 0x1c4)[0], 0x813f4000)
        q = page[0x800 + ord('Q') - 32]
        self.assertEqual(q, 36)
        self.assertEqual(page[0x840 + q * 8:0x848 + q * 8],
                         bytes.fromhex('3c4242424a443a00'))

    def test_marker_is_explicit_and_old_default_is_preserved(self):
        self.assertEqual(mmu.console_input_marker(False, False, fiq_self_test=True),
                         'aries.xnu_fiq=fiq1')
        self.assertEqual(mmu.console_input_marker(False, False), 'aries.xnu_console=con2')
