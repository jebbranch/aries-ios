"""Independent MB1 observations in the same Unicorn instance as arm_init."""
from collections import Counter
import struct
from unicorn import arm_const as arm

import arm_init as ai
import vm_mem_bootstrap as mb
from vm_page_queue import check_snapshot

GOOD = ("original", "write trace", "F0", "alternate SP", "raw wrap", "dirty RAM",
        "offset zero", "offset maximum")
# Synthetic L2-only CCSIDR inputs. L1, CLIDR, the carrier and its guards stay
# unchanged. These are counterexamples, not measurements of Krait caches.
# Values are (raw CCSIDR, resulting colors, expected old-checker error).
CACHE_CASES = {
    "cache colors 1": (0xF007E01A, 1, 80),
    "cache colors 4": (0xF01FE01A, 4, 80),
    "cache colors 64": (0xF1FFE01A, 64, 79),
    "cache colors 128": (0xF3FFE01A, 128, 79),
}
CCSIDR = ("p15", "1", "c0", "c0", "0")
CSSELR = ("p15", "2", "c0", "c0", "0")
DEFAULT_CCSIDR = 0xF00FE01A
GEOMETRY, REFILL, COLOR_MASK = 0x804351AC, 0x804351B0, 0x80436098
LINK_COMPARE = {0x813F8E00: 0, 0x813F8E1C: 4}
# Fault stage, word address, replacement, expected error, previous stage and
# affected one-based slot. Register mutations are handled separately below.
BROKEN = {
    "allocator moved": (mb.ENTER, mb.CURSOR, mb.PA_START+4096, 43, 0, 0),
    "prior PTE": (mb.ENTER, mb.PTE+37*4, 0x8546A413, 45, 0, 38),
    "failed pmap": (mb.RETURN, None, 1, 47, 1, 46),
    "wrong mapping VA": (mb.RETURN, None, 0, 50, 1, 46),
    "wrong mapping PA": (mb.RETURN, mb.CURSOR, 0, 51, 1, 46),
    "wrong permission": (mb.RETURN, mb.PTE+45*4, 0x85472412, 52, 1, 46),
    "extra mapping": (mb.RETURN, mb.PTE+46*4, 0x85473413, 53, 1, 46),
    "missing return": (mb.PAGES, mb.STATE+0x18, 90, 54, 2, 0),
    "initial free": (mb.PAGES, 0x80435FC8, 7007, 55, 2, 0),
    "initial wire": (mb.PAGES, 0x80435FCC, 0, 56, 2, 0),
    "L1 changed": (mb.PAGES, 0x81407000, 0, 69, 3, 0),
    "low globals": (mb.PAGES, 0x800044C4, 0, 74, 3, 0),
    "page limit": (mb.PAGES, 0x80435FE0, 0xC005A728, 75, 3, 0),
    "page count": (mb.PAGES, 0x804351A4, 7007, 76, 3, 0),
    "early link": (mb.PAGES, mb.ARRAY+3500*40, 0xBAD00000, 79, 3, 3501),
    "last link": (mb.PAGES, mb.ARRAY+7007*40+4, 0, 80, 3, 7008),
    "free tail": (mb.PAGES, mb.QUEUE+12, 0, 82, 3, 7008),
    "wrong endpoint": (mb.ENDPOINT, None, 0, 57, 4, 0),
    "wrong frame": (mb.ENDPOINT, None, 0, 58, 4, 0),
    "final free": (mb.ENDPOINT, 0x80435FC8, 7008, 61, 4, 0),
    "final wire": (mb.ENDPOINT, 0x80456044, 0x14A0, 62, 4, 0),
    "pmap flag": (mb.ENDPOINT, 0x80437548, 0, 63, 4, 0),
    "pager mismatch": (mb.ENDPOINT, 0x80435038, 0, 64, 4, 0),
    "stale completion": (mb.ENDPOINT, mb.STATE+0x78, mb.COOKIE, 66, 5, 0),
    "final cursor": (mb.ENDPOINT, mb.CURSOR, 0x86FFF000, 72, 5, 0),
    "late PTE": (mb.ENDPOINT, mb.PTE+65*4, 0, 77, 5, 66),
    "late queue": (mb.ENDPOINT, mb.ARRAY+3497*40+4, 0, 80, 5, 3498),
    "late state": (mb.ENDPOINT, mb.ARRAY+6999*40+28, 0, 81, 5, 7000),
    "held page": (mb.ENDPOINT, mb.ARRAY+7001*40+28, 0x30000, 65, 5, 2),
    "used page": (mb.ENDPOINT, mb.ARRAY+7007*40+28, 0x30000, 65, 5, 8),
}
EARLY_STOP = 0x813F59F4
SILENT_STOP = ai.REPORT + 0xFF4
ERROR_REPORT = ai.REPORT + 0xF00
# Same low 1-GiB split test before arm_init continues and at the final snapshot.
BAD_TTBR = {"early TTBR0 bit 12": (0x800D8710, 0x1000),
            "early TTBR0 bit 13": (0x800D8710, 0x2000),
            "late TTBR0 bit 12": (mb.ENDPOINT, 0x1000),
            "late TTBR0 bit 13": (mb.ENDPOINT, 0x2000)}
