#!/usr/bin/env python3
"""Build a RAM-only probe for the iPhone 5 kernel's post-MMU entry point."""

import argparse
import hashlib
import json
from pathlib import Path
import struct
import subprocess

import aries_bootimg as boot
from build_kernel_display_probe import Scanout, build as build_display_probe
from build_kernel_entry_probe import assemble
from flatten_iphone_kernelcache import flatten
from patch_aries_kernelcache import EXPECTED_SOURCE_SHA256, a32_branch

SOURCE = Path(__file__).resolve().parents[1] / "shim" / "aries_ios_mmu_probe.S"
STOCK_SHA256 = "fd2ff865c1c5d781f417c2e8f1707d13992db1ded5ad20c67a7dd950d1ae64ff"
PAGE = 0x1000
KERNEL_LOAD = 0x80208000
TAGS = 0x80200100
RAMDISK_LOAD = 0x82200000
VIRT_BASE = 0x80000000
PHYS_BASE = 0x84000000
MEM_SIZE = 0x03000000
RAM_START, RAM_END = 0x80200000, 0x88E00000
TABLE_BASE = 0x85400000
TABLE_VA = VIRT_BASE + TABLE_BASE - PHYS_BASE
HIGH_VECTOR_PTE_OFFSET = 0x93C0
PRE_CALLBACK_OFFSET = 0x240
MMU_CALLBACK_OFFSET = 0x400
MMU_EXIT_OFFSET = 0x600
STATE_OFFSET = 0x780
BOOT_ARGS_OFFSET = 0x800
MARKER_OFFSET = 0x700
XNU_CONTINUE = 0x8000733C
PRE_PATCH = (0x800072FC, 0xE3A0B000, VIRT_BASE + PRE_CALLBACK_OFFSET)
KRAIT_PATCH = (0x80007378, 0xEE7FBF70, 0x8000744C)
MMU_PATCH = (0x800074B4, 0xEE112F50, VIRT_BASE + MMU_CALLBACK_OFFSET)
MARKERS = tuple(
    f"aries.xnu={suffix}".encode("ascii")
    for suffix in ("pre", "m01", "m02", "m03", "m04", "m05", "mm1")
)


def patch_plan() -> tuple[dict, ...]:
    return tuple({
        "vm_address": address,
        "expected_word": expected,
        "replacement_word": a32_branch(address, target),
        "target_vm_address": target,
    } for address, expected, target in (PRE_PATCH, KRAIT_PATCH, MMU_PATCH))


def patch_flat(flat: bytes) -> tuple[bytes, tuple[dict, ...]]:
    result = bytearray(flat)
    plan = patch_plan()
    for item in plan:
        offset = item["vm_address"] - (VIRT_BASE + PAGE)
        observed, = struct.unpack_from("<I", result, offset)
        if observed != item["expected_word"]:
            raise ValueError(
                f"unexpected instruction at 0x{item['vm_address']:08x}: 0x{observed:08x}"
            )
        struct.pack_into("<I", result, offset, item["replacement_word"])
    continuation_offset = 0x8000744C - (VIRT_BASE + PAGE)
    continuation, = struct.unpack_from("<I", result, continuation_offset)
    if continuation != 0xF57FF06F:
        raise ValueError("unexpected instruction after the guarded Krait c15 bypass")
    pre_continue, = struct.unpack_from("<I", result, 0x8000733C - (VIRT_BASE + PAGE))
    if pre_continue != 0xE3A0B000:
        raise ValueError("unexpected XNU instruction after the pre-MMU checkpoint")
    mmu_continue, = struct.unpack_from("<I", result, 0x800074B8 - (VIRT_BASE + PAGE))
    if mmu_continue != 0xE3A0300F:
        raise ValueError("unexpected XNU instruction after the post-MMU checkpoint")
    return bytes(result), plan


