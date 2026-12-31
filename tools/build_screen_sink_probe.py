#!/usr/bin/env python3
"""Build and verify the fixed SL1 RAM carrier entirely offline."""
import argparse
import copy
import json
from pathlib import Path

from capstone import Cs, CS_ARCH_ARM, CS_MODE_ARM
import aries_bootimg as boot
from build_kernel_display_probe import Scanout
from build_kernel_mmu_probe import STOCK_SHA256
import build_printf_readiness_probe as rf
import early_log as log
import fiq_window as fw
from patch_aries_kernelcache import EXPECTED_SOURCE_SHA256, a32_branch
import printf_log as plog
import printf_readiness as rd
import screen_sink as sl
from screen_sink import sha, u32

BASE_SHA256 = "d377b1331ef4f81524763448db6b88342d660fb64d9879edb84239f48203c899"
PAYLOAD = 0x4F1800


def at(va):
    return PAYLOAD + va - sl.BASE


def section(image, va, length=4096):
    return image[at(va):at(va)+length]


def patch_image(previous, metadata, pages):
    if sha(previous) != BASE_SHA256 or metadata["image_sha256"] != BASE_SHA256:
        raise ValueError("SL1 requires the exact rf1 carrier")
    if (int(metadata["ios_kernel_source_pa"], 16) != 0x806F9000 or
            metadata["source_kernelcache_sha256"] != EXPECTED_SOURCE_SHA256 or
            metadata["stock_image_sha256"] != STOCK_SHA256 or metadata["console"]["board_clock"]):
        raise ValueError("SL1 source, payload position or page ownership changed")
    module = sl.manifest(*pages)
    info = boot.inspect(previous)
    data = bytearray(previous)
    changes = []
    for va, before, after in (*sl.edits(),
                              (sl.OBSERVER, section(previous, sl.OBSERVER, 3*sl.PAGE), b"".join(pages))):
        if section(previous, va, len(before)) != before or len(before) != len(after):
            raise ValueError(f"SL1 preimage guard at {va:#x}")
        data[at(va):at(va)+len(after)] = after
        changes.append(dict(va=hex(va), size=len(after), before_sha256=sha(before), after_sha256=sha(after)))
    cmdline = info["cmdline"]
    if not cmdline.endswith(" "+rf.MARKER):
        raise ValueError("rf1 marker missing")
    first, extra = boot.encode_cmdline(cmdline[:-len(rf.MARKER)]+sl.MARKER)
    data[64:576], data[608:1632] = first, extra
    end = boot.PAGE_SIZE+info["kernel_size"]
    ramdisk = boot.align(end)
    data[576:608] = boot.image_id([data[boot.PAGE_SIZE:end], data[ramdisk:ramdisk+info["ramdisk_size"]], b""])
    image = bytes(data)
    report = copy.deepcopy(metadata)
    report.update(boot.inspect(image), image_sha256=sha(image), sl1_base_image_sha256=BASE_SHA256,
                  checkpoint="0x800d8710 VM endpoint, 22 readiness checks and direct screen sink",
                  sl1_patch_plan=changes)
    # The older file-level patch list describes intermediate binaries only.
    for key in ("fw1_patch_plan", "fw1_preservation", "patches"):
        report.pop(key)
    console = report["console"]
    del console["fiq_window"], console["printf_readiness"]
    console.update(input_marker=sl.MARKER, screen_sink=module,
                   high_vector_sha256=sha(section(image, 0x80004000)))
    console["printf_log"] = dict(printf_reachable=False, natural_boot_log=False,
        entry_diagnostics_enabled=True, sctlr_diagnostics_enabled=True,
        code_page_sha256=sha(section(image, plog.VA)), guard_va=hex(fw.GUARD),
        callback_target_va=hex(log.PUTC), call_origin="Legacy page unreachable; direct SL1 BLX only")
    console["dgt_clock_provider"]["marker"] = sl.MARKER
    vm = console["vm_bootstrap"]
    vm.update(marker=sl.MARKER, endpoint=report["checkpoint"], success_scope=module["scope"],
              code_page_sha256=sha(section(image, 0x813F5000)), failure_report_va=hex(sl.VM_FALLBACK))
    vm["failure_screen_fields"] = vm.pop("screen_fields")
    report["screen_progress"]["patterns"].update(text=module["screen"]["titles"],
        meaning=module["scope"], printf_log=False, screen_sink=True)
    return image, report


