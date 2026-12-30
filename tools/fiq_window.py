"""fw1 raw-only observer for the VM-end F0 rejection window.

The image builder owns vector/source guards and the fresh zero gate's load and
mapping contract. This module only assembles and describes the two new pages.
No result from this module establishes hardware FIQ delivery or first-event
ownership, and no code here operates a device.
"""
from pathlib import Path
import hashlib
import struct

from build_kernel_entry_probe import assemble

SOURCE = Path(__file__).resolve().parents[1] / "shim/aries_xnu_fiq_window.S"
SECTION = b".text.aries_xnu_fiq_window"
TEMPLATE_SECTION = b".text.aries_xnu_fiq_window_templates"
MARKER = "aries.xnu_fiq=fw1"
PAGE = 0x1000
VA, PA, TEMPLATES, GATE = 0x813F8000, 0x853F8000, 0x813F9000, 0x813FA000
ENTRY, ARM_WINDOW, FINISH_WINDOW, F1_SKIP = VA, VA+0x200, VA+0x400, VA+0x600
FAILURE, FAILURE_STRIPE, REPORT, REFRESH, HALT = (VA+0x640, VA+0x700, VA+0x800,
                                               VA+0xE00, VA+0xE80)
RECORD, BUFFER = 0x902A2C60, 0x902A2CA0
STACK_BOTTOM, STACK_TOP = 0x902A2CC0, 0x902A2D00
ARMED, CAPTURED, RETURNED = 0x31574641, 0x31574643, 0x31574652
CANARY_A, CANARY_B = 0xA55A3CC3, 0x5AA5C33C
FORMAT_HEX8, DRAW_LINE = 0xFFFF01A0, 0xFFFF01B0
START, RESUME, END = 0x813F57D0, 0x813F57D4, 0x813F57F4
GUARD, GUARD_BYTES = 0x813F6030, bytes.fromhex("df100ce2d30051e3b002001a")
RECORD_FIELDS = ("cookie", "state", "commit", "entry_cpsr", "spsr_fiq", "lr_fiq",
                 "shared_r0", "shared_r1", "shared_r2", "pre_svc_cpsr",
                 "pre_svc_sp", "controller_stage", "error", "controller_cpsr",
                 "canary_a", "canary_b")
FIELDS = (("VM1", 0x902A2060), ("VMSTATE", 0x902A2064), ("PC", 0x902A2068),
          ("STAGE", RECORD+0x2C), ("PRE", RECORD+0x24), ("SP", RECORD+0x28),
          ("E CPSR", RECORD+0x34), ("MPIDR", 0x902A20C8), ("E MAGIC", 0x902A20D0),
          ("CPSR", RECORD+0xC), ("SPSR", RECORD+0x10), ("LR", RECORD+0x14),
          ("R0", RECORD+0x18), ("R1", RECORD+0x1C), ("R2", RECORD+0x20),
          ("COOKIE", RECORD), ("GATE", GATE), ("CAN A", RECORD+0x38),
          ("CAN B", RECORD+0x3C), ("ERROR", RECORD+0x30), ("STATE", RECORD+4),
          ("COMMIT", RECORD+8))
ERRORS = {1: "saved mode FIQ: nested terminal rejection",
          2: "entry not A32 FIQ or saved context not A32 SVC with I set",
          3: "armed record cookie/state/commit rejected",
          4: "record canary rejected before capture",
          6: "one of the six stored raw fields differs from its live input",
          7: "controller did not return stage 2 (F1 is deliberately stage 5)",
          8: "controller diagnostic cookie/MPIDR/CPSR rejected",
          9: "no-event record does not remain initialized and empty",
          10: "VM endpoint is not 0/8/800D8710",
          11: "record or low renderer-stack canary damaged"}
METADATA = (0x31574946, VA, PA, TEMPLATES, GATE, RECORD, BUFFER, STACK_BOTTOM,
            STACK_TOP, ARMED, CAPTURED, RETURNED, CANARY_A, CANARY_B)
RANGE_NAMES = ("capture", "arm", "finish", "f1_skip", "failure", "failure_stripe",
               "report", "refresh")
RANGE_STARTS = (ENTRY, ARM_WINDOW, FINISH_WINDOW, F1_SKIP, FAILURE, FAILURE_STRIPE,
                REPORT, REFRESH)


def build(clang):
    """Return (code page, immutable template page), each exactly 4 KiB."""
    return tuple(assemble(clang, {"XNU_FIQ_WINDOW": 1}, SOURCE, section=section)
                 for section in (SECTION, TEMPLATE_SECTION))


def decode(record):
    if len(record) != 64:
        raise ValueError("fw1 requires the complete 64-byte record")
    return dict(zip(RECORD_FIELDS, struct.unpack("<16I", record)))


