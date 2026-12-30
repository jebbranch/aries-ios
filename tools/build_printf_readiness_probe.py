#!/usr/bin/env python3
"""Build rf1: read the original printf prerequisites, never call its backend."""
import argparse
import copy
import hashlib
import json
from pathlib import Path
import struct

import aries_bootimg as boot
from build_kernel_entry_probe import assemble
from build_kernel_display_probe import Scanout
import build_fiq_window_probe as base
import fiq_window as fw
import printf_readiness as rd

BASE = base.BASE
BASE_SHA256 = "e1e5b095000807bdce21497f8ab07ccc11f105116e6710f0f3ba449efd66cf28"
MARKER = "aries.xnu_read=rf1"
DISPATCH = 0x813F57E8
DISPATCH_BEFORE = bytes.fromhex("00c006e3")
DISPATCH_AFTER = bytes.fromhex("00c809e3")
FIELDS = (("VM1",0x902A2060),("VMSTATE",0x902A2064),("PC",0x902A2068),
          ("PRE",fw.RECORD+0x24),("SP",fw.RECORD+0x28),("E CPSR",0x813FA040),
          *((name,fw.RECORD+0x0C+4*i) for i,name in enumerate(("CPSR","SPSR","LR","R0","R1","R2"))),
          *((name,0x813FA044+4*i) for i,name in enumerate(("MPIDR","THREAD","TCOUNT","PCOUNT","OSCOUNT","LOCK","CB0","CB1","FPEXC","ERROR","ADDR","ACT","EXP","DONE"))),
          ("GATE",fw.GATE),("CAN A",fw.RECORD+0x38),("CAN B",fw.RECORD+0x3C),
          ("STATE",fw.RECORD+4),("COMMIT",fw.RECORD+8))


def line(text):
    if len(text) > 31:
        raise ValueError("rf1 row exceeds the renderer width")
    return text.ljust(31).encode("ascii")+b"\0"


def observer_pages(clang="clang"):
    code = assemble(clang, {"XNU_FIQ_WINDOW":1,"XNU_PRINTF_READINESS":1,"XNU_WINDOW_LINES":32},
                    fw.SOURCE, section=fw.SECTION)
    page = bytearray(rd.build(clang))
    if page[:0x800] != bytes(0x800):
        raise ValueError("rf1 controller overlaps the report templates")
    page[:32] = line("RF1 RETURN")
    for i,(name,_) in enumerate(FIELDS,1):
        page[i*32:(i+1)*32] = line((name+":").ljust(8)+"00000000")
    page[0x400:0x420],page[0x420:0x440] = line("RF1 RAW"),line("RF1 FAIL")
    table = (fw.TEMPLATES,0xFFFFFFFF,0)+tuple(x for i,(_,address) in enumerate(FIELDS,1)
                                            for x in (fw.TEMPLATES+32*i,address,8))
    struct.pack_into("<96I",page,0x500,*table)
    return code,bytes(page)


def observer_manifest(code,templates):
    if len(code) != 4096 or len(templates) != 4096 or len(FIELDS) != 31:
        raise ValueError("rf1 must have two pages and 32 rows")
    if struct.unpack_from("<14I",code,0xF00) != fw.METADATA:
        raise ValueError("rf1 observer ABI differs from fw1")
    if code[0xEC0:0xEC0+len(MARKER)+1] != MARKER.encode()+b"\0":
        raise ValueError("rf1 observer marker changed")
    meta = struct.unpack_from("<16I",code,0xF38)
    sizes = meta[:8]
    if meta[-1] != 32:
        raise ValueError("rf1 line count changed")
    ranges = {name:[start,size] for name,start,size in zip(fw.RANGE_NAMES,fw.RANGE_STARTS,sizes)}
    for (start,size),end in zip(ranges.values(),fw.RANGE_STARTS[1:]+(fw.HALT,)):
        if not size or size%4 or start+size > end:
            raise ValueError("rf1 observer region overflow")
    expected = bytearray(templates)
    expected[:0x800] = bytes(0x800)
    detail = rd.manifest(bytes(expected))
    return dict(marker=MARKER,code_va=hex(fw.VA),template_va=hex(fw.TEMPLATES),
                code_page_sha256=hashlib.sha256(code).hexdigest(),
                template_page_sha256=hashlib.sha256(templates).hexdigest(),
                code_ranges=ranges,delay_offsets=list(meta[13:15]),
                capture_disarm_offset=meta[8],capture_commit_offset=meta[9],
                arm_store_offset=meta[10],finish_disarm_offset=meta[11],finish_commit_offset=meta[12],
                gate_va=hex(fw.GATE),record_va=hex(fw.RECORD),
                screen={"lines":32,"title_return":"RF1 RETURN","title_raw":"RF1 RAW","title_fail":"RF1 FAIL",
                        "fields":[{"label":n,"address":hex(a)} for n,a in FIELDS]},
                controller=detail,
                success_scope="Read-only prerequisite samples; callback patch bytes are not a callable backend",
                not_validated=["printf or logger execution","original FIQ chain","hardware FIQ delivery",
                               "first event or SMP ownership","full arm_init","IRQ or userland"])


