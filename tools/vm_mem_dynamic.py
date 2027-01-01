"""MB3: bounded runtime-color page-queue validation with exact failure capture."""
import re

import arm_init as ai
import board_timer as timer
import vm_mem_bootstrap as mb
import vm_mem_diagnostic as md
from build_kernel_entry_probe import assemble

MARKER = "aries.xnu_mem=mb3"
TITLE = "MB3 DYNAMIC QUEUE CHECK"
CHECKPOINT = mb.CHECKPOINT
SCOPE = ("CPU0 with IRQ masked through vm_mem_bootstrap, dynamic runtime-color "
         "page-queue validation at both snapshots, no cs_init, vm_mem_init, "
         "hardware IRQ, scheduling or userland.")
STATE = mb.STATE
DESC, QUEUE, STRIDE, COUNT, PPN = mb.ARRAY, mb.QUEUE, mb.STRIDE, mb.COUNT, mb.PPN
GEOMETRY, COLOR_MASK, REFILL = md.GEOMETRY, md.COLOR_MASK, md.REFILL
SNAPSHOT_COOKIE, FAILURE_COOKIE = 0x33504D53, 0x33444D56
SNAP_COOKIE, FAIL_COOKIE = SNAPSHOT_COOKIE, FAILURE_COOKIE
COMMIT_COOKIE = 0x31424D56
FIELDS = md.FIELDS + ("BATCH",)
WORDS, LINES = len(FIELDS), len(FIELDS) + 1
BATCH = 41
SITES = mb.SITES
LABELS = mb.LABELS
THREAD_READS = mb.THREAD_READS

# Exact CMP instruction addresses in the timer-page checker (0x813f6000 base).
GEOMETRY_RESIDUAL_PC = 0x813F6708
GEOMETRY_MASK_PC = 0x813F671C
GEOMETRY_REFILL_PC = 0x813F6734
STATE_PC = 0x813F6808
FREE_WORD_PC = 0x813F683C
LINK_FIRST_PC = 0x813F6888
LINK_PREV_NEXT_PC = 0x813F68BC
LINK_NEXT_PC = 0x813F68D8
COUNT_FREE_PC = 0x813F694C
COUNT_HELD_PC = 0x813F6968
COUNT_USED_PC = 0x813F6984
EMPTY_HEAD0_PC = 0x813F69D0
EMPTY_HEAD1_PC = 0x813F69E0
LAST_NEXT_PC = 0x813F6A14
HEAD0_PC = 0x813F6A50
HEAD1_PC = 0x813F6A78
SITE_PCS = ((GEOMETRY_RESIDUAL_PC, 84), (GEOMETRY_MASK_PC, 84), (GEOMETRY_REFILL_PC, 84),
            (STATE_PC, 86), (FREE_WORD_PC, 85), (LINK_FIRST_PC, 79),
            (LINK_PREV_NEXT_PC, 80), (LINK_NEXT_PC, 79),
            (COUNT_FREE_PC, 87), (COUNT_HELD_PC, 87), (COUNT_USED_PC, 87),
            (EMPTY_HEAD0_PC, 88), (EMPTY_HEAD1_PC, 89), (LAST_NEXT_PC, 80),
            (HEAD0_PC, 88), (HEAD1_PC, 89))
PC_BY_CODE = {}
for _pc, _code in SITE_PCS:
    PC_BY_CODE.setdefault(_code, []).append(_pc)
DYNAMIC_ERRORS = frozenset(PC_BY_CODE)
FREE_WORD_EXPECTED = {8: 0, 12: 0, 16: 0xFFFFFFFF, 20: 0xFFFFFFFF, 24: 0, 32: 0, 36: 1}
STATE_FREE, STATE_HELD, STATE_USED = 0x30000, 0x40000, 0x10001
TIMER_ENTRY = 0x813F6680
TIMER_CODE_LO, TIMER_CODE_HI = 0x813F6000, 0x813F6E80
COMMIT_STORE_PC = 0x813F88D0
EXTRA_CP = {0x813F88FC: "p15, #0, r1, c2, c0, #0",
            0x813F8900: "p15, #0, r2, c2, c0, #1",
            0x813F8934: "p15, #0, r1, c2, c0, #2"}


def synthetic_ccsidr(geometry):
    """Host-only selector2 input used by the offline queue study."""
    sets = geometry * 64 if geometry else 1
    return 0xF000001A | ((sets - 1) << 13)