def manifest(code, templates):
    if len(code) != PAGE or len(templates) != PAGE:
        raise ValueError("fw1 code and template pages must each be 4 KiB")
    if struct.unpack_from("<14I", code, 0xF00) != METADATA:
        raise ValueError("fw1 ABI metadata changed")
    if code[0xEC0:0xEC0+len(MARKER)+1] != MARKER.encode()+b"\0":
        raise ValueError("fw1 marker changed")
    expected_text = [("FW1 RETURN").ljust(31).encode()+b"\0"] + [
        ((label+":").ljust(8)+"00000000").ljust(31).encode()+b"\0"
        for label, _ in FIELDS]
    for index, expected in enumerate(expected_text):
        if templates[index*32:(index+1)*32] != expected:
            raise ValueError(f"fw1 report template {index} changed")
    for offset, text in ((0x400, "FW1 RAW"), (0x420, "FW1 FAIL")):
        if templates[offset:offset+32] != text.ljust(31).encode()+b"\0":
            raise ValueError("fw1 source title changed")
    table = (TEMPLATES, 0xFFFFFFFF, 0) + tuple(
        x for i, (_, address) in enumerate(FIELDS, 1)
        for x in (TEMPLATES+i*32, address, 8))
    if struct.unpack_from("<69I", templates, 0x500) != table:
        raise ValueError("fw1 report source table changed")
    sizes_and_offsets = struct.unpack_from("<16I", code, 0xF38)
    sizes = sizes_and_offsets[:8]
    capture_disarm, capture_commit, arm_store, finish_disarm, finish_commit = sizes_and_offsets[8:13]
    delay_a, delay_b, line_count = sizes_and_offsets[13:]
    ranges = {name: [start, size] for name, start, size in zip(RANGE_NAMES, RANGE_STARTS, sizes)}
    if line_count != 23 or any(size <= 0 or size % 4 for size in sizes):
        raise ValueError("fw1 code range/line count metadata changed")
    for (start, size), next_start in zip(ranges.values(), RANGE_STARTS[1:]+(VA+0xE80,)):
        if start+size > next_start:
            raise ValueError("fw1 code range overlaps the next pinned region")
    return {
        "marker": MARKER, "code_va": hex(VA), "code_pa": hex(PA),
        "template_va": hex(TEMPLATES), "template_pa": hex(PA+PAGE),
        "code_page_sha256": hashlib.sha256(code).hexdigest(),
        "template_page_sha256": hashlib.sha256(templates).hexdigest(),
        "entry_va": hex(ENTRY), "arm_va": hex(ARM_WINDOW),
        "finish_va": hex(FINISH_WINDOW), "f1_skip_va": hex(F1_SKIP),
        "failure_va": hex(FAILURE), "failure_stripe_va": hex(FAILURE_STRIPE),
        "report_va": hex(REPORT), "refresh_va": hex(REFRESH), "halt_va": hex(HALT),
        "gate_va": hex(GATE), "gate_armed": hex(ARMED),
        "record_va": hex(RECORD), "record_size": 64,
        "record_fields": [{"name": name, "offset": i*4} for i, name in enumerate(RECORD_FIELDS)],
        "buffer_va": hex(BUFFER), "stack_bottom_va": hex(STACK_BOTTOM),
        "stack_top_va": hex(STACK_TOP), "stack_size": 64,
        "captured_commit": hex(CAPTURED), "returned_commit": hex(RETURNED),
        "code_ranges": ranges, "delay_offsets": [delay_a, delay_b],
        "capture_disarm_offset": capture_disarm, "capture_commit_offset": capture_commit,
        "arm_store_offset": arm_store, "finish_disarm_offset": finish_disarm,
        "finish_commit_offset": finish_commit,
        "screen": {"lines": line_count, "first_address": hex(0x90008730),
                   "line_stride": hex(0x8700), "title_return": "FW1 RETURN",
                   "title_raw": "FW1 RAW", "title_fail": "FW1 FAIL",
                   "fields": [{"label": label, "address": hex(address)} for label, address in FIELDS],
                   "failure": "unstacked alternating solid title rows; not a valid source label"},
        "active_interval": "after arm STR completes through finish/capture disarm STR; includes wrapper tail and finish prefix",
        "unarmed_entry": "SPSR.mode != FIQ and gate != ARMED: no writes, no calls, halt",
        "nested_entry": "SPSR.mode=FIQ before gate check: invalidate commit/state and unstacked failure stripe, halt",
        "return_semantics": "stage2, exact diagnostic and VM endpoint plus empty raw record; not absence of hardware FIQ",
        "capture_semantics": "six stored raw values individually match live entry values; not hardware delivery or first event",
        "not_validated": ["hardware FIQ delivery/routing/mask semantics", "first event or cross-CPU ownership",
                          "long-lived asynchronous safety", "printf", "full arm_init", "IRQ or userland"],
        "errors": ERRORS,
    }
