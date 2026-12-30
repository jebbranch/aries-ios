"""rf1 read-only printf-precondition controller, separate from the original.

Only a fixed A32/SVC/I1/F0 caller is supported. This controller saves/restores
GPRs, full entry CPSR, SP and LR, performs named reads and records the first
failure. It does not call printf, initialize its state, invoke a logger, save
VFP/NEON data, write CP15, or establish asynchronous FIQ safety.
"""
from pathlib import Path
import hashlib
import struct

from build_kernel_entry_probe import assemble

SOURCE = Path(__file__).resolve().parents[1] / "shim/aries_xnu_printf_readiness.S"
SECTION = b".text.aries_xnu_printf_readiness"
MARKER = "aries.xnu_read=rf1"
PAGE = 0x1000
VA, PA, ENTRY, STATE = 0x813F9000, 0x853F9000, 0x813F9800, 0x813FA040
TEMPLATES, GATE = VA, 0x813FA000
DONE = 0x31524459
UNKNOWN = 0xFFFFFFFF
STATE_FIELDS = ("cpsr", "mpidr", "thread", "tcount", "pcount", "oscount", "lock",
                "cb0", "cb1", "fpexc", "error", "address", "actual", "expected", "done",
                "entry_sp", "frame_arg", "frame_cpsr", "vm1", "vmstate", "pc",
                "dgtstate", "dgtstatus")
RECORD_WORDS, RECORD_SIZE = len(STATE_FIELDS), len(STATE_FIELDS) * 4
# Error order also pins the read-PC/guard-PC table at +F00. ACT always holds
# the full raw input. EXP describes the condition's comparison value; masks
# remain explicit here rather than silently normalizing ACT.
ERROR_CONDITIONS = (
    ("cpsr", "(CPSR & 0xff) == 0x93", 0x93, "read instruction PC"),
    ("mpidr", "(MPIDR & 0xff) == 0", 0, "read instruction PC"),
    ("frame_arg", "original r0 == controller entry SP", "entry SP", "saved r0 stack slot"),
    ("frame_alignment", "(frame pointer & 7) == 0", 0, "frame pointer"),
    ("frame_min", "frame pointer >= 0x80005000 unsigned", 0x80005000, "frame pointer"),
    ("frame_max", "frame pointer <= 0x82ffe000 unsigned", 0x82FFE000, "frame pointer"),
    ("frame_cpsr", "(caller[0] & 0xbf) == 0x93; F may differ", 0x93, "frame pointer"),
    ("vm1", "[0x902a2060] == 0", 0, "memory read address"),
    ("vmstate", "[0x902a2064] == 8", 8, "memory read address"),
    ("pc", "[0x902a2068] == 0x800d8710", 0x800D8710, "memory read address"),
    ("dgtstate", "[0x902a2000] == 6", 6, "memory read address"),
    ("dgtstatus", "[0x902a2004] == 0", 0, "memory read address"),
    ("thread_alignment", "(TPIDRPRW & 3) == 0", 0, "read instruction PC"),
    ("thread_min", "TPIDRPRW >= 0x80000000 unsigned", 0x80000000, "read instruction PC"),
    ("thread_max", "TPIDRPRW <= 0x82fff000 unsigned", 0x82FFF000, "read instruction PC"),
    ("tcount", "[TPIDRPRW+0x5a0] == 0", 0, "memory read address"),
    ("pcount", "[0x80402e70] == 0", 0, "memory read address"),
    ("oscount", "[0x80436950] == 0", 0, "memory read address"),
    ("lock", "[0x80407ba4] == 0", 0, "memory read address"),
    ("cb0", "[0x8003111c] == 0xf000f8df", 0xF000F8DF, "memory read address"),
    ("cb1", "[0x80031120] == 0x813f8100", 0x813F8100, "memory read address"),
    ("fpexc", "(FPEXC & 0x40000000) != 0", 0x40000000, "read instruction PC"),
)
METADATA = (0x31524650, VA, PA, ENTRY, STATE, RECORD_WORDS, DONE)


