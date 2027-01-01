#!/usr/bin/env python3
"""Build one private AI1, MB1 or MB2 RAM carrier, or reproduce its own input."""
import argparse
import json
import os
from pathlib import Path
import struct

from capstone import CS_ARCH_ARM, CS_MODE_THUMB, Cs
from unicorn import Uc, UC_ARCH_ARM, UC_MODE_ARM
from unicorn import arm_const as a

import aries_bootimg as boot
import arm_init as ai
import vm_mem_bootstrap as mb
import vm_mem_diagnostic as md
import vm_mem_dynamic as md3
import build_kernel_mmu_probe as mm
from build_kernel_display_probe import Scanout
from flatten_iphone_kernelcache import flatten
from patch_aries_kernelcache import EXPECTED_SOURCE_SHA256, a32_branch

PAYLOAD = 0x4F1800
KERNEL = 0x80208000


def section(image, va, size=4096):
    if va < ai.BASE:
        off = boot.PAGE_SIZE + va - 0x80000000
    else:
        off = PAYLOAD + va - ai.BASE
    return image[off:off+size]


def build(stock, macho, screen, seed, clang="clang", *, vm_mem=False, vm_mem_diag=False,
          vm_mem_dyn=False):
    return mm.build(stock, macho, clang, screen, console=True, exception_report=True,
                    dgt_clock_provider=True, vm_bootstrap=True, arm_init_seed=seed,
                    vm_mem_bootstrap=vm_mem or vm_mem_diag or vm_mem_dyn,
                    vm_mem_diag=vm_mem_diag, vm_mem_dyn=vm_mem_dyn)


def relocation(image, info):
    """Run the unmodified copy and input-discard loops before the cache operations."""
    m = Uc(UC_ARCH_ARM, UC_MODE_ARM)
    kernel = image[boot.PAGE_SIZE:boot.PAGE_SIZE+info["kernel_size"]]
    m.mem_map(KERNEL, len(kernel))
    m.mem_map(0x84000000, ai.END - 0x80000000)
    m.mem_write(KERNEL, kernel)
    m.reg_write(a.UC_ARM_REG_CPSR, 0x1D3)
    m.emu_start(KERNEL+0x1C4, KERNEL+0x1F0, timeout=8_000_000)
    offset = PAYLOAD-boot.PAGE_SIZE+ai.SEED-ai.BASE
    return {
        "copy_stopped_before_cache_maintenance": m.reg_read(a.UC_ARM_REG_PC) == KERNEL+0x1F0,
        "copied_entire_payload": m.mem_read(0x84001000, ai.END-ai.BASE) == image[PAYLOAD:PAYLOAD+ai.END-ai.BASE],
        "discard_only_source_input": m.mem_read(KERNEL, len(kernel)) ==
                                     kernel[:offset]+bytes(64)+kernel[offset+64:],
    }


