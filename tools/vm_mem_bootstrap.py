"""MB1: bounded 14G61 vm_mem_bootstrap continuation and photograph contract."""
import re

import arm_init as ai
import board_timer as timer
from build_kernel_entry_probe import assemble

MARKER = "aries.xnu_mem=mb1"
CHECKPOINT = "0x8003edf2 after vm_mem_bootstrap done, before cs_init label call"
SCOPE = ("CPU0 with IRQ masked through vm_mem_bootstrap, two page queue snapshots, "
         "no cs_init, vm_mem_init, hardware IRQ, scheduling or userland.")
TITLE = "MB1 VM MEM BOOTSTRAP"
STATE = ai.TREE + 0x400
START = 0x8003CD0A
RETURN = 0x800AD39C
PAGES = 0x8003D93E
ENDPOINT = 0x8003EDF2
ENTER = ai.REPORT + 0x200
MAPPED = ai.REPORT + 0x3A0
QUEUED = ai.REPORT + 0x500
TERMINAL = ai.REPORT + 0x640
CURSOR = 0x80437E5C
VM_START = 0xC0000000
PA_START = 0x85445000
PTE = 0x81443000
ARRAY = 0xC0016000
QUEUE = 0x80435A74
STRIDE = 0x28
MAP_COUNT = 91
PPN = PA_START // ai.PAGE + MAP_COUNT
COUNT = 0x87000 - PPN
FREE = COUNT - 8
COOKIE = 0x31424D56
SITES = ai.SITES[:5] + (
    (START, "46f26420", ai.CODE + 0x800, "validate arm_init frames and resume original vm_mem_bootstrap label"),
    (RETURN, "d8f80000", MAPPED, "check successive mapping returns and replay the original counter load"),
    (PAGES, "47f2f260", QUEUED, "check resident pages and both free queues after vm_page_bootstrap label"),
    (ENDPOINT, "19f26cf9", TERMINAL, "stop before cs_init and recheck both queues and the paging allocation"),
)
# Caller Thumb BL, literal, spelling. Each mainline label must return.
LABELS = (
    (0x8003CD14, 0x80392F7A, "vm_mem_bootstrap"),
    (0x8003CD22, 0x803954A2, "vm_page_bootstrap"),
    (0x8003D308, 0x80396CC6, "vm_map_steal_memory"),
    (0x8003D41A, 0x80396CDA, "vm_page_buckets"),
    (0x8003D440, 0x80396CEA, "vm_page_bucket_locks"),
    (0x8003D5B6, 0x80396CFF, "pmap_startup"),
    (0x8003D630, 0x80396D27, "Initialize the page frames"),
    (0x8003D72C, 0x80396D42, "page fill/release"),
    (0x8003D93A, 0x80396D0C, "vm_page_bootstrap complete"),
    (0x8003D962, 0x803954B4, "zone_bootstrap"),
    (0x8003DBC6, 0x803954C3, "vm_object_bootstrap"),
    (0x8003E086, 0x803954D7, "vm_map_init"),
    (0x8003E318, 0x803954E3, "kmem_init"),
    (0x8003E502, 0x8039551E, "pmap_init"),
    (0x8003E72A, 0x8039552E, "kext_alloc_init"),
    (0x8003E748, 0x8039553E, "zone_init"),
    (0x8003E848, 0x80395548, "vm_page_module_init"),
    (0x8003E92C, 0x8039555C, "kalloc_init"),
    (0x8003EB56, 0x80395568, "vm_fault_init"),
    (0x8003EC78, 0x80395576, "memory_manager_default_init"),
    (0x8003ECCC, 0x80395592, "memory_object_control_bootstrap"),
    (0x8003ED08, 0x803955B2, "device_pager_bootstrap"),
    (0x8003EDE4, 0x803955C9, "vm_mem_bootstrap done"),
)
# Only TPIDRPRW reads. Whitelist the destination register as well as the PC.
THREAD_READS = {
    **dict.fromkeys((0x80059B1C, 0x8005A09E, 0x8005A7AC, 0x8005B1BA, 0x8005B2F6, 0x8005B426,
                     0x8008A36C, 0x8008BAF4, 0x8009113A, 0x80091886, 0x80098114, 0x800AD702,
                     0x800AD81E, 0x800AF0A0, 0x800AF0AE, 0x800AF10C, 0x800AF152, 0x800AF160,
                     0x800AF1B2, 0x800AF266, 0x800AF274, 0x800C8184, 0x800C8192, 0x800CDB68,
                     0x800DA25C, 0x800DB314), "r0"),
    **dict.fromkeys((0x8009CC12, 0x800AF122, 0x800AF258, 0x800DAA12, 0x800DADB8), "r1"),
}
FIELDS = ("ERROR", "STAGE", "INIT", "ARM SP", "KERN SP", "START PA", "RETURNS",
          "FIRST PTE", "LAST PTE", "NEXT VA", "CURSOR", "PAGES VA", "END VA",
          "FIRST PPN", "COUNT", "FREE A", "WIRE A", "LINKS A", "FREE B", "WIRE B",
          "LINKS B", "HELD", "USED", "PMAP", "PAGER", "PTES", "LABEL", "LAST LR",
          "CPSR", "BAD SLOT", "COMMIT")