def build(clang):
    """Return one 4KiB page with the controller at +800; prefix is zero.

    The image builder may replace +000..+7FF with immutable report templates.
    """
    page = assemble(clang, {"XNU_PRINTF_READINESS": 1}, SOURCE, section=SECTION)
    manifest(page)
    return page


def decode(record):
    if len(record) != RECORD_SIZE:
        raise ValueError(f"rf1 readiness requires {RECORD_SIZE}-byte record")
    return dict(zip(STATE_FIELDS, struct.unpack(f"<{RECORD_WORDS}I", record)))


def manifest(page):
    if len(page) != PAGE or page[:0x800] != bytes(0x800) or struct.unpack_from("<7I", page, 0xEC0) != METADATA:
        raise ValueError("rf1 readiness page/ABI metadata changed")
    if page[0xE80:0xE80 + len(MARKER) + 1] != MARKER.encode() + b"\0":
        raise ValueError("rf1 readiness marker changed")
    body_size, commit_offset = struct.unpack_from("<2I", page, 0xEDC)
    if not 0 < body_size <= 0x600 or body_size % 4 or not 0 < commit_offset < body_size:
        raise ValueError("rf1 readiness body overlaps reserved page metadata")
    pc_table = struct.unpack_from("<44I", page, 0xF00)
    errors = {}
    for i, (name, condition, expected, address_kind) in enumerate(ERROR_CONDITIONS):
        read_pc, guard_pc = pc_table[i * 2:i * 2 + 2]
        if any(pc & 3 or not ENTRY <= pc < ENTRY + body_size for pc in (read_pc, guard_pc)):
            raise ValueError("rf1 read/guard PC is outside controller body")
        errors[i + 1] = {
            "name": name, "condition": condition, "expected": expected,
            "address_semantics": address_kind,
            "read_pc": hex(read_pc), "condition_pc": hex(guard_pc - 4),
            "guard_pc": hex(guard_pc), "branch_pc": hex(guard_pc + 4),
            "actual": "full raw input, not masked comparison intermediate",
        }
    return {
        "marker": MARKER, "page_va": hex(VA), "page_pa": hex(PA), "entry_va": hex(ENTRY),
        "page_sha256": hashlib.sha256(page).hexdigest(),
        "controller_sha256": hashlib.sha256(page[0x800:0x800 + body_size]).hexdigest(),
        "code_range": [hex(ENTRY), hex(ENTRY + body_size)], "body_size": body_size,
        "commit_pc": hex(ENTRY + commit_offset),
        "read_pc_table_va": hex(VA + 0xF00), "state_va": hex(STATE),
        "state_size": RECORD_SIZE, "state_words": RECORD_WORDS,
        "state_fields": [{"name": name, "offset": i * 4, "address": hex(STATE + i * 4)}
                         for i, name in enumerate(STATE_FIELDS)],
        "initialization": "all 23 words ffffffff, then ERROR/ADDR/ACT/EXP/DONE zero; every reached input copied before its guard",
        "success": {"error": 0, "address": 0, "actual": 0, "expected": 0, "done": hex(DONE)},
        "failure": "first rejected guard stores ERROR/ADDR/raw ACT/EXP and returns immediately; DONE remains zero; later inputs remain ffffffff",
        "entry_abi": "A32/SVC, entry CPSR low8 exactly 93; original r0 equals entry SP; existing 64-byte VM caller frame",
        "preservation": "all entry GPRs, CPSR, SP, LR; 64-byte private caller-stack save; no VFP/NEON mutation",
        "snapshot_fields": ["vm1", "vmstate", "pc", "dgtstate", "dgtstatus"],
        "callback_scope": "cb1 checks fixed original patched pointer 813f8100 only; in rf1 that address is in the observer, so the check does not establish a callable logger backend",
        "errors": errors,
        "not_validated": ["printf or logger execution", "callable callback backend in this mode",
                          "hardware FIQ delivery or asynchronous safety", "original printf F0 safety",
                          "long-lived thread/counter/lock stability", "complete arm_init"],
    }
