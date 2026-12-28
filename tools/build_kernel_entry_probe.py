#!/usr/bin/env python3
"""Package the iOS 10 A32 page-table probe with the original Aries Android fallback."""

import argparse
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import tempfile

import aries_bootimg as boot
from flatten_iphone_kernelcache import flatten
from patch_aries_kernelcache import EXPECTED_SOURCE_SHA256, a32_branch

SOURCE = Path(__file__).resolve().parents[1] / "shim" / "aries_ios_loader.S"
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
TABLES_CALLBACK_OFFSET = 0x200
STATE_OFFSET = 0x780
BOOT_ARGS_OFFSET = 0x800
HIGH_VECTOR_VA = 0xFFFF0000
HIGH_VECTOR_L2_INDEX = (HIGH_VECTOR_VA >> 12) & 0xFF
HIGH_VECTOR_PTE_OFFSET = 0x9000 + HIGH_VECTOR_L2_INDEX * 4
PATCH_PC, PATCH_WORD = 0x800072FC, 0xE3A0B000
TOKEN = b"aries.xnu=pt1"
CHECKPOINT_MARKERS = tuple(
    f"aries.xnu={suffix}".encode("ascii")
    for suffix in ("cp0", "e01", "e02", "e03", "e04", "e05", "e06", "pt1")
)


def assemble(
    clang: str, definitions: dict[str, int], source: Path = SOURCE,
    section: bytes = b".text.aries_ios_loader",
) -> bytes:
    with tempfile.TemporaryDirectory() as temporary:
        obj = Path(temporary) / "entry.o"
        subprocess.run([
            clang, "-target", "armv7-none-eabi", "-mcpu=krait", "-marm",
            *(f"-D{name}={value:#x}" for name, value in definitions.items()),
            "-c", str(source), "-o", str(obj),
        ], check=True)
        elf = obj.read_bytes()
    if elf[:7] != b"\x7fELF\x01\x01\x01" or struct.unpack_from("<HH", elf, 16) != (1, 40):
        raise ValueError("expected a little-endian ARM ELF32 relocatable object")
    start, = struct.unpack_from("<I", elf, 32)
    width, count, string_index = struct.unpack_from("<HHH", elf, 46)
    if width != 40 or string_index >= count or start + width * count > len(elf):
        raise ValueError("invalid ELF section table")
    sections = [struct.unpack_from("<10I", elf, start + i * width) for i in range(count)]
    if any(s[1] in (4, 9) for s in sections):
        raise ValueError("loader contains unresolved ELF relocations")
    strings = sections[string_index]
    names = elf[strings[4]:strings[4] + strings[5]]
    for name, kind, flags, _, offset, size, *_ in sections:
        if names[name:].split(b"\0", 1)[0] == section:
            if (kind, flags, size) != (1, 6, PAGE) or offset + size > len(elf):
                raise ValueError("unexpected loader section layout")
            return elf[offset:offset + size]
    raise ValueError("loader section missing")


def make_table_model(virt: int, phys: int, mem: int, pc: int) -> dict[int, int]:
    """Replicate the cold entry's section writes; the probe uses whole sections."""
    section = 1 << 20
    if mem <= 0 or any(value % section for value in (virt, phys, mem)):
        raise ValueError("boot window must consist of whole 1 MiB sections")
    if max(virt, phys) + mem > 1 << 32:
        raise ValueError("boot window exceeds the ARM address space")
    table = {pc >> 20: (pc & -section) | 0x10402}
    for offset in range(0, mem, section):
        table[(virt + offset) >> 20] = (phys + offset) | 0x10402
    table[0xFFF] = (TABLE_BASE + 0x9000) | 1
    return table


