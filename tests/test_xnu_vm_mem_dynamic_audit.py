"""MB3 audit model guards: 43-line raster and reachable capture sites."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import arm_init as ai
import audit_xnu_arm_init as audit
import audit_xnu_vm_mem as host
import vm_mem_dynamic as d


class DynamicAuditModelTests(unittest.TestCase):
    def test_raster_accepts_the_43_line_mb3_report_and_rejects_other_extents(self):
        vectors = bytearray(ai.PAGE)
        vectors[0x800 + ord("A") - 32] = 1
        vectors[0x848] = 0x80
        lines = [""] * 42 + ["A"]
        pixels = audit.raster(lines, vectors, rows=43)
        self.assertEqual(len(pixels), 832 * 2160)
        for dy in (0, 1):
            start = (16 + 42 * 19 + dy) * 2160 + 48
            self.assertEqual(pixels[start:start + 6], b"\xff" * 6)
        for wrong in (lines[:-1], lines + [""], ["A"] * 32):
            with self.assertRaises(ValueError):
                audit.raster(wrong, vectors, rows=43)
        with self.assertRaises(ValueError):
            audit.raster(lines, vectors)

    def test_variant_sets_are_unique_and_cover_every_reachable_site(self):
        self.assertEqual(d.GOOD[0], "original")
        self.assertEqual(len(set(d.GOOD)), len(d.GOOD))
        self.assertEqual(len(set(d.BROKEN)), len(d.BROKEN))
        self.assertFalse(set(d.GOOD) & set(d.BROKEN))
        self.assertEqual(set(d.GOOD[1:]), set(d.CACHE_GEOMETRY))
        self.assertEqual(len(d.GOOD) - 1, 9)
        reachable = {spec["pc"] for spec in d.BROKEN.values()}
        all_pcs = {pc for pcs in d.PC_BY_CODE.values() for pc in pcs}
        self.assertEqual(reachable, all_pcs - {d.EMPTY_HEAD0_PC, d.EMPTY_HEAD1_PC,
                                               d.COUNT_USED_PC})
        # Every site code agrees with the stub table.
        for name, spec in d.BROKEN.items():
            self.assertIn(spec["pc"], d.PC_BY_CODE[spec["error"]], name)
        self.assertEqual(len(d.SITE_PCS), 16)

    def test_dynamic_trace_state_extent_and_broken_registry(self):
        trace = host.Trace("original", dynamic=d)
        self.assertEqual(trace.state_words, 42)
        self.assertNotIn(0x813F8E00, trace.points)
        self.assertNotIn(0x813F8E1C, trace.points)
        self.assertEqual(d.geometry_contract(64, 63, 256), (64, 256))
        self.assertEqual(d.expected_counts(0, 256), (7008, 0, 0))
        self.assertEqual(d.expected_counts(1, 256), (6752, 250, 6))


if __name__ == "__main__":
    unittest.main()
