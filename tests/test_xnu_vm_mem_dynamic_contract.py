"""Firmware-free MB3 dynamic queue contract: runtime counts and exact failure."""
from pathlib import Path
import sys
import unittest

from capstone import CS_ARCH_ARM, CS_MODE_ARM, Cs

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import arm_init as ai
import vm_mem_bootstrap as mb
import vm_mem_diagnostic as md
import vm_mem_dynamic as d


def success_words(geometry=64):
    colors = min(geometry or 32, 128)
    mask, refill = colors - 1, colors * 4
    batch = max(8, refill)
    words = [0] * d.WORDS
    words[0], words[1] = 0, 6
    words[2], words[3], words[4] = 8, 0x803E6F40, 0x803E6E80
    words[5:15] = [0x85445000, 91, 0x85445413, 0x8549F413, 0xC005B000, 0x87000000,
                   d.DESC, d.DESC + d.COUNT * d.STRIDE, d.PPN, d.COUNT]
    words[15:18] = [d.COUNT, 0x14A0, d.COUNT]
    words[18:23] = [d.COUNT - batch, 0x14A6, d.COUNT - batch, batch - 6, 6]
    words[23:27] = [1, 1, 91, 0x80392F8B]
    words[26:30] = [0x80392F8B, 0x800DC7CD, 0x60000193, 0]
    words[30] = d.COMMIT_COOKIE
    words[31:35] = [geometry, mask, refill, d.SNAPSHOT_COOKIE]
    words[35:41] = [0] * 6
    words[41] = batch
    return words


def broken_words(spec):
    stage, error = spec["stage"], spec["error"]
    if error == 84:
        if spec["pc"] == d.GEOMETRY_RESIDUAL_PC:
            geometry = (3, 1, 8)
        elif spec["pc"] == d.GEOMETRY_MASK_PC:
            geometry = (2, 3, 8)
        else:
            geometry = (2, 1, 16)
        batch = 0
    else:
        geometry = (2, 1, 8)
        batch = 8
    words = [0] * d.WORDS
    words[0], words[1] = error, stage
    words[2], words[3], words[4] = 8, 0x803E6F40, 0x803E6E80
    words[5:15] = [0x85445000, 91, 0x85445413, 0x8549F413, 0xC005B000, 0x87000000,
                   d.DESC, d.DESC + d.COUNT * d.STRIDE, d.PPN, d.COUNT]
    words[15], words[16] = d.COUNT, 0x14A0
    if stage == 5:
        words[17:20] = [d.COUNT, d.COUNT - batch, 0x14A6]
        words[23:25] = [1, 1]
        words[26], words[27], words[28] = 0x80392F8B, 0x800DC7CD, 0x60000193
    words[25] = 91
    words[29], words[30] = spec["slot"], 0
    words[31:35] = [*geometry, d.SNAPSHOT_COOKIE]
    words[35:41] = [spec["pc"], spec["va"], spec["actual"], spec["expect"],
                    spec["slot"], d.FAIL_COOKIE]
    words[41] = batch
    return words