SILENT = {name: EARLY_STOP if site == 0x800D8710 else SILENT_STOP
          for name, (site, _) in BAD_TTBR.items()}
SILENT.update({"early missing display": EARLY_STOP, "late missing display": SILENT_STOP,
               "failed map and missing display": SILENT_STOP})
PANIC = "late allocation panic"
RENDER = ("original", "F0", "failed pmap", "early link", "late state", "token changed")
OFFSETS = {"offset zero": 0, "offset maximum": 511}
EXTRA_CP = {ai.REPORT+0x950: "p15, #0, r1, c2, c0, #0",
            ai.REPORT+0x954: "p15, #0, r2, c2, c0, #1",
            ai.REPORT+0x988: "p15, #0, r1, c2, c0, #2"}
ALLOC = ((0x8003D31C, 0x1000, 0xC0000000), (0x8003D33C, 0x6000, 0xC0001000),
         (0x8003D362, 0x6000, 0xC0007000), (0x8003D426, 0x8000, 0xC000D000),
         (0x8003D44C, 0x1000, 0xC0015000), (0x8003D614, 0x44700, 0xC0016000))
LABEL_RETURNS = {pc+4 for pc, _, _ in mb.LABELS}
ALLOC_RETURNS = {pc+4 for pc, _, _ in ALLOC}
RANDOM_CALLERS = (0x800D878B, 0x8003D999, 0x8003D9DF, 0x8003DA7D, 0x8003DA99,
                  0x8003DAA9, 0x8003DAB9, 0x8003DAC9, 0x8003E4AF)
POINTS = set(LINK_COMPARE) | {0x800C7EC6, mb.START, mb.START+4, mb.ENTER, mb.RETURN-4, mb.RETURN, mb.RETURN+4, mb.PAGES,
          mb.PAGES+4, mb.ENDPOINT, 0x802580CE, 0x800AD2E8, 0x8003D72C, 0x8003E4AE,
          0x8003ED54, 0x8003ED58, 0x8003EDD8, 0x8003EDE8} | LABEL_RETURNS | ALLOC_RETURNS
LOW_GLO = ((0x8003D6B8, 0x800044C4, mb.ARRAY), (0x8003D6BE, 0x800044C8, mb.ARRAY+mb.COUNT*40),
           (0x8003D6C2, 0x800044D0, mb.PPN))
# Avoid instrumentation of the map-entry trees and later dynamic aliases.
TRACE_RANGES = ((ai.SHADOW, ai.TREE-1), (0x81443000, 0x81443FFF),
                (mb.ARRAY, mb.ARRAY+mb.COUNT*40-1), (0x80435FC0, 0x80435FE3),
                (mb.CURSOR, mb.CURSOR+3))


def expected_links(n, colors=2):
    """Build free queues by ascending insertion, independently of shim arithmetic."""
    if n not in (mb.FREE, mb.COUNT):
        raise ValueError("unexpected queue extent")
    if type(colors) is not int or not 1 <= colors <= 128 or colors & (colors-1):
        raise ValueError("expected a power-of-two color count in 1..128")
    links = {}
    for head in range(mb.QUEUE, mb.QUEUE+8*colors, 8):
        links[head] = [head, head]
    for i in range(n):
        head = mb.QUEUE+((mb.PPN+i) & (colors-1))*8
        new, old = mb.ARRAY+40*i, links[head][0]
        links[new] = [old, head]
        links[old][1] = links[head][0] = new
    return links


