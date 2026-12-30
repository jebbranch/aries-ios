"""Compose explicit window-like snapshots with the independent raw host model.

These firmware-free inputs are test data. Pinned-image replay is a separate
local audit; assigning expected metadata cannot authenticate an audit JSON.
"""
from copy import deepcopy
from pathlib import Path
import struct
import sys
import unittest

from unicorn import arm_const as arm

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import audit_xnu_fiq_window as window
import audit_xnu_fiq_window_capture as capture
import fiq_capture_model as model
from test_xnu_exception import clang_path


def sample_boundary(pc=window.START):
    return {"pc": pc, "gprs": [0x80001000 + i * 0x101 for i in range(13)],
            "sp": 0x803E1F00, "lr": 0x813F57F4, "cpsr": 0x60000993}


class FiqWindowCaptureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        clang = clang_path()
        if not clang:
            raise unittest.SkipTest("Clang is not installed")
        cls.page = model.build(clang)
        # Deliberate repeated PC tests dynamic indexing rather than PC dedup.
        cls.boundaries = [sample_boundary(), sample_boundary()]
        cls.boundaries[1]["gprs"][:3] = [0, 0xFFFFFFFF, 0xA7A7A7A7]
        cls.result = capture.run_cases(cls.boundaries, cls.page)

    def test_every_dynamic_snapshot_and_sensitivity_input_preserves_full_raw_and_writes(self):
        self.assertTrue(self.result["passed"])
        self.assertEqual(self.result["counts"]["captures"], 10)
        self.assertEqual([row["input"]["window_index"] for row in self.result["captures"]],
                         [0] * 5 + [1] * 5)
        for index in (0, 1):
            row = self.result["captures"][index * 5]
            self.assertEqual(row["input"]["kind"], "window_replay_snapshot")
            self.assertEqual(row["raw_record"]["spsr_fiq"], 0x60000993)
            self.assertEqual(row["input"]["svc_bank"],
                             self.boundaries[index]["gprs"][8:] + [0x803E1F00, 0x813F57F4])
            self.assertTrue(all(row["checks"].values()))
            self.assertEqual(len(row["writes"]), 9)

    def test_explicit_sensitivity_rows_cover_arm_thumb_f0_f1_and_data_edges(self):
        rows = [row["input"] for row in self.result["captures"][:5]]
        changed = rows[1:]
        self.assertEqual({row["saved_cpsr"] & 0x60 for row in changed}, {0, 0x20, 0x40, 0x60})
        self.assertEqual(changed[0]["shared"][:3], [0, 0, 0])
        self.assertEqual(changed[1]["shared"][:3], [0xFFFFFFFF] * 3)
        self.assertTrue(all(row["kind"].startswith("host_sensitivity_") for row in changed))
        # Entry values are explicit A32/LE/FIQ inputs; never copy snapshot IT bits.
        self.assertTrue(all(row["host_entry_cpsr"] & 0x0600FC3F == 0x11 for row in rows))

    def test_every_capture_boundary_reentry_only_invalidates_and_preserves_prefix(self):
        rows = self.result["modeled_fiq_reentries"]
        self.assertEqual(len(rows), 76)
        for index in (0, 1):
            own = [row for row in rows if row["window_index"] == index]
            self.assertEqual([row["capture_index"] for row in own], list(range(38)))
            self.assertTrue(all(row["passed"] for row in own))
            self.assertEqual(own[-1]["capture_pc"], model.CODE + model.HALT_OFFSET)
            self.assertTrue(any(row["prefix_had_completion"] for row in own))
            self.assertTrue(any(not row["prefix_had_completion"] for row in own))

    def test_six_missing_strs_still_complete_cookie_but_fail_raw_and_write_checks(self):
        rows = self.result["omitted_payload_stores"]
        self.assertEqual(len(rows), 12)
        self.assertTrue(all(row["passed"] for row in rows))
        for index in (0, 1):
            self.assertEqual(sorted(row["payload_offset"] for row in rows if row["window_index"] == index),
                             list(range(12, 36, 4)))

    def test_preclaim_second_svc_event_counterexample_is_required(self):
        rows = self.result["preclaim_second_svc_counterexamples"]
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(row["passed"] for row in rows))
        self.assertTrue(all(row["first_host_raw_lr"] != row["second_host_raw_lr"] for row in rows))

    def test_inverse_initialization_prevents_expected_a7_payload_from_hiding_missing_str(self):
        boundary = sample_boundary()
        boundary["gprs"][:3] = [0xA7A7A7A7] * 3
        case = next(capture.capture_inputs(boundary, 0))
        fix = capture.fixture(self.page, case)
        self.assertEqual(struct.unpack_from("<6I", fix.record(), 12),
                         tuple(word ^ 0xFFFFFFFF for word in capture.expected_payload(case)))
        before = capture.data_page(fix)
        capture.enter(fix, case)
        self.assertTrue(capture.acceptance(fix, case, before)["passed"])

    def test_corrupted_payload_source_is_not_accepted_even_when_cookie_completes(self):
        case = next(capture.capture_inputs(sample_boundary(), 0))
        faulty = bytearray(self.page)
        store = next(item for item in capture.payload_stores(self.page)
                     if item.operands[1].mem.disp == 24)
        offset = store.address - model.CODE
        # STR r3 instead of raw r0; the source snapshot deliberately differs.
        word, = struct.unpack_from("<I", faulty, offset)
        struct.pack_into("<I", faulty, offset, (word & ~0xF000) | 0x3000)
        fix = capture.fixture(bytes(faulty), case)
        before = capture.data_page(fix)
        capture.enter(fix, case)
        result = capture.acceptance(fix, case, before)
        self.assertTrue(result["checks"]["completion_shape"])
        self.assertFalse(result["checks"]["six_raw_fields_exact"])
        self.assertFalse(result["passed"])

    def test_snapshot_fields_are_validated_without_normalizing_cpsr(self):
        capture.validate_boundaries([sample_boundary()])
        for field, invalid in (("cpsr", 0x60000192), ("pc", window.START + 2),
                               ("lr", -1), ("sp", True), ("gprs", [0] * 12)):
            boundary = sample_boundary()
            boundary[field] = invalid
            with self.subTest(field=field), self.assertRaises(ValueError):
                capture.validate_boundaries([boundary])
        with self.assertRaises(ValueError):
            capture.validate_boundaries([])

    def test_consumer_rejects_unpinned_failed_reordered_or_guard_changed_reports(self):
        # This object tests schema checks only. It is not image execution evidence.
        report = {"image_sha256": window.EXPECTED_IMAGE_SHA256, "passed": True,
                  "checks": dict.fromkeys(capture.REQUIRED_SOURCE_CHECKS, True),
                  "start_pc_inclusive": window.START, "end_pc_exclusive": window.END,
                  "boundary_count": len(window.EXPECTED_PATH),
                  "boundaries": [sample_boundary(pc) for pc in window.EXPECTED_PATH],
                  "guard": {"pc": window.GUARD, "bytes": window.GUARD_BYTES.hex(),
                            "expected_bytes": window.GUARD_BYTES.hex()}}
        self.assertEqual(len(capture.validate_window(report)), len(window.EXPECTED_PATH))
        variants = []
        for field, value in (("image_sha256", "0" * 64), ("passed", False),
                             ("checks", {}), ("checks", {"bad": False}),
                             ("boundary_count", 1), ("end_pc_exclusive", window.END + 4)):
            changed = deepcopy(report)
            changed[field] = value
            variants.append(changed)
        changed = deepcopy(report)
        changed["boundaries"].reverse()
        variants.append(changed)
        changed = deepcopy(report)
        changed["guard"]["bytes"] = "00" * len(window.GUARD_BYTES)
        variants.append(changed)
        # A summary flag cannot substitute for any source-level check.
        for name in capture.REQUIRED_SOURCE_CHECKS:
            changed = deepcopy(report)
            del changed["checks"][name]
            variants.append(changed)
        for changed in variants:
            with self.subTest(changed=changed.keys()), self.assertRaises(ValueError):
                capture.validate_window(changed)


if __name__ == "__main__":
    unittest.main()