# Variant name -> (synthetic CCSIDR, raw geometry written by original code).
CACHE_GEOMETRY = {f"queue geometry {g}": (synthetic_ccsidr(g), g)
                  for g in (0, 1, 4, 8, 16, 32, 64, 128, 256)}
GOOD = ("original",) + tuple(CACHE_GEOMETRY)


def _desc(index, offset=0):
    return DESC + index * STRIDE + offset


_HEAD0, _HEAD1 = QUEUE, QUEUE + 4
# Host default original geometry is two colors: even indices -> bucket 0,
# odd -> bucket 1. A has 7008 free; B has 7000 free + 2 held + 6 used.
BROKEN = {
    "mb3 A free word": dict(site=mb.PAGES, address=_desc(100, 16), value=0x12345678,
        error=85, stage=3, pc=FREE_WORD_PC, va=_desc(100, 16), actual=0x12345678,
        expect=0xFFFFFFFF, slot=101),
    "mb3 A invalid state": dict(site=mb.PAGES, address=_desc(50, 28), value=0,
        error=86, stage=3, pc=STATE_PC, va=_desc(50, 28), actual=0,
        expect=STATE_USED, slot=51),
    "mb3 A first prev": dict(site=mb.PAGES, address=_desc(0), value=0xDEAD0001,
        error=79, stage=3, pc=LINK_FIRST_PC, va=_desc(0), actual=0xDEAD0001,
        expect=_HEAD0, slot=1),
    "mb3 A next word0": dict(site=mb.PAGES, address=_desc(64), value=0xDEAD0002,
        error=79, stage=3, pc=LINK_NEXT_PC, va=_desc(64), actual=0xDEAD0002,
        expect=_desc(62), slot=65),
    "mb3 A next word1": dict(site=mb.PAGES, address=_desc(0, 4), value=0xDEAD0003,
        error=80, stage=3, pc=LINK_PREV_NEXT_PC, va=_desc(0, 4), actual=0xDEAD0003,
        expect=_desc(2), slot=1),
    "mb3 A head0": dict(site=mb.PAGES, address=_HEAD0, value=0xDEAD0004,
        error=88, stage=3, pc=HEAD0_PC, va=_HEAD0, actual=0xDEAD0004,
        expect=_desc(7006), slot=0),
    "mb3 A head1": dict(site=mb.PAGES, address=_HEAD1, value=0xDEAD0005,
        error=89, stage=3, pc=HEAD1_PC, va=_HEAD1, actual=0xDEAD0005,
        expect=_desc(0), slot=0),
    "mb3 A count free": dict(site=mb.PAGES, address=_desc(7007, 28), value=STATE_HELD,
        error=87, stage=3, pc=COUNT_FREE_PC, va=0, actual=COUNT - 1,
        expect=COUNT, slot=1),
    "mb3 A geometry residual": dict(site=mb.PAGES, address=GEOMETRY, value=3,
        error=84, stage=3, pc=GEOMETRY_RESIDUAL_PC, va=STATE + 0x7c, actual=2,
        expect=0, slot=0),
    "mb3 A geometry mask": dict(site=mb.PAGES, address=COLOR_MASK, value=3,
        error=84, stage=3, pc=GEOMETRY_MASK_PC, va=STATE + 0x80, actual=3,
        expect=1, slot=0),
    "mb3 A geometry refill": dict(site=mb.PAGES, address=REFILL, value=16,
        error=84, stage=3, pc=GEOMETRY_REFILL_PC, va=STATE + 0x84, actual=16,
        expect=8, slot=0),
    "mb3 B free word": dict(site=mb.ENDPOINT, address=_desc(100, 24), value=1,
        error=85, stage=5, pc=FREE_WORD_PC, va=_desc(100, 24), actual=1,
        expect=0, slot=101),
    "mb3 B next word0": dict(site=mb.ENDPOINT, address=_desc(64), value=0xDEAD0006,
        error=79, stage=5, pc=LINK_NEXT_PC, va=_desc(64), actual=0xDEAD0006,
        expect=_desc(62), slot=65),
    "mb3 B last next": dict(site=mb.ENDPOINT, address=_desc(6998, 4), value=0xDEAD0007,
        error=80, stage=5, pc=LAST_NEXT_PC, va=_desc(6998, 4), actual=0xDEAD0007,
        expect=_HEAD0, slot=6999),
    "mb3 B head1": dict(site=mb.ENDPOINT, address=_HEAD1, value=0xDEAD0008,
        error=89, stage=5, pc=HEAD1_PC, va=_HEAD1, actual=0xDEAD0008,
        expect=_desc(0), slot=0),
    "mb3 B invalid state": dict(site=mb.ENDPOINT, address=_desc(7002, 28), value=0x1234,
        error=86, stage=5, pc=STATE_PC, va=_desc(7002, 28), actual=0x1234,
        expect=STATE_USED, slot=7003),
    "mb3 B count held": dict(site=mb.ENDPOINT, address=_desc(7000, 28), value=STATE_USED,
        error=87, stage=5, pc=COUNT_HELD_PC, va=0, actual=1, expect=2, slot=2),
}

