"""MB2: preserve the MB1 guards and record a rejected link and cache globals."""
import re

import arm_init as ai
import board_timer as timer
import vm_mem_bootstrap as mb
from build_kernel_entry_probe import assemble

# The original functional layout, hooks and success cookie remain the MB1 ones.
STATE, START, RETURN, PAGES, ENDPOINT = mb.STATE, mb.START, mb.RETURN, mb.PAGES, mb.ENDPOINT
ENTER, MAPPED, QUEUED, TERMINAL = mb.ENTER, mb.MAPPED, mb.QUEUED, mb.TERMINAL
CURSOR, VM_START, PA_START, PTE = mb.CURSOR, mb.VM_START, mb.PA_START, mb.PTE
ARRAY, QUEUE, STRIDE = mb.ARRAY, mb.QUEUE, mb.STRIDE
MAP_COUNT, PPN, COUNT, FREE, COOKIE = mb.MAP_COUNT, mb.PPN, mb.COUNT, mb.FREE, mb.COOKIE
SITES, LABELS, THREAD_READS = mb.SITES, mb.LABELS, mb.THREAD_READS
MARKER = "aries.xnu_mem=mb2"
TITLE = "MB2 VM QUEUE DIAGNOSTIC"
CHECKPOINT = mb.CHECKPOINT
SCOPE = ("CPU0 with IRQ masked, unchanged MB1 comparisons and failure stops; "
         "read-only cache globals and exact rejected-link capture. A diagnostic "
         "failure report is distinct from complete VM validation; no hardware IRQ, "
         "scheduling or userland.")
GEOMETRY, COLOR_MASK, REFILL = 0x804351AC, 0x80436098, 0x804351B0
SNAPSHOT_COOKIE, FAILURE_COOKIE = 0x32504D53, 0x32444D56
SNAP_COOKIE, FAIL_COOKIE = SNAPSHOT_COOKIE, FAILURE_COOKIE
LINK_COMPARE = {0x813F8E00: 0, 0x813F8E1C: 4}
FIELDS = mb.FIELDS + ("GEOMETRY", "MASK", "REFILL", "SNAP DONE", "FAIL PC",
                      "FAIL VA", "ACTUAL", "EXPECT", "FAIL SLOT", "FAIL DONE")
FIXED = mb.FIXED + (None, None, None, SNAPSHOT_COOKIE, 0, 0, 0, 0, 0, 0)
WORDS, LINES, CLEAR_HEIGHT = len(FIELDS), len(FIELDS)+1, 832


def _validate(words):
    if len(words) != WORDS or any(type(v) is not int or not 0 <= v <= 0xFFFFFFFF for v in words):
        raise ValueError("expected 41 unsigned MB2 words")


def _geometry_checks(words):
    geometry, mask, refill, cookie = words[31:35]
    colors = min(geometry or 32, 128)
    return dict(snapshot_complete=cookie == SNAPSHOT_COOKIE,
                geometry_relation=bool(colors and not colors & (colors-1))
                                  and mask == colors-1 and refill == colors*4)


def screen_checks(words):
    """Accept complete VM validation only, keeping diagnostic rejection separate."""
    _validate(words)
    checks = mb.screen_checks(words[:31])
    checks.update(_geometry_checks(words),
                  two_color_success=tuple(words[31:34]) == (2, 1, 8),
                  no_failure_capture=not any(words[35:41]))
    return checks


def diagnostic_checks(words):
    """Validate a completed 4F/50 capture, without accepting full VM success."""
    _validate(words)
    error, stage, slot = words[0], words[1], words[29]
    offset = 0 if error == 79 else 4
    extent = COUNT if stage == 3 else FREE
    index = slot-1
    head = QUEUE + ((PPN+index) & 1)*8
    expected = (head if index < 2 else ARRAY+(index-2)*STRIDE) if offset == 0 else (
        head if index >= extent-2 else ARRAY+(index+2)*STRIDE)
    pc = next((pc for pc, off in LINK_COMPARE.items() if off == offset), 0)
    common = (2, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 25)
    checks = dict(
        link_rejection=error in (79, 80) and stage in (3, 5),
        original_prerequisites=all(words[i] == mb.FIXED[i] for i in common),
        frames=0x803E1000 <= words[3] <= 0x803E7000 and words[3] % 16 == 0
               and words[4] == words[3]-0xC0,
        no_vm_completion=words[30] == 0,
        failure_complete=words[40] == FAILURE_COOKIE,
        slot=1 <= slot <= extent and words[39] == slot,
        compare_pc=words[35] == pc,
        compare_address=words[36] == ARRAY+index*STRIDE+offset,
        expected_link=words[38] == expected,
        rejected_actual=words[37] != words[38])
    checks.update(_geometry_checks(words))
    if stage == 3:
        checks["initial_stop"] = not any(words[17:25]) and not any(words[26:29])
    elif stage == 5:
        checks["final_stop"] = tuple(words[17:25]) == (COUNT, FREE, 0x14A6, 0, 0, 0, 1, 1)
        checks["terminal_context"] = tuple(words[26:28]) == (0x80392F8B, 0x800DC7CD) and words[28] & 0x3BF == 0x193
    else:
        checks["valid_stop_stage"] = False
    return checks


def parse_screen(text):
    """Require the complete ordered MB2 title and all 41 hexadecimal rows."""
    lines = text.splitlines()
    if len(lines) != LINES or lines[0].rstrip(" ") != TITLE:
        raise ValueError("expected the MB2 title followed by all 41 lines")
    words = []
    for line, field in zip(lines[1:], FIELDS):
        match = re.fullmatch(re.escape(field)+r": *([0-9A-F]{8}) *", line)
        if not match:
            raise ValueError(f"expected {field} with eight uppercase hexadecimal digits")
        words.append(int(match.group(1), 16))
    return words


def template_page():
    lines = [TITLE]+[(field+":").ljust(10)+"00000000" for field in FIELDS]
    if len(lines) != 42 or any(len(line) > 31 for line in lines):
        raise ValueError("MB2 report geometry changed")
    return b"".join(line.encode("ascii").ljust(31)+b"\0" for line in lines).ljust(ai.PAGE, b"\0")


def assemble_pages(clang):
    defs = {"XNU_VM_MEM": 1, "XNU_VM_MEM_DIAG": 1}
    control = assemble(clang, defs, ai.SOURCE / "aries_xnu_arm_init.S", b".text.aries_xnu_arm_init")
    report = assemble(clang, defs, ai.SOURCE / "aries_xnu_arm_init_report.S", b".text.aries_xnu_arm_init_report")
    mem = assemble(clang, defs, ai.SOURCE / "aries_xnu_vm_mem.S", b".text.aries_xnu_vm_mem")
    if any(report[0x104:]) or any(mem[:0x104]):
        raise ValueError("MB2 renderer and VM diagnostic controller overlap")
    return (assemble(clang, {"BOARD_TIMER_FAILURE_ADDRESS": ai.CODE+0xE00}, timer.SOURCE, timer.SECTION),
            control, report[:0x104]+mem[0x104:], template_page())