def loader_definitions(image_span: int, source_offset: int, payload_size: int) -> dict[str, int]:
    return {
        "ZIMAGE_TOTAL_SIZE": image_span,
        "TAGS_ADDRESS": TAGS,
        "PAYLOAD_ADDRESS": KERNEL_LOAD + source_offset,
        "KERNEL_WORD_COUNT": payload_size // 4,
        "STOCK_ENTRY": KERNEL_LOAD + PAGE,
        "VIRT_BASE": VIRT_BASE,
        "PHYS_BASE": PHYS_BASE,
        "MEM_SIZE": MEM_SIZE,
        "TABLE_BASE": TABLE_BASE,
        "TABLE_VA": TABLE_VA,
        "IOS_ENTRY_PHYS": PHYS_BASE + 0x7084,
        "STATE_OFFSET": STATE_OFFSET,
        "BOOT_ARGS_OFFSET": BOOT_ARGS_OFFSET,
        "PRE_CALLBACK_OFFSET": PRE_CALLBACK_OFFSET,
        "MMU_CALLBACK_OFFSET": MMU_CALLBACK_OFFSET,
        "MMU_EXIT_OFFSET": MMU_EXIT_OFFSET,
        "XNU_CONTINUE_PHYS": PHYS_BASE + (XNU_CONTINUE - VIRT_BASE),
        "HIGH_VECTOR_PTE_OFFSET": HIGH_VECTOR_PTE_OFFSET,
        "MARKER_OFFSET": MARKER_OFFSET,
    }


