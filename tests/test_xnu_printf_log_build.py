"""Keep the active literal printf candidate separate from continuation/IRQ modes."""
import inspect
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import build_kernel_mmu_probe as mmu


class PrintfLogBuildTests(unittest.TestCase):
    def options(self, **overrides):
        options = dict(console=True, exception_report=True,
                       exception_registers=True, dgt_clock_provider=True,
                       vm_bootstrap=True, printf_log=True)
        options.update(overrides)
        return options

    def test_sctlr_snapshot_requires_entry_diagnostics_and_keeps_a_unique_marker(self):
        with self.assertRaisesRegex(ValueError, "SCTLR diagnostics requires"):
            mmu.build(b"", b"", "clang", **self.options(printf_sctlr_diagnostics=True))
        with self.assertRaisesRegex(ValueError, "entry diagnostics requires"):
            mmu.build(b"", b"", "clang", printf_sctlr_diagnostics=True,
                      printf_entry_diagnostics=True)
        with self.assertRaisesRegex(ValueError, "known stock Aries RAM boot image"):
            mmu.build(b"", b"", "clang", **self.options(
                printf_entry_diagnostics=True, printf_sctlr_diagnostics=True))
        self.assertIs(inspect.signature(mmu.build).parameters[
            "printf_sctlr_diagnostics"].default, False)
        self.assertEqual(mmu.console_input_marker(
            False, False, True, False, True, printf_log=True,
            printf_entry_diagnostics=True, printf_sctlr_diagnostics=True), "aries.xnu_log=prl3")

    def test_entry_diagnostics_require_explicit_printf_mode(self):
        with self.assertRaisesRegex(ValueError, "entry diagnostics requires"):
            mmu.build(b"", b"", "clang", printf_entry_diagnostics=True)
        self.assertEqual(mmu.console_input_marker(
            False, False, True, False, True, printf_log=True,
            printf_entry_diagnostics=True), "aries.xnu_log=prl2")
        self.assertIs(inspect.signature(mmu.build).parameters[
            "printf_entry_diagnostics"].default, False)
        with self.assertRaisesRegex(ValueError, "known stock Aries RAM boot image"):
            mmu.build(b"", b"", "clang", **self.options(printf_entry_diagnostics=True))

    def test_capture_clock_and_vm_requirements_fail_before_firmware_parsing(self):
        for missing in ("console", "exception_report", "exception_registers",
                        "dgt_clock_provider", "vm_bootstrap"):
            with self.subTest(missing=missing), self.assertRaisesRegex(
                    ValueError, "printf log requires"):
                mmu.build(b"", b"", "clang", **self.options(**{missing: False}))

    def test_active_literal_cannot_enable_irq_panic_or_another_progress_probe(self):
        for mode in ("board_clock", "panic_log", "generic_timer_probe",
                     "exception_self_test", "arm_init_progress", "arm_init_cpu_state"):
            with self.subTest(mode=mode), self.assertRaisesRegex(
                    ValueError, "printf log cannot combine"):
                mmu.build(b"", b"", "clang", **self.options(**{mode: True}))

    def test_valid_mode_reaches_the_existing_stock_input_guard(self):
        with self.assertRaisesRegex(ValueError, "known stock Aries RAM boot image"):
            mmu.build(b"", b"", "clang", **self.options())

    def test_printf_mode_is_explicit_and_does_not_change_existing_markers(self):
        self.assertIs(inspect.signature(mmu.build).parameters["printf_log"].default, False)
        self.assertEqual(mmu.console_input_marker(
            False, False, True, False, True, dgt_clock_provider=True,
            vm_bootstrap=True, printf_log=True), "aries.xnu_log=prl1")
        cases = (
            ({"panic_log": True}, "aries.xnu_log=plg1"),
            ({"board_clock": True}, "aries.xnu_clock=irq3"),
            ({"vm_bootstrap": True}, "aries.xnu_vm=vm1"),
            ({"dgt_clock_provider": True}, "aries.xnu_timer=dgt1"),
            ({}, "aries.xnu_exception=exc3"),
        )
        for options, marker in cases:
            with self.subTest(options=options):
                self.assertEqual(mmu.console_input_marker(
                    False, False, True, False, True, **options), marker)


if __name__ == "__main__":
    unittest.main()
