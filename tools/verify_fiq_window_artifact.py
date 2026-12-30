#!/usr/bin/env python3
"""Byte and layout verification of fw1 against its pinned prl3 carrier."""
import argparse
import hashlib
import json
from pathlib import Path
import struct

from capstone import Cs, CS_ARCH_ARM, CS_MODE_ARM
import aries_bootimg as boot
from build_fiq_window_probe import BASE, BASE_SHA256
from build_kernel_mmu_probe import STOCK_SHA256
from patch_aries_kernelcache import a32_branch, EXPECTED_SOURCE_SHA256
import fiq_window as fw


def verify(stock, base, image, manifest, clang="clang"):
    sha = lambda b: hashlib.sha256(b).hexdigest()
    if sha(stock) != STOCK_SHA256 or sha(base) != BASE_SHA256:
        raise ValueError("stock/prl3 input identity mismatch")
    info, original, previous = boot.inspect(image), boot.inspect(stock), boot.inspect(base)
    if sha(image) != manifest["image_sha256"]:
        raise ValueError("candidate manifest identity mismatch")
    at = boot.PAGE_SIZE+int(manifest["ios_kernel_source_pa"], 16)-0x80208000
    payload = image[at:]
    code, templates = fw.build(clang)
    details = fw.manifest(code, templates)
    rstart = boot.align(boot.PAGE_SIZE+info["kernel_size"])
    stock_rstart = boot.align(boot.PAGE_SIZE+original["kernel_size"])
    allowed = [(64,576),(576,608)]
    for va, size in ((fw.START,4),(fw.END,4),(0x813F603C,4),
                     (0x8000401C,4),(0x800041C0,8),(0x80004800,0x180),(fw.VA,0x2000)):
        allowed.append((at+va-BASE, at+va-BASE+size))
    outside = [i for i,(a,b) in enumerate(zip(base,image)) if a != b and not any(x <= i < y for x,y in allowed)]
    ranges = details["code_ranges"]
    decoded = {name: list(Cs(CS_ARCH_ARM, CS_MODE_ARM).disasm(code[start-fw.VA:start-fw.VA+size], start))
               for name,(start,size) in ranges.items()}
    capture = decoded["capture"]
    checks = {
        "same_base_length": len(image) == len(base),
        "only_frozen_diff_ranges": not outside,
        "header_geometry": (info["page_size"], info["kernel_address"], info["ramdisk_address"], info["tags_address"], info["image_id_components"]) == (2048,"0x80208000","0x82200000","0x80200100",3),
        "stock_cmdline_plus_single_marker": info["cmdline"] == original["cmdline"]+" "+fw.MARKER,
        "stock_zimage_exact": image[boot.PAGE_SIZE+0x1000:boot.PAGE_SIZE+0x1000+original["kernel_size"]] == stock[boot.PAGE_SIZE:boot.PAGE_SIZE+original["kernel_size"]],
        "stock_ramdisk_and_padding_exact": image[rstart:] == stock[stock_rstart:],
        "carrier_prefix_exact": image[boot.PAGE_SIZE:boot.PAGE_SIZE+0x1000] == base[boot.PAGE_SIZE:boot.PAGE_SIZE+0x1000],
        "kernel_section_padding_exact": image[boot.PAGE_SIZE+info["kernel_size"]:rstart] == base[boot.PAGE_SIZE+previous["kernel_size"]:rstart],
        "fixed_source_identity": manifest["source_kernelcache_sha256"] == EXPECTED_SOURCE_SHA256,
        "original_guard_bytes": payload[fw.GUARD-BASE:fw.GUARD-BASE+12] == fw.GUARD_BYTES,
        "three_exact_patch_branches": all(payload[a-BASE:a-BASE+4] == struct.pack("<I", a32_branch(a,t)) for a,t in ((fw.START,fw.ARM_WINDOW),(fw.END,fw.FINISH_WINDOW),(0x813F603C,fw.F1_SKIP))),
        "fresh_image_zero_gate_page": payload[fw.GATE-BASE:fw.GATE-BASE+0x1000] == bytes(0x1000),
        "code_and_templates_reassemble_exact": payload[fw.VA-BASE:fw.TEMPLATES-BASE+0x1000] == code+templates,
        "fiq_vector_and_veneer": payload[0x301C:0x3020] == struct.pack("<I", a32_branch(0xFFFF001C,0xFFFF01C0)) and payload[0x31C0:0x31C8] == bytes.fromhex("04f01fe5")+struct.pack("<I",fw.ENTRY),
        "all_code_ranges_decode": all(sum(i.size for i in instructions) == ranges[name][1] for name,instructions in decoded.items()),
        "no_new_cp_or_vfp_instruction": not any(i.mnemonic in ("mrc","mcr","mrrc","mcrr") or i.mnemonic.startswith("v") for instructions in decoded.values() for i in instructions),
        "capture_uses_no_old_stack_or_call": not any("[sp" in i.op_str or i.mnemonic in ("push","pop","bl","blx") for i in capture),
        "failure_chain_has_no_stack_or_call": not any("[sp" in i.op_str or i.mnemonic in ("push","pop","bl","blx") for n in ("failure","failure_stripe","refresh") for i in decoded[n]),
    }
    return {"image_sha256": sha(image), "passed": all(checks.values()), "checks": checks,
            "code_sha256": sha(code), "templates_sha256": sha(templates),
            "vector_sha256": sha(payload[0x3000:0x4000]), "unexpected_diff_offsets": outside[:20]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("stock", "base", "image"):
        parser.add_argument(name, type=Path)
    parser.add_argument("-o", "--output", required=True, type=Path)
    args = parser.parse_args()
    report = verify(args.stock.read_bytes(), args.base.read_bytes(), args.image.read_bytes(),
                    json.loads(args.image.with_suffix(".json").read_text()))
    args.output.write_text(json.dumps(report, indent=2)+"\n")
    print(json.dumps(report, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
