"""Exact local F0 window replay; no firmware, exception or device delivery."""
from pathlib import Path
import struct
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from build_kernel_entry_probe import assemble
from test_xnu_exception import clang_path
import audit_xnu_fiq_window as window
import printf_log as plog
import vm_bootstrap as vm


class FiqWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        compiler = clang_path()
        if not compiler:
            raise unittest.SkipTest("Clang is not installed")
        options = {"XNU_PRINTF_LOG": 1, "XNU_PRINTF_ENTRY_DIAGNOSTICS": 1,
                   "XNU_PRINTF_SCTLR_DIAGNOSTICS": 1,
                   "XNU_SHIM_CODE_END": 0x813FA000, "XNU_SHIM_RESERVED_BYTES": 0x8000}
        cls.vm = assemble(compiler, options, vm.SOURCE, section=vm.SECTION)
        cls.controller = assemble(compiler, options, plog.SOURCE, section=plog.SECTION)

    def run_window(self, controller=None, vm_page=None, initial=None):
        return window.trace_pages(vm_page or self.vm, controller or self.controller, initial)

    def test_exact_32_instruction_path_rejects_f0_and_returns_before_diag_copy(self):
        result = self.run_window()
        self.assertTrue(result["passed"], result["checks"])
        self.assertEqual(result["boundary_count"], 32)
        self.assertEqual(tuple(x["pc"] for x in result["boundaries"]), window.EXPECTED_PATH)
        self.assertNotIn(window.END, [b["pc"] for b in result["boundaries"]])
        self.assertEqual(result["end_pc_exclusive"], 0x813F57F4)
        self.assertFalse(result["translation_register_accesses"])
        self.assertFalse(result["page_table_or_high_vector_accesses"])
        self.assertEqual(result["guard"]["bytes"], window.GUARD_BYTES.hex())
        self.assertEqual(result["controller_full_context_before"], result["controller_full_context_after"])

    def test_all_25_writes_are_exact_and_stay_inside_private_caller_stack(self):
        result = self.run_window()
        self.assertEqual(result["writes"], result["expected_writes"])
        self.assertEqual(len(result["writes"]), 25)
        self.assertEqual(len(result["reads"]), 16)
        self.assertFalse(result["private_region"]["writes"])
        sp = result["controller_entry_context"]["sp"]
        self.assertEqual(min(w["address"] for w in result["writes"]), sp-80)
        self.assertEqual(max(w["address"]+w["size"] for w in result["writes"]), sp)
        self.assertEqual(result["writes"][-1], {"pc": 0x813F6B04, "address": sp-72, "size": 4, "value": 2})

    def test_each_of_four_preparation_stores_is_required(self):
        for offset in (0x7D4, 0x7D8, 0x7DC, 0x7E0):
            with self.subTest(offset=offset):
                changed = bytearray(self.vm)
                changed[offset:offset+4] = bytes.fromhex("0000a0e1")
                result = self.run_window(vm_page=bytes(changed))
                self.assertFalse(result["passed"])
                self.assertFalse(result["checks"]["exact_25_stack_writes"])

    def test_each_diagnostic_store_and_rejected_stage_store_is_required(self):
        for offset in (0x10, 0x18, 0x20, 0x2C, 0xB04):
            with self.subTest(offset=offset):
                changed = bytearray(self.controller)
                changed[offset:offset+4] = bytes.fromhex("0000a0e1")
                result = self.run_window(controller=bytes(changed))
                self.assertFalse(result["passed"])
                self.assertFalse(result["checks"]["exact_25_stack_writes"])

    def test_low_mask_guard_bytes_cannot_be_substituted(self):
        changed = bytearray(self.controller)
        # Change the comparison to accept only a different mask. F0 still
        # rejects, so path/count evidence alone would miss this mutation.
        struct.pack_into("<I", changed, 0x34, 0xE35100D2)
        result = self.run_window(controller=bytes(changed))
        self.assertTrue(result["checks"]["exact_instruction_path"])
        self.assertFalse(result["checks"]["original_f_guard_bytes"])
        self.assertFalse(result["passed"])

    def test_api_cpsr_and_executed_mrs_are_separate_unmodified_observations(self):
        result = self.run_window()
        observation = result["cpsr_observation"]
        boundaries = result["boundaries"]
        mrs_before = next(b for b in boundaries if b["pc"] == plog.ENTRY+4)
        mrs_after = next(b for b in boundaries if b["pc"] == plog.ENTRY+8)
        self.assertEqual(observation["controller_mrs"]["hook_cpsr_api_raw"], mrs_before["cpsr"])
        self.assertEqual(observation["controller_mrs"]["executed_mrs_result_in_next_r12"], mrs_after["gprs"][12])
        self.assertEqual([x["boundary_index"] for x in observation["nonzero_itstate_api_boundaries"]],
                         [i for i, b in enumerate(boundaries) if b["cpsr"] & 0x0600FC00])

    def test_audit_rejects_unbound_artifacts_before_firmware_or_emulator(self):
        with self.assertRaisesRegex(ValueError, "exact pinned prl3"):
            window.audit(b"not firmware", b"not prl3", {"image_sha256": window.EXPECTED_IMAGE_SHA256})


if __name__ == "__main__":
    unittest.main()
