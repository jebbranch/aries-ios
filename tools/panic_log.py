"""Bounded rendering of the captured, naturally reached timebase panic.

This page accepts only the fixed iOS 10.3.4 panic caller and its captured 0/1
arguments. It invokes the original formatter; it does not synthesize a boot
message, continue the panic, or claim the public printf wrapper was executed.
"""
from pathlib import Path
import hashlib
import struct

import early_log as elog

SOURCE = Path(__file__).resolve().parents[1] / "shim" / "aries_xnu_panic_log.S"
SECTION = b".text.aries_xnu_panic_log"
MARKER = "aries.xnu_log=plg1"
VA, PA, ENTRY = 0x813F4000, 0x853F4000, 0x813F4000
STATE = elog.DATA + 0x40
MAGIC = 0x31474C50
FRAME, RECORD = 0x902A2FC0, 0x902A2980
PANIC_PC, CALLER_LR = 0x80026D80, 0x800DE88B
FORMAT, FORMATTER = 0x80399293, elog.FORMATTER
FORMAT_BYTES = b'"rtclock timebase_callback: invalid constant %ld / %ld"\0'
EXPECTED_ARGS = (0, 1)
EXPECTED_TEXT = '"rtclock timebase_callback: invalid constant 0 / 1"'
LABEL = "ARIES: captured XNU panic text follows\n"
LABEL_VA = VA + 0x800
DONE_LABEL = "ARIES: panic formatter returned\n"
DONE_LABEL_VA = VA + 0x840
FIRST_ROW = 10
CALL_SITE = 0x800DE87A
CALL_SITE_BYTES = bytes.fromhex("4af60d20c0f22b007844514648f77bfa")
STATE_FIELDS = (
    ("magic", 0), ("busy", 4), ("status", 8), ("format", 0xC),
    ("arg1", 0x10), ("arg2", 0x14), ("formatter_returned", 0x18),
    ("accepted", 0x1C), ("source_frame", 0x20), ("source_kind", 0x24),
    ("characters_before", 0x28), ("characters_after", 0x2C),
    ("newlines", 0x30), ("refreshes", 0x34),
)


def validate_source(payload: bytes, base: int = 0x80001000) -> None:
    """Guard the native format and the exact two-register panic call site."""
    for address, expected, name in (
        (FORMAT, FORMAT_BYTES, "timebase panic format"),
        (CALL_SITE, CALL_SITE_BYTES, "timebase panic caller"),
    ):
        offset = address - base
        if offset < 0 or payload[offset:offset + len(expected)] != expected:
            raise ValueError(f"unexpected original {name}")


def manifest(page: bytes) -> dict:
    if len(page) != 0x1000:
        raise ValueError("panic log control page must be exactly 4 KiB")
    expected = (
        MAGIC, VA, PA, STATE, FRAME, RECORD, FORMAT, FORMATTER,
        elog.INIT, elog.PUTC, elog.FLUSH, LABEL_VA, FIRST_ROW,
        PANIC_PC, CALLER_LR, 1,
    )
    if struct.unpack_from("<16I", page, 0xF00) != expected:
        raise ValueError("panic log ABI metadata changed")
    label = LABEL.encode("ascii") + b"\0"
    if page[0x800:0x800 + len(label)] != label:
        raise ValueError("panic log label changed")
    done_label = DONE_LABEL.encode("ascii") + b"\0"
    if page[0x840:0x840 + len(done_label)] != done_label:
        raise ValueError("panic log completion label changed")
    marker = MARKER.encode("ascii") + b"\0"
    if page[0xC00:0xC00 + len(marker)] != marker:
        raise ValueError("panic log marker changed")
    return {
        "marker": MARKER, "code_va": hex(VA), "code_pa": hex(PA),
        "entry_va": hex(ENTRY), "code_page_sha256": hashlib.sha256(page).hexdigest(),
        "state_va": hex(STATE), "state_size": 0x38,
        "state_fields": [{"name": name, "offset": hex(offset)} for name, offset in STATE_FIELDS],
        "entry_abi": "r0=fixed 64-byte panic capture frame, r1=kind; record already locked and populated",
        "accepted_frame": hex(FRAME), "record_va": hex(RECORD),
        "accepted_kind": 4, "accepted_panic_pc": hex(PANIC_PC),
        "accepted_caller_lr": hex(CALLER_LR), "format_va": hex(FORMAT),
        "format_bytes_hex": FORMAT_BYTES.hex(), "expected_arguments": list(EXPECTED_ARGS),
        "argument_source": "untouched frame r1/r2, checked against record; no stack varargs or r3",
        "formatter_va": hex(FORMATTER), "sink_va": hex(elog.HOOK),
        "label": LABEL, "completion_label": DONE_LABEL,
        "completion_label_va": hex(DONE_LABEL_VA), "first_log_row": FIRST_ROW,
        "expected_text": EXPECTED_TEXT, "expected_total_characters": 123,
        "expected_newlines": 3, "expected_refreshes": 4,
        "completion": {"status": 3, "busy": 0, "accepted": 1, "formatter_returned": 1},
        "status_errors": {"0x82": "label counters inconsistent", "0x83": "panic counters inconsistent",
                          "0x84": "final flush counters inconsistent"},
        "initialization": "early_log compiled with XNU_PANIC_LOG=1; clear only 0x2a2000 framebuffer bytes, preserve final scratch page",
        "nested_entry": "existing one-shot exception record protects INIT; private accepted/busy state rejects later entries",
        "preservation": "all GPRs, full CPSR, LR, SP; native terminal formatting may use SIMD",
        "not_validated": ["public printf/vprintf wrappers", "general panic formatting", "normal boot progress",
                          "real panel output or interrupt delivery from host tests"],
    }
