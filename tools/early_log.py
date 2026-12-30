"""Pinned conslog callback and CPU0 early screen transcript.

This is a bounded early replacement for conslog_putc, so original downstream
console/msgbuf side effects are intentionally not called by this candidate.
Bounded shim controllers explicitly select this callback when calling the
original __doprnt_log formatter. The fixed printf/vprintf wrappers instead
select 0x8003111d; this hook alone does not redirect their output. This module
performs no device operations.
"""
from pathlib import Path
import hashlib
import struct

SOURCE = Path(__file__).resolve().parents[1] / "shim" / "aries_xnu_early_log.S"
SECTION = b".text.aries_xnu_early_log"
VA, PA, DATA = 0x813F8000, 0x853F8000, 0x813FA000
INIT, PUTC, FLUSH = VA, VA + 0x100, VA + 0x400
EMIT = VA + 0x900
FORMATTER = 0x80030789
STATUS = (
    (VA + 0x980, "ARIES: early screen log attached\n"),
    (VA + 0x9C0, "ARIES: VM checks passed\n"),
    (VA + 0xA00, "ARIES: CPU0 timer ready\n"),
)
HOOK = 0x80031160
EXPECTED = bytes.fromhex("b0b502af41f60055")
COLUMNS, ROWS, STRIDE, TEXT = 72, 48, 73, 0x100
STATE_FIELDS = (
    ("magic", 0), ("busy", 4), ("row", 8), ("column", 0xC),
    ("accepted_characters", 0x10), ("newlines", 0x14),
    ("refreshes", 0x18), ("scrolls", 0x1C),
    ("redraw_all", 0x20), ("row_dirty", 0x24),
)


def patch_sink(payload: bytes) -> tuple[bytes, list[dict]]:
    """Replace only the guarded fixed-version conslog_putc entry.

    The Thumb literal load uses Align(PC,4), and the A32 target is even. The
    fixed hook is word aligned and covers whole original Thumb instructions.
    """
    offset = HOOK - 0x80001000
    if payload[offset:offset + len(EXPECTED)] != EXPECTED:
        raise ValueError("unexpected original conslog_putc entry")
    replacement = bytes.fromhex("dff800f0") + struct.pack("<I", PUTC)
    result = bytearray(payload)
    result[offset:offset + len(EXPECTED)] = replacement
    return bytes(result), [{"vm_address": HOOK, "expected_bytes": EXPECTED.hex(),
                            "replacement_bytes": replacement.hex(),
                            "target_vm_address": PUTC,
                            "kind": "bounded early conslog_putc replacement; original formatter retained"}]


def manifest(page: bytes) -> dict:
    if len(page) != 0x1000:
        raise ValueError("early log page must be exactly 4 KiB")
    if struct.unpack_from("<16I", page, 0xF00) != (
        0x31474F4C, VA, PA, DATA, 0, 0x100, 0x400,
        COLUMNS, ROWS, STRIDE, TEXT,
        0x900, 0x980, 0x9C0, 0xA00, FORMATTER,
    ):
        raise ValueError("early log ABI metadata changed")
    for address, text in STATUS:
        expected = text.encode("ascii") + b"\0"
        offset = address - VA
        if page[offset:offset + len(expected)] != expected:
            raise ValueError("early log labeled status text changed")
    return {
        "code_va": hex(VA), "code_pa": hex(PA),
        "code_page_sha256": hashlib.sha256(page).hexdigest(),
        "data_va": hex(DATA), "data_pa": hex(DATA + 0x04000000),
        "data_size": 0x1000, "data_permissions": "privileged RW, XN",
        "init_va": hex(INIT), "putc_va": hex(PUTC), "flush_va": hex(FLUSH),
        "emit_va": hex(EMIT), "formatter_va": hex(FORMATTER),
        "emit_input": "R0 points to percent-free NUL-terminated status text; CPU0 SVC only",
        "emit_preservation": "all GPRs, full CPSR, SP and SIMD state on the tested literal-only path",
        "formatter_global_reads": {"0x803d20a4": "fixed stack-canary pointer 0x80456000",
                                   "0x80456000": "stable canary value; no nonzero initialization required"},
        "shim_status": [{"va": hex(a), "text": t} for a, t in STATUS],
        "original_sink": hex(HOOK),
        "callback_contract": "Explicit bounded shim formatter callback; original printf/vprintf select 0x8003111d instead",
        "original_sink_side_effects": "replaced in this bounded early candidate",
        "formatting": "original fixed-version __doprnt_log, not reconstructed strings",
        "framebuffer_va": "0x90000000", "width": 720, "height": 1280,
        "pitch": 2160, "pixel_format": "RGB888", "top": 32,
        "columns": COLUMNS, "rows": ROWS, "text_offset": TEXT,
        "text_stride": STRIDE, "line_height": 24,
        "font": "locally authored ASCII 32..126, 8x8 doubled vertically",
        "refresh_policy": "newline/wrap or explicit masked flush; draw dirty row unless deferred/scroll",
        "deferred_policy": "SVC entered with I=0 updates transcript and marks full redraw; no framebuffer/MMIO",
        "irq_policy": "CPU0 SVC only; save/restore CPSR and GPRs, disable I during transcript update; reject IRQ/FIQ",
        "mmio_writes": {"0x0510000c": 1, "0x04700090": 1},
        "refresh_wait_iterations_each": 0x01000000,
        "state_fields": [{"name": n, "offset": hex(o)} for n, o in STATE_FIELDS],
        "not_validated": ["real panel refresh and original printf reachability in this candidate",
                          "SMP, FIQ output, general terminal escapes or full console semantics",
                          "normal post-boot console/msgbuf behavior"],
    }