# Static word positions in the 31-word MB1 prefix kept by MB3.
_BASE_FIXED = {0: 0, 2: 8, 5: 0x85445000, 6: 91, 7: 0x85445413, 8: 0x8549F413,
               9: 0xC005B000, 10: 0x87000000, 11: DESC, 12: DESC + COUNT * STRIDE,
               13: PPN, 14: COUNT, 15: COUNT, 16: 0x14A0, 17: COUNT,
               19: 0x14A6, 23: 1, 24: 1, 25: 91, 26: 0x80392F8B, 27: 0x800DC7CD,
               29: 0, 30: COMMIT_COOKIE}
FIXED = tuple(_BASE_FIXED.get(i) for i in range(31)) + (None,) * 11


def geometry_contract(geometry, mask, refill):
    """Derive colors/batch from the sampled globals; return None when invalid."""
    if any(type(v) is not int or not 0 <= v <= 0xFFFFFFFF for v in (geometry, mask, refill)):
        return None
    colors = min(geometry or 32, 128)
    if colors <= 0 or colors & (colors - 1):
        return None
    if mask != colors - 1 or refill != colors * 4:
        return None
    return colors, max(8, refill)


def expected_counts(phase, batch):
    return (COUNT, 0, 0) if phase == 0 else (COUNT - batch, batch - 6, 6)


def _validate(words):
    if len(words) != WORDS or any(type(v) is not int or not 0 <= v <= 0xFFFFFFFF for v in words):
        raise ValueError("expected 42 unsigned MB3 words")


def _prerequisites(words, stage, batch):
    """Fields already fixed before the failing snapshot at STAGE 3 or 5."""
    checks = dict(
        identity=(words[2], words[5], words[6], words[7], words[8], words[9], words[10],
                  words[11], words[12], words[13], words[14], words[25])
                 == (8, 0x85445000, 91, 0x85445413, 0x8549F413, 0xC005B000, 0x87000000,
                     DESC, DESC + COUNT * STRIDE, PPN, COUNT, 91),
        frames=0x803E1000 <= words[3] <= 0x803E7000 and words[3] % 16 == 0
               and words[4] == words[3] - 0xC0,
        no_vm_completion=words[30] == 0)
    if stage == 3:
        checks.update(stage_a_slots=tuple(words[15:25]) == (COUNT, 0x14A0, 0, 0, 0, 0, 0, 0, 0, 0)
                      and not words[26] and not words[27] and not words[28])
    else:
        checks.update(stage_b_slots=tuple(words[15:23]) ==
                      (COUNT, 0x14A0, COUNT, COUNT - batch, 0x14A6, 0, 0, 0)
                      and words[23] == 1 and words[24] == 1
                      and (words[26], words[27]) == (0x80392F8B, 0x800DC7CD)
                      and words[28] & 0x3BF == 0x193)
    return checks


