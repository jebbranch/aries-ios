"""Post-run consistency check for rf1. No change to the preflight model or image."""
import hashlib
import json
from pathlib import Path
import sys
import unittest

from unicorn.arm_const import UC_ARM_REG_SP

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import audit_xnu_printf_log as joint
import audit_xnu_printf_readiness as rf1
from build_printf_readiness_probe import FIELDS

IMAGE_SHA256 = "d377b1331ef4f81524763448db6b88342d660fb64d9879edb84239f48203c899"
# The 32 transcribed lines in 90c3e9e, with LF after each line (not the JPEG hash).
ROWS_SHA256 = "75c47e73e37e595724470a7bcbfc87ce3b075f33d8e9cd12e8520f22bba05309"


class PhotoInputs(rf1.Observer):
    """Change only the arm_init input SP and/or the controller's own MRC input."""

    def __init__(self, use_entry_stack, use_sampled_mpidr):
        super().__init__("F0")
        self.use_entry_stack = use_entry_stack
        self.use_sampled_mpidr = use_sampled_mpidr

    def attach(self, machine):
        super().attach(machine)
        if self.use_entry_stack:
            # Original 14G61 entry literal calculation, before the VM call frames.
            machine.reg_write(UC_ARM_REG_SP, 0x803E6FB0)

    def _controller_inputs(self, machine):
        super()._controller_inputs(machine)
        if self.use_sampled_mpidr:
            # Photo evidence is local to the read at 813F9878. Keep DGT unchanged.
            self.inputs["mpidr"] = 0x80000000


class ReadinessReplayTests(unittest.TestCase):
    def photo_rows(self):
        # Use the archived transcription as an independent reference. Exclude
        # the earlier template with XXXXXXXX placeholders.
        doc = (ROOT / "docs/aries-xnu-printf-readiness.md").read_text(encoding="utf-8")
        blocks = [block.split("```", 1)[0] for block in doc.split("```text\n")[1:]]
        matches = [block for block in blocks if hashlib.sha256(block.encode()).hexdigest() == ROWS_SHA256]
        self.assertEqual(len(matches), 1, "expected the original 32-line rf1 photo transcription")
        return matches[0].splitlines()

    def test_transcription_has_all_report_fields_in_order(self):
        rows = self.photo_rows()
        self.assertEqual(rows[0], "RF1 RETURN")
        self.assertEqual(len(rows), 32)
        self.assertEqual([line[:8] for line in rows[1:]], [(name + ":").ljust(8) for name, _ in FIELDS])
        for line in rows[1:]:
            self.assertRegex(line[8:], r"^[0-9A-F]{8}$")

    def test_two_independent_model_inputs_explain_only_their_own_screen_rows(self):
        firmware = ROOT / "firmware/extracted/kernelcache.iphone5.macho"
        candidate = ROOT / "out/boot-probe/aries-xnu-read-rf1.img"
        metadata = candidate.with_suffix(".json")
        if not all(path.is_file() for path in (firmware, candidate, metadata)):
            self.skipTest("local 14G61 kernelcache, frozen rf1 image and manifest required")
        image = candidate.read_bytes()
        self.assertEqual(hashlib.sha256(image).hexdigest(), IMAGE_SHA256)
        manifest = json.loads(metadata.read_text())
        macho = firmware.read_bytes()
        photo = self.photo_rows()
        for stack, mpidr in ((False, False), (True, False), (False, True), (True, True)):
            with self.subTest(entry_stack=stack, sampled_mpidr=mpidr):
                result = joint.audit(macho, image, manifest, extension=PhotoInputs(stack, mpidr))
                self.assertTrue(result["passed"], [k for k, ok in result["checks"].items() if not ok])
                self.assertEqual(len(result["active_boundaries"]), 281)
                self.assertEqual(len(result["active_writes"]), 68)
                expected = photo.copy()
                if not stack:
                    expected[photo.index("SP:     803E6F00")] = "SP:     803E1F40"
                if not mpidr:
                    expected[photo.index("MPIDR:  80000000")] = "MPIDR:  00000000"
                self.assertEqual(result["screen_rows"], expected)
