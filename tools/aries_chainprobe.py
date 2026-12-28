#!/usr/bin/env python3
"""Prepend an A32 entry probe to an existing Aries Android boot image (offline)."""

import argparse
import hashlib
import json
import struct
import subprocess
import tempfile
from pathlib import Path

import aries_bootimg as boot

SOURCE = Path(__file__).resolve().parents[1] / "shim" / "aries_chainprobe.S"
PREFIX_SIZE = 4096
ZIMAGE_MAGIC = 0x016F2818
MARKER = b"aries.ram_probe=a32-chain-v1"


def compile_prefix(clang: str, kernel_size: int) -> bytes:
    with tempfile.TemporaryDirectory() as work:
        obj = Path(work) / "probe.o"
        subprocess.run([
            clang, "-target", "armv7-none-eabi", "-mcpu=krait", "-marm",
            f"-DORIGINAL_ZIMAGE_SIZE={kernel_size}", "-c", str(SOURCE), "-o", str(obj),
        ], check=True)
        elf = obj.read_bytes()

    if elf[:7] != b"\x7fELF\x01\x01\x01" or struct.unpack_from("<HH", elf, 16) != (1, 40):
        raise ValueError("Clang did not produce a little-endian ARM ELF32 object")
    offset = struct.unpack_from("<I", elf, 32)[0]
    size, count, string_index = struct.unpack_from("<HHH", elf, 46)
    if size != 40 or string_index >= count or offset + size * count > len(elf):
        raise ValueError("invalid ELF section table")
    sections = [struct.unpack_from("<10I", elf, offset + i * size) for i in range(count)]
    if any(s[1] in (4, 9) for s in sections):
        raise ValueError("probe must not contain unresolved ELF relocations")
    strings = sections[string_index]
    names = elf[strings[4]:strings[4] + strings[5]]
    for section in sections:
        name, kind, flags, _, start, length, *_ = section
        if names[name:].split(b"\0", 1)[0] == b".text.aries_probe":
            if kind != 1 or flags != 6 or length != PREFIX_SIZE or start + length > len(elf):
                raise ValueError("unexpected probe section layout")
            prefix = elf[start:start + length]
            expected = (0xE1A00000,) * 8 + (0xEA0003F6, ZIMAGE_MAGIC, 0, length + kernel_size)
            if struct.unpack_from("<12I", prefix) != expected or any(prefix[48:]):
                raise ValueError("probe must branch to the original zImage at offset 0x1000")
            return prefix
    raise ValueError("missing probe code section")


def build(source: bytes, clang: str) -> tuple[bytes, dict]:
    if len(source) < boot.PAGE_SIZE or source[:8] != boot.MAGIC:
        raise ValueError("input must be a complete Aries Android boot image")
    kernel_size, kernel_address, ramdisk_size, ramdisk_address, second, _, tags, page, dt, _ = (
        struct.unpack_from("<10I", source, 8)
    )
    if (kernel_address, ramdisk_address, tags, page, second, dt) != (
        0x80208000, 0x82200000, 0x80200100, boot.PAGE_SIZE, 0, 0,
    ):
        raise ValueError("input does not match the Aries legacy boot layout")
    ramdisk_start = boot.align(page + kernel_size)
    end = boot.align(ramdisk_start + ramdisk_size)
    if not ramdisk_size or len(source) != end:
        raise ValueError("input is truncated or contains bytes beyond the boot image")
    kernel = source[page:page + kernel_size]
    ramdisk = source[ramdisk_start:ramdisk_start + ramdisk_size]
    if kernel_size < 48 or struct.unpack_from("<III", kernel, 36) != (ZIMAGE_MAGIC, 0, kernel_size):
        raise ValueError("input kernel must be a complete position-independent ARM zImage")
    if any(source[page + kernel_size:ramdisk_start]) or any(source[ramdisk_start + ramdisk_size:]):
        raise ValueError("input contains nonzero alignment padding")

    for parts in ([kernel, ramdisk, b""], [kernel, ramdisk, b"", b""]):
        if boot.image_id(parts) == source[576:608]:
            break
    else:
        raise ValueError("input boot image ID does not match its sections")

    header = bytearray(source[:page])
    cmdline = header[64:576].split(b"\0", 1)[0]
    if any(header[608:1632]) or b"aries.ram_probe=" in cmdline:
        raise ValueError("input has extended arguments or already carries a probe marker")
    cmdline = cmdline + (b" " if cmdline else b"") + MARKER
    if len(cmdline) >= 512:
        raise ValueError("no room for the probe marker in the legacy command line")

    prefix = compile_prefix(clang, kernel_size)
    if kernel_address + len(prefix) + kernel_size > ramdisk_address:
        raise ValueError("wrapped kernel would overlap the ramdisk load address")
    wrapped = prefix + kernel
    struct.pack_into("<I", header, 8, len(wrapped))
    header[64:576] = cmdline.ljust(512, b"\0")
    header[576:608] = boot.image_id([wrapped, *parts[1:]])
    # The prefix is page-aligned, so copying the original remainder also
    # preserves every byte of the original ramdisk and alignment padding.
    result = bytes(header) + prefix + source[page:]
    return result, {
        "sha256": hashlib.sha256(result).hexdigest(),
        "source_sha256": hashlib.sha256(source).hexdigest(),
        "image_size": len(result),
        "entry_address": hex(kernel_address),
        "chained_zimage_address": hex(kernel_address + PREFIX_SIZE),
        "kernel_cmdline_marker": MARKER.decode("ascii"),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path, help="boot image from the currently installed Aries ROM")
    parser.add_argument("-o", "--output", type=Path, required=True)
    parser.add_argument("--clang", default="clang")
    args = parser.parse_args()
    if args.image.resolve() == args.output.resolve():
        parser.error("use a different path for the probe image")
    try:
        image, report = build(args.image.read_bytes(), args.clang)
        args.output.write_bytes(image)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"aries_chainprobe: {error}\n")
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
