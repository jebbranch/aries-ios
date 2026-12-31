"""Independent insertion fixtures exercise the bounded snapshot verifier."""
from pathlib import Path
import struct
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import vm_page_queue as queue


def snapshot(n, colors, held=(), used=(), first_ppn=0x854A0):
    """Build by head insertion; do not use the verifier's grouped-index order."""
    links = {queue.QUEUE+8*c: [queue.QUEUE+8*c]*2 for c in range(colors)}
    held, used = set(held), set(used)
    if held & used or any(i < 0 or i >= n for i in held | used):
        raise ValueError("invalid fixture states")
    records = bytearray(n*40)
    for i in range(n):
        address = queue.ARRAY+i*40
        state = queue.HELD if i in held else queue.USED if i in used else queue.FREE
        # Allocated-page fields are intentionally different and unrestricted.
        words = [0xA5A5A5A5]*10 if state != queue.FREE else list((0, 0)+queue.FREE_WORDS)
        words[7] = state
        struct.pack_into("<10I", records, i*40, *words)
        if state != queue.FREE:
            continue
        head = queue.QUEUE+((first_ppn+i) & (colors-1))*8
        old = links[head][0]
        links[address] = [old, head]
        links[old][1] = address
        links[head][0] = address
    heads = bytearray([0xCC])*1024
    for address, pair in links.items():
        target, offset = ((heads, address-queue.QUEUE) if address < queue.ARRAY
                          else (records, address-queue.ARRAY))
        struct.pack_into("<II", target, offset, *pair)
    return bytes(records), bytes(heads)


def replace_word(buffer, offset, value):
    buffer = bytearray(buffer)
    struct.pack_into("<I", buffer, offset, value)
    return bytes(buffer)