def patch_image(image,metadata,code,templates):
    if hashlib.sha256(image).hexdigest() != BASE_SHA256:
        raise ValueError("rf1 requires the pinned reproducible fw1 image")
    info = boot.inspect(image)
    result = bytearray(image)
    at = boot.PAGE_SIZE+int(metadata["ios_kernel_source_pa"],16)-0x80208000
    off = at+DISPATCH-BASE
    if image[off:off+4] != DISPATCH_BEFORE:
        raise ValueError("rf1 VM controller dispatch guard failed")
    result[off:off+4] = DISPATCH_AFTER
    result[at+fw.VA-BASE:at+fw.VA-BASE+0x2000] = code+templates
    cmdline = info["cmdline"].replace(fw.MARKER,MARKER)
    if cmdline == info["cmdline"]:
        raise ValueError("fw1 input marker missing")
    first,extra = boot.encode_cmdline(cmdline)
    result[64:576],result[608:1632] = first,extra
    rstart = boot.align(boot.PAGE_SIZE+info["kernel_size"])
    result[576:608] = boot.image_id([bytes(result[2048:2048+info["kernel_size"]]),
                                   bytes(result[rstart:rstart+info["ramdisk_size"]]),b""])
    final = bytes(result)
    report = copy.deepcopy(metadata)
    report.update(boot.inspect(final),image_sha256=hashlib.sha256(final).hexdigest(),
                  rf1_base_image_sha256=BASE_SHA256)
    report["console"]["input_marker"] = MARKER
    report["console"]["fiq_window"] = observer_manifest(code,templates)
    report["console"]["printf_readiness"] = report["console"]["fiq_window"]["controller"]
    report["console"]["printf_log"].update(printf_reachable=False,
        call_origin="rf1 never dispatches the old controller or callback backend",
        continues_arm_init=False,natural_boot_log=False)
    report["console"]["vm_bootstrap"].update(
        endpoint="0x800d8710 checked, independent F0 read-only prerequisite samples, terminal rf1 report",
        success_scope="No printf/INIT/formatter; matching callback patch words do not establish a callable backend",
        code_page_sha256=hashlib.sha256(final[at+0x813F5000-BASE:at+0x813F6000-BASE]).hexdigest())
    return final,report


def build(stock,macho,screen,clang="clang"):
    image,metadata = base.build(stock,macho,screen,clang)
    code,templates = observer_pages(clang)
    return patch_image(image,metadata,code,templates)