def verify(stock, macho, screen, image, manifest, clang="clang", *, vm_mem=False, vm_mem_diag=False,
           vm_mem_dyn=False):
    if vm_mem_diag and vm_mem_dyn:
        raise ValueError("MB2 and MB3 are separate candidates")
    vm_mem = vm_mem or vm_mem_diag or vm_mem_dyn
    probe = md3 if vm_mem_dyn else md if vm_mem_diag else mb if vm_mem else ai
    original, info = boot.inspect(stock), boot.inspect(image)
    seed = section(image, ai.SEED, 64)
    if len(image) != 27887616 or ai.sha(stock) != mm.STOCK_SHA256:
        raise ValueError("unexpected carrier extent or stock image")
    rebuilt, metadata = build(stock, macho, screen, seed, clang, vm_mem=vm_mem,
                              vm_mem_diag=vm_mem_diag, vm_mem_dyn=vm_mem_dyn)
    flat, _ = flatten(macho, EXPECTED_SOURCE_SHA256)
    vect = section(image, 0x80004000)
    pre = section(image, 0x80000000)
    thumb = Cs(CS_ARCH_ARM, CS_MODE_THUMB)
    branches = []
    for i, (pc, before, target, _) in enumerate(probe.SITES):
        thunk = ai.VENEERS+8*i
        ins = next(thumb.disasm(section(image, pc, 4), pc, count=1), None)
        branches.append(ins is not None and ins.mnemonic == "b.w" and
                        ins.op_str == f"#{thunk:#x}" and ins.size == 4 and
                        section(image, thunk, 8) == bytes.fromhex("dff800f0")+struct.pack("<I", target)
                        and flat[pc-ai.BASE:pc-ai.BASE+4].hex() == before)
    preserved = (
        (0x80003000, 0x80004000), (0x80007FC8, 0x80008080),
        (0x800D5B1C, 0x800D5C9A), (0x800D5C9E, 0x800D5D8E),
        (0x800D5D92, 0x800D5DD2), (0x800D5DDA, 0x800D5EDC),
        (0x800D8714, 0x800D8782), (0x800D8786, 0x800D87B2),
        (0x800C5FBC, 0x800C81C0), (0x800DB92A, 0x800DBA14),
        (0x8003CBD0, mb.START if vm_mem else ai.ENDPOINT), (0x8036ED06, 0x8036F100),
        (0x800310B2, 0x800311FC), (0x80008FA0, 0x800095C0),
    )
    if vm_mem:
        preserved += ((mb.START+4, mb.PAGES), (mb.PAGES+4, mb.ENDPOINT),
                      (mb.ENDPOINT+4, 0x8003EEA4), (0x800AD2E8, mb.RETURN),
                      (mb.RETURN+4, 0x800AD3D4), (0x800CDB1C, 0x800CEC98),
                      (0x802580CE, 0x8025812E), (0x80099BEC, 0x8009A6B2))
    stock_end = boot.align(2048+original["kernel_size"])
    end = 2048+info["kernel_size"]
    chars = set(probe.TITLE+"".join(probe.FIELDS)+"0123456789ABCDEF:") - {" "}
    checks = {
        "source_identity": ai.sha(macho) == EXPECTED_SOURCE_SHA256 == manifest["source_kernelcache_sha256"],
        "image_identity": ai.sha(image) == manifest["image_sha256"],
        "identical_rebuild": rebuilt == image,
        "identical_manifest": json.loads(json.dumps(metadata)) == json.loads(json.dumps(manifest)),
        "geometry": (info["header_version"], info["page_size"], info["kernel_address"],
                     info["ramdisk_address"], info["tags_address"], info["image_id_components"]) ==
                    (0, 2048, "0x80208000", "0x82200000", "0x80200100", 3),
        "cmdline": info["cmdline"] == original["cmdline"]+" "+probe.MARKER,
        "stock_kernel_and_padding": image[6144:6144+stock_end-2048] == stock[2048:stock_end],
        "stock_ramdisk_and_padding": image[boot.align(end):] == stock[stock_end:] and info["padding_valid"],
        "source_and_extent": PAYLOAD+ai.END-ai.BASE == end and manifest["ios_kernel_source_pa"] == "0x806f9000"
                            and manifest["ios_kernel_end_pa"] == "0x853fc000",
        "frame_and_tree": pre[0x800:0x93c] == struct.pack("<5I", 0, 0x80000000, 0x84000000, 0x3000000,
                            0x85400000)+bytes(28)+struct.pack("<II", ai.TREE, 0xd0)+bytes(0x104),
        "one_input_only": image.count(seed) == 1 and section(image, ai.TREE) == ai.tree(seed).ljust(4096, b"\0"),
        "inactive_page": section(image, ai.SHADOW) ==
                         bytes(0x90)+struct.pack("<4I", *([0x51a1cafe]*4))+bytes(0xf60),
        ("nine_hooks" if vm_mem else "six_hooks"): all(branches) and len(branches) == (9 if vm_mem else 6),
        "original_calls_and_bodies": all(section(image, lo, hi-lo) == flat[lo-ai.BASE:hi-ai.BASE]
                                           for lo, hi in preserved),
        "active_vector_stops": all(struct.unpack_from("<I", vect, slot)[0] ==
                                   a32_branch(0xffff0000+slot, 0xffff01c0) for slot in (0x18, 0x1c))
                               and vect[0x1c0:0x1c8] == bytes.fromhex("c0010cf1feffffea"),
        "native_low_globals_reserved": not any(vect[0x480:0x500])
                                      and struct.unpack_from("<I", vect, 0x468)[0] ==
                                      a32_branch(0xffff0468, 0xffff0500),
        "original_labels": all(section(image, addr, len(s)) == s for addr, s in (
            (0x803CFAA9, b"/chosen\0"), (0x803CF81B, b"random-seed\0"),
            (0x80392F7A, b"vm_mem_bootstrap\0"))),
        "no_logging_or_irq_adapter": all(not manifest["console"].get(k) for k in
                             ("board_clock", "early_log", "printf_log", "exception_registers")),
        "report_glyphs": all(0 < vect[0x800+ord(c)-32] < 40 and
                             any(vect[0x840+vect[0x800+ord(c)-32]*8:0x848+vect[0x800+ord(c)-32]*8])
                             for c in chars),
        "timer_and_report_pages": section(image, 0x813F6000, 4*4096) == b"".join(probe.assemble_pages(clang)),
    }
    if vm_mem:
        def instruction(pc):
            return next(thumb.disasm(section(image, pc, 4), pc, count=1), None)

        checks.update(
            label_calls=all((ins := instruction(pc)) is not None and ins.mnemonic == "bl"
                            and ins.op_str == "#0x802580ce" and section(image, addr, len(s)+1) == s.encode()+b"\0"
                            for pc, addr, s in mb.LABELS) and section(image, 0x80392F8B, 8) == b"cs_init\0",
            native_mapping_call=section(image, mb.RETURN-4, 4).hex() == "20f0c0fb",
            original_thread_reads=all((ins := instruction(pc)) is not None and ins.mnemonic == "mrc"
                                    and ins.op_str == f"p15, #0, {reg}, c13, c0, #4"
                                    for pc, reg in mb.THREAD_READS.items()),
            bounds=manifest["checkpoint"] == mb.CHECKPOINT and manifest["console"]["arm_init"]["state_va"]
                   == hex(mb.STATE) and not any(section(image, ai.STATE, ai.END-ai.STATE)),
            report_is_private=section(image, ai.TEMPLATES) ==
                              (md3.template_page() if vm_mem_dyn else
                               md.template_page() if vm_mem_diag else ai.template_page(mb.TITLE, mb.FIELDS))
                              and len(probe.FIELDS) == len(probe.FIXED) ==
                              (42 if vm_mem_dyn else 41 if vm_mem_diag else 31))
    if checks["identical_rebuild"]:
        checks.update(relocation(image, info))
    return dict(passed=all(checks.values()), checks=checks, image_sha256=ai.sha(image))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("stock", type=Path)
    p.add_argument("macho", type=Path)
    p.add_argument("--screen-profile", type=Path, required=True)
    p.add_argument("--clang", default="clang")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--vm-mem-bootstrap", action="store_true", help="build or verify MB1 instead of AI1")
    mode.add_argument("--vm-mem-diagnostic", action="store_true", help="build or verify MB2 link diagnostics")
    mode.add_argument("--vm-mem-dynamic", action="store_true", help="build or verify MB3 dynamic queue validation")
    group = p.add_mutually_exclusive_group(required=True)
    group.add_argument("-o", "--output", type=Path, help="new private image under out/")
    group.add_argument("--verify", type=Path, help="check only, no new image or random input")
    args = p.parse_args()
    image_path = args.output or args.verify
    meta_path = image_path.with_suffix(".json")
    check_path = image_path.with_suffix(".verify.json")
    stock, macho = args.stock.read_bytes(), args.macho.read_bytes()
    screen = Scanout.read(args.screen_profile)
    if args.output:
        root = Path(__file__).resolve().parents[1] / "out"
        if not image_path.resolve().is_relative_to(root) or image_path.suffix != ".img":
            p.error("choose a fresh .img in out/")
        if any(path.exists() for path in (image_path, meta_path, check_path)):
            p.error("refusing to reuse or overwrite an existing round")
        image, manifest = build(stock, macho, screen, os.urandom(64), args.clang,
                                vm_mem=args.vm_mem_bootstrap, vm_mem_diag=args.vm_mem_diagnostic,
                                vm_mem_dyn=args.vm_mem_dynamic)
    else:
        image, manifest = image_path.read_bytes(), json.loads(meta_path.read_text())
    report = verify(stock, macho, screen, image, manifest, args.clang,
                    vm_mem=args.vm_mem_bootstrap, vm_mem_diag=args.vm_mem_diagnostic,
                    vm_mem_dyn=args.vm_mem_dynamic)
    if not report["passed"]:
        raise ValueError([k for k, ok in report["checks"].items() if not ok])
    if args.output:
        image_path.parent.mkdir(parents=True, exist_ok=True)
        with os.fdopen(os.open(image_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as output:
            output.write(image)
        for path, record in ((meta_path, manifest), (check_path, report)):
            with path.open("x") as output:
                output.write(json.dumps(record, indent=2)+"\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
