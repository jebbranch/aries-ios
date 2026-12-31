"""SL1 page layout. All addresses refer to the fixed 14G61 RAM carrier."""
import hashlib
import struct

from build_kernel_entry_probe import assemble
import build_printf_readiness_probe as rf
import early_log as log
import fiq_window as fw
import printf_log as plog
import printf_readiness as rd
from patch_aries_kernelcache import a32_branch

MARKER = "aries.xnu_sink=sl1"
BASE = rf.BASE
PAGE = 4096
OBSERVER, LOGGER, TEMPLATES = 0x813F7000, log.VA, rd.VA
GATE, DATA, RESULT = fw.GATE, 0x813FB000, 0x813FA100
ARM, FINISH, SKIP = OBSERVER+0x200, OBSERVER+0x400, OBSERVER+0x600
FAILURE, STRIPE, REPORT, HALT = (OBSERVER+n for n in (0x640, 0x700, 0x800, 0xE80))
VM_FALLBACK, VM_DELAY, VM_HALT = 0x813F5A08, 0x813F5AD4, 0x813F5AEC
SINK, DONE, MAGIC, COPY_CANARY = 0x813F9B40, 0x314B4E53, 0x31474F4C, 0x31574E44
VERSION = plog.VERSION_BYTES[:-1]
BODY = (VERSION[:72], VERSION[72:])
TITLES = ("SL1 RETURN / DIRECT SINK", "SL1 RAW / DIRECT SINK", "SL1 FAIL")
FIELDS = rf.FIELDS[:-5] + (
    ("STEP", RESULT), ("SENT", RESULT+4), ("MATCH", RESULT+8),
    ("CHARS", DATA+0x10), ("WRAPS", DATA+0x14), ("DRAWS", DATA+0x18),
    ("L ERR", RESULT+12), ("L DONE", RESULT+16),
) + rf.FIELDS[-5:]
LOG_ERRORS = (
    "gate not armed or result area dirty", "logger page initially dirty",
    "INIT gate, magic or cleared page invalid", "input byte or terminator invalid",
    "PUTC count or busy mismatch", "pre-FLUSH draw count or dirty flag",
    "post-FLUSH state", "transcript or line terminators", "gate, copy, canary or results",
)
MPIDR_PCS = (LOGGER+0x20, LOGGER+0x11C, LOGGER+0x420)


def sha(blob):
    return hashlib.sha256(blob).hexdigest()


def u32(n):
    return struct.pack("<I", n)


def row_y(i):
    return 0 if i == 0 else 96 + 16*(i-1)


def templates():
    """The 40 rows end exactly where the 40 triples start. No body string."""
    buf = bytearray(0x800)
    if len(FIELDS) != 39 or len(set(n for n, _ in FIELDS)) != 39:
        raise ValueError("SL1 requires 39 unique report fields")
    for i, (name, address) in enumerate((("", 0xFFFFFFFF),) + FIELDS):
        if len(name) > 7:
            raise ValueError("field name encroaches on the hex value")
        buf[32*i:32*(i+1)] = rf.line((name+":").ljust(8)+"00000000" if i else TITLES[0])
        struct.pack_into("<III", buf, 0x500+i*12, TEMPLATES+32*i, address, 8 if i else 0)
    buf[0x700:0x720], buf[0x720:0x740] = map(rf.line, TITLES[1:])
    return bytes(buf)


def assemble_pages(clang="clang"):
    code = assemble(clang, {"XNU_SCREEN_SINK": 1, "XNU_PRINTF_READINESS": 1,
                            "XNU_FIQ_WINDOW": 1, "XNU_WINDOW_LINES": 40}, fw.SOURCE, fw.SECTION)
    logger = assemble(clang, {"XNU_SCREEN_SINK": 1, "XNU_PRINTF_LOG": 1}, log.SOURCE, log.SECTION)
    page = assemble(clang, {"XNU_SCREEN_SINK": 1, "XNU_PRINTF_READINESS": 1}, rd.SOURCE, rd.SECTION)
    if page[:0x800] != bytes(0x800):
        raise ValueError("controller intrudes on SL1 report")
    return code, logger, templates()+page[0x800:]