def verify(stock,previous,image,manifest,clang="clang"):
    from capstone import Cs,CS_ARCH_ARM,CS_MODE_ARM
    from build_kernel_mmu_probe import STOCK_SHA256
    from patch_aries_kernelcache import EXPECTED_SOURCE_SHA256
    sha = lambda b:hashlib.sha256(b).hexdigest()
    if sha(stock) != STOCK_SHA256 or sha(previous) != BASE_SHA256:
        raise ValueError("rf1 input identity mismatch")
    info,original = boot.inspect(image),boot.inspect(stock)
    at = boot.PAGE_SIZE+int(manifest["ios_kernel_source_pa"],16)-0x80208000
    code,templates = observer_pages(clang)
    details = observer_manifest(code,templates)
    allowed = [(64,608),(at+DISPATCH-BASE,at+DISPATCH-BASE+4),
               (at+fw.VA-BASE,at+fw.VA-BASE+0x2000)]
    outside = any(a != b and not any(lo<=i<hi for lo,hi in allowed)
                  for i,(a,b) in enumerate(zip(previous,image)))
    rstart = boot.align(2048+info["kernel_size"])
    stock_rstart = boot.align(2048+original["kernel_size"])
    ranges = details["code_ranges"]
    decoder = Cs(CS_ARCH_ARM,CS_MODE_ARM)
    decoded = {n:list(decoder.disasm(code[a-fw.VA:a-fw.VA+s],a)) for n,(a,s) in ranges.items()}
    checks = {
        "candidate_sha_matches_manifest":sha(image)==manifest["image_sha256"],
        "fixed_source_identity":manifest["source_kernelcache_sha256"]==EXPECTED_SOURCE_SHA256,
        "same_base_length":len(image)==len(previous),
        "only_frozen_diff_ranges":not outside,
        "header_geometry":(info["page_size"],info["kernel_address"],info["ramdisk_address"],info["tags_address"])==(2048,"0x80208000","0x82200000","0x80200100"),
        "stock_cmdline_plus_single_marker":info["cmdline"]==original["cmdline"]+" "+MARKER,
        "stock_zimage_exact":image[2048+4096:2048+4096+original["kernel_size"]]==stock[2048:2048+original["kernel_size"]],
        "stock_ramdisk_padding_exact":image[rstart:]==stock[stock_rstart:],
        "carrier_prefix_exact":image[2048:6144]==previous[2048:6144],
        "kernel_section_padding_exact":image[2048+info["kernel_size"]:rstart]==previous[2048+info["kernel_size"]:rstart],
        "old_controller_page_and_guard_unchanged":image[at+0x813F6000-BASE:at+0x813F7000-BASE]==previous[at+0x813F6000-BASE:at+0x813F7000-BASE],
        "dispatch_exact":image[at+DISPATCH-BASE:at+DISPATCH-BASE+4]==DISPATCH_AFTER,
        "code_templates_reassemble_exact":image[at+fw.VA-BASE:at+fw.VA-BASE+0x2000]==code+templates,
        "image_owned_zero_gate_data_page":image[at+fw.GATE-BASE:at+fw.GATE-BASE+4096]==bytes(4096),
        "high_vectors_unchanged":image[at+0x3000:at+0x4000]==previous[at+0x3000:at+0x4000],
        "all_observer_ranges_decode":all(sum(i.size for i in ins)==ranges[n][1] for n,ins in decoded.items()),
        "observer_no_cp_vfp_instruction":not any(i.mnemonic in ("mrc","mcr","mrrc","mcrr") or i.mnemonic.startswith("v") for ins in decoded.values() for i in ins),
        "capture_no_stack_or_calls":not any("[sp" in i.op_str or i.mnemonic in ("push","pop","bl","blx") for i in decoded["capture"]),
        "failure_chain_no_stack_or_calls":not any("[sp" in i.op_str or i.mnemonic in ("push","pop","bl","blx") for n in ("failure","failure_stripe","refresh") for i in decoded[n]),
    }
    return dict(image_sha256=sha(image),passed=all(checks.values()),checks=checks,
                code_sha256=sha(code),templates_sha256=sha(templates))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stock",type=Path)
    parser.add_argument("macho",type=Path)
    parser.add_argument("--screen-profile",required=True,type=Path)
    parser.add_argument("--clang",default="clang")
    parser.add_argument("-o","--output",required=True,type=Path)
    args=parser.parse_args()
    if args.output.resolve() in {p.resolve() for p in (args.stock,args.macho,args.screen_profile)}:
        parser.error("output must not overwrite inputs")
    image,report=build(args.stock.read_bytes(),args.macho.read_bytes(),Scanout.read(args.screen_profile),args.clang)
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_bytes(image)
    args.output.with_suffix(".json").write_text(json.dumps(report,indent=2)+"\n")
    print(json.dumps(report,indent=2))


if __name__=="__main__":
    main()
