#!/usr/bin/env python3
"""Build fw1 from the reproducible, hash-pinned prl3 carrier; host only."""
import argparse
import copy
import hashlib
import json
from pathlib import Path
import struct

import aries_bootimg as boot
from build_kernel_display_probe import Scanout
from build_kernel_mmu_probe import build as build_base
from patch_aries_kernelcache import a32_branch
import fiq_window as fw

BASE = 0x80001000
BASE_SHA256 = "361290fabf8e74eadbdc91132d52ec1324d714b4e42a0301aab512f8ae9c905e"
GUARD = bytes.fromhex("df100ce2d30051e3b002001a")


def patch_image(image, metadata, code, templates, vectors):
    if hashlib.sha256(image).hexdigest() != BASE_SHA256:
        raise ValueError("fw1 requires the reproducible pinned prl3 base")
    original = boot.inspect(image)
    result = bytearray(image)
    payload = boot.PAGE_SIZE + int(metadata["ios_kernel_source_pa"], 16) - 0x80208000
    changes = []
    def replace(va, expected, replacement):
        at = payload + va - BASE
        if len(expected) != len(replacement) or result[at:at+len(expected)] != expected:
            raise ValueError(f"fw1 source guard failed at {va:#x}")
        result[at:at+len(expected)] = replacement
        changes.append({"va": hex(va), "before_sha256": hashlib.sha256(expected).hexdigest(),
                        "after_sha256": hashlib.sha256(replacement).hexdigest(), "size": len(expected)})
    for va, target in ((0x813F57D0, fw.ARM_WINDOW), (0x813F57F4, fw.FINISH_WINDOW), (0x813F603C, fw.F1_SKIP)):
        at = payload + va - BASE
        replace(va, image[at:at+4], struct.pack("<I", a32_branch(va, target)))
    # Original high-vector helpers retain DGT and opt-in glyphs from fiq1.
    replace(0x80004000, image[payload+0x3000:payload+0x4000], vectors)
    for va, page in ((fw.VA, code), (fw.TEMPLATES, templates)):
        at = payload + va - BASE
        replace(va, image[at:at+0x1000], page)
    if result[payload+0x813F6030-BASE:payload+0x813F603C-BASE] != GUARD:
        raise ValueError("original F guard changed")
    gate_at = payload + fw.GATE - BASE
    if result[gate_at:gate_at+0x1000] != bytes(0x1000):
        raise ValueError("fresh gate page is not image-owned zero data")
    cmdline = original["cmdline"].replace("aries.xnu_log=prl3", fw.MARKER)
    if cmdline == original["cmdline"]:
        raise ValueError("missing prl3 marker")
    first, extra = boot.encode_cmdline(cmdline)
    result[64:576], result[608:1632] = first, extra
    ksize, rsize = original["kernel_size"], original["ramdisk_size"]
    rstart = boot.align(boot.PAGE_SIZE + ksize)
    result[576:608] = boot.image_id([bytes(result[boot.PAGE_SIZE:boot.PAGE_SIZE+ksize]),
                                   bytes(result[rstart:rstart+rsize]), b""])
    final = bytes(result)
    inspected = boot.inspect(final)
    preserved = (image[rstart:] == final[rstart:] and
                 image[boot.PAGE_SIZE+0x1000:payload] == final[boot.PAGE_SIZE+0x1000:payload] and
                 image[boot.PAGE_SIZE:boot.PAGE_SIZE+0x1000] == final[boot.PAGE_SIZE:boot.PAGE_SIZE+0x1000])
    if not preserved:
        raise ValueError("stock kernel, ramdisk, padding or carrier prefix changed")
    report = copy.deepcopy(metadata)
    report.update(inspected, image_sha256=hashlib.sha256(final).hexdigest(),
                  fw1_base_image_sha256=BASE_SHA256, fw1_patch_plan=changes,
                  fw1_preservation={"stock_kernel_ramdisk_padding_and_prefix": preserved})
    report["console"]["input_marker"] = fw.MARKER
    report["console"]["fiq_window"] = fw.manifest(code, templates)
    report["console"]["printf_log"].update(continues_arm_init=False,
        call_origin="disabled in fw1: original guard retained; F1 fallthrough returns stage5",
        natural_boot_log=False, printf_reachable=False,
        code_page_sha256=hashlib.sha256(final[payload+0x813F6000-BASE:payload+0x813F7000-BASE]).hexdigest())
    report["console"]["vm_bootstrap"].update(
        endpoint="0x800d8710 checked, bounded F0 rejection window and terminal fw1 report",
        success_scope="VM checks then arm/disarm observer; no printf or later arm_init",
        code_page_sha256=hashlib.sha256(final[payload+0x813F5000-BASE:payload+0x813F6000-BASE]).hexdigest())
    report["console"]["early_log"] = None
    return final, report


def build(stock, macho, screen, clang="clang"):
    from build_kernel_entry_probe import assemble
    from build_kernel_mmu_probe import EXCEPTION_SOURCE
    image, metadata = build_base(stock, macho, clang, screen=screen,
        console=True, exception_report=True, exception_registers=True,
        dgt_clock_provider=True, vm_bootstrap=True, printf_log=True,
        printf_entry_diagnostics=True, printf_sctlr_diagnostics=True)
    code, templates = fw.build(clang)
    optin = assemble(clang, {"XNU_EXCEPTION_REGISTERS": 1,
        "XNU_DGT_PROVIDER": 1, "XNU_PRINTF_LOG": 1, "XNU_FIQ_SELF_TEST": 1},
        EXCEPTION_SOURCE, section=b".text.aries_xnu_exception")
    at = boot.PAGE_SIZE + int(metadata["ios_kernel_source_pa"], 16) - 0x80208000 + 0x3000
    vectors = bytearray(image[at:at+0x1000])
    vectors[0x1C:0x20] = optin[0x1C:0x20]
    vectors[0x1C0:0x1C8] = optin[0x1C0:0x1C8]
    vectors[0x800:0x980] = optin[0x800:0x980]
    struct.pack_into("<I", vectors, 0x1C4, fw.ENTRY)
    return patch_image(image, metadata, code, templates, bytes(vectors))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stock", type=Path)
    parser.add_argument("macho", type=Path)
    parser.add_argument("--screen-profile", required=True, type=Path)
    parser.add_argument("--clang", default="clang")
    parser.add_argument("-o", "--output", required=True, type=Path)
    args = parser.parse_args()
    if args.output.resolve() in {p.resolve() for p in (args.stock, args.macho, args.screen_profile)}:
        parser.error("output must not overwrite an input")
    image, report = build(args.stock.read_bytes(), args.macho.read_bytes(),
                          Scanout.read(args.screen_profile), args.clang)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_bytes(image)
    args.output.with_suffix(".json").write_text(json.dumps(report, indent=2)+"\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
