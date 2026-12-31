"""Bounded offline validation of 14G61 page queues from complete snapshots.

This module never reads a device or follows a captured pointer. It reconstructs
the ascending-insertion queue order from descriptor states and physical page
numbers. Held/used counts are checked, but their allocation provenance is not.
"""
import struct

ARRAY, QUEUE = 0xC0016000, 0x80435A74
STRIDE, MAX_PAGES, MAX_COLORS = 40, 7008, 128
FREE, HELD, USED = 0x30000, 0x40000, 0x10001
FREE_WORDS = (0, 0, 0xFFFFFFFF, 0xFFFFFFFF, 0, FREE, 0, 1)
STATE_NAMES = {FREE: "free", HELD: "held", USED: "used"}
MAX_ERRORS = 32


def _u32(value):
    return type(value) is int and 0 <= value <= 0xFFFFFFFF


def check_snapshot(descriptors, heads, geometry, mask, refill, *,
                   expected_counts, first_ppn=0x854A0):
    """Check every free descriptor and active bucket's two sentinel words.

    ``descriptors`` contains 0..7008 complete 40-byte records. ``heads`` is a
    complete 128-slot/1024-byte queue-head area; inactive slots are ignored.
    ``expected_counts`` gives (free, held, used), independently of captured
    state. Invalid inputs fail before any snapshot traversal. Error details
    retain at most 32 mismatches while ``error_count`` includes every mismatch.

    The fixed virtual addresses describe the pinned 14G61 layout only. No
    mapping, cache-coherence, allocation-provenance or device claim is implied.
    """
    checks, errors = {}, []
    result = dict(passed=False, checks=checks, colors=None, counts=None,
                  held_indices=[], used_indices=[], errors=errors,
                  first_failure=None, error_count=0,
                  checked_free_descriptors=0, checked_heads=0)

    def fail(check, actual, expected, *, address=None, slot=None):
        checks[check] = False
        result["error_count"] += 1
        error = dict(check=check, address=address, actual=actual,
                     expected=expected, slot=slot)
        if result["first_failure"] is None:
            result["first_failure"] = error
        if len(errors) < MAX_ERRORS:
            errors.append(error)

    def require(check, condition, actual, expected):
        checks[check] = bool(condition)
        if not condition:
            fail(check, actual, expected)

    buffers = isinstance(descriptors, bytes) and isinstance(heads, bytes)
    require("input_buffers", buffers,
            [type(descriptors).__name__, type(heads).__name__], ["bytes", "bytes"])
    if not buffers:
        return result
    n, remainder = divmod(len(descriptors), STRIDE)
    require("descriptor_extent", not remainder and n <= MAX_PAGES,
            len(descriptors), f"0..{MAX_PAGES} complete {STRIDE}-byte records")
    require("head_extent", len(heads) == MAX_COLORS*8, len(heads), MAX_COLORS*8)
    require("globals_u32", all(_u32(v) for v in (geometry, mask, refill)),
            [type(v).__name__ if not _u32(v) else v for v in (geometry, mask, refill)],
            "three unsigned 32-bit integers, excluding bool")
    require("first_ppn", _u32(first_ppn) and first_ppn+n <= 0x100000000,
            first_ppn if _u32(first_ppn) else type(first_ppn).__name__,
            "unsigned 32-bit first PPN and nonwrapping extent")
    count_contract = (type(expected_counts) is tuple and len(expected_counts) == 3
                      and all(type(v) is int and 0 <= v <= MAX_PAGES for v in expected_counts)
                      and sum(expected_counts) == n)
    require("expected_counts", count_contract,
            list(expected_counts) if count_contract else "invalid count contract",
            f"(free, held, used), nonnegative integers summing to {n}")
    if not all(checks.values()):
        return result

    colors = min(geometry or 32, MAX_COLORS)
    result["colors"] = colors
    require("color_count", colors > 0 and colors & (colors-1) == 0,
            colors, "power of two in 1..128")
    require("mask", mask == colors-1, mask, colors-1)
    require("refill", refill == colors*4, refill, colors*4)
    if not all(checks.values()):
        return result

    checks.update(states=True, counts=True, free_words=True, links=True, sentinels=True)
    counts = dict(free=0, held=0, used=0)
    result["counts"] = counts
    buckets = [[] for _ in range(colors)]
    records = list(struct.iter_unpack("<10I", descriptors))
    for index, words in enumerate(records):
        state = words[7]
        name = STATE_NAMES.get(state)
        if name is None:
            fail("states", state, list(STATE_NAMES),
                 address=ARRAY+index*STRIDE+28, slot=index+1)
            continue
        counts[name] += 1
        if state != FREE:
            result[name+"_indices"].append(index)
            continue
        buckets[(first_ppn+index) % colors].append(index)
        result["checked_free_descriptors"] += 1
        for word_index, expected in enumerate(FREE_WORDS, 2):
            if words[word_index] != expected:
                fail("free_words", words[word_index], expected,
                     address=ARRAY+index*STRIDE+word_index*4, slot=index+1)

    for name, expected in zip(("free", "held", "used"), expected_counts):
        if counts[name] != expected:
            fail("counts", counts[name], expected)

    # Index lists derive solely from bounded descriptor offsets and modulo
    # membership. Captured links are scalar values to compare, never addresses
    # used to access either buffer. This also rejects cycles and missing nodes.
    for color, indices in enumerate(buckets):
        head = QUEUE+8*color
        expected_pair = ((ARRAY+indices[-1]*STRIDE, ARRAY+indices[0]*STRIDE)
                         if indices else (head, head))
        for word_index, expected in enumerate(expected_pair):
            actual = struct.unpack_from("<I", heads, color*8+word_index*4)[0]
            if actual != expected:
                fail("sentinels", actual, expected,
                     address=head+word_index*4, slot=0)
        result["checked_heads"] += 1
        for position, index in enumerate(indices):
            expected_pair = (ARRAY+indices[position-1]*STRIDE if position else head,
                             ARRAY+indices[position+1]*STRIDE
                             if position+1 < len(indices) else head)
            for word_index, expected in enumerate(expected_pair):
                actual = records[index][word_index]
                if actual != expected:
                    fail("links", actual, expected,
                         address=ARRAY+index*STRIDE+word_index*4, slot=index+1)

    result["passed"] = all(checks.values())
    return result
