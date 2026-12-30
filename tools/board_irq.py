"""Pinned CPU0 diagnostic deadline/GIC IRQ17 page. No device operations.

The normal arm_init callback stores remain original. This candidate omits the
idle/sleep/SMP reset-vector setup, replaces direct CNTV enable and stops before
the EntropyData consumer at 800d8786; it does not run kernel_bootstrap or XNU's
scheduler IRQ/rtclock_intr or claim an Aries platform implementation.
"""
from pathlib import Path
import hashlib
import struct

SOURCE = Path(__file__).resolve().parents[1] / "shim" / "aries_xnu_board_irq.S"
SECTION = b".text.aries_xnu_board_irq"
MARKER = "aries.xnu_irq=irq3"
VA, PA, DATA = 0x813F7000, 0x853F7000, 0x902A2000
SETUP, IRQ_ENTRY, COMPLETE = VA, VA + 0x400, VA + 0x600
FAIL, TIMER_FAILURE, REPORT = VA + 0x980, VA + 0x9C0, VA + 0xA00
IRQ_STACK = (0x813FB000, 0x813FC000)
# Original idle initialization copies reset-vector code through a physBase
# translation. That idle/sleep/SMP setup is outside this bounded CPU0 test and
# would overwrite its low prefix/boot arguments/veneers if allowed to continue.
IDLE_SETUP_SKIP = (
    0x800D8714, bytes.fromhex("fdf702fa"), bytes.fromhex("aff30080"),
    "omit cpu_machine_idle_init idle/sleep/SMP reset-vector setup for bounded CPU0 diagnostics",
)
# Build patches each original call into a nearby guarded interworking veneer.
# The setup entry resumes Thumb8786 explicitly; final entry never returns.
PATCHES = (
    (0x800D8782, bytes.fromhex("2ff722ec"), SETUP,
     "replace direct CNTV enable; preserve original call-site state and resume 800d8786"),
    (0x800D8786, bytes.fromhex("eff79efb"), COMPLETE,
     "stop before the EntropyData consumer; exercise diagnostic deadlines and two IRQ17 deliveries"),
)
STATE_FIELDS = (
    ("IRQ1", 0x400), ("STATE", 0x404), ("IRQS", 0x408), ("EOIS", 0x40C),
    ("TOKEN A", 0x410), ("TOKEN B", 0x414), ("RAW A", 0x418), ("RAW B", 0x41C),
    ("CLOCK", 0x444), ("GETDEC", 0x448), ("SETDEC", 0x44C), ("READS", 0x5C),
    ("TIMERR", 0xC0), ("DGT1", 4), ("MASKED", 0x46C), ("GROUP", 0x428),
    ("CPU CTL", 0x424), ("DISTCTL", 0x420), ("CONFIG", 0x440), ("PRIOR", 0x43C),
    ("EXPIRED", 0x47C),
)
SETUP_FAILURE_FIELDS = (
    ("FAIL AT", 0x480), ("MMIO", 0x484), ("GOT", 0x488),
    ("EXPECT", 0x48C), ("MASK", 0x490),
    ("PRE SGI", 0x494), ("ENAB", 0x434), ("PEND", 0x438), ("ACTIVE", 0x42C),
)
ERRORS = {
    0: "success only with STATE=3 and all frozen cross-checks",
    1: "not CPU0 SVC with IRQ already masked",
    2: "disabled or unsupported legacy controller view; controls/groups not rewritten",
    3: "inherited active source; no EOI invented for old ownership",
    4: "isolation/config/priority/PMR readback mismatch",
    5: "runtime CPUData callbacks differ from original installer source",
    6: "timer callback failure or initial deadline already expired",
    7: "unexpected/spurious IRQ token or more than two deliveries",
    8: "IRQ arrived before local MATCH expiry",
    9: "finite wait exhausted before expected delivery",
    10: "two-event, elapsed-time, masked-expiry or preserved-group check failed",
}


def patch_hooks(payload: bytes, thumb_branch, veneers: tuple[int, int]) -> tuple[bytes, list[dict]]:
    if len(veneers) != 2:
        raise ValueError("two distinct setup/final Thumb interworking veneers required")
    result, plan = bytearray(payload), []
    address, expected, replacement, meaning = IDLE_SETUP_SKIP
    offset = address - 0x80001000
    if bytes(result[offset:offset + len(expected)]) != expected:
        raise ValueError(f"unexpected original CPU idle setup call at {address:#x}")
    result[offset:offset + len(expected)] = replacement
    plan.append({"vm_address": address, "expected_bytes": expected.hex(),
                 "replacement_bytes": replacement.hex(), "kind": meaning})
    for (address, expected, target, meaning), veneer in zip(PATCHES, veneers):
        offset = address - 0x80001000
        if bytes(result[offset:offset + len(expected)]) != expected:
            raise ValueError(f"unexpected board IRQ original call at {address:#x}")
        replacement = thumb_branch(address, veneer)
        if len(replacement) != 4:
            raise ValueError("board IRQ hook must be exactly one Thumb B.W")
        result[offset:offset + 4] = replacement
        plan.append({"vm_address": address, "expected_bytes": expected.hex(),
                     "replacement_bytes": replacement.hex(), "target_vm_address": veneer,
                     "interworking_target_va": target, "kind": meaning})
    return bytes(result), plan


