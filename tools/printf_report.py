"""Terminal raw report for the bounded, adapter-called original printf.

This page uses the existing high-vector renderer and preserves the version
body on screen. It has no dependency on the logger callback for its verdict.
"""
from pathlib import Path
import hashlib
import struct

SOURCE = Path(__file__).resolve().parents[1] / "shim" / "aries_xnu_printf_report.S"
SECTION = b".text.aries_xnu_printf_report"
VA, PA, VM, STATE = 0x813F7000, 0x853F7000, 0x902A2000, 0x813FA040
LABEL = "ARIES ADAPTER CALLS XNU PRINTF"
LABEL_OFFSET = 0x900
FIRST_Y, LINE_HEIGHT = 112, 24
FIELDS = (
    ("PASS", VM+0xC0, 1), ("PRL1", STATE+8, 4),
    ("RETURN", STATE+0x28, 1), ("CHARS", STATE+0x30, 103),
    ("WRAPS", STATE+0x34, 1), ("REFRESH", STATE+0x38, 2),
    ("SCROLLS", STATE+0x3C, 0), ("CALLS", STATE+0x78, 1),
    ("ACCEPT", STATE+0xC, 1), ("RESULT", STATE+0x2C, 0),
    ("VM1", VM+0x60, 0), ("VMSTATE", VM+0x64, 8),
    ("PC", VM+0x68, 0x800D8710), ("COUNT", STATE+0x54, 0),
    ("GATE", STATE+0x58, 0), ("C MUTEX", STATE+0x5C, 0),
    ("O MUTEX", STATE+0x60, 0), ("IN USE", STATE+4, 0),
    ("MAGIC", STATE, 0x314C5250), ("DETAIL", STATE+0x6C, 0),
)
FIELDS24 = (
    FIELDS[:1] + (("PRL2", STATE+8, 4),) + FIELDS[2:]
    + (("E CPSR", VM+0xC4, None), ("MPIDR", VM+0xC8, None),
       ("STAGE", VM+0xCC, 4), ("E MAGIC", VM+0xD0, 0x32474944))
)
FIELDS26 = (
    FIELDS24[:1] + (("PRL3", STATE+8, 4),) + FIELDS24[2:]
    + (("SCTLR", VM+0xD4, None), ("S MAGIC", VM+0xD8, 0x334C5443))
)
GUARDS = (
    (STATE, 0x314C5250), (STATE+4, 0), (STATE+8, 4),
    (STATE+0xC, 1), (STATE+0x28, 1), (STATE+0x2C, 0),
    (STATE+0x30, 103), (STATE+0x34, 1), (STATE+0x38, 2),
    (STATE+0x3C, 0), (STATE+0x40, 1), (STATE+0x44, 31),
    (STATE+0x48, 0), (STATE+0x4C, 0), (STATE+0x50, 0),
    (STATE+0x20, 0), (STATE+0x24, 0), (STATE+0x54, 0),
    (STATE+0x58, 0), (STATE+0x5C, 0), (STATE+0x60, 0),
    (STATE+0x64, 0xF000F8DF), (STATE+0x68, 0x813F8100),
    (STATE+0x70, 0x8039142C), (STATE+0x74, 1), (STATE+0x78, 1),
    (VM+0x60, 0), (VM+0x64, 8),
)


def fields(entry_diagnostics: bool = False, sctlr_diagnostics: bool = False) -> tuple:
    """Select report rows; raw entry diagnostics do not affect success guards."""
    if sctlr_diagnostics and not entry_diagnostics:
        raise ValueError("SCTLR diagnostics require entry diagnostics")
    if sctlr_diagnostics:
        return FIELDS26
    return FIELDS24 if entry_diagnostics else FIELDS


def manifest(page: bytes, entry_diagnostics: bool = False,
             sctlr_diagnostics: bool = False) -> dict:
    selected_fields = fields(entry_diagnostics, sctlr_diagnostics)
    template_offset = 0xB00 if sctlr_diagnostics else 0xC00
    if len(page) != 0x1000:
        raise ValueError("printf report must occupy exactly one page")
    if struct.unpack_from("<8I", page, 0xF80) != (
        0x31525050, VA, VM, STATE, len(selected_fields), FIRST_Y, LINE_HEIGHT, LABEL_OFFSET,
    ):
        raise ValueError("printf report ABI metadata changed")
    guards = tuple(x for pair in GUARDS for x in pair)
    if struct.unpack_from(f"<{len(guards)}I", page, 0xA00) != guards:
        raise ValueError("printf report success guards changed")
    if struct.unpack_from(f"<{len(selected_fields)}I", page, 0xF00) != tuple(
        a for _, a, _ in selected_fields
    ):
        raise ValueError("printf report fields changed")
    if page[LABEL_OFFSET:LABEL_OFFSET+len(LABEL)+1] != LABEL.encode("ascii") + b"\0":
        raise ValueError("printf report source label changed")
    for i, (label, _, _) in enumerate(selected_fields):
        expected = (label+":").ljust(8).encode("ascii") + b"00000000               \0"
        if page[template_offset+i*32:template_offset+(i+1)*32] != expected:
            raise ValueError("printf report template changed")
    return {
        "code_va": hex(VA), "code_pa": hex(PA),
        "page_sha256": hashlib.sha256(page).hexdigest(),
        "source_label": LABEL, "label_y": 0,
        "first_report_y": FIRST_Y, "line_height": LINE_HEIGHT,
        "fields": [{"label": label, "address": hex(a),
                    "expected": None if v is None else hex(v)}
                   for label, a, v in selected_fields],
        "success_guards": [{"address": hex(a), "expected": hex(v)} for a, v in GUARDS],
        "pass_word_va": hex(VM+0xC0),
        "completion": "terminal report only; no later arm_init continuation",
        "logger_characters_added": 0,
        "renderer": "immutable high-vector hex32/draw veneers 0xffff01a0/0xffff01b0",
        "additional_refreshes": 1,
        "additional_mmio_writes": {"0x0510000c": 1, "0x04700090": 1},
    }
