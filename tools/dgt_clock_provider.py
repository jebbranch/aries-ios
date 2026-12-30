"""Pinned patches/manifest for the bounded Aries DGT clock provider.

Only the local timer control bank is written. The global COUNT is read through
the same 1 MiB privileged strongly ordered mapping. This is an early CPU0
provider with a private epoch, not an interrupt or sleep-capable clock driver.
"""

from pathlib import Path
import hashlib
import struct

SOURCE = Path(__file__).resolve().parents[1] / "shim" / "aries_xnu_dgt_provider.S"
SECTION = b".text.aries_xnu_dgt"
MARKER = "aries.xnu_timer=dgt1"
VA = 0x813F4000
PA = 0x853F4000
DATA = 0x902A2000
TABLE_ENTRIES = {0x020: 0x0201041E}
PATCHES = (
    (0x800D6416, bytes.fromhex("506a0d90"), 0x80000E40,
     "DGT setup after CPUData initialization; replay ldr r0,[r2,#0x24]; str r0,[sp,#0x34]"),
    (0x800D6424, bytes.fromhex("4cf60a30c0f22b00"), 0x80000E50,
     "stop at original timebase helper return, before parser/architected timer enable"),
)
STATE_FIELDS = (
    ("DGT1", 4), ("STATE", 0), ("STATUS", 8), ("ENABLE", 0xC), ("DIV", 0x10),
    ("RAW A", 0x20), ("RAW B", 0x24), ("RAW LA", 0x38), ("RAW LB", 0x3C),
    ("TICK AL", 0x28), ("TICK AH", 0x2C), ("TICK BL", 0x30), ("TICK BH", 0x34),
    ("SEC D", 0x40), ("USEC D", 0x44), ("NS N", 0x48), ("NS D", 0x4C),
    ("TIME S", 0x50), ("TIME US", 0x54), ("RETURN", 0x58), ("READS", 0x5C),
)
ERRORS = {
    0: "success only when STATE=6 and all frozen cross-checks hold",
    1: "not boot CPU0", 2: "disable/clear/match STATUS timeout",
    3: "disable readback mismatch", 4: "enable STATUS timeout",
    5: "enable readback mismatch", 6: "divider readback mismatch",
    7: "global COUNT did not stabilize in at most 17 reads",
    8: "thread/CPUData pointer invalid or callback was already nonzero",
    9: "zero or gross backward/reset-ambiguous global raw difference",
    10: "logical difference differs from raw modulo difference times four",
    11: "original helper output differs from 27000000,27,1000,27",
    12: "microtime output or callback invocation count invalid",
    13: "CPSR A/I masks not set after CPSID request; FIQ routing remains unverified",
}


def patch_payload(payload: bytes, page: bytes, thumb_branch) -> tuple[bytes, list[dict]]:
    if len(payload) != VA - 0x80001000 or len(page) != 0x1000:
        raise ValueError("DGT page must follow the exact pinned flat image")
    if PA + len(page) > 0x85400000:
        raise ValueError("DGT page overlaps bootstrap tables")
    result = bytearray(payload)
    plan = []
    for address, expected, target, meaning in PATCHES:
        offset = address - 0x80001000
        if bytes(result[offset:offset + len(expected)]) != expected:
            raise ValueError(f"unexpected DGT hook instructions at {address:#x}")
        replacement = thumb_branch(address, target)
        result[offset:offset + 4] = replacement
        plan.append({"vm_address": address, "expected_bytes": expected.hex(),
                     "replacement_bytes": replacement.hex(), "target_vm_address": target,
                     "kind": meaning})
    plan.append({"vm_address": VA, "kind": "appended bounded DGT provider page",
                 "physical_address": hex(PA), "page_sha256": hashlib.sha256(page).hexdigest()})
    return bytes(result) + page, plan


def manifest(page: bytes) -> dict:
    if len(page) != 0x1000:
        raise ValueError("DGT provider page must be exactly 4 KiB")
    if struct.unpack_from("<21I", page, 0xF00) != tuple(offset for _, offset in STATE_FIELDS):
        raise ValueError("DGT screen field table differs from frozen layout")
    return {
        "marker": MARKER, "code_va": hex(VA), "code_pa": hex(PA),
        "data_va": hex(DATA), "clockread_va": hex(VA + 0x700),
        "setup_hook": "0x800d6416", "helper_return_hook": "0x800d6424",
        "source_hz_nominal": 6750000, "logical_ticks_per_raw_tick": 4,
        "logical_ticks_per_second": 27000000,
        "timer_table_entries": {hex(k): hex(v) for k, v in TABLE_ENTRIES.items()},
        "mmio_writes": {"0x0200a024": "MATCH=ffffffff", "0x0200a02c": "ENABLE=0 then 1",
                        "0x0200a030": "CLEAR=0", "0x0200a034": "CLK_CTL=3"},
        "global_count": "0x0208a028", "local_count": "0x0200a028",
        "status_address": "0x0200a088", "status_mask": "0x4",
        "status_read_limit_per_wait": 65536, "count_read_limit_per_call": 17,
        "fixed_change_delay_iterations": 65536,
        "screen_fields": [{"label": label, "state_offset": hex(offset)}
                          for label, offset in STATE_FIELDS],
        "errors": ERRORS,
        "success": {"DGT1": 0, "STATE": 6, "ENABLE_low2": 1, "DIV_low2": 3,
                    "STATUS_bit2": 0, "SEC D": 27000000, "USEC D": 27,
                    "NS N": 1000, "NS D": 27, "RETURN": "0x800d6424", "READS": 3,
                    "change": "0 < (RAW B-RAW A) mod 2^32 < 2^31",
                    "units": "(TICK B-TICK A) mod 2^64 = raw difference * 4",
                    "microseconds": "TIME US < 1000000",
                    "consumer": "0 <= third_ticks - (TIME S * 27000000 + TIME US * 27) < 27"},
        "scope": "CPU0; verified A/I masks; FIQ routing unverified; no sleep; reads much less than 636 seconds apart; private epoch",
        "not_validated": ["independently calibrated frequency", "GIC/decrementer/interrupts",
                          "SMP, sleep/resume or full arm_init", "general hang recovery"],
    }