def manifest(page: bytes) -> dict:
    if len(page) != 0x1000:
        raise ValueError("board IRQ page must be exactly 4 KiB")
    if struct.unpack_from("<21I", page, 0xF00) != tuple(offset for _, offset in STATE_FIELDS):
        raise ValueError("board IRQ report field table changed")
    if struct.unpack_from("<10I", page, 0xF80) != (
        0x42524931, VA, PA, DATA, 0, 0x400, 0x600, 0x980, 0xA00, IRQ_STACK[1],
    ):
        raise ValueError("board IRQ ABI metadata changed")
    failure_labels = b"".join(f"{label}:".ljust(8).encode("ascii")
                              for label, _ in SETUP_FAILURE_FIELDS)
    if page[0xFB0:0xFB0 + len(failure_labels)] != failure_labels:
        raise ValueError("board IRQ setup failure labels changed")
    if struct.unpack_from("<9I", page, 0xF58) != tuple(
        offset for _, offset in SETUP_FAILURE_FIELDS
    ):
        raise ValueError("board IRQ setup failure field table changed")
    return {
        "marker": MARKER, "code_va": hex(VA), "code_pa": hex(PA),
        "page_sha256": hashlib.sha256(page).hexdigest(),
        "setup_va": hex(SETUP), "irq_entry_va": hex(IRQ_ENTRY),
        "complete_va": hex(COMPLETE), "report_va": hex(REPORT),
        "timer_failure_va": hex(TIMER_FAILURE),
        "irq_stack_va": [hex(v) for v in IRQ_STACK],
        "scratch_fields_va": [hex(DATA + 0x400), hex(DATA + 0x498)],
        "endpoint": "0x800d8786 before the EntropyData consumer",
        "original_arm_init_scope": (
            "fixed empty-input VM path and original CPUData clock callback stores; "
            "idle/sleep/SMP reset-vector setup omitted, direct CNTV enable replaced, "
            "stop before EntropyData consumption and kernel_bootstrap"
        ),
        "omitted_idle_setup": {
            "vm_address": hex(IDLE_SETUP_SKIP[0]),
            "expected_bytes": IDLE_SETUP_SKIP[1].hex(),
            "replacement_bytes": IDLE_SETUP_SKIP[2].hex(),
            "scope": IDLE_SETUP_SKIP[3],
        },
        "original_deadline_consumer": "0x800d5f54 timer_resync_deadlines",
        "original_dispatchers": {"clockread": "0x80007ff8", "getdec": "0x8000803c", "setdec": "0x80008058"},
        "diagnostic_cpu_data_changes": ["+108/+10c now+270000 logical ticks", "+d8/+dc=0", "+110 bit1 cleared", "original consumer updates +e0/+e4 and +70"],
        "gic_writes": {"0x02000180..0x020001fc": "FFFFFFFF to TYPER-derived implemented disable banks only",
                       "0x02000400..0x0200040c": "F0F0F0F0 SGI priorities to isolate permanently enabled IDs",
                       "0x02000410": "RMW bits15:8=A0 for IRQ17; preserve adjacent IDs",
                       "0x02000c04": "RMW OR8, IRQ17 rising edge only",
                       "0x02000280": "BIT17 stale pending clear with source disabled and CPU I=1",
                       "0x02002004": "PMR=F0",
                       "0x02000100": "BIT17 only, fresh event armed before enable",
                       "0x02002010": "exact raw IAR ACK token; no EOI for IDs1020..1023"},
        "gic_controls_and_group": "read/record/preserve; no CTLR, group, FIQ or EOImode changes",
        "report_framebuffer_clear": "top400 rows /864000 bytes only, before fixed-pitch21-rowreport",
        "shim_status_emit": {"entry": "0x813f8900", "string": "0x813f8a00", "text": "ARIES: CPU0 timer ready\n"},
        "irq_return": "64-byte integer frame; SPSR restored; SUBS PC,LR,#4 preserves interrupted ARM/Thumb state",
        "wait_iterations_per_event": 0x1000000, "masked_getdec_poll_limit": 0x100000,
        "deadline_logical_ticks": 270000, "masked_alarm_logical_ticks": 27000,
        "success": {"IRQ1": 0, "STATE": 3, "IRQS": 2, "EOIS": 2,
                    "TOKEN_A_ID": 17, "TOKEN_B_ID": 17, "MASKED": 2,
                    "TIMERR": 0, "DGT1": 0,
                    "raw_difference": "0 < (RAW_B-RAW_A) modulo2^32 < 2^31",
                    "callbacks": ["813F4700", "813F6000", "813F6100"],
                    "masked_expiry": "third alarm expired while no extra IRQ was delivered"},
        "screen_fields": [{"label": label, "offset": hex(offset)} for label, offset in STATE_FIELDS],
        "setup_failure_report": {
            "condition": "STATE=0 and IRQ1=4 only",
            "replaced_rows_zero_based": list(range(4, 13)),
            "fields": [{"label": label, "offset": hex(offset)}
                       for label, offset in SETUP_FAILURE_FIELDS],
            "label_table_va": hex(VA + 0xFB0),
            "field_table_va": hex(VA + 0xF58),
            "pre_sgi_read": {
                "address": "0x0200040c", "width_bytes": 4, "additional_reads": 1,
                "ordering": "after source isolation, before all four existing SGI priority writes",
                "validity": "sampled only after all isolation guards pass; zero after an isolation failure is unsampled",
            },
            "snapshot_scope": {
                "ENAB": "initial ISENABLER0 read before isolation; not the later enable state",
                "PEND": "initial ISPENDR0 read before isolation; not sampled with PRE SGI",
                "ACTIVE": "first nonzero inherited active word, or zero for all banks visited so far; no new read",
            },
            "scope": "one extra aligned pre-write priority read; original guards and MMIO writes unchanged",
        },
        "errors": ERRORS,
        "not_validated": ["scheduler/rtclock_intr delivery", "complete arm_init/kernel_bootstrap",
                          "idle/sleep/SMP reset-vector setup (explicitly omitted)",
                          "FIQ/security classification/SMP", "independent frequency/long-term clock/suspend"],
    }
