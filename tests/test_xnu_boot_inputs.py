"""Checks for the bounded startup CFG; test data is synthetic Thumb code."""

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from audit_xnu_boot_inputs import thumb_cfg


class StartupCfgTests(unittest.TestCase):
    def test_unconditional_branch_skips_undecodable_literal_pool(self):
        result = thumb_cfg(bytes.fromhex("01 e0 ff ff ff ff 70 47"), 0x1000, 0x1000, 0x1008)
        self.assertEqual(result["instruction_addresses"], ["0x1000", "0x1006"])
        self.assertEqual(result["calls"], [])
        self.assertEqual(result["exits"][0]["instruction"], "bx lr")

    def test_conditional_branch_retains_both_paths(self):
        result = thumb_cfg(bytes.fromhex("01 d0 70 47 ff ff 70 47"), 0x2000, 0x2000, 0x2008)
        self.assertEqual(result["instruction_addresses"], ["0x2000", "0x2002", "0x2006"])
        self.assertEqual(len(result["exits"]), 2)

    def test_noreturn_call_has_no_invented_fallthrough(self):
        result = thumb_cfg(bytes.fromhex("00 f0 00 f8 70 47"), 0x3000, 0x3000, 0x3006,
                           noreturn=(0x3004,))
        self.assertEqual(result["instruction_addresses"], ["0x3000"])
        self.assertEqual(result["calls"][0]["target"], "0x3004")

    def test_out_of_bounds_branch_is_reported(self):
        result = thumb_cfg(bytes.fromhex("03 e0"), 0x4000, 0x4000, 0x4002)
        self.assertEqual(result["exits"], [{"address": "0x4000", "reason": "branch outside bounds",
                                           "target": "0x400a"}])

    def test_wide_instruction_cannot_read_past_scope_end(self):
        # A complete BL exists in the buffer, but its second halfword lies
        # outside this audit's scope and must not become an invented call.
        result = thumb_cfg(bytes.fromhex("00 f0 00 f8"), 0x5000, 0x5000, 0x5002)
        self.assertEqual(result["instruction_addresses"], [])
        self.assertEqual(result["calls"], [])
        self.assertEqual(result["exits"], [{"address": "0x5000", "reason": "undecodable"}])

    def test_fallthrough_to_scope_end_is_reported(self):
        result = thumb_cfg(bytes.fromhex("00 bf"), 0x6000, 0x6000, 0x6002)
        self.assertEqual(result["exits"], [{"address": "0x6000", "reason": "fallthrough outside bounds",
                                           "target": "0x6002"}])

    def test_it_predicated_returns_retain_skipped_fallthrough(self):
        # IT EQ; POP/LDM PC; BX LR. The final return remains reachable when
        # the predicated return is skipped, including a wide non-SP LDM.
        for instruction in ("10 bd", "b0 e8 10 80"):
            with self.subTest(instruction=instruction):
                code = bytes.fromhex("08 bf " + instruction + " 70 47")
                result = thumb_cfg(code, 0x7000, 0x7000, 0x7000 + len(code))
                self.assertEqual(result["instruction_addresses"][-1], hex(0x7000 + len(code) - 2))
                self.assertTrue(result["exits"][0]["conditional"])
                self.assertEqual(result["exits"][1]["instruction"], "bx lr")

    def test_it_predicated_noreturn_call_retains_skipped_fallthrough(self):
        code = bytes.fromhex("08 bf 00 f0 00 f8 70 47")
        result = thumb_cfg(code, 0x8000, 0x8000, 0x8008, noreturn=(0x8006,))
        self.assertEqual(result["instruction_addresses"], ["0x8000", "0x8002", "0x8006"])
        self.assertEqual(result["exits"][0]["instruction"], "bx lr")

    def test_unconditional_wide_ldm_pc_has_no_invented_fallthrough(self):
        result = thumb_cfg(bytes.fromhex("b0 e8 10 80 00 bf"), 0x9000, 0x9000, 0x9006)
        self.assertEqual(result["instruction_addresses"], ["0x9000"])
        self.assertEqual(result["exits"][0]["instruction"], "ldm.w r0!, {r4, pc}")


if __name__ == "__main__":
    unittest.main()
