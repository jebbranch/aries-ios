"""CPU0 DGT decrementer page and pinned original installation-source table.

The callbacks require the existing continuous 6.75 MHz DGT configuration and
expose signed TVAL-style intervals in the provider's 27 MHz logical unit. GIC
configuration, IRQ dispatch, exception return and a final report belong to the
integrating board candidate. This module performs no device operations.
"""
from pathlib import Path
import hashlib
import struct

SOURCE = Path(__file__).resolve().parents[1] / "shim" / "aries_xnu_board_timer.S"
SECTION = b".text.aries_xnu_board_timer"
VA = 0x813F6000
PA = 0x853F6000
DATA = 0x902A2000
GET = VA
SET = VA + 0x100
LOCAL_STABLE_READ = VA + 0x400
FAIL = VA + 0x600
RTCLOCK_POINTER = 0x803D20B4
RTCLOCK_DATA = 0x803EA2B8
SOURCE_FIELDS = (
    # Same-version arm_init 800D874C..800D8766 provides these CPUData offsets.
    ("fiq_handler", 0x20, 0x7C, 0),
    ("clockread", 0x24, 0x80, 0x813F4700),
    ("get_decrementer", 0x28, 0x74, GET),
    ("set_decrementer", 0x2C, 0x78, SET),
    ("fiq_hardware_address", 0x30, 0x84, 0),
    ("fiq_hardware_value", 0x34, 0x88, 0),
)
STATE_FIELDS = (
    ("error", 0xC0), ("set_calls", 0xC4), ("get_calls", 0xC8),
    ("requested_logical", 0xCC), ("applied_raw_delta", 0xD0),
    ("match", 0xD4), ("local_before", 0xD8), ("local_after", 0xDC),
    ("get_local", 0xE0), ("get_logical_signed", 0xE4),
    ("late_retries", 0xE8), ("armed", 0xEC),
)
ERRORS = {0: "no callback error", 1: "not boot CPU0",
          2: "local COUNT did not stabilize in at most 17 reads",
          3: "invalid thread or CPUData pointer before CPU_DECREMENTER write",
          4: "MATCH did not retain more than 9 raw ticks of lead in 4 attempts"}


def patch_source_table(payload: bytes) -> tuple[bytes, list[dict]]:
    """Patch the original source object, so original arm_init installs it.

    All six original words, including the three left zero, are guarded. The
    nonzero FIQ-handler installation guard remains false; no sentinel handler
    or Apple interrupt-register pair is invented for this IRQ-only candidate.
    """
    base = 0x80001000
    if len(payload) < RTCLOCK_DATA + 0x38 - base:
        raise ValueError("payload does not cover the pinned rtclock source table")
    if struct.unpack_from("<I", payload, RTCLOCK_POINTER - base) != (RTCLOCK_DATA,):
        raise ValueError("unexpected pinned rtclock pointer")
    if struct.unpack_from("<6I", payload, RTCLOCK_DATA + 0x20 - base) != (0,) * 6:
        raise ValueError("unexpected original rtclock callback/source words")
    result, plan = bytearray(payload), []
    for name, offset, cpu_offset, replacement in SOURCE_FIELDS:
        address = RTCLOCK_DATA + offset
        if replacement:
            struct.pack_into("<I", result, address - base, replacement)
        plan.append({"vm_address": address, "expected_word": 0,
                     "replacement_word": replacement, "field": name,
                     "cpu_data_offset": cpu_offset,
                     "kind": "original arm_init installation source"})
    return bytes(result), plan


def manifest(page: bytes) -> dict:
    if len(page) != 0x1000:
        raise ValueError("board timer callback page must be exactly 4 KiB")
    words = struct.unpack_from("<13I", page, 0xF00)
    if words[:12] != (0x42544D31, VA, PA, DATA, 0, 0x100, 0x400, 0x600,
                      13, 9, 4, 17):
        raise ValueError("board timer ABI metadata changed")
    if not words[12] or words[12] & 3:
        raise ValueError("board timer failure sink must be an aligned A32 address")
    return {"code_va": hex(VA), "code_pa": hex(PA), "data_va": hex(DATA),
            "page_sha256": hashlib.sha256(page).hexdigest(),
            "get_decrementer_va": hex(GET), "set_decrementer_va": hex(SET),
            "failure_sink_va": hex(words[12]), "failure_entry_va": hex(FAIL),
            "local_count": "0x0200a028", "local_match": "0x0200a024",
            "only_mmio_write": "local MATCH; never CLEAR, ENABLE or CLK_CTL",
            "logical_ticks_per_raw_tick": 4,
            "set_semantics": "signed positive input rounded up /4; <=0 due now; min raw 13",
            "get_semantics": "signed (MATCH-local COUNT) modulo32 *4, saturated to int32",
            "cpu_decrementer_offset": "0x70",
            "cpu_decrementer_semantics": "store original 32-bit logical input as original fallback",
            "irq_exclusion": "save/restore caller I across samples and state; no F write assumption",
            "min_raw_delta": 13, "min_post_write_lead_raw": 10,
            "set_attempt_limit": 4, "count_read_limit_per_call": 17,
            "source_table_pointer": hex(RTCLOCK_POINTER),
            "source_table_object": hex(RTCLOCK_DATA),
            "source_fields": [{"name": name, "vm_address": hex(RTCLOCK_DATA + offset),
                               "cpu_data_offset": hex(cpu), "original": 0,
                               "replacement": hex(value)}
                              for name, offset, cpu, value in SOURCE_FIELDS],
            "state_fields": [{"name": name, "offset": hex(offset)}
                             for name, offset in STATE_FIELDS],
            "errors": ERRORS,
            "scope": "CPU0 early window shorter than half raw32 period; same enabled DGT divider",
            "not_validated": ["GIC/security group and real IRQ delivery",
                              "rtclock_intr/scheduler consumption and complete exception return",
                              "independent frequency calibration, SMP, suspend or long-term time"]}