def build(stock, macho, screen, clang="clang"):
    previous, metadata = rf.build(stock, macho, screen, clang)
    return patch_image(previous, metadata, sl.assemble_pages(clang))


def layout_checks(image, manifest, pages):
    """Check the final bytes, independent of intermediate manifest claims."""
    code, logger, page = pages
    details = sl.manifest(*pages)
    vectors = section(image, 0x80004000)
    mapping = vectors[0x800:0x840]
    chars = set("".join(sl.TITLES)+"0123456789ABCDEF:"+ "".join(n for n, _ in sl.FIELDS))
    chars.discard(" ")
    vm = section(image, 0x813F5000)
    console = manifest["console"]
    decoder = Cs(CS_ARCH_ARM, CS_MODE_ARM)
    regions = {name: list(decoder.disasm(section(image, va, length), va))
               for name, (va, length) in details["code_ranges"].items()}
    sysregs = [(i.address, i.mnemonic, i.op_str) for items in regions.values() for i in items
               if i.mnemonic.startswith(("mrc", "mcr", "mrrc", "v", "cps"))]
    expected = [(pc, "mrc", f"p15, #0, {reg}, c0, c0, #5")
                for pc, reg in zip(sl.MPIDR_PCS, ("r0", "r1", "r0"))] + [
                    (0x813F9878, "mrc", "p15, #0, r8, c0, c0, #5"),
                    (0x813F99BC, "mrc", "p15, #0, r8, c13, c0, #4"),
                    (0x813F9AD0, "vmrs", "r8, fpexc")]
    shared = section(image, rd.ENTRY, 0x328)
    return {
        "source_and_base": manifest["source_kernelcache_sha256"] == EXPECTED_SOURCE_SHA256 and
            manifest["sl1_base_image_sha256"] == BASE_SHA256 and manifest["stock_image_sha256"] == STOCK_SHA256,
        "payload_extent": int(manifest["ios_kernel_source_pa"], 16) == 0x806F9000 and
            at(sl.DATA+4096) == boot.PAGE_SIZE + manifest["kernel_size"] and
            manifest["ios_kernel_end_pa"] == "0x853fc000",
        "manifest_matches_pages": console["screen_sink"] == details and
            console["input_marker"] == sl.MARKER and not console["board_clock"] and
            not console["printf_log"]["printf_reachable"] and
            console["high_vector_sha256"] == sha(vectors) and console["vm_bootstrap"]["code_page_sha256"] == sha(vm)
            and console["printf_log"]["code_page_sha256"] == sha(section(image, plog.VA)),
        "actual_pages": section(image, sl.OBSERVER, 3*4096) == code+logger+page,
        "branches_literals": all(section(image, pc, 4) == value for pc, _, value in sl.edits()),
        "vm_failure_to_existing_report": all(section(image, pc, 8) == bytes.fromhex("04f01fe5")+u32(sl.VM_FALLBACK)
                                              for pc in (0x813F5814, 0x813F5A00)),
        "dispatch_readiness_only": vm[0x7E8:0x7F4] == rf.DISPATCH_AFTER+bytes.fromhex("3fc148e33cff2fe1"),
        "old_guard_exact": section(image, fw.GUARD, 12) == fw.GUARD_BYTES,
        "callback_patch_exact": section(image, plog.HOOK, 8) == bytes.fromhex("dff800f0")+u32(log.PUTC),
        "native_literal_exact": section(image, plog.VERSION, 104) == plog.VERSION_BYTES,
        "vector_to_observer": vectors[0x1C:0x20] == u32(a32_branch(0xFFFF001C, 0xFFFF01C0)) and
            vectors[0x1C0:0x1C8] == bytes.fromhex("04f01fe5")+u32(sl.OBSERVER),
        "fresh_gate_and_logger_pages": section(image, sl.GATE, 8192) == bytes(8192),
        "valid_text_glyphs": all(0 < mapping[ord(c)-32] < 40 and
                                 any(vectors[0x840+mapping[ord(c)-32]*8:0x848+mapping[ord(c)-32]*8]) for c in chars)
            and all(b == 32 or any(logger[0xC00+(b-32)*8:0xC08+(b-32)*8]) for b in sl.VERSION),
        "full_code_decode": all(sum(i.size for i in items) == details["code_ranges"][name][1]
                                for name, items in regions.items()),
        "exact_cp_whitelist": sysregs == expected,
        "three_sink_call_sites": [(i.address, i.op_str) for i in regions["sink"] if i.mnemonic in ("bl", "blx")]
            == [(pc, "ip") for pc in details["calls"]],
        "capture_failure_no_stack_or_calls": not any("[sp" in i.op_str or i.mnemonic in ("push", "pop", "bl", "blx")
            for name in ("capture", "failure", "failure_stripe", "refresh") for i in regions[name]),
        "readiness_present": shared == page[0x800:0xB28] and page[0xF00:0xFB0] == section(image, 0x813F9F00, 176),
    }