def manifest(code, logger, page):
    """Check shared ABI tables, actual code extents, markers and row sources."""
    for blob, at in ((code, 0xEC0), (logger, 0x900), (page, 0xE80)):
        if len(blob) != PAGE or blob[at:at+len(MARKER)+1] != MARKER.encode()+b"\0":
            raise ValueError("SL1 page size or marker changed")
    if page[:0x800] != templates() or VERSION in code+logger+page:
        raise ValueError("SL1 report table changed or version copied into shim")
    if struct.unpack_from("<14I", code, 0xF00) != (
            fw.METADATA[0], OBSERVER, OBSERVER+0x04000000, *fw.METADATA[3:]):
        raise ValueError("relocated observer ABI changed")
    meta = struct.unpack_from("<16I", code, 0xF38)
    if meta[8:] != (0xD0, 0x168, 0x294, 0x410, 0x59C, 0xE1C, 0xE38, 40):
        raise ValueError("observer gate, commit or delay sites changed")
    starts = tuple(a-0x1000 for a in fw.RANGE_STARTS)
    ranges = {}
    for name, va, size, end in zip(fw.RANGE_NAMES, starts, meta[:8], starts[1:]+(HALT,)):
        if not size or size % 4 or va+size > end:
            raise ValueError("overlapping SL1 observer code")
        # Exclude the absolute resume address following each LDR PC.
        ranges[name] = [va, size-4 if name in ("arm", "f1_skip") else size]
    if code[0x2AC:0x2B0] != u32(fw.RESUME) or code[0x60C:0x610] != u32(0x813F6540):
        raise ValueError("SL1 observer return literals changed")
    if struct.unpack_from("<16I", logger, 0xF00) != (
            MAGIC, LOGGER, log.PA, DATA, 0, 0x100, 0x400, 72, 48, 73, 0x100, 0, 0, 0, 0, 0):
        raise ValueError("SL1 logger ABI changed")
    end, draw, glyph, init_end, putc_end = struct.unpack_from("<5I", logger, 0xF40)
    if not (0 < init_end <= 0x100 < putc_end <= 0x400 < draw < glyph < end <= 0x900):
        raise ValueError("SL1 logger code overlaps data")
    key, entry, size, result, init, putc, flush, commit = struct.unpack_from("<8I", page, 0xEA0)
    if ((key, entry, result) != (0x31474C53, SINK, RESULT)
            or not 0 < init < putc < flush < commit < size <= 0xE80-0xB40
            or struct.unpack_from("<7I", page, 0xEC0) != rd.METADATA):
        raise ValueError("SL1 controller offsets invalid")
    body, ready_commit = struct.unpack_from("<2I", page, 0xEDC)
    if (body, ready_commit) != (0x328, 0x2FC) or page[0xB00:0xB04] != u32(a32_branch(rd.ENTRY+0x300, SINK)):
        raise ValueError("SL1 readiness dispatch changed")
    if any(page[0xB40+o:0xB44+o] != bytes.fromhex("3cff2fe1") for o in (init, putc, flush)):
        raise ValueError("expected three controller BLX ip sites")
    ranges.update(init=[LOGGER, init_end], putc=[log.PUTC, putc_end-0x100],
                  flush_and_draw=[log.FLUSH, end-0x400], readiness=[rd.ENTRY, body], sink=[entry, size])
    return {
        "marker": MARKER, "page_hashes": {hex(va): sha(blob) for va, blob in
                                         ((OBSERVER, code), (LOGGER, logger), (TEMPLATES, page))},
        "code_ranges": ranges, "delay_pcs": [OBSERVER+o for o in meta[13:15]],
        "gate_pcs": [OBSERVER+o for o in (meta[10], meta[8], meta[11])],
        "draw_line": LOGGER+draw, "glyph_loop": LOGGER+glyph,
        "calls": [entry+o for o in (init, putc, flush)], "commit_pc": entry+commit,
        "logger_data": hex(DATA), "observation_gate": hex(GATE), "snapshot": hex(rd.STATE),
        "result": hex(RESULT), "result_words": ["step", "sent", "match", "error", "done"],
        "success": [6, 103, 103, 0, DONE], "errors_1_to_9": list(LOG_ERRORS),
        "source": {"va": hex(plog.VERSION), "length": len(VERSION), "sha256": sha(VERSION)},
        "screen": {"titles": list(TITLES), "body_y": [32, 56], "body_lengths": [72, 31],
                   "lines": 40, "fields": [{"label": n, "address": hex(a), "y": row_y(i)}
                                           for i, (n, a) in enumerate(FIELDS, 1)]},
        "scope": "Armed CPU0 F0 direct screen sink after 22 prerequisites. DRAWS counts raster passes.",
        "not_validated": ["original printf, formatter, OS-log or natural boot log",
                          "hardware FIQ delivery, first event, SMP or asynchronous safety",
                          "later arm_init, IRQ or userland"],
    }


def edits():
    """Fixed rf1 -> sl1 non-page deltas, each guarded at its own preimage."""
    yield 0x800041C4, u32(fw.ENTRY), u32(OBSERVER)
    for pc, old, new in ((fw.START, fw.ARM_WINDOW, ARM), (fw.END, fw.FINISH_WINDOW, FINISH),
                         (0x813F603C, fw.F1_SKIP, SKIP)):
        yield pc, u32(a32_branch(pc, old)), u32(a32_branch(pc, new))
    # Both the dormant restored path and the nine VM failures must avoid
    # entering FIQ code in SVC mode. Reuse the existing VM-only 21-line report.
    for pc in (0x813F5818, 0x813F5A04):
        yield pc, u32(OBSERVER), u32(VM_FALLBACK)
