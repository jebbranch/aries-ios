"""Keep the fixed panic logger independent of continuation/IRQ experiments."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import build_kernel_mmu_probe as mmu


class PanicLogBuildTests(unittest.TestCase):
    def test_capture_and_mapping_requirements_fail_before_firmware_parsing(self):
        for missing in ("console", "exception_report", "exception_registers"):
            options = dict(console=True, exception_report=True,
                           exception_registers=True, panic_log=True)
            options[missing] = False
            with self.subTest(missing=missing), self.assertRaisesRegex(
                    ValueError, "panic log requires"):
                mmu.build(b"", b"", "clang", **options)

    def test_fixed_panic_path_cannot_enable_a_continuation_or_injected_fault(self):
        for mode in ("board_clock", "vm_bootstrap", "dgt_clock_provider",
                     "generic_timer_probe", "exception_self_test",
                     "arm_init_progress", "arm_init_cpu_state"):
            options = dict(console=True, exception_report=True,
                           exception_registers=True, panic_log=True)
            options[mode] = True
            with self.subTest(mode=mode), self.assertRaisesRegex(
                    ValueError, "panic log cannot combine"):
                mmu.build(b"", b"", "clang", **options)

    def test_markers_keep_panic_and_existing_experiments_distinct(self):
        self.assertEqual(mmu.console_input_marker(
            False, False, True, False, True, panic_log=True), "aries.xnu_log=plg1")
        self.assertEqual(mmu.console_input_marker(
            False, False, True, False, True), "aries.xnu_exception=exc3")
        self.assertEqual(mmu.console_input_marker(
            False, False, board_clock=True), "aries.xnu_clock=irq3")


if __name__ == "__main__":
    unittest.main()