class DynamicContractTests(unittest.TestCase):
    def test_fields_keep_legacy_prefix_and_add_exactly_batch(self):
        self.assertEqual(d.FIELDS[:41], md.FIELDS)
        self.assertEqual(d.FIELDS[:31], mb.FIELDS)
        self.assertEqual((len(d.FIELDS), len(d.FIXED), d.WORDS), (42, 42, 42))
        self.assertEqual(d.LINES, 43)
        self.assertEqual(d.MARKER, "aries.xnu_mem=mb3")
        self.assertNotEqual(d.MARKER, mb.MARKER)
        self.assertNotEqual(d.MARKER, md.MARKER)
        self.assertNotEqual(d.SNAPSHOT_COOKIE, md.SNAPSHOT_COOKIE)
        self.assertNotEqual(d.FAILURE_COOKIE, md.FAILURE_COOKIE)
        self.assertEqual(d.FIELDS[-1], "BATCH")
        self.assertTrue(all(len(name) <= 9 for name in d.FIELDS))
        self.assertEqual(len(set(d.FIELDS)), 42)
        self.assertEqual(d.SITES, mb.SITES)
        self.assertEqual(d.STATE, mb.STATE)

    def test_geometry_contract_default_cap_and_rejections(self):
        cases = {0: (32, 128), 1: (1, 8), 2: (2, 8), 4: (4, 16), 8: (8, 32),
                 16: (16, 64), 32: (32, 128), 64: (64, 256), 128: (128, 512),
                 129: (128, 512), 256: (128, 512), 0xFFFFFFFF: (128, 512)}
        for geometry, (colors, batch) in cases.items():
            with self.subTest(geometry=geometry):
                self.assertEqual(d.geometry_contract(geometry, colors - 1, colors * 4),
                                 (colors, batch))
        for bad in ((3, 2, 12), (5, 4, 20), (6, 5, 24), (64, 63, 257), (64, 62, 256),
                    (64, 64, 256), (True, 0, 4), (-1, 0, 4), (0, 31, 129)):
            with self.subTest(bad=bad):
                self.assertIsNone(d.geometry_contract(*bad))

    def test_complete_success_is_geometry_dependent_and_rejects_each_word(self):
        for geometry in (0, 1, 2, 4, 8, 16, 32, 64, 128, 256):
            with self.subTest(geometry=geometry):
                words = success_words(geometry)
                checks = d.screen_checks(words)
                self.assertTrue(all(checks.values()), [k for k, v in checks.items() if not v])
                self.assertFalse(all(d.diagnostic_checks(words).values()))
                for index in range(d.WORDS):
                    broken = words.copy()
                    broken[index] ^= 1
                    if index == 31 and d.geometry_contract(broken[31], broken[32], broken[33]):
                        continue  # another raw geometry with the same capped contract
                    self.assertFalse(all(d.screen_checks(broken).values()), d.FIELDS[index])
        # Inconsistent dynamic counts are rejected even when geometry is valid.
        words = success_words(64)
        for index in (18, 20, 21, 22, 41):
            broken = words.copy()
            broken[index] += 1
            self.assertFalse(all(d.screen_checks(broken).values()), d.FIELDS[index])

    def test_every_corruption_spec_is_accepted_as_a_failure_not_success(self):
        for name, spec in d.BROKEN.items():
            with self.subTest(case=name):
                words = broken_words(spec)
                checks = d.diagnostic_checks(words)
                self.assertTrue(all(checks.values()), [k for k, v in checks.items() if not v])
                self.assertFalse(all(d.screen_checks(words).values()))
                # Structural fields and the "rejected operands differ" contract.
                for index in (0, 1, 29, 34, 39, 40):
                    broken = words.copy()
                    broken[index] ^= 1
                    self.assertFalse(all(d.diagnostic_checks(broken).values()),
                                     (name, d.FIELDS[index]))
                stale = words.copy()
                stale[40] = 0
                self.assertFalse(all(d.diagnostic_checks(stale).values()))
                equal = words.copy()
                equal[37] = equal[38]
                self.assertFalse(all(d.diagnostic_checks(equal).values()))

    def test_capture_requires_matching_bad_slot_and_stage(self):
        spec = d.BROKEN["mb3 B last next"]
        words = broken_words(spec)
        self.assertTrue(all(d.diagnostic_checks(words).values()))
        for index, value in ((29, 0), (29, 7008), (1, 3), (1, 4), (30, d.COMMIT_COOKIE)):
            broken = words.copy()
            broken[index] = value
            self.assertFalse(all(d.diagnostic_checks(broken).values()), (index, value))
        # Geometry failures are only reachable at snapshot A.
        for name in ("mb3 A geometry residual", "mb3 A geometry mask", "mb3 A geometry refill"):
            wrong = broken_words(d.BROKEN[name])
            wrong[1] = 5
            self.assertFalse(all(d.diagnostic_checks(wrong).values()), name)

    def test_schema_lengths_and_parser_order_are_strict(self):
        words = success_words(64)
        rows = [d.TITLE] + [(name + ":").ljust(10) + f"{value:08X}"
                            for name, value in zip(d.FIELDS, words)]
        self.assertEqual(d.parse_screen("\n".join(rows) + "\n"), words)
        for bad in (rows[:-1], [md.TITLE] + rows[1:], rows + [""],
                    rows[:2] + rows[3:4] + rows[2:3] + rows[4:],
                    rows[:-1] + ["BATCH: 0000010g"], rows[:-1] + ["BATCH: 0000010a"]):
            with self.assertRaises(ValueError):
                d.parse_screen("\n".join(bad) + "\n")
        for bad in (words[:-1], words + [0], [False] + words[1:], [-1] + words[1:],
                    [2**32] + words[1:]):
            for check in (d.screen_checks, d.diagnostic_checks):
                with self.assertRaises(ValueError):
                    check(bad)
        page = d.template_page()
        self.assertEqual(len(page), ai.PAGE)
        self.assertEqual(page[:32].rstrip(b"\0 ").decode(), d.TITLE)
        for i, name in enumerate(d.FIELDS, 1):
            self.assertEqual(page[32*i:32*(i+1)].rstrip(b"\0 ").decode(),
                             (name + ":").ljust(10) + "00000000")
        self.assertFalse(any(page[d.LINES*32:]))

    def test_pinned_site_pcs_point_at_cmp_instructions_and_cp_sites(self):
        clang = "/usr/bin/clang"
        try:
            pages = d.assemble_pages(clang)
        except FileNotFoundError:
            self.skipTest("clang required")
        timer, code, report, template = pages
        self.assertEqual([len(p) for p in pages], [4096]*4)
        self.assertEqual(template, d.template_page())
        # The original timer body before the MB3 gap is unchanged.
        import board_timer as bt
        baseline = __import__("build_kernel_entry_probe").assemble(
            clang, {"BOARD_TIMER_FAILURE_ADDRESS": ai.CODE + 0xE00}, bt.SOURCE, bt.SECTION)
        self.assertEqual(timer[:0x680], baseline[:0x680])
        self.assertEqual(timer[0xF00:], baseline[0xF00:])
        decoder = Cs(CS_ARCH_ARM, CS_MODE_ARM)
        for pc, _ in d.SITE_PCS:
            ins = next(decoder.disasm(timer[pc - 0x813F6000:pc - 0x813F6000 + 4], pc), None)
            self.assertIsNotNone(ins, hex(pc))
            self.assertEqual((ins.mnemonic, ins.op_str), ("cmp", "r0, r1"), hex(pc))
        for idx, (offset, value) in enumerate(d.FREE_WORD_EXPECTED.items()):
            self.assertEqual(int.from_bytes(timer[0xE80+8*idx:0xE84+8*idx], "little"), offset)
            self.assertEqual(int.from_bytes(timer[0xE84+8*idx:0xE88+8*idx], "little"), value)
        for addr, op in d.EXTRA_CP.items():
            ins = next(decoder.disasm(report[addr - ai.REPORT:addr - ai.REPORT + 4], addr), None)
            self.assertEqual((ins.mnemonic, ins.op_str), ("mrc", op), hex(addr))
        ins = next(decoder.disasm(report[d.COMMIT_STORE_PC - ai.REPORT:
                                          d.COMMIT_STORE_PC - ai.REPORT + 4], d.COMMIT_STORE_PC), None)
        self.assertEqual(ins.mnemonic, "str")
        self.assertIn("#0x78", ins.op_str)
        self.assertEqual(report[:0x104], pages[2][:0x104])
        self.assertEqual(report[0x104:0x110], bytes(12))


if __name__ == "__main__":
    unittest.main()
