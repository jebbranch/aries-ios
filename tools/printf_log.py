"""Fixed original printf wrapper -> bounded early screen callback.

The controller makes one explicit call with the native percent-free _version
literal after vm1 validation. This is an ARIES-generated test call, not an
observed natural boot message. The original OS-log branch and gate are kept.
No device operations are performed by this module.
"""
from pathlib import Path
import hashlib
import struct

import early_log as elog

SOURCE = Path(__file__).resolve().parents[1] / "shim" / "aries_xnu_printf_log.S"
SECTION = b".text.aries_xnu_printf_log"
MARKER = "aries.xnu_log=prl1"
ENTRY_DIAGNOSTICS_MARKER = "aries.xnu_log=prl2"
SCTLR_DIAGNOSTICS_MARKER = "aries.xnu_log=prl3"
ENTRY_DIAGNOSTICS_COOKIE = 0x32474944
ENTRY_DIAGNOSTICS_BYTES = 16
ENTRY_DIAGNOSTICS_STACK_OFFSET = 80
VA, PA, ENTRY = 0x813F6000, 0x853F6000, 0x813F6000
STATE, MAGIC = elog.DATA + 0x40, 0x314C5250
HOOK = 0x8003111C
EXPECTED = bytes.fromhex("41f64851c0f23d01")
PRINTF = 0x800310B3
PRINTF_BYTES = bytes.fromhex("83b0b0b502af83b0")
VERSION = FORMAT = 0x8039142C
VERSION_BYTES = (b"Darwin Kernel Version 16.7.0: Wed Jul 26 11:08:56 PDT 2017; "
                 b"root:xnu-3789.70.16~21/RELEASE_ARM_S5L8950X\0")
VM_DATA = 0x902A2000
GATE, CONSOLE_LOCK, OSLOG_LOCK = 0x80402E70, 0x80436950, 0x80407BA4
STACK_MIN, STACK_MAX = 0x80005000, 0x82FFE000
STATE_FIELDS = (
    ("magic", 0), ("busy", 4), ("status", 8), ("accepted", 0xC),
    ("source_frame", 0x10), ("entry_sp", 0x14), ("entry_cpsr", 0x18),
    ("thread", 0x1C), ("count_before", 0x20), ("gate_before", 0x24),
    ("printf_returned", 0x28), ("printf_result", 0x2C),
    ("characters", 0x30), ("newlines", 0x34), ("refreshes", 0x38),
    ("scrolls", 0x3C), ("row", 0x40), ("column", 0x44),
    ("logger_busy", 0x48), ("redraw_all", 0x4C), ("row_dirty", 0x50),
    ("count_after", 0x54), ("gate_after", 0x58),
    ("console_lock_after", 0x5C), ("oslog_lock_after", 0x60),
    ("callback_word0", 0x64), ("callback_target", 0x68),
    ("failure_detail", 0x6C), ("format", 0x70), ("init_done", 0x74),
    ("printf_call_count", 0x78), ("source_cpsr", 0x7C),
)
ERRORS = {
    0x81: "original caller frame or stack range/alignment rejected",
    0x82: "VM1/DGT completion state rejected",
    0x83: "TPIDRPRW pointer, preemption count, gate or lock rejected",
    0x84: "patched original printf callback rejected",
    0x85: "VFP is not enabled at the VM endpoint",
    0x86: "logger INIT did not produce an empty initialized state",
    0x87: "post-printf logger state before explicit FLUSH inconsistent",
    0x88: "logger state after FLUSH inconsistent",
    0x89: "original count/gate/locks changed after printf returned",
    0x8A: "original printf returned a nonzero value",
}


def validate_source(payload: bytes, base: int = 0x80001000) -> None:
    """Pin the fixed literal, wrapper prologue and actual wrapper callback."""
    for address, expected, name in (
        (PRINTF & ~1, PRINTF_BYTES, "printf entry"),
        (VERSION, VERSION_BYTES, "version literal"),
        (HOOK, EXPECTED, "printf callback entry"),
    ):
        offset = address - base
        if offset < 0 or payload[offset:offset + len(expected)] != expected:
            raise ValueError(f"unexpected original {name}")


def patch_sink(payload: bytes) -> tuple[bytes, list[dict]]:
    """Redirect the actual printf callback; retain the wrapper and OS-log."""
    validate_source(payload)
    replacement = bytes.fromhex("dff800f0") + struct.pack("<I", elog.PUTC)
    result = bytearray(payload)
    offset = HOOK - 0x80001000
    result[offset:offset + len(EXPECTED)] = replacement
    return bytes(result), [{"vm_address": HOOK, "expected_bytes": EXPECTED.hex(),
                            "replacement_bytes": replacement.hex(),
                            "target_vm_address": elog.PUTC,
                            "kind": "fixed printf callback replacement; original wrapper, gate and OS-log retained"}]


