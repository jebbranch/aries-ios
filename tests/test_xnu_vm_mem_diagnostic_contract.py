"""Firmware-free MB2 report contract: rejected diagnostics are not VM success."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import arm_init as ai
import vm_mem_bootstrap as mb
import vm_mem_diagnostic as md


def successful_words():
    words = list(md.FIXED)
    words[3:5] = [0x803E6F40, 0x803E6E80]
    words[28] = 0x60000193
    words[31:34] = [2, 1, 8]
    return words


def rejected_words(stage=3, error=79, slot=1):
    words = successful_words()
    words[0:2] = [error, stage]
    words[29:31] = [slot, 0]
    words[31:34] = [64, 63, 256]
    offset = 0 if error == 79 else 4
    index = slot-1
    extent = md.COUNT if stage == 3 else md.FREE
    head = md.QUEUE + ((md.PPN+index) & 1)*8
    expected = (head if index < 2 else md.ARRAY+(index-2)*40) if not offset else (
        head if index >= extent-2 else md.ARRAY+(index+2)*40)
    words[35:41] = [next(pc for pc, off in md.LINK_COMPARE.items() if off == offset),
                    md.ARRAY+index*40+offset, 0x80435B74, expected, slot, md.FAIL_COOKIE]
    if stage == 3:
        words[17:25] = [0]*8
        words[26:29] = [0]*3
    else:
        words[20:23] = [0]*3
    return words


class DiagnosticReportTests(unittest.TestCase):
    def test_reports_keep_old_fields_and_use_a_distinct_marker(self):
        self.assertEqual(md.FIELDS[:31], mb.FIELDS)
        self.assertEqual(md.FIXED[:31], mb.FIXED)
        self.assertEqual((md.WORDS, md.LINES, md.CLEAR_HEIGHT), (41, 42, 832))
        self.assertEqual(md.MARKER, "aries.xnu_mem=mb2")
        self.assertNotEqual(md.MARKER, mb.MARKER)
        self.assertEqual(md.SITES, mb.SITES)
        self.assertEqual(len(set(md.FIELDS)), 41)
        self.assertTrue(all(len(name) <= 9 for name in md.FIELDS))
        self.assertLessEqual(md.STATE+md.WORDS*4, ai.END)

    def test_full_vm_and_failed_link_are_separate_outcomes(self):
        words = successful_words()
        self.assertTrue(all(md.screen_checks(words).values()))
        self.assertFalse(all(md.diagnostic_checks(words).values()))
        for stage in (3, 5):
            for error in (79, 80):
                for slot in (1, 2, 3500, md.COUNT if stage == 3 else md.FREE):
                    with self.subTest(stage=stage, error=error, slot=slot):
                        failed = rejected_words(stage, error, slot)
                        self.assertTrue(all(md.diagnostic_checks(failed).values()))
                        self.assertTrue(all(md.diagnostic_checks(tuple(failed)).values()))
                        self.assertFalse(all(md.screen_checks(failed).values()))

    def test_incomplete_capture_wrong_tuple_and_stale_success_are_rejected(self):
        words = rejected_words()
        for i in (2, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 25, 29, 30,
                  31, 32, 33, 34, 35, 36, 38, 39, 40):
            with self.subTest(field=md.FIELDS[i]):
                broken = words.copy()
                broken[i] ^= 1
                self.assertFalse(all(md.diagnostic_checks(broken).values()))
        for error in (0, 78, 81, 82):
            broken = words.copy()
            broken[0] = error
            self.assertFalse(all(md.diagnostic_checks(broken).values()))
        broken = words.copy()
        broken[37] = broken[38]
        self.assertFalse(all(md.diagnostic_checks(broken).values()))
        for slot in (0, md.COUNT+1):
            broken = words.copy()
            broken[29] = broken[39] = slot
            self.assertFalse(all(md.diagnostic_checks(broken).values()))
        # A captured zero is data, distinct from an absent completion cookie.
        broken = words.copy()
        broken[37] = 0
        self.assertTrue(all(md.diagnostic_checks(broken).values()))

    def test_geometry_default_and_cap_preserve_raw_sample(self):
        for geometry, colors in ((0, 32), (1, 1), (4, 4), (64, 64), (128, 128), (256, 128)):
            words = rejected_words()
            words[31:34] = [geometry, colors-1, colors*4]
            self.assertTrue(all(md.diagnostic_checks(words).values()))
        words[31:34] = [3, 2, 12]
        self.assertFalse(all(md.diagnostic_checks(words).values()))

    def test_parser_requires_all_rows_in_order_and_unsigned_hex_words(self):
        words = rejected_words()
        rows = [md.TITLE]+[(name+":").ljust(10)+f"{value:08X}" for name, value in zip(md.FIELDS, words)]
        self.assertEqual(md.parse_screen("\n".join(rows)+"\n"), words)
        for bad in (rows[:-1], [mb.TITLE]+rows[1:], rows+[""], rows[:2]+rows[3:4]+rows[2:3]+rows[4:],
                    rows[:-1]+["FAIL DONE: 32444d56"]):
            with self.assertRaises(ValueError):
                md.parse_screen("\n".join(bad)+"\n")
        for bad in (words[:-1], words+[0], [False]+words[1:], [-1]+words[1:], [2**32]+words[1:]):
            for check in (md.screen_checks, md.diagnostic_checks):
                with self.assertRaises(ValueError):
                    check(bad)

    def test_all_template_rows_fit_a_private_page(self):
        page = md.template_page()
        self.assertEqual(len(page), ai.PAGE)
        self.assertEqual(page[:32].rstrip(b"\0 ").decode(), md.TITLE)
        for i, field in enumerate(md.FIELDS, 1):
            self.assertEqual(page[32*i:32*(i+1)].rstrip(b"\0 ").decode(),
                             (field+":").ljust(10)+"00000000")
        self.assertFalse(any(page[md.LINES*32:]))


if __name__ == "__main__":
    unittest.main()