def _failure_tuple(words, colors, batch, stage):
    """Validate the five saved operands plus FAIL PC/FAIL DONE for MB3."""
    error, pc, va, actual, expect, slot, done = (
        words[0], words[35], words[36], words[37], words[38], words[39], words[40])
    checks = dict(
        error_known=error in DYNAMIC_ERRORS,
        capture_done=done == FAILURE_COOKIE,
        compare_pc=pc in PC_BY_CODE.get(error, ()),
        rejected_operands=actual != expect,
        bad_slot_matches_fail_slot=words[29] == slot)
    if not all(checks.values()):
        return checks
    if error == 84:
        checks.update(geometry_batch_zero=batch is None and words[BATCH] == 0,
                      geometry_fails_at_a=stage == 3)
        if pc == GEOMETRY_RESIDUAL_PC:
            raw = words[31]
            guess = min(raw or 32, 128)
            residual = guess & (guess - 1)
            checks.update(geometry_residual=va == STATE + 0x7c and expect == 0
                          and actual == residual != 0 and slot == 0 and actual != expect)
        elif pc == GEOMETRY_MASK_PC:
            guess = min(words[31] or 32, 128)
            checks.update(geometry_mask=va == STATE + 0x80 and slot == 0
                          and actual == words[32] and expect == guess - 1
                          and actual != expect)
        else:
            guess = min(words[31] or 32, 128)
            checks.update(geometry_refill=va == STATE + 0x84 and slot == 0
                          and actual == words[33] and expect == guess * 4
                          and actual != expect)
        return checks

    if colors is None or batch is None:
        checks.update(valid_batch_contract=False)
        return checks
    checks.update(valid_batch_contract=words[BATCH] == batch)
    phase = 0 if stage == 3 else 1
    exp_counts = expected_counts(phase, batch)
    mask = colors - 1
    head_lo, head_hi = QUEUE, QUEUE + 8 * colors
    array_lo, array_hi = DESC, DESC + COUNT * STRIDE

    def node_ok(addr):
        return array_lo <= addr < array_hi and (addr - array_lo) % STRIDE == 0

    def head_ok(addr):
        return head_lo <= addr < head_hi and (addr - head_lo) % 8 == 0

    def color_of_index(index):
        return (PPN + index) & mask

    if error == 86:
        index = slot - 1
        checks.update(invalid_state=pc == STATE_PC and 0 <= index < COUNT
                      and va == DESC + index * STRIDE + 28 and expect == STATE_USED
                      and actual not in (STATE_FREE, STATE_HELD, STATE_USED))
    elif error == 85:
        index = slot - 1
        off = va - (DESC + index * STRIDE) if 0 <= index < COUNT else -1
        checks.update(free_word=pc == FREE_WORD_PC and 0 <= index < COUNT
                      and off in FREE_WORD_EXPECTED and expect == FREE_WORD_EXPECTED.get(off)
                      and actual != expect)
    elif error == 79:
        index = slot - 1
        if 0 <= index < COUNT and va == DESC + index * STRIDE:
            color = color_of_index(index)
            if pc == LINK_FIRST_PC:
                checks.update(link_prev=expect == QUEUE + 8 * color and head_ok(expect))
            elif pc == LINK_NEXT_PC:
                exp_index = (expect - array_lo) // STRIDE if node_ok(expect) else -1
                checks.update(link_prev=node_ok(expect) and 0 <= exp_index < index
                              and color_of_index(exp_index) == color)
            else:
                checks.update(link_prev=False)
        else:
            checks.update(link_prev=False)
    elif error == 80:
        index = slot - 1
        if 0 <= index < COUNT and va == DESC + index * STRIDE + 4:
            color = color_of_index(index)
            if pc == LINK_PREV_NEXT_PC:
                exp_index = (expect - array_lo) // STRIDE if node_ok(expect) else -1
                checks.update(link_next=node_ok(expect) and exp_index > index
                              and color_of_index(exp_index) == color)
            elif pc == LAST_NEXT_PC:
                checks.update(link_next=head_ok(expect) and expect == QUEUE + 8 * color)
            else:
                checks.update(link_next=False)
        else:
            checks.update(link_next=False)
    elif error == 87:
        index = slot - 1
        checks.update(counts=pc in (COUNT_FREE_PC, COUNT_HELD_PC, COUNT_USED_PC)
                      and va == 0 and index in (0, 1, 2)
                      and pc == (COUNT_FREE_PC, COUNT_HELD_PC, COUNT_USED_PC)[index]
                      and expect == exp_counts[index] and actual != expect and actual <= COUNT)
    elif error in (88, 89):
        word = 0 if error == 88 else 4
        head = va - word
        if pc in (EMPTY_HEAD0_PC, EMPTY_HEAD1_PC):
            ok = (pc == (EMPTY_HEAD0_PC if word == 0 else EMPTY_HEAD1_PC)
                  and head_ok(head) and expect == head and actual != expect and slot == 0)
        elif pc in (HEAD0_PC, HEAD1_PC):
            exp_index = (expect - array_lo) // STRIDE if node_ok(expect) else -1
            bucket = (head - QUEUE) // 8 if head_ok(head) else -1
            ok = (pc == (HEAD0_PC if word == 0 else HEAD1_PC) and head_ok(head)
                  and exp_index >= 0 and bucket >= 0 and color_of_index(exp_index) == bucket
                  and actual != expect and slot == 0)
        else:
            ok = False
        checks.update(sentinel=bool(ok))
    return checks