def verify(stock, previous, image, manifest, clang="clang"):
    if sha(stock) != STOCK_SHA256 or sha(previous) != BASE_SHA256:
        raise ValueError("stock/rf1 identity mismatch")
    original, info = boot.inspect(stock), boot.inspect(image)
    pages = sl.assemble_pages(clang)
    checks = layout_checks(image, manifest, pages)
    allowed = [(64, 608), (at(sl.OBSERVER), at(sl.GATE))] + [
        (at(va), at(va)+len(after)) for va, _, after in sl.edits()]
    cursor = 0
    outside_equal = True
    for start, end in sorted(allowed):
        outside_equal &= previous[cursor:start] == image[cursor:start]
        cursor = end
    kend = boot.PAGE_SIZE+info["kernel_size"]
    stock_end = boot.PAGE_SIZE+original["kernel_size"]
    prev_ready = section(previous, rd.ENTRY, 0x328)
    new_ready = section(image, rd.ENTRY, 0x328)
    checks.update(
        sha256_and_header=sha(image) == manifest["image_sha256"] and all(manifest[k] == v for k, v in info.items()),
        v0_geometry=(info["header_version"], info["page_size"], info["kernel_address"],
                     info["ramdisk_address"], info["tags_address"], info["image_id_components"])
                    == (0, 2048, "0x80208000", "0x82200000", "0x80200100", 3),
        exact_cmdline=info["cmdline"] == original["cmdline"]+" "+sl.MARKER,
        identical_length=len(image) == len(previous),
        only_declared_ranges=outside_equal and previous[cursor:] == image[cursor:],
        original_zimage_and_padding=image[6144:6144+boot.align(original["kernel_size"])] ==
                                    stock[2048:boot.align(stock_end)],
        stock_ramdisk_and_padding=image[boot.align(kend):] == stock[boot.align(stock_end):],
        carrier_and_padding=previous[2048:6144] == image[2048:6144] and
            previous[kend:boot.align(kend)] == image[kend:boot.align(kend)] and info["padding_valid"],
        readiness_diff_success_branch_only=new_ready[:0x300]+new_ready[0x304:] ==
            prev_ready[:0x300]+prev_ready[0x304:] and section(image, 0x813F9F00, 176) == section(previous, 0x813F9F00, 176),
        original_vector_font_preserved=section(image, 0x80004800, 0x180) == section(previous, 0x80004800, 0x180),
    )
    return dict(passed=all(checks.values()), image_sha256=sha(image), checks=checks)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("stock", type=Path)
    p.add_argument("macho", type=Path)
    p.add_argument("--screen-profile", required=True, type=Path)
    p.add_argument("--clang", default="clang")
    p.add_argument("-o", "--output", required=True, type=Path)
    args = p.parse_args()
    files = (args.output, args.output.with_suffix(".json"), args.output.with_suffix(".verify.json"))
    if args.output.suffix != ".img" or any(f.resolve() in {x.resolve() for x in
            (args.stock, args.macho, args.screen_profile)} for f in files):
        p.error("choose a distinct .img output")
    stock = args.stock.read_bytes()
    prev, meta = rf.build(stock, args.macho.read_bytes(), Scanout.read(args.screen_profile), args.clang)
    image, report = patch_image(prev, meta, sl.assemble_pages(args.clang))
    verification = verify(stock, prev, image, report, args.clang)
    if not verification["passed"]:
        raise ValueError([k for k, ok in verification["checks"].items() if not ok])
    args.output.parent.mkdir(parents=True, exist_ok=True)
    for path, data in zip(files, (image, *(json.dumps(obj, indent=2).encode()+b"\n" for obj in (report, verification)))):
        if path.exists() and path.read_bytes() != data:
            p.error(f"refusing to replace different artifact {path}")
    args.output.write_bytes(image)
    files[1].write_text(json.dumps(report, indent=2)+"\n")
    files[2].write_text(json.dumps(verification, indent=2)+"\n")
    print(json.dumps(verification, indent=2))


if __name__ == "__main__":
    main()