FIXED = (0, 6, 8, None, None, PA_START, MAP_COUNT, 0x85445413, 0x8549F413, 0xC005B000,
         0x87000000, ARRAY, ARRAY + COUNT * STRIDE, PPN, COUNT, COUNT, 0x14A0, COUNT,
         FREE, 0x14A6, FREE, 2, 6, 1, 1, MAP_COUNT, 0x80392F8B, 0x800DC7CD,
         None, 0, COOKIE)


def screen_checks(words):
    if len(words) != len(FIELDS) or any(type(v) is not int or not 0 <= v <= 0xffffffff for v in words):
        raise ValueError("expected 31 unsigned MB1 words")
    checks = {field: got == want for field, got, want in zip(FIELDS, words, FIXED) if want is not None}
    checks.update(stack=0x803E1000 <= words[3] <= 0x803E7000 and words[3] % 16 == 0,
                  frame=words[4] == words[3] - 0xC0, svc_le_irq_masked=words[28] & 0x3BF == 0x193)
    return checks


def parse_screen(text):
    """Validate the title and every row of a manual transcription, preserving order."""
    lines = text.splitlines()
    if len(lines) != len(FIELDS)+1 or lines[0].rstrip(" ") != TITLE:
        raise ValueError("expected the MB1 title followed by all 31 lines")
    words = []
    for line, field in zip(lines[1:], FIELDS):
        match = re.fullmatch(re.escape(field) + r": *([0-9A-F]{8}) *", line)
        if not match:
            raise ValueError(f"expected {field} with eight uppercase hexadecimal digits")
        words.append(int(match.group(1), 16))
    return words


def assemble_pages(clang):
    defs = {"XNU_VM_MEM": 1}
    control = assemble(clang, defs, ai.SOURCE / "aries_xnu_arm_init.S", b".text.aries_xnu_arm_init")
    report = assemble(clang, defs, ai.SOURCE / "aries_xnu_arm_init_report.S", b".text.aries_xnu_arm_init_report")
    mem = assemble(clang, {}, ai.SOURCE / "aries_xnu_vm_mem.S", b".text.aries_xnu_vm_mem")
    if any(report[0x200:]) or any(mem[:0x200]):
        raise ValueError("MB1 report and VM controller overlap")
    return (assemble(clang, {"BOARD_TIMER_FAILURE_ADDRESS": ai.CODE + 0xE00}, timer.SOURCE, timer.SECTION),
            control, report[:0x200] + mem[0x200:], ai.template_page(TITLE, FIELDS))