def diagnostic_checks(words):
    """Validate a completed dynamic failure capture without accepting VM success."""
    _validate(words)
    error = words[0]
    # Geometry contract failure is the only case where the contract itself is bad.
    contract = geometry_contract(words[31], words[32], words[33])
    colors, batch = contract if contract else (None, None)
    stage = words[1]
    checks = dict(
        dynamic_error=error in DYNAMIC_ERRORS,
        stage_ab=stage in (3, 5),
        snapshot_sampled=words[34] == SNAPSHOT_COOKIE)
    if error == 84:
        checks.update(geometry_contract_bad=contract is None,
                      geometry_fails_at_a=stage == 3)
    else:
        checks.update(geometry_contract_ok=contract is not None)
    if not all(checks.values()):
        return checks
    checks.update(_prerequisites(words, stage, batch))
    checks.update(_failure_tuple(words, colors, batch, stage))
    if stage == 5 and error != 84:
        checks.update(free_b_valid=words[18] == COUNT - batch)
    return checks


def screen_checks(words):
    """Accept complete dynamic VM validation only."""
    _validate(words)
    contract = geometry_contract(words[31], words[32], words[33])
    checks = dict(geometry_contract=contract is not None, error=words[0] == 0,
                  stage=words[1] == 6, snapshot_sampled=words[34] == SNAPSHOT_COOKIE,
                  no_failure_capture=not any(words[35:41]))
    if contract is None:
        return checks
    colors, batch = contract
    checks.update(
        geometry_fields=(words[32], words[33], words[BATCH]) == (colors - 1, colors * 4, batch))
    for index, want in _BASE_FIXED.items():
        key = "fixed_" + FIELDS[index].lower().replace(" ", "_")
        checks[key] = words[index] == want
    checks.update(
        frames=0x803E1000 <= words[3] <= 0x803E7000 and words[3] % 16 == 0
               and words[4] == words[3] - 0xC0,
        svc_le_irq_masked=words[28] & 0x3BF == 0x193,
        free_b=words[18] == COUNT - batch,
        links_b=words[20] == COUNT - batch,
        held=words[21] == batch - 6,
        used=words[22] == 6)
    return checks


def parse_screen(text):
    """Require the complete ordered MB3 title and all 42 hexadecimal rows."""
    lines = text.splitlines()
    if len(lines) != LINES or lines[0].rstrip(" ") != TITLE:
        raise ValueError("expected the MB3 title followed by all 42 lines")
    words = []
    for line, field in zip(lines[1:], FIELDS):
        match = re.fullmatch(re.escape(field) + r": *([0-9A-F]{8}) *", line)
        if not match:
            raise ValueError(f"expected {field} with eight uppercase hexadecimal digits")
        words.append(int(match.group(1), 16))
    return words


def template_page():
    lines = [TITLE] + [(field + ":").ljust(10) + "00000000" for field in FIELDS]
    if len(lines) != 43 or any(len(line) > 31 for line in lines):
        raise ValueError("MB3 report geometry changed")
    return b"".join(line.encode("ascii").ljust(31) + b"\0" for line in lines).ljust(ai.PAGE, b"\0")


def assemble_pages(clang):
    defs = {"XNU_VM_MEM": 1, "XNU_VM_MEM_DYN": 1}
    control = assemble(clang, defs, ai.SOURCE / "aries_xnu_arm_init.S", b".text.aries_xnu_arm_init")
    report = assemble(clang, defs, ai.SOURCE / "aries_xnu_arm_init_report.S",
                      b".text.aries_xnu_arm_init_report")
    mem = assemble(clang, defs, ai.SOURCE / "aries_xnu_vm_mem.S", b".text.aries_xnu_vm_mem")
    timer_page = assemble(clang, {"BOARD_TIMER_FAILURE_ADDRESS": ai.CODE + 0xE00,
                                  "XNU_VM_MEM_DYN": 1}, timer.SOURCE, timer.SECTION)
    if any(report[0x104:]) or any(mem[:0x104]):
        raise ValueError("MB3 renderer and VM dynamic controller overlap")
    return (timer_page, control, report[:0x104] + mem[0x104:], template_page())
