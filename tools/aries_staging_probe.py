#!/usr/bin/env python3
"""Build an offline Aries RAM image that executes a probe from candidate RAM."""

import argparse
import hashlib
import json
import struct
import subprocess
import tempfile
from pathlib import Path

import aries_bootimg as boot

SOURCE = Path(__file__).resolve().parents[1] / "shim" / "aries_staging_probe.S"
PREFIX_SIZE = 4096
ZIMAGE_MAGIC = 0x016F2818
STAGING_START = 0x81600000
STAGING_END_EXCLUSIVE = 0x82200000
KERNEL_LOAD_ADDRESS = 0x80208000
SOURCE_TOKEN = b"user_debug=31"
PROBE_TOKEN = b"aries.probe=1"


def compile_prefix(clang: str, kernel_size: int, staging_address: int) -> bytes:
    with tempfile.TemporaryDirectory() as work:
        obj = Path(work) / "probe.o"
        subprocess.run([
            clang, "-target", "armv7-none-eabi", "-mcpu=krait", "-marm",
            f"-DZIMAGE_TOTAL_SIZE={PREFIX_SIZE + kernel_size}",
            f"-DSTAGING_ADDRESS={staging_address}",
            f"-DKERNEL_LOAD_ADDRESS={KERNEL_LOAD_ADDRESS}",
            "-c", str(SOURCE), "-o", str(obj),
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
        if names[name:].split(b"\0", 1)[0] == b".text.aries_staging_probe":
            if kind != 1 or flags != 6 or length != PREFIX_SIZE or start + length > len(elf):
                raise ValueError("unexpected probe section layout")
            prefix = elf[start:start + length]
            expected_header = (
                (0xE1A00000,) * 8
                + (0xEA000002, ZIMAGE_MAGIC, 0, PREFIX_SIZE + kernel_size)
            )
            if struct.unpack_from("<12I", prefix) != expected_header:
                raise ValueError("probe zImage header does not match its 4 KiB layout")
            if prefix.count(SOURCE_TOKEN) != 1 or prefix.count(PROBE_TOKEN) != 1:
                raise ValueError("probe command-line token literals are missing or duplicated")
            if any(prefix[48 + len(prefix[48:].rstrip(b"\0")):]):
                raise ValueError("unexpected nonzero bytes after the probe code")
            return prefix
    raise ValueError("missing probe code section")


def build(source: bytes, clang: str, staging_address: int = STAGING_START) -> tuple[bytes, dict]:
    if staging_address % 4096:
        raise ValueError("staging address must be 4 KiB aligned")
    if not STAGING_START <= staging_address or staging_address + PREFIX_SIZE > STAGING_END_EXCLUSIVE:
        raise ValueError("staging prefix must fit inside the verified candidate RAM envelope")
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

    parts = next(
        (
            values
            for values in (
                [kernel, ramdisk, b"", b""],
                [kernel, ramdisk, b""],
            )
            if boot.image_id(values) == source[576:608]
        ),
        None,
    )
    if parts is None:
        raise ValueError("input boot image ID does not match its sections")

    header = bytearray(source[:page])
    cmdline = header[64:576].split(b"\0", 1)[0]
    if any(header[608:1632]) or b"aries.probe=" in cmdline:
        raise ValueError("input has extended arguments or already carries a probe marker")
    if cmdline.count(SOURCE_TOKEN) != 1:
        raise ValueError("expected exactly one stock cmdline token for the self-report marker")

    prefix = compile_prefix(clang, kernel_size, staging_address)
    wrapped = prefix + kernel
    struct.pack_into("<I", header, 8, len(wrapped))
    header[576:608] = boot.image_id([wrapped, *parts[1:]])
    result = bytes(header) + prefix + source[page:]
    return result, {
        "source_sha256": hashlib.sha256(source).hexdigest(),
        "image_sha256": hashlib.sha256(result).hexdigest(),
        "image_size": len(result),
        "kernel_address": hex(kernel_address),
        "chained_zimage_address": hex(kernel_address + PREFIX_SIZE),
        "staging_address": hex(staging_address),
        "staging_size": PREFIX_SIZE,
        "ramdisk_address": hex(ramdisk_address),
        "generated_atag_marker": PROBE_TOKEN.decode("ascii"),
        "marker_in_boot_header": False,
        "replaced_atag_argument": SOURCE_TOKEN.decode("ascii"),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path, help="boot image from the currently installed Aries ROM")
    parser.add_argument("-o", "--output", type=Path, required=True)
    parser.add_argument("--staging-address", type=lambda value: int(value, 0), default=STAGING_START)
    parser.add_argument("--clang", default="clang")
    args = parser.parse_args()
    if args.image.resolve() == args.output.resolve():
        parser.error("use a different path for the probe image")
    try:
        image, report = build(args.image.read_bytes(), args.clang, args.staging_address)
        args.output.write_bytes(image)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"aries_staging_probe: {error}\n")
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