def build(stock: bytes, macho: bytes, clang: str) -> tuple[bytes, dict]:
    if hashlib.sha256(stock).hexdigest() != STOCK_SHA256:
        raise ValueError("expected the known stock Aries RAM boot image")
    original = boot.inspect(stock)
    if (original["page_size"], original["image_id_components"]) != (boot.PAGE_SIZE, 3):
        raise ValueError("expected a legacy three-part stock image ID")
    ksize = original["kernel_size"]
    rsize = original["ramdisk_size"]
    kstart = boot.PAGE_SIZE
    rstart = boot.align(kstart + ksize)
    stock_zimage = stock[kstart:kstart + ksize]
    ramdisk = stock[rstart:rstart + rsize]
    source_offset = boot.align(PAGE + ksize, PAGE)
    flat, info = flatten(macho, EXPECTED_SOURCE_SHA256)
    flat_vm = int(info["load_base"], 16)
    entry_vm = int(info["entry_address"], 16)
    if (flat_vm, entry_vm, len(flat)) != (VIRT_BASE + PAGE, 0x80007084, 0x13F3000):
        raise ValueError("unexpected iOS flat image layout")
    if struct.unpack_from("<I", flat, PATCH_PC - flat_vm) != (PATCH_WORD,):
        raise ValueError("unexpected original instruction at XNU checkpoint")
    if struct.unpack_from("<I", flat, 0x803D2000 - flat_vm) != (0x80004000,):
        raise ValueError("unexpected iOS high-vector page address")
    payload = bytearray(flat)
    struct.pack_into("<I", payload, PATCH_PC - flat_vm,
                     a32_branch(PATCH_PC, VIRT_BASE + TABLES_CALLBACK_OFFSET))
    entry_pa = PHYS_BASE + entry_vm - VIRT_BASE
    sections = make_table_model(VIRT_BASE, PHYS_BASE, MEM_SIZE, entry_pa)
    if sections[entry_pa >> 20] & 0xFFF00000 != entry_pa & 0xFFF00000:
        raise ValueError("linear mapping overwrites the entry identity mapping")
    image_span = source_offset + len(payload)
    if not (RAM_START <= KERNEL_LOAD < KERNEL_LOAD + image_span <= RAMDISK_LOAD
            < RAMDISK_LOAD + rsize <= PHYS_BASE < PHYS_BASE + PAGE + len(payload)
            <= TABLE_BASE <= TABLE_BASE + 0xA000 <= PHYS_BASE + MEM_SIZE <= RAM_END):
        raise ValueError("overlapping or out-of-bank physical segments")
    if TABLE_BASE % 0x4000:
        raise ValueError("bootstrap table lacks 16 KiB alignment")
    prefix = assemble(clang, {
        "ZIMAGE_TOTAL_SIZE": image_span,
        "TAGS_ADDRESS": TAGS,
        "PAYLOAD_ADDRESS": KERNEL_LOAD + source_offset,
        "KERNEL_WORD_COUNT": len(payload) // 4,
        "STOCK_ENTRY": KERNEL_LOAD + PAGE,
        "VIRT_BASE": VIRT_BASE,
        "PHYS_BASE": PHYS_BASE,
        "MEM_SIZE": MEM_SIZE,
        "TABLE_BASE": TABLE_BASE,
        "IOS_ENTRY_PHYS": entry_pa,
        "TABLES_CALLBACK_OFFSET": TABLES_CALLBACK_OFFSET,
        "STATE_OFFSET": STATE_OFFSET,
        "BOOT_ARGS_OFFSET": BOOT_ARGS_OFFSET,
        "HIGH_VECTOR_PTE_OFFSET": HIGH_VECTOR_PTE_OFFSET,
    })
    if struct.unpack_from("<12I", prefix) != (
        (0xE1A00000,) * 8 + (0xEA000002, 0x016F2818, 0, image_span)
    ) or struct.unpack_from("<5I", prefix, BOOT_ARGS_OFFSET) != (
        0, VIRT_BASE, PHYS_BASE, MEM_SIZE, TABLE_BASE
    ) or prefix.count(TOKEN) != 1 or any(prefix.count(marker) != 1 for marker in CHECKPOINT_MARKERS):
        raise ValueError("loader header, boot args, or checkpoint marker mismatch")
    if any(marker in stock[:boot.PAGE_SIZE] for marker in CHECKPOINT_MARKERS):
        raise ValueError("loader header, boot args, or marker mismatch")
    kernel = prefix + stock_zimage + bytes(source_offset - PAGE - ksize) + payload
    header = bytearray(stock[:kstart])
    struct.pack_into("<I", header, 8, len(kernel))
    header[576:608] = boot.image_id([kernel, ramdisk, b""])
    image = bytes(header) + kernel + bytes(boot.align(len(kernel)) - len(kernel)) + stock[rstart:]
    output = boot.inspect(image)
    if (output["cmdline"], output["ramdisk_sha256"]) != (original["cmdline"], original["ramdisk_sha256"]):
        raise ValueError("stock ramdisk or command line changed")
    return image, {
        **output, "image_sha256": hashlib.sha256(image).hexdigest(),
        "stock_image_sha256": STOCK_SHA256, "source_kernelcache_sha256": EXPECTED_SOURCE_SHA256,
        "ios_entry_pa": hex(entry_pa), "ios_handoff_word_in_flat_va": hex(PATCH_PC),
        "ios_callback_pa": hex(PHYS_BASE + TABLES_CALLBACK_OFFSET),
        "ios_kernel_source_pa": hex(KERNEL_LOAD + source_offset),
        "ios_kernel_dest_pa": hex(PHYS_BASE + PAGE), "ios_tables_pa": hex(TABLE_BASE),
        "stock_fallback_pa": hex(KERNEL_LOAD + PAGE), "generated_atag_marker": TOKEN.decode(),
        "ios_high_vector_pte_pa": hex(TABLE_BASE + HIGH_VECTOR_PTE_OFFSET),
        "ios_high_vector_pte_expected": hex(PHYS_BASE + 0x4412),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stock", type=Path)
    parser.add_argument("macho", type=Path)
    parser.add_argument("-o", "--output", type=Path, required=True)
    parser.add_argument("--clang", default="clang")
    args = parser.parse_args()
    if args.output.resolve() in (args.stock.resolve(), args.macho.resolve()):
        parser.error("use a different output path for the probe")
    try:
        image, report = build(args.stock.read_bytes(), args.macho.read_bytes(), args.clang)
        args.output.write_bytes(image)
    except (OSError, ValueError, struct.error, subprocess.CalledProcessError) as error:
        parser.exit(1, f"build_kernel_entry_probe: {error}\n")
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
