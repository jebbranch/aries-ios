"""Execute MB3's real dynamic checker on synthetic page queues without firmware."""
from pathlib import Path
import struct
import sys
import unittest

from capstone import CS_ARCH_ARM, CS_MODE_ARM, Cs
from unicorn import Uc, UC_ARCH_ARM, UC_MODE_ARM, UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE
from unicorn import arm_const as arm

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import arm_init as ai
import vm_mem_dynamic as d


STATE = d.STATE
SCRATCH_LO = 0x813FB800
SCRATCH_HI = 0x813FBC28
STOP = 0x813F9800
ERROR_REPORT = 0x813F8F00
TABLE_LO, TABLE_HI = d.TIMER_CODE_LO + 0xE80, d.TIMER_CODE_LO + 0xEB8


def put(machine, address, value):
    machine.mem_write(address, struct.pack("<I", value))


def links_for(free_indices, colors):
    """Independent ascending-insertion oracle (never used by the device code)."""
    links = {head: [head, head] for head in range(d.QUEUE, d.QUEUE + 8 * colors, 8)}
    for index in free_indices:
        head = d.QUEUE + ((d.PPN + index) & (colors - 1)) * 8
        new, old = d.DESC + d.STRIDE * index, links[head][0]
        links[new] = [old, head]
        links[old][1] = new
        links[head][0] = new
    return links


def make_snapshot(geometry, colors, phase, nonfree=None):
    """Build a complete descriptor array/head area with valid free lists.

    ``nonfree`` optionally maps arbitrary descriptor indices to HELD/USED so
    sparse layouts (not just the contiguous tail of the real allocator) are
    exercised. Counts always match the MB3 runtime contract.
    """
    batch = max(8, 4 * colors)
    if phase == 0:
        expected_nonfree = {}
    else:
        free_count, held_count, used_count = d.COUNT - batch, batch - 6, 6
        if nonfree is None:
            tail = list(range(free_count, d.COUNT))
            expected_nonfree = {i: d.STATE_HELD for i in tail[:-6]}
            expected_nonfree.update({i: d.STATE_USED for i in tail[-6:]})
        else:
            expected_nonfree = dict(nonfree)
            held = sum(v == d.STATE_HELD for v in expected_nonfree.values())
            used = sum(v == d.STATE_USED for v in expected_nonfree.values())
            if (len(expected_nonfree), held, used) != (batch, held_count, used_count):
                raise ValueError("sparse state counts do not match the MB3 contract")
        assert len(expected_nonfree) == batch and \
            sum(v == d.STATE_HELD for v in expected_nonfree.values()) == batch - 6 and \
            sum(v == d.STATE_USED for v in expected_nonfree.values()) == 6
    free = [i for i in range(d.COUNT) if i not in expected_nonfree]
    assert len(free) == (d.COUNT if phase == 0 else d.COUNT - batch)
    descriptors = bytearray(d.COUNT * d.STRIDE)
    for i in range(d.COUNT):
        state = d.STATE_FREE if i in set(free) else expected_nonfree[i]
        struct.pack_into("<10I", descriptors, i * d.STRIDE,
                         0, 0, 0, 0, 0xFFFFFFFF, 0xFFFFFFFF, 0, state, 0, 1)
    links = links_for(free, colors)
    for address, (first, last) in links.items():
        if address >= d.DESC:
            struct.pack_into("<II", descriptors, address - d.DESC, first, last)
    heads = bytearray(128 * 8)
    for address, pair in links.items():
        if address < d.DESC:
            struct.pack_into("<II", heads, address - d.QUEUE, *pair)
    return bytes(descriptors), bytes(heads), batch


class DynamicControllerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            cls.pages = d.assemble_pages("/usr/bin/clang")
        except FileNotFoundError:
            raise unittest.SkipTest("clang required")
        cls.timer, cls.code, cls.report, cls.template = cls.pages
        cls.decoder = Cs(CS_ARCH_ARM, CS_MODE_ARM)

    def machine(self, geometry, colors, phase, *, nonfree=None, state_fields=None,
                corrupt=None, break_mem=None):
        descriptors, heads, batch = make_snapshot(geometry, colors, phase, nonfree)
        if break_mem:
            for address, value in break_mem.items():
                if d.DESC <= address < d.DESC + d.COUNT * d.STRIDE:
                    descriptors = bytearray(descriptors)
                    struct.pack_into("<I", descriptors, address - d.DESC, value)
                elif d.QUEUE <= address < d.QUEUE + 1024:
                    heads = bytearray(heads)
                    struct.pack_into("<I", heads, address - d.QUEUE, value)
                else:
                    raise ValueError("unclassified break address")
        descriptors, heads = bytes(descriptors), bytes(heads)
        m = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        m.mem_map(0x813F6000, 0x4000)
        m.mem_map(0x813FB000, 0x1000)
        m.mem_map(d.DESC, 0x45000)
        m.mem_map(d.QUEUE & ~0xFFF, 0x1000)
        m.mem_write(0x813F6000, self.timer)
        m.mem_write(0x813F8000, self.report)
        m.mem_write(d.DESC, descriptors)
        m.mem_write(d.QUEUE & ~0xFFF, bytes(0x1000))
        m.mem_write(d.QUEUE, heads)
        put(m, STATE + 0x7C, geometry)
        put(m, STATE + 0x80, min(geometry or 32, 128) - 1 if colors else 0)
        put(m, STATE + 0x84, colors * 4)
        if state_fields:
            for offset, value in state_fields.items():
                put(m, STATE + offset, value)
        m.reg_write(arm.UC_ARM_REG_R4, STATE)
        m.reg_write(arm.UC_ARM_REG_R10, phase)
        m.reg_write(arm.UC_ARM_REG_R11, STOP)
        m.reg_write(arm.UC_ARM_REG_CPSR, 0x193)
        return m, descriptors, heads, batch

    def execute(self, m, *, allowed_reads, allowed_writes):
        hits, reads, writes = [], [], []

        def code(uc, pc, size, _):
            hits.append(pc)
            if pc in (STOP, ERROR_REPORT):
                uc.emu_stop()

        def read(uc, access, address, size, value, _):
            reads.append((address, size))

        def write(uc, access, address, size, value, _):
            writes.append((address, size, value))

        m.hook_add(UC_HOOK_CODE, code)
        m.hook_add(UC_HOOK_MEM_READ, read)
        m.hook_add(UC_HOOK_MEM_WRITE, write)
        m.emu_start(d.TIMER_ENTRY, 0, count=20_000_000)
        self.assertTrue(hits and hits[0] == d.TIMER_ENTRY)
        for address, size in reads:
            self.assertTrue(any(lo <= address < hi for lo, hi in allowed_reads),
                            f"unbounded read {address:#x}")
            self.assertEqual(size, 4)
        for address, size, _ in writes:
            self.assertTrue(any(lo <= address < hi for lo, hi in allowed_writes),
                            f"unbounded write {address:#x}")
            self.assertEqual(size, 4)
        return hits, reads, writes

    def state(self, m):
        return struct.unpack(f"<{d.WORDS}I", m.mem_read(STATE, d.WORDS * 4))

    def allowed(self, colors):
        return ([ (STATE, STATE + d.WORDS * 4), (SCRATCH_LO, SCRATCH_HI),
                  (d.DESC, d.DESC + d.COUNT * d.STRIDE),
                  (d.QUEUE, d.QUEUE + 8 * colors), (TABLE_LO, TABLE_HI) ],
                [(STATE, STATE + d.WORDS * 4), (SCRATCH_LO, SCRATCH_HI)])

    def test_all_supported_geometries_validate_both_snapshots_with_exact_bounds(self):
        for geometry, colors in ((0, 32), (1, 1), (2, 2), (4, 4), (8, 8), (16, 16),
                                 (32, 32), (64, 64), (128, 128), (256, 128)):
            for phase in (0, 1):
                with self.subTest(geometry=geometry, phase=phase):
                    m, descriptors, heads, batch = self.machine(geometry, colors, phase)
                    reads_allowed, writes_allowed = self.allowed(colors)
                    hits, _, writes = self.execute(m, allowed_reads=reads_allowed,
                                                   allowed_writes=writes_allowed)
                    self.assertEqual(hits[-1], STOP)
                    words = self.state(m)
                    self.assertEqual(words[0], 0)
                    self.assertEqual(words[29], 0)
                    self.assertEqual(words[41], batch)
                    expected = d.expected_counts(phase, batch)
                    work = struct.unpack("<10I", m.mem_read(0x813FBC00, 40))
                    self.assertEqual(work[:6], (*expected, *expected))
                    self.assertEqual(work[6:], (batch, colors, colors - 1, phase))
                    self.assertEqual(work[3] - work[0], 0)
                    self.assertEqual(m.reg_read(arm.UC_ARM_REG_R3), expected[0])
                    if phase == 0:
                        self.assertEqual((words[21], words[22]), (0, 0))
                    else:
                        self.assertEqual((words[21], words[22]), (batch - 6, 6))
                    # Only STATE offsets 74/A4 (and 54/58 at B) are written.
                    state_offsets = {address - STATE for address, _, _ in writes
                                     if STATE <= address < STATE + d.WORDS * 4}
                    expected_offsets = {0x74, 0xA4} | ({0x54, 0x58} if phase else set())
                    self.assertEqual(state_offsets, expected_offsets)
                    self.assertEqual(m.mem_read(d.DESC, len(descriptors)), descriptors)
                    self.assertEqual(m.mem_read(d.QUEUE, len(heads)), heads)

    def test_sparse_free_sets_are_rebuilt_from_states_not_tail_assumptions(self):
        cases = ((4, [5, 17, 64, 100, 255, 512, 999, 2048, 3000, 4095, 5000, 6000, 6500, 6800, 6990, 7007]),
                 (1, [0, 1, 2, 3, 4, 5, 6, 7]))
        for colors, missing in cases:
            with self.subTest(colors=colors):
                batch = max(8, 4 * colors)
                nonfree = {index: d.STATE_HELD for index in missing[:batch - 6]}
                nonfree.update({index: d.STATE_USED for index in missing[batch - 6:]})
                geometry = 0 if colors == 32 else colors
                m, descriptors, heads, _ = self.machine(geometry, colors, 1, nonfree=nonfree)
                reads_allowed, writes_allowed = self.allowed(colors)
                hits, _, _ = self.execute(m, allowed_reads=reads_allowed,
                                          allowed_writes=writes_allowed)
                self.assertEqual(hits[-1], STOP)
                words = self.state(m)
                self.assertEqual((words[0], words[29], words[21], words[22]),
                                 (0, 0, batch - 6, 6))
                self.assertEqual(m.mem_read(d.DESC, len(descriptors)), descriptors)

    def test_geometry_contract_and_every_descriptor_failure_capture_exact_operands(self):
        for name, spec in d.BROKEN.items():
            with self.subTest(case=name):
                phase = 0 if spec["stage"] == 3 else 1
                state_fields = {}
                break_mem = {}
                if spec["error"] == 84:
                    if spec["pc"] == d.GEOMETRY_RESIDUAL_PC:
                        state_fields = {0x7C: 3}
                    elif spec["pc"] == d.GEOMETRY_MASK_PC:
                        state_fields = {0x80: 3}
                    else:
                        state_fields = {0x84: 16}
                else:
                    break_mem = {spec["address"]: spec["value"]}
                state_fields.update({0x04: spec["stage"], 0x78: d.COMMIT_COOKIE})
                m, descriptors, heads, _ = self.machine(2, 2, phase, state_fields=state_fields,
                                                         break_mem=break_mem)
                # For geometry failures the global geometry fields must hold invalid raw values;
                # the regular builder wrote mask/refill for 2 colors, matching BROKEN.
                reads_allowed, writes_allowed = self.allowed(2)
                hits, reads, writes = self.execute(m, allowed_reads=reads_allowed,
                                                   allowed_writes=writes_allowed)
                self.assertEqual(hits[-1], ERROR_REPORT)
                words = self.state(m)
                self.assertEqual((words[0], words[1], words[29], words[30]),
                                 (spec["error"], spec["stage"], spec["slot"], 0))
                self.assertEqual(tuple(words[35:41]), (spec["pc"], spec["va"], spec["actual"],
                                                       spec["expect"], spec["slot"], d.FAIL_COOKIE))
                item = next(self.decoder.disasm(
                    self.timer[spec["pc"] - d.TIMER_CODE_LO:spec["pc"] - d.TIMER_CODE_LO + 4],
                    spec["pc"]), None)
                self.assertEqual((item.mnemonic, item.op_str), ("cmp", "r0, r1"))
                # No descriptor/head field was written while checking or capturing.
                self.assertEqual(m.mem_read(d.DESC, len(descriptors)), descriptors)
                self.assertEqual(m.mem_read(d.QUEUE, len(heads)), heads)
                self.assertFalse(any(STATE <= a < STATE + d.WORDS * 4 and off == 0x78 and val
                                     for a, size, val in writes for off in [a - STATE]))
                # A captured failure must never write through ACTUAL/EXPECT as pointers.
                self.assertTrue(all(STATE <= a < STATE + d.WORDS * 4 or
                                    SCRATCH_LO <= a < SCRATCH_HI for a, _, _ in writes))

    def test_sampler_reads_only_three_globals_and_stores_the_mb3_cookie(self):
        m = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        m.mem_map(0x813F8000, 0x1000)
        m.mem_map(0x813FB000, 0x1000)
        m.mem_map(0x80435000, 0x2000)
        put(m, 0x804351AC, 64)
        put(m, 0x80436098, 63)
        put(m, 0x804351B0, 256)
        m.mem_write(0x813F8000, self.report)
        m.mem_write(STATE, bytes([0xA5]) * 168)
        m.reg_write(arm.UC_ARM_REG_R4, STATE)
        m.reg_write(arm.UC_ARM_REG_CPSR, 0x193)
        reads, writes = [], []
        m.hook_add(UC_HOOK_MEM_READ, lambda _m, _a, a, s, _v, _d: reads.append((a, s)))
        m.hook_add(UC_HOOK_MEM_WRITE, lambda _m, _a, a, s, v, _d: writes.append((a, s, v)))
        stop = ai.REPORT + 0x154
        m.reg_write(arm.UC_ARM_REG_LR, stop)
        m.emu_start(ai.REPORT + 0x110, stop, count=200)
        self.assertEqual(reads, [(0x804351AC, 4), (0x80436098, 4), (0x804351B0, 4)])
        self.assertEqual(writes, [(STATE + 0x7C, 4, 64), (STATE + 0x80, 4, 63),
                                  (STATE + 0x84, 4, 256), (STATE + 0x88, 4, d.SNAPSHOT_COOKIE)])
        self.assertEqual(struct.unpack("<42I", m.mem_read(STATE, 168))[31:35],
                         (64, 63, 256, d.SNAPSHOT_COOKIE))


if __name__ == "__main__":
    unittest.main()