def manifest(page: bytes, entry_diagnostics: bool = False,
             sctlr_diagnostics: bool = False) -> dict:
    if sctlr_diagnostics and not entry_diagnostics:
        raise ValueError("SCTLR diagnostics requires entry diagnostics")
    if len(page) != 0x1000:
        raise ValueError("printf log controller must be exactly 4 KiB")
    expected = (MAGIC, VA, PA, STATE, VM_DATA, PRINTF, VERSION, HOOK,
                elog.INIT, elog.PUTC, elog.FLUSH, STACK_MIN, STACK_MAX,
                GATE, CONSOLE_LOCK, OSLOG_LOCK, 103, 1, 2, 0, 1, 31, 0x80, 1)
    if struct.unpack_from("<24I", page, 0xF00) != expected:
        raise ValueError("printf log ABI metadata changed")
    marker_text = (SCTLR_DIAGNOSTICS_MARKER if sctlr_diagnostics else
                   ENTRY_DIAGNOSTICS_MARKER if entry_diagnostics else MARKER)
    marker = marker_text.encode("ascii") + b"\0"
    if page[0xC00:0xC00 + len(marker)] != marker:
        raise ValueError("printf log marker changed")
    if entry_diagnostics and struct.unpack_from("<9I", page, 0xF60) != (
        ENTRY_DIAGNOSTICS_COOKIE, ENTRY_DIAGNOSTICS_BYTES,
        ENTRY_DIAGNOSTICS_STACK_OFFSET, 344, 0xFFFFFFFF, 1, 2, 3, 4,
    ):
        raise ValueError("printf entry diagnostics ABI metadata changed")
    result = {
        "marker": marker_text, "code_va": hex(VA), "code_pa": hex(PA),
        "entry_va": hex(ENTRY), "code_page_sha256": hashlib.sha256(page).hexdigest(),
        "state_va": hex(STATE), "state_size": 0x80,
        "state_fields": [{"name": n, "offset": hex(o)} for n, o in STATE_FIELDS],
        "entry_abi": "A32; r0=original 64-byte vm1 caller frame, equal to controller entry SP; caller restores that frame after return",
        "source_frame_layout": {"0": "veneer-normalized A32 CPSR, T=0; prebranch Thumb T bit was not captured",
                                "4": "padding", "8..56": "r0..r12", "60": "LR"},
        "preservation": "controller entry GPRs, full CPSR, SP, LR, D0..D31, FPSCR and FPEXC; independent of printf R9 changes",
        "controller_stack_bytes": 344 if entry_diagnostics else 328,
        "stack_guard": {"alignment": 8, "entry_sp_min": hex(STACK_MIN), "entry_sp_max": hex(STACK_MAX),
                        "scope": "bounded address/alignment guard; downstream stack mapping remains a VM precondition"},
        "printf_va": hex(PRINTF), "literal_va": hex(VERSION),
        "literal_bytes_hex": VERSION_BYTES.hex(), "callback_va": hex(HOOK),
        "callback_target_va": hex(elog.PUTC), "gate_va": hex(GATE),
        "call_source": "one explicit ARIES controller call; not an observed natural boot call site",
        "formatting": "original fixed-version printf wrapper, formatter and unchanged gate=0 OS-log branch",
        "initialization": "early_log compiled with XNU_PRINTF_LOG=1; preserve framebuffer final page 0x902a2000..0x902a3000 before clearing screen",
        "body_only": "103 native literal bytes; no labels, injected newline, EMIT or synthetic status text in logger counters",
        "success": {"status": 4, "busy": 0, "accepted": 1, "printf_returned": 1,
                    "printf_result": 0, "printf_call_count": 1, "characters": 103,
                    "newlines": 1, "refreshes": 2, "scrolls": 0, "row": 1, "column": 31,
                    "logger_busy": 0, "redraw_all": 0, "row_dirty": 0,
                    "count_before": 0, "count_after": 0, "gate_before": 0, "gate_after": 0,
                    "console_lock_after": 0, "oslog_lock_after": 0, "init_done": 1},
        "status_errors": {hex(k): v for k, v in ERRORS.items()},
        "failure_detail": "address of rejected frame/state/word, or raw FPEXC for 0x85",
        "rejected_before_state_write": "non-CPU0, non-SVC or IRQ/FIQ-unmasked entry; existing busy/accepted one-shot state",
        "completion": "return to vm1; caller independently restores its original frame and enters a separate terminal reporter",
        "not_validated": ["natural boot printf reachability", "general printf formats or arbitrary varargs",
                          "hardware display by host tests", "asynchronous calls, IRQ/FIQ output or SMP",
                          "complete arm_init, later timer setup, drivers or userland"],
    }
    if entry_diagnostics:
        result["entry_diagnostics"] = {
            "stack_record_bytes": ENTRY_DIAGNOSTICS_BYTES,
            "record_below_controller_entry_sp": ENTRY_DIAGNOSTICS_STACK_OFFSET,
            "fields": [{"name": name, "offset": offset} for name, offset in (
                ("entry_cpsr", 0), ("raw_mpidr", 4), ("early", 8), ("cookie", 12),
            )],
            "cookie": hex(ENTRY_DIAGNOSTICS_COOKIE),
            "mpidr_unread": "0xffffffff",
            "early_reasons": {"1": "entry recorded; guard result not recorded",
                              "2": "original CPSR DF/D3 guard rejected",
                              "3": "original MPIDR low-byte CPU0 guard rejected",
                              "4": "both original entry guards passed"},
            "privileged_accesses": "unchanged; full MPIDR retained at its original read, skipped after CPSR rejection",
            "storage": "private caller stack only; no shared STATE writes before both entry guards pass",
            "lifetime": "record remains below restored SP; VM must collect before reusing that stack memory",
        }
    return result