class PageQueueSnapshotTests(unittest.TestCase):
    def check(self, records, heads, colors, counts, **kwargs):
        return queue.check_snapshot(records, heads, colors, colors-1, colors*4,
                                    expected_counts=counts, **kwargs)

    def test_full_initial_and_final_snapshots_for_every_supported_bucket_count(self):
        for colors in (1, 2, 4, 8, 16, 32, 64, 128):
            for held, used in (((), ()), ((7000, 7001), tuple(range(7002, 7008))),
                               ((0, 6990), (1, 31, 127, 4095, 7006, 7007))):
                with self.subTest(colors=colors, held=held):
                    records, heads = snapshot(7008, colors, held, used)
                    report = self.check(records, heads, colors,
                                        (7008-len(held)-len(used), len(held), len(used)))
                    self.assertTrue(report["passed"], report)
                    self.assertEqual(report["checked_heads"], colors)
                    self.assertEqual(report["checked_free_descriptors"], 7008-len(held)-len(used))
                    self.assertEqual(report["held_indices"], list(held))
                    self.assertEqual(report["used_indices"], list(used))
                    self.assertEqual(report["errors"], [])

    def test_empty_singleton_short_and_all_allocated_queues_include_empty_sentinels(self):
        for colors in (1, 2, 4, 8, 16, 32, 64, 128):
            for n, held, used in ((0, (), ()), (1, (), ()), (3, (), ()),
                                  (7, (0, 3), (1, 2, 4, 5, 6))):
                with self.subTest(colors=colors, n=n):
                    records, heads = snapshot(n, colors, held, used)
                    report = self.check(records, heads, colors,
                                        (n-len(held)-len(used), len(held), len(used)))
                    self.assertTrue(report["passed"], report)
                    self.assertEqual(report["checked_heads"], colors)
                    if colors > n:
                        empty = next(c for c in range(colors)
                                     if all((0x854A0+i) % colors != c for i in range(n)))
                        bad = replace_word(heads, empty*8, 0)
                        self.assertFalse(self.check(records, bad, colors,
                                         (n-len(held)-len(used), len(held), len(used)))["passed"])

    def test_runtime_sized_refill_batches_do_not_assume_eight_removed_pages(self):
        for colors in (1, 2, 4, 8, 16, 32, 64, 128):
            # Synthetic snapshots cover the newly observed batch sizes. The
            # verifier receives counts, and does not infer allocation policy.
            removed = max(8, 4*colors)
            start = 7008-removed
            used = tuple(range(start, start+6))
            held = tuple(range(start+6, 7008))
            with self.subTest(colors=colors):
                records, heads = snapshot(7008, colors, held, used)
                report = self.check(records, heads, colors, (start, removed-6, 6))
                self.assertTrue(report["passed"], report)
                self.assertEqual(report["counts"],
                                 dict(free=start, held=removed-6, used=6))
                if colors > 2:
                    legacy = self.check(records, heads, colors, (7000, 2, 6))
                    self.assertFalse(legacy["passed"])
                    self.assertFalse(legacy["checks"]["counts"])

    def test_runtime_geometry_default_and_upper_clamp(self):
        for geometry, colors in ((0, 32), (1, 1), (64, 64), (128, 128),
                                 (129, 128), (256, 128), (0xFFFFFFFF, 128)):
            records, heads = snapshot(130, colors)
            report = queue.check_snapshot(records, heads, geometry, colors-1, colors*4,
                                          expected_counts=(130, 0, 0))
            self.assertTrue(report["passed"], report)
            self.assertEqual(report["colors"], colors)

    def test_bad_geometry_mask_and_refill_fail_before_descriptor_traversal(self):
        records, heads = snapshot(8, 4)
        for geometry, mask, refill in ((3, 2, 12), (6, 5, 24), (127, 126, 508),
                                       (4, 0xFFFFFFFF, 16), (4, 3, 0), (0, 3, 16)):
            with self.subTest(values=(geometry, mask, refill)):
                report = queue.check_snapshot(records, heads, geometry, mask, refill,
                                              expected_counts=(8, 0, 0))
                self.assertFalse(report["passed"])
                self.assertEqual(report["checked_heads"], 0)
                self.assertEqual(report["checked_free_descriptors"], 0)

    def test_types_lengths_limits_and_count_contract_are_bounded(self):
        records, heads = snapshot(8, 2)
        invalid = (-1, 2**32, True, 2.0, None, "2")
        for value in invalid:
            for position in range(3):
                values = [2, 1, 8]
                values[position] = value
                report = queue.check_snapshot(records, heads, *values,
                                              expected_counts=(8, 0, 0))
                self.assertFalse(report["passed"], (position, value))
                self.assertEqual(report["checked_free_descriptors"], 0)
            self.assertFalse(self.check(records, heads, 2, (8, 0, 0), first_ppn=value)["passed"])
        for rec, hd in ((records[:-1], heads), (records+b"x", heads),
                        (bytes(7009*40), heads), (records, heads[:-1]),
                        (records, heads+b"x"), (None, heads), (records, None),
                        (bytearray(records), heads)):
            report = self.check(rec, hd, 2, (8, 0, 0))
            self.assertFalse(report["passed"])
            self.assertEqual(report["checked_free_descriptors"], 0)
        for counts in ((7, 0, 0), (8, 0), (8, 0, 0, 0), [8, 0, 0],
                       (True, 0, 7), (-1, 0, 9), (8.0, 0, 0), (7009, 0, 0), None):
            self.assertFalse(self.check(records, heads, 2, counts)["passed"], counts)
        self.assertFalse(self.check(records, heads, 2, (8, 0, 0), first_ppn=0xFFFFFFFE)["passed"])

    def test_first_middle_last_links_both_directions_reject_every_pointer_shape(self):
        for colors in (1, 2, 4, 8, 16, 32, 64, 128):
            records, heads = snapshot(7008, colors)
            for index in (0, 3503, 7007):
                for offset in (0, 4):
                    for actual in (0, 0xFFFFFFFF, queue.ARRAY+1,
                                   queue.ARRAY+index*40, queue.ARRAY+7008*40,
                                   queue.QUEUE+8*((0x854A0+index+1) % colors)):
                        expected = struct.unpack_from("<I", records, index*40+offset)[0]
                        if actual == expected:
                            continue
                        with self.subTest(colors=colors, index=index, offset=offset, actual=actual):
                            bad = replace_word(records, index*40+offset, actual)
                            report = self.check(bad, heads, colors, (7008, 0, 0))
                            self.assertFalse(report["passed"])
                            self.assertFalse(report["checks"]["links"])
                            self.assertEqual(report["first_failure"],
                                dict(check="links", address=queue.ARRAY+index*40+offset,
                                     actual=actual, expected=expected, slot=index+1))

    def test_every_sentinel_word_and_inactive_head_boundary(self):
        for colors in (1, 2, 4, 8, 16, 32, 64, 128):
            records, heads = snapshot(257, colors)
            for color in range(colors):
                for offset in (0, 4):
                    with self.subTest(colors=colors, color=color, offset=offset):
                        location = color*8+offset
                        expected = struct.unpack_from("<I", heads, location)[0]
                        bad = replace_word(heads, location, 0xDEADBEEF)
                        report = self.check(records, bad, colors, (257, 0, 0))
                        self.assertFalse(report["passed"])
                        self.assertEqual(report["first_failure"],
                            dict(check="sentinels", address=queue.QUEUE+location,
                                 actual=0xDEADBEEF, expected=expected, slot=0))
            if colors < 128:
                bad = replace_word(heads, colors*8, 0xDEADBEEF)
                self.assertTrue(self.check(records, bad, colors, (257, 0, 0))["passed"])

    def test_each_free_descriptor_word_and_unknown_state_is_rejected(self):
        records, heads = snapshot(7008, 64)
        for index in (0, 3503, 7007):
            for word in range(2, 10):
                offset = index*40+word*4
                actual = struct.unpack_from("<I", records, offset)[0] ^ 1
                bad = replace_word(records, offset, actual)
                report = self.check(bad, heads, 64, (7008, 0, 0))
                self.assertFalse(report["passed"])
                self.assertEqual(report["first_failure"]["address"], queue.ARRAY+offset)
                self.assertEqual(report["first_failure"]["slot"], index+1)
        for state in (0, 0x30001, 0x40001, 0x10000, 0xFFFFFFFF):
            bad = replace_word(records, 99*40+28, state)
            report = self.check(bad, heads, 64, (7008, 0, 0))
            self.assertFalse(report["checks"]["states"])
            self.assertFalse(report["checks"]["counts"])

    def test_valid_states_with_wrong_counts_and_stale_allocated_links_are_distinguished(self):
        held, used = (0, 17), (1, 2, 3, 4, 5, 7007)
        records, heads = snapshot(7008, 128, held, used)
        self.assertTrue(self.check(records, heads, 128, (7000, 2, 6))["passed"])
        for counts in ((7008, 0, 0), (7000, 6, 2), (6999, 3, 6)):
            report = self.check(records, heads, 128, counts)
            self.assertFalse(report["passed"])
            self.assertFalse(report["checks"]["counts"])
        # Nonfree links belong to other structures and need not be zeroed.
        bad = replace_word(records, 17*40, 0xDEADBEEF)
        self.assertTrue(self.check(bad, heads, 128, (7000, 2, 6))["passed"])

    def test_self_consistent_cross_bucket_swap_and_detached_cycle_do_not_pass(self):
        records, heads = snapshot(8, 2)
        # Swap same-sized descriptor records, including valid states: a local
        # pair may still look plausible but the complete expected graph fails.
        swapped = records[40:80]+records[:40]+records[80:]
        self.assertFalse(self.check(swapped, heads, 2, (8, 0, 0))["passed"])
        # Isolate middle nodes into a two-node cycle; no pointer is followed.
        bad = replace_word(records, 2*40, queue.ARRAY+4*40)
        bad = replace_word(bad, 4*40+4, queue.ARRAY+2*40)
        report = self.check(bad, heads, 2, (8, 0, 0))
        self.assertFalse(report["passed"])
        self.assertEqual(report["error_count"], 2)

    def test_nonzero_ppn_remainder_and_capped_error_details(self):
        for ppn in (0, 1, 31, 127, 0xFFFF0000):
            records, heads = snapshot(257, 128, first_ppn=ppn)
            self.assertTrue(self.check(records, heads, 128, (257, 0, 0),
                                       first_ppn=ppn)["passed"])
        records, heads = snapshot(7008, 64)
        bad = bytearray(records)
        for index in range(7008):
            struct.pack_into("<I", bad, index*40, 0)
        report = self.check(bytes(bad), heads, 64, (7008, 0, 0))
        self.assertFalse(report["passed"])
        self.assertEqual(report["error_count"], 7008)
        self.assertEqual(len(report["errors"]), queue.MAX_ERRORS)


if __name__ == "__main__":
    unittest.main()
