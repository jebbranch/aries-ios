"""Pinned AI1 bounded CPU0 continuation for 14G61, with no device access."""
import hashlib
from pathlib import Path
import struct

import adt
import board_timer as timer
from build_kernel_entry_probe import assemble

MARKER = "aries.xnu_init=ai1"
BASE = 0x80001000
PAGE = 4096
CODE = 0x813F7000
REPORT = CODE + PAGE
TEMPLATES = CODE + PAGE * 2
SHADOW = CODE + PAGE * 3
TREE = CODE + PAGE * 4
SEED = TREE + 0x90
STATE = TREE + 0x200
ARGS = 0x80000800
END = TREE + PAGE
ENDPOINT = 0x8003CD14
SOURCE = Path(__file__).resolve().parents[1] / "shim"
TITLE = "AI1 ARM INIT REPORT"
FIELDS = ("ERROR", "STAGE", "VM1", "VMSTATE", "MPIDR", "ARM SP", "LOW PAGE",
          "BOOT PA", "CPUS PA", "RESET", "CHECKED", "CLOCK", "GETDEC", "SETDEC",
          "ADT", "INPUT", "CLEARED", "READS", "GUARD", "ARM LR", "MACH LR",
          "KERN SP", "MEM", "SCALE A", "SCALE B", "SCALE C", "HALF", "LABEL",
          "LAST LR", "CPSR", "COMMIT")
FIXED = (0, 8, 0, 8, None, None, SHADOW, 0x843D5C98, 0x843E9000, 0x84007000,
         4096, 0x813F4700, timer.GET, timer.SET, TREE, 64, 64, 4, 1,
         0x800D87A1, 0x800DBA11, None, 0x3000000, 0x205, 0xB440, 0xEC8,
         0x5A20, 0x80392F7A, 0x8003CC8F, None, 0x3149414B)
SITES = (
    (0x800D5C9A, "31f7acee", CODE + 0x100, "select the reserved RW/XN low-vector copy"),
    (0x800D5D8E, "02f0c9ff", CODE + 0x180, "copy boot-args PA into the inert page"),
    (0x800D5DD2, "02f0a7ff", CODE + 0x200, "copy CPU entries PA into the inert page"),
    (0x800D5DD6, "d8f80000", CODE + 0x280, "clean the inert page instead of the prefix"),
    (0x800D8782, "2ff722ec", CODE + 0x300, "verify installed clock with IRQ masked, no CNTV"),
    (ENDPOINT, "1bf2dbf9", CODE + 0x800, "stop before vm_mem_bootstrap label call"),
)
VENEERS = 0x80000E90
CHECKPOINT = "0x8003cd14 before vm_mem_bootstrap label call, IRQ masked"
SCOPE = ("CPU0 arm_init with inactive low-vector copy and minimal chosen input, "
         "machine_startup and kernel_bootstrap prefix only. No IRQ enable, "
         "SMP, sleep, general VM bootstrap, drivers or userland.")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def tree(seed):
    if not isinstance(seed, bytes) or len(seed) != 64 or not any(seed):
        raise ValueError("AI1 requires exactly 64 nonempty bytes from the host random source")
    root, chosen = adt.Node(), adt.Node()
    root.props = [("name", 0, b"device-tree\0")]
    root.children = [chosen]
    chosen.props = [("name", 0, b"chosen\0"), ("random-seed", 0, seed)]
    blob = adt.serialize(root)
    if len(blob) != 0xD0 or blob[0x90:] != seed:
        raise ValueError("AI1 ADT changed")
    return blob


def template_page(title=TITLE, fields=FIELDS):
    lines = [title] + [(name + ":").ljust(10) + "00000000" for name in fields]
    if len(lines) != 32 or any(len(line) > 31 for line in lines):
        raise ValueError("AI1 report geometry changed")
    return b"".join(line.encode("ascii").ljust(31) + b"\0" for line in lines).ljust(PAGE, b"\0")


def assemble_pages(clang):
    return (assemble(clang, {"BOARD_TIMER_FAILURE_ADDRESS": CODE + 0xE00},
                     timer.SOURCE, timer.SECTION),
            assemble(clang, {}, SOURCE / "aries_xnu_arm_init.S", b".text.aries_xnu_arm_init"),
            assemble(clang, {}, SOURCE / "aries_xnu_arm_init_report.S", b".text.aries_xnu_arm_init_report"),
            template_page())


def patch_hooks(payload, branch, sites=SITES):
    body = bytearray(payload)
    changes = []
    for index, (pc, original, target, meaning) in enumerate(sites):
        veneer = VENEERS + 8 * index
        if body[pc-BASE:pc-BASE+4] != bytes.fromhex(original):
            raise ValueError(f"unexpected AI1 preimage at {pc:#x}")
        replacement = branch(pc, veneer)
        if len(replacement) != 4:
            raise ValueError("AI1 requires a single Thumb B.W")
        body[pc-BASE:pc-BASE+4] = replacement
        changes.append(dict(vm_address=pc, expected_bytes=original, replacement_bytes=replacement.hex(),
                            target_vm_address=veneer, interworking_target_va=hex(target), kind=meaning))
    return bytes(body), changes


def integrate(payload, seed, clang, branch, *, probe):
    if len(payload) != timer.VA - BASE:
        raise ValueError("AI1 layout requires VM and DGT pages")
    blob = tree(seed)
    payload, timer_changes = timer.patch_source_table(payload)
    payload, edits = patch_hooks(payload, branch, probe.SITES)
    pages = probe.assemble_pages(clang)
    shadow = bytearray(PAGE)
    shadow[0x90:0xA0] = struct.pack("<4I", *([0x51A1CAFE] * 4))
    payload += b"".join(pages) + bytes(shadow) + blob.ljust(PAGE, b"\0")
    if len(payload) != END - BASE:
        raise ValueError("AI1 layout overflow")
    detail = dict(marker=probe.MARKER, endpoint=probe.CHECKPOINT, scope=probe.SCOPE,
                  rox_va=[hex(0x813F4000), hex(SHADOW)], data_rwnx_va=[hex(SHADOW), hex(END)],
                  timer=timer.manifest(pages[0]), code_sha256=sha(pages[1]), report_sha256=sha(pages[2]),
                  template_sha256=sha(pages[3]), adt_va=hex(TREE), adt_bytes=len(blob),
                  seed_bytes=64, seed_policy="one per RAM image, never reuse for another boot",
                  fields=list(probe.FIELDS), title=probe.TITLE, state_va=hex(probe.STATE))
    return payload, timer_changes + edits, detail


def screen_checks(words):
    if len(words) != len(FIELDS) or any(type(v) is not int or not 0 <= v <= 0xffffffff for v in words):
        raise ValueError("expected 31 unsigned words")
    checks = {name: want == got for name, want, got in zip(FIELDS, FIXED, words) if want is not None}
    sp = words[5]
    checks.update(cpu0=(words[4] & 255) == 0, stack=0x803E1000 <= sp <= 0x803E7000 and not sp & 15,
                  frames=words[21] == sp - 0xc0, svc_le_irq_masked=words[29] & 0x3bf == 0x193)
    return checks