def build(stock: bytes, macho: bytes, clang: str, screen: Scanout | None = None) -> tuple[bytes, dict]:
    if hashlib.sha256(stock).hexdigest() != STOCK_SHA256:
        raise ValueError("expected the known stock Aries RAM boot image")
    original = boot.inspect(stock)
    if (original["page_size"], original["image_id_components"]) != (boot.PAGE_SIZE, 3):
        raise ValueError("expected a legacy three-part stock image ID")
    ksize, rsize = original["kernel_size"], original["ramdisk_size"]
    kstart = boot.PAGE_SIZE
    rstart = boot.align(kstart + ksize)
    stock_zimage = stock[kstart:kstart + ksize]
    ramdisk = stock[rstart:rstart + rsize]
    source_offset = boot.align(PAGE + ksize, PAGE)
    flat, info = flatten(macho, EXPECTED_SOURCE_SHA256)
    flat_vm = int(info["load_base"], 16)
    if (flat_vm, int(info["entry_address"], 16), len(flat)) != (
        VIRT_BASE + PAGE, 0x80007084, 0x13F3000,
    ):
        raise ValueError("unexpected iOS flat image layout")
    payload, patches = patch_flat(flat)
    kernel_end = PHYS_BASE + PAGE + len(payload)
    image_span = source_offset + len(payload)
    table_end = TABLE_BASE + 0xA000
    if not (
        RAM_START <= KERNEL_LOAD < KERNEL_LOAD + image_span <= RAMDISK_LOAD
        < RAMDISK_LOAD + rsize <= PHYS_BASE
        < PHYS_BASE + PAGE + len(payload) <= TABLE_BASE
        <= table_end <= PHYS_BASE + MEM_SIZE <= RAM_END
    ):
        raise ValueError("overlapping or out-of-bank physical segments")
    if TABLE_BASE % 0x4000:
        raise ValueError("bootstrap table lacks 16 KiB alignment")
    if not (VIRT_BASE <= TABLE_VA and TABLE_VA + 0xA000 <= VIRT_BASE + MEM_SIZE):
        raise ValueError("table alias lies outside the XNU linear map")
    definitions = loader_definitions(image_span, source_offset, len(payload))
    screen_report = {}
    if screen is not None:
        if screen.refresh_mode != "autonomous":
            raise ValueError("command-panel refresh is currently limited to the independent stock display control")
        screen_defs = screen.definitions((
            (boot.BASE, RAMDISK_LOAD + boot.align(rsize, PAGE)),
            (PHYS_BASE, PHYS_BASE + MEM_SIZE),
        ))
        if screen.stock_probe_sha256 is None:
            raise ValueError("screen progress requires the observed stock display probe SHA-256")
        _, control = build_display_probe(stock, screen, clang)
        if screen.stock_probe_sha256 != control["image_sha256"]:
            raise ValueError("screen profile does not match the observed stock display probe image")
        definitions.update(screen_defs)
        screen_report = {
            "screen_progress": {
                **screen.report(),
                "marker": control["marker"]["rect"],
                "patterns": {
                    "checker": "shim copied XNU and is about to enter",
                    "horizontal": "XNU reached the existing initial-table callback",
                    "vertical": "post-MMU descriptors matched; identity exit restored M/C off",
                },
            },
        }
    prefix = assemble(clang, definitions, SOURCE)
    if struct.unpack_from("<12I", prefix) != (
        (0xE1A00000,) * 8 + (0xEA000002, 0x016F2818, 0, image_span)
    ) or struct.unpack_from("<5I", prefix, BOOT_ARGS_OFFSET) != (
        0, VIRT_BASE, PHYS_BASE, MEM_SIZE, TABLE_BASE
    ):
        raise ValueError("loader header or boot-args template mismatch")
    if any(prefix.count(marker) != 1 for marker in MARKERS):
        raise ValueError("loader marker must appear once and be 13 bytes")
    if any(len(marker) != 13 for marker in MARKERS):
        raise ValueError("loader status markers must be equal length")
    kernel = prefix + stock_zimage + bytes(source_offset - PAGE - ksize) + payload
    header = bytearray(stock[:kstart])
    struct.pack_into("<I", header, 8, len(kernel))
    header[576:608] = boot.image_id([kernel, ramdisk, b""])
    image = bytes(header) + kernel + bytes(boot.align(len(kernel)) - len(kernel)) + stock[rstart:]
    inspected = boot.inspect(image)
    if (inspected["cmdline"], inspected["ramdisk_sha256"]) != (
        original["cmdline"], original["ramdisk_sha256"],
    ):
        raise ValueError("stock ramdisk or command line changed")
    return image, {
        **inspected,
        "image_sha256": hashlib.sha256(image).hexdigest(),
        "stock_image_sha256": STOCK_SHA256,
        "source_kernelcache_sha256": EXPECTED_SOURCE_SHA256,
        "checkpoint": "after SCTLR.M/C enable and ISB at VM 0x800074b0",
        "patches": [
            {**item, "vm_address": hex(item["vm_address"]),
             "expected_word": hex(item["expected_word"]),
             "replacement_word": hex(item["replacement_word"]),
             "target_vm_address": hex(item["target_vm_address"]),
             "runtime_identity_target_pa": hex(
                 PHYS_BASE + item["target_vm_address"] - VIRT_BASE
             )}
            for item in patches
        ],
        "ios_entry_pa": hex(PHYS_BASE + 0x7084),
        "ios_kernel_source_pa": hex(KERNEL_LOAD + source_offset),
        "ios_kernel_dest_pa": hex(PHYS_BASE + PAGE),
        "ios_tables_pa": hex(TABLE_BASE),
        "ios_tables_va_alias": hex(TABLE_VA),
        "ios_high_vector_pte_pa": hex(TABLE_BASE + HIGH_VECTOR_PTE_OFFSET),
        "ios_high_vector_pte_va": hex(TABLE_VA + HIGH_VECTOR_PTE_OFFSET),
        "ios_high_vector_pte_expected": hex(PHYS_BASE + 0x4412),
        "ios_kernel_end_pa": hex(kernel_end),
        "stock_fallback_pa": hex(KERNEL_LOAD + PAGE),
        "generated_status_markers": [marker.decode() for marker in MARKERS],
        **screen_report,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stock", type=Path)
    parser.add_argument("macho", type=Path)
    parser.add_argument("-o", "--output", type=Path, required=True)
    parser.add_argument("--clang", default="clang")
    parser.add_argument("--screen-profile", type=Path, help="scanout profile with a matching visible stock probe")
    args = parser.parse_args()
    inputs = [args.stock, args.macho] + ([args.screen_profile] if args.screen_profile else [])
    if args.output.resolve() in (path.resolve() for path in inputs):
        parser.error("use a different output path from the probe inputs")
    try:
        screen = Scanout.read(args.screen_profile) if args.screen_profile else None
        image, report = build(args.stock.read_bytes(), args.macho.read_bytes(), args.clang, screen)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_bytes(image)
    except (OSError, ValueError, struct.error, subprocess.CalledProcessError) as error:
        parser.exit(1, f"build_kernel_mmu_probe: {error}\n")
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