def queue_checks(m, n, colors=2):
    links = expected_links(n, colors)
    buf = bytes(m.mem_read(mb.ARRAY, 40*mb.COUNT))
    heads = bytes(m.mem_read(mb.QUEUE, 8*colors))
    valid = all(list(struct.unpack_from("<II", heads if va < mb.ARRAY else buf,
                     va-(mb.QUEUE if va < mb.ARRAY else mb.ARRAY))) == pair for va, pair in links.items())
    free = all(struct.unpack_from("<8I", buf, i*40+8) == (0, 0, 0xFFFFFFFF, 0xFFFFFFFF, 0, 0x30000, 0, 1)
               for i in range(n))
    other = [struct.unpack_from("<I", buf, i*40+28)[0] for i in range(n, mb.COUNT)]
    return valid, free, other == ([] if n == mb.COUNT else [0x40000]*2+[0x10001]*6)


class Trace:
    def __init__(self, variant, *, diagnostic=None, dynamic=None):
        if diagnostic is not None and dynamic is not None:
            raise ValueError("MB2 and MB3 traces are separate contracts")
        self.name = variant
        self.diagnostic = diagnostic
        self.dynamic = dynamic
        self.link_compare = diagnostic.LINK_COMPARE if diagnostic else (() if dynamic else LINK_COMPARE)
        self.points = (POINTS - (set(LINK_COMPARE) if dynamic else set())) | set(self.link_compare)
        self.state_words = dynamic.WORDS if dynamic else 41 if diagnostic else 31
        self.dynamic_snapshots, self.dynamic_geometry = {}, None
        self.dynamic_events = []
        self.broken_applied = False
        self.labels, self.returns, self.allocations, self.results = [], [], [], []
        self.calls, self.mappings, self.restored = [], [], []
        self.random_callers, self.observed = [], {}
        self.cursor_writes, self.pte_writes = [], []
        self.release_writes = Counter()
        self.offset_input = False
        self.state_stores = []
        self.display_pages = set()
        self.display_invalid = False
        self.pending = None
        self.cache_reads, self.cache_snapshot, self.link_failure = [], None, None
        self.diagnostic_stores, self.diagnostic_reads = [], []

    def write(self, pc, va, size, value):
        if mb.STATE <= va < mb.STATE + self.state_words*4:
            self.state_stores.append((pc, va-mb.STATE, size))
        if self.dynamic and self.dynamic.TIMER_CODE_LO <= pc < self.dynamic.TIMER_CODE_HI:
            if self.dynamic.DESC <= va < self.dynamic.DESC + self.dynamic.COUNT*self.dynamic.STRIDE:
                self.dynamic_events.append(("write_descriptor", pc, va, size, value))
            if self.dynamic.QUEUE <= va < self.dynamic.QUEUE + 128*8:
                self.dynamic_events.append(("write_head", pc, va, size, value))
        if self.diagnostic and mb.STATE+124 <= va < mb.STATE+164:
            self.diagnostic_stores.append((pc, va-mb.STATE, size, value))
        if va == mb.CURSOR:
            self.cursor_writes.append((pc, size, value))
        if mb.PTE <= va < mb.PTE+92*4:
            self.pte_writes.append((pc, va, size, value))
        if pc in (0x8003D820, 0x8003D874, 0x8003D878):
            self.release_writes[(pc, va, size)] += 1

    def read(self, pc, va, size):
        if ai.REPORT+0x104 <= pc < mb.ENTER:
            self.diagnostic_reads.append((pc, va, size))

    def _dynamic_snapshot(self, m, pc, reg, word, translate):
        d = self.dynamic
        phase = "initial" if pc == mb.PAGES else "final"
        index = 0 if pc == mb.PAGES else 1
        geometry, mask, refill = word(d.GEOMETRY), word(d.COLOR_MASK), word(d.REFILL)
        contract = d.geometry_contract(geometry, mask, refill)
        validation = None
        if contract is not None:
            colors, batch = contract
            n = d.COUNT if index == 0 else d.COUNT - batch
            descriptors = bytes(m.mem_read(d.DESC, d.COUNT * d.STRIDE))
            heads = bytes(m.mem_read(d.QUEUE, 128 * 8))
            validation = check_snapshot(descriptors, heads, geometry, mask, refill,
                                        expected_counts=d.expected_counts(index, batch),
                                        first_ppn=d.PPN)
        else:
            colors = batch = None
            n = d.COUNT if index == 0 else 0
        self.dynamic_snapshots[phase] = dict(
            geometry=geometry, mask=mask, refill=refill, colors=colors, batch=batch,
            validation=validation)
        if pc == mb.PAGES:
            self.dynamic_geometry = (geometry, mask, refill)
        ok = bool(validation and validation["passed"])
        self.observed.update({phase+"_links": ok, phase+"_descriptors": ok, phase+"_rest": ok,
            phase+"_PTEs": all(word(mb.PTE+i*4) == mb.PA_START+4096*i+0x413
                               and translate(mb.VM_START+i*4096) == mb.PA_START+i*4096
                               for i in range(91)) and word(mb.PTE+91*4) == 0,
            phase+"_counts": tuple(word(0x80435FC0+4*i) for i in range(9)) ==
                (0xC005B000, 0xFFFEF000, n, 0x14A0 if index == 0 else 0x144E, 7008,
                 91 if index == 0 else 9, 0x854A0, 0xC0016000, 0xC005A700)
                 and word(0x80456044) == (0x14A0 if index == 0 else 0x14A6)})

    def on_pc(self, m, pc, reg, word, put, translate, context):
        name = self.name
        if self.dynamic and name in self.dynamic.BROKEN and not self.broken_applied:
            spec = self.dynamic.BROKEN[name]
            if pc == spec["site"]:
                put(m, spec["address"], spec["value"])
                self.broken_applied = True
        if pc in self.link_compare and reg("r0") != reg("r2") and self.link_failure is None:
            self.link_failure = dict(pc=hex(pc), address=hex(reg("r5")+self.link_compare[pc]),
                                     actual=hex(reg("r0")), expected=hex(reg("r2")), slot=reg("r3"))
        if pc == 0x800C7EC6:
            self.random_callers.append(reg("lr"))
        if pc == 0x802580CE:
            self.labels.append((reg("lr")-5, reg("r0")))
        if pc in LABEL_RETURNS:
            self.returns.append(pc)
        if pc == 0x800AD2E8:
            self.allocations.append((reg("lr")-5, reg("r0")))
        if pc in ALLOC_RETURNS:
            self.results.append((pc, reg("r0")))
        if pc == mb.RETURN-4:
            self.calls.append((reg("r0"), reg("r1"), reg("r2"), reg("r3"),
                               tuple(struct.unpack("<4I", m.mem_read(reg("sp"), 16))),
                               translate(reg("r1"))))
        if pc == mb.RETURN:
            self.mappings.append((reg("r0"), reg("r6"), translate(reg("r6")), word(mb.CURSOR)))
        if pc == 0x8003D72C:
            empty = struct.pack("<10I", 0, 0, 0, 0, 0xffffffff, 0xffffffff, 0, 0, 0, 1)
            self.observed["initialized_frames"] = m.mem_read(mb.ARRAY, 40*mb.COUNT) == empty*mb.COUNT
        if pc in (mb.PAGES, mb.ENDPOINT):
            if self.dynamic:
                self._dynamic_snapshot(m, pc, reg, word, translate)
            else:
                n = mb.COUNT if pc == mb.PAGES else mb.FREE
                phase = "initial" if n == mb.COUNT else "final"
                links, free, other = queue_checks(m, n)
                if pc == mb.PAGES:
                    colors = word(COLOR_MASK)+1
                    dynamic_links, dynamic_free, _ = queue_checks(m, n, colors)
                    self.cache_snapshot = dict(geometry=word(GEOMETRY), colors=colors,
                        mask=word(COLOR_MASK), refill=word(REFILL),
                        first_links=[hex(word(mb.ARRAY)), hex(word(mb.ARRAY+4))],
                        all_dynamic_links=dynamic_links, all_free_descriptors=dynamic_free)
                self.observed.update({phase+"_links": links, phase+"_descriptors": free, phase+"_rest": other,
                    phase+"_PTEs": all(word(mb.PTE+i*4) == mb.PA_START+4096*i+0x413
                                       and translate(mb.VM_START+i*4096) == mb.PA_START+i*4096
                                       for i in range(91)) and word(mb.PTE+91*4) == 0,
                    phase+"_counts": tuple(word(0x80435FC0+4*i) for i in range(9)) ==
                        (0xC005B000, 0xFFFEF000, n, 0x14A0 if n == mb.COUNT else 0x144E, 7008,
                         91 if n == mb.COUNT else 9, 0x854A0, 0xC0016000, 0xC005A700)
                         and word(0x80456044) == (0x14A0 if n == mb.COUNT else 0x14A6)})
            if pc == mb.ENDPOINT:
                self.observed["end_label"] = (reg("r0"), reg("lr")) == (0x80392F8B, 0x800DC7CD)
                self.observed["paging_store"] = (0 <= word(0x80429DC4) <= 511 and word(0x80435038)
                    == reg("r5") == word(reg("sp")+0x50) == 0xC1AFE000+word(0x80429DC4)*4096)
                self.observed["offset_bound"] = name not in OFFSETS or word(0x80429DC4) == OFFSETS[name]
        if pc == 0x8003ED54:
            self.observed["paging_request"] = reg("r2") == 0x40000 and reg("r1") == reg("sp")+0x50
        if pc == 0x8003ED58:
            self.observed["paging_return"] = reg("r0") == 0
        if pc == 0x8003EDD8:
            self.observed["paging_target"] = reg("r0") == 0x80435038 and word(reg("r0")) == 0
        if pc == 0x8003E4AE and name in OFFSETS:
            m.reg_write(arm.UC_ARM_REG_R0, OFFSETS[name])
            self.offset_input = True
        if pc in (mb.START, mb.RETURN, mb.PAGES):
            gprs, sp, lr, flags, fp = context(m)
            gprs[0] = {mb.START: 0x6264, mb.RETURN: len(self.mappings)-1, mb.PAGES: 0x76F2}[pc]
            self.pending = (gprs, sp, lr, flags, fp)
        if pc in (mb.START+4, mb.RETURN+4, mb.PAGES+4):
            self.restored.append(context(m) == self.pending)
            self.pending = None
        if name == PANIC and pc == 0x8003ED58:
            m.reg_write(arm.UC_ARM_REG_R0, 1)
            return True
        if self.dynamic:
            return self.broken_applied
        if name not in BROKEN:
            return False
        site, addr, value, *_ = BROKEN[name]
        if pc != site or (site == mb.RETURN and len(self.mappings) != 46):
            return False
        if addr is not None:
            put(m, addr, value)
        else:
            key = {"wrong frame": arm.UC_ARM_REG_R7, "wrong mapping VA": arm.UC_ARM_REG_R6}
            m.reg_write(key.get(name, arm.UC_ARM_REG_R0), value)
        return True

    def bad_table(self, pc, cpvalues, m, put, translate):
        if self.name in BAD_TTBR:
            site, mask = BAD_TTBR[self.name]
            if pc != site:
                return False
            cpvalues[("p15", "0", "c2", "c0", "0")] ^= mask
        elif ((self.name == "early missing display" and pc == 0x800D8710)
              or (self.name == "late missing display" and pc == mb.ENDPOINT)
              or (self.name == "failed map and missing display" and pc == mb.RETURN)):
            put(m, 0x81404144, 0)
            if pc == mb.RETURN:
                m.reg_write(arm.UC_ARM_REG_R0, 1)
        else:
            return False
        self.display_invalid = translate(0x0510000C) is None
        return True

    def diagnostic_checks(self, counts, words, stages):
        """Compare MB2 records to independent live observations and exact writes."""
        if not self.diagnostic:
            raise ValueError("MB2 diagnostic observations require the MB2 contract")
        sampled = 3 in stages
        failure = self.link_failure
        expected = [0] * 10
        stores = [(mb.ENTER+0x14, off, 4, 0) for off in range(124, 164, 4)] if counts[mb.ENTER] else []
        reads = []
        if sampled:
            source = self.cache_snapshot or {}
            expected[:4] = [source.get("geometry"), source.get("mask"), source.get("refill"),
                            self.diagnostic.SNAPSHOT_COOKIE]
            stores += [(pc, off, 4, val) for pc, off, val in zip(
                (ai.REPORT+0x11C, ai.REPORT+0x12C, ai.REPORT+0x13C, ai.REPORT+0x14C),
                (0x7C, 0x80, 0x84, 0x88), expected[:4])]
            reads = [(ai.REPORT+0x118, GEOMETRY, 4), (ai.REPORT+0x128, COLOR_MASK, 4),
                     (ai.REPORT+0x138, REFILL, 4)]
        if failure is not None:
            expected[4:8] = [int(failure[k], 16) for k in ("pc", "address", "actual", "expected")]
            expected[8:] = [failure["slot"], self.diagnostic.FAILURE_COOKIE]
            stores += [(pc, off, 4, val) for pc, off, val in zip(
                (ai.REPORT+0x178, ai.REPORT+0x17C, ai.REPORT+0x180, ai.REPORT+0x184,
                 ai.REPORT+0x188, ai.REPORT+0x198), range(0x8C, 0xA4, 4), expected[4:])]
        checks = dict(
            diagnostic_words_match_live=tuple(words[31:]) == tuple(expected),
            diagnostic_exact_write_sequence=self.diagnostic_stores == stores,
            diagnostic_only_three_original_global_reads=self.diagnostic_reads == reads,
            diagnostic_failure_stays_rejected=(words[0] in (79, 80) and words[30] == 0
                and words[29] == failure["slot"] and not counts[mb.ENDPOINT+4]
                and (words[1] != 3 or not counts[mb.PAGES+4])) if failure else not any(words[35:]))
        if failure is not None:
            checks["diagnostic_capture_contract"] = all(self.diagnostic.diagnostic_checks(words).values())
        return checks

    def dynamic_failure_checks(self, counts, words, stages, commits):
        d = self.dynamic
        spec = d.BROKEN.get(self.name)
        if spec is None:
            return {}
        diag = d.diagnostic_checks(words)
        stage = spec["stage"]
        expected_stages = list(range(4)) if stage == 3 else list(range(6))
        checks = dict(
            injected_once=self.broken_applied,
            diagnostic_contract=all(diag.values()),
            exact_error_stage_slot=(words[0], words[1], words[29]) ==
                (spec["error"], stage, spec["slot"]),
            exact_failure_tuple=(words[35], words[36], words[37], words[38], words[39], words[40]) ==
                (spec["pc"], spec["va"], spec["actual"], spec["expect"], spec["slot"], d.FAILURE_COOKIE),
            bad_slot_equals_fail_slot=words[29] == words[39],
            no_continuation=counts[mb.PAGES] == 1 and
                counts[mb.PAGES + 4] == (1 if stage == 5 else 0) and
                counts[mb.ENDPOINT] == (1 if stage == 5 else 0) and not counts[mb.ENDPOINT + 4],
            no_success_cookie=words[30] == 0 and not any(c[2] for c in commits),
            screen_rejected=not all(d.screen_checks(words).values()),
            failure_stage_sequence=stages == expected_stages,
            no_descriptor_or_head_writes=not self.dynamic_events,
            **{"diag_" + k: v for k, v in diag.items()} if not all(diag.values()) else {})
        return checks

    def dynamic_checks(self, counts, aliases, words, stages, commits, translate):
        d = self.dynamic
        if self.name not in d.GOOD:
            return self.dynamic_failure_checks(counts, words, stages, commits)
        n = mb.MAP_COUNT
        extra = [(v, p) for v, p in aliases if v >= 0xC005B000]
        supplied = {addr for addr in mb.THREAD_READS if counts[addr]}
        initial = self.dynamic_snapshots.get("initial") or {}
        final = self.dynamic_snapshots.get("final") or {}
        both = len(self.dynamic_snapshots) == 2 and bool(initial.get("validation")) and bool(final.get("validation"))
        initial_ok = both and initial["validation"]["passed"]
        final_ok = both and final["validation"]["passed"]
        geometry = d.CACHE_GEOMETRY[self.name][1] if self.name in d.CACHE_GEOMETRY else 2
        ccsidr = d.CACHE_GEOMETRY[self.name][0] if self.name in d.CACHE_GEOMETRY else DEFAULT_CCSIDR
        base_colors = min(geometry or 32, 128)
        contract = d.geometry_contract(geometry, base_colors - 1, base_colors * 4)
        colors, batch = contract if contract else (None, None)
        checks = dict(
            visible_regions=self.display_pages == set(range(0x90000000, 0x90000000 + 832 * 2160, 4096)),
            random_call_sites=tuple(self.random_callers) == RANDOM_CALLERS,
            all_23_native_labels=self.labels == [(pc, addr) for pc, addr, _ in mb.LABELS]
                                   and self.returns == [pc + 4 for pc, _, _ in mb.LABELS],
            six_requests=self.allocations == [(pc, size) for pc, size, _ in ALLOC]
                         and self.results == [(pc + 4, va) for pc, _, va in ALLOC],
            pmap_inputs=self.calls == [(0x80456050, mb.VM_START + i * 4096, 0x85445 + i, 3, (0, 128, 0, 0), None)
                                       for i in range(n)],
            pmap_returns=self.mappings == [(0, mb.VM_START + i * 4096, mb.PA_START + i * 4096,
                                           mb.PA_START + (i + 1) * 4096) for i in range(n)],
            all_93_contexts=len(self.restored) == 93 and all(self.restored) and self.pending is None,
            dynamic_aliases=len(aliases) == 97 and len(set(aliases)) == 97 and len(extra) == 6
                           and final_ok and sorted(p for _, p in extra) ==
                               sorted(0x854A0000 + i * 4096
                                      for i in final["validation"]["used_indices"])
                           and all(translate(v) == p for v, p in aliases),
            mrc_allowlist=supplied == set(mb.THREAD_READS) and all(counts[p] == 3 for p in d.EXTRA_CP),
            offset_input=self.offset_input == (self.name in OFFSETS),
            reports_only_in_state=all(size == 4 and off % 4 == 0 and
                                      (ai.REPORT + 0x104 <= pc < ai.TEMPLATES
                                       or d.TIMER_CODE_LO <= pc < d.TIMER_CODE_HI)
                                      for pc, off, size in self.state_stores)
                                  and {off for _, off, _ in self.state_stores} == set(range(0, d.WORDS * 4, 4)),
            progress=stages == list(range(7)),
            completion=commits == [(mb.ENTER + 0x14, True, False), (d.COMMIT_STORE_PC, False, True)],
            all_observations=len(self.observed) == 17,
            dynamic_snapshots=both and initial_ok and final_ok,
            dynamic_geometry_values=both and contract is not None and
                (initial["geometry"], initial["mask"], initial["refill"], initial["colors"], initial["batch"])
                == (geometry, colors - 1, colors * 4, colors, batch)
                and (final["geometry"], final["mask"], final["refill"], final["colors"], final["batch"])
                == (geometry, colors - 1, colors * 4, colors, batch),
            dynamic_counts=bool(both) and contract is not None and
                initial["validation"]["counts"] == dict(free=d.COUNT, held=0, used=0)
                and final["validation"]["counts"] == dict(free=d.COUNT - batch, held=batch - 6, used=6),
            dynamic_report_words=both and tuple(words[31:]) ==
                (initial["geometry"], initial["mask"], initial["refill"], d.SNAPSHOT_COOKIE,
                 0, 0, 0, 0, 0, 0, initial["batch"]),
            only_selector2_cache_input=self.cache_reads == [
                (0x800D56EA, 0, DEFAULT_CCSIDR), (0x800D574C, 2, ccsidr)],
            no_descriptor_or_head_writes=not self.dynamic_events,
            **self.observed)
        return checks

    def checks(self, counts, aliases, words, stages, commits, translate):
        if self.dynamic:
            return self.dynamic_checks(counts, aliases, words, stages, commits, translate)
        if self.name in CACHE_CASES:
            raw, colors, error = CACHE_CASES[self.name]
            offset = 0 if error == 79 else 4
            expected = mb.QUEUE if offset == 0 else mb.ARRAY+80
            actual = expected_links(mb.COUNT, colors)[mb.ARRAY][offset//4]
            snapshot = self.cache_snapshot or {}
            return dict(
                l2_input_only=self.cache_reads == [(0x800D56EA, 0, DEFAULT_CCSIDR),
                                                    (0x800D574C, 2, raw)],
                geometry_from_original_code=(snapshot.get("geometry"), snapshot.get("mask"), snapshot.get("refill"))
                                            == (colors, colors-1, 4*colors),
                original_queue_valid=snapshot.get("all_dynamic_links", False),
                original_descriptors_valid=snapshot.get("all_free_descriptors", False),
                mappings_and_ptes=len(self.mappings) == words[6] == words[25] == mb.MAP_COUNT
                                  and self.observed.get("initial_PTEs", False),
                exact_error_stage_slot=(words[0], words[1], words[29], words[30]) == (error, 3, 1, 0),
                exact_comparison=self.link_failure == dict(pc=hex(next(pc for pc, off in self.link_compare.items() if off == offset)),
                    address=hex(mb.ARRAY+offset), actual=hex(actual), expected=hex(expected), slot=1),
                no_continuation=counts[mb.PAGES] == 1 and not counts[mb.ENDPOINT]
                                and not counts[mb.PAGES+4] and stages == [0, 1, 2, 3])
        if self.name in SILENT:
            if SILENT[self.name] == EARLY_STOP:
                expected_path = not counts[ai.CODE]
            elif self.name == "failed map and missing display":
                expected_path = counts[ERROR_REPORT] == 1 and words[0] == 47 and words[29] == 1
            else:
                expected_path = counts[mb.ENDPOINT] == 1 and words[1] == 5
            return dict(lost_display=self.display_invalid, no_render=not counts[ai.REPORT],
                        no_display_after_failure=not self.display_pages, error_path=expected_path)
        if self.name in BROKEN:
            _, _, _, err, stage, slot = BROKEN[self.name]
            return dict(exact_error_stage_slot=(words[0], words[1], words[29]) == (err, stage, slot),
                        stopped_at_failure=counts[mb.ENDPOINT] == int(stage >= 4)
                            and counts[mb.PAGES] == int(stage >= 2))
        if self.name not in GOOD:
            return {}
        n = mb.MAP_COUNT
        extra = [(v, p) for v, p in aliases if v >= 0xC005B000]
        supplied = {addr for addr in mb.THREAD_READS if counts[addr]}
        checks = dict(
            visible_regions=(self.display_pages == set(range(0x90000000, 0x90000000+(832 if self.diagnostic else 640)*2160, 4096))
                             if self.name in RENDER else not self.display_pages),
            random_call_sites=tuple(self.random_callers) == RANDOM_CALLERS,
            all_23_native_labels=self.labels == [(pc, addr) for pc, addr, _ in mb.LABELS]
                                   and self.returns == [pc+4 for pc, _, _ in mb.LABELS],
            six_requests=self.allocations == [(pc, size) for pc, size, _ in ALLOC]
                         and self.results == [(pc+4, va) for pc, _, va in ALLOC],
            pmap_inputs=self.calls == [(0x80456050, mb.VM_START+i*4096, 0x85445+i, 3, (0, 128, 0, 0), None)
                                       for i in range(n)],
            pmap_returns=self.mappings == [(0, mb.VM_START+i*4096, mb.PA_START+i*4096,
                                           mb.PA_START+(i+1)*4096) for i in range(n)],
            all_93_contexts=len(self.restored) == 93 and all(self.restored) and self.pending is None,
            dynamic_aliases=len(aliases) == 97 and len(set(aliases)) == 97 and len(extra) == 6
                           and final_ok and sorted(p for _, p in extra) ==
                               sorted(0x854A0000 + i * 4096
                                      for i in final["validation"]["used_indices"])
                           and all(translate(v) == p for v, p in aliases),
            mrc_allowlist=supplied == set(mb.THREAD_READS) and all(counts[p] == 3 for p in EXTRA_CP),
            offset_input=self.offset_input == (self.name in OFFSETS),
            reports_only_in_state=all(size == 4 and off % 4 == 0 and
                                     (ai.REPORT+0x104 if self.diagnostic else mb.ENTER) <= pc < ai.TEMPLATES
                                        for pc, off, size in self.state_stores)
                                  and {off for _, off, _ in self.state_stores} == set(range(0, 164 if self.diagnostic else 124, 4)),
            progress=stages == list(range(7)),
            completion=commits == [(mb.ENTER+0x14, True, False), (ai.REPORT+0x924, False, True)],
            all_observations=len(self.observed) == 17,
            **self.observed)
        if self.name == "write trace":
            checks["cursor_advances"] = self.cursor_writes == (
                [(0x800AD37C, 4, mb.PA_START+(i+1)*4096) for i in range(n)] +
                [(0x8003D694, 4, (mb.PPN+i+1)*4096) for i in range(mb.COUNT)])
            checks["all_pte_writes"] = [(v, sz, val) for _, v, sz, val in self.pte_writes] == [
                (mb.PTE+i*4, 4, mb.PA_START+i*4096+0x413) for i in range(n)]
            checks["release_writes"] = self.release_writes == Counter(
                (pc, mb.ARRAY+i*40+offset, 4) for i in range(mb.COUNT)
                for pc, offset in ((0x8003D820, 28), (0x8003D874, 0), (0x8003D878, 4)))
        return checks
