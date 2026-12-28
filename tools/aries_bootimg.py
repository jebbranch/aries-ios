#!/usr/bin/env python3
"""Build and inspect legacy Android boot-image v0 files for Xiaomi Mi 2S.

This tool only packages bytes on the host. It does not establish that a kernel
payload is executable by the device bootloader, and it never communicates with
an Android device.
"""

import argparse
import hashlib
import json
import struct
from pathlib import Path

MAGIC = b"ANDROID!"
PAGE_SIZE = 2048
BASE = 0x80200000
KERNEL_OFFSET = 0x00008000
RAMDISK_OFFSET = 0x02000000
TAGS_OFFSET = 0x00000100
HEADER_SIZE = 1632
HEADER_NAME_SIZE = 16
CMDLINE_SIZE = 512
EXTRA_CMDLINE_SIZE = 1024


def align(value: int, page: int = PAGE_SIZE) -> int:
    if page <= 0 or page & (page - 1):
        raise ValueError("page size must be a positive power of two")
    return (value + page - 1) & ~(page - 1)


def image_id(parts: list[bytes]) -> bytes:
    digest = hashlib.sha1()
    for part in parts:
        digest.update(part)
        digest.update(struct.pack("<I", len(part)))
    return digest.digest().ljust(32, b"\0")


def encode_cmdline(command_line: str) -> tuple[bytes, bytes]:
    encoded = command_line.encode("ascii")
    if len(encoded) > CMDLINE_SIZE + EXTRA_CMDLINE_SIZE - 1:
        raise ValueError("boot command line exceeds 1535 ASCII bytes")
    if b"\0" in encoded:
        raise ValueError("boot command line contains NUL")
    first = encoded[:CMDLINE_SIZE - 1]
    extra = encoded[CMDLINE_SIZE - 1:]
    return first.ljust(CMDLINE_SIZE, b"\0"), extra.ljust(EXTRA_CMDLINE_SIZE, b"\0")


def build(kernel: bytes, ramdisk: bytes, output: Path, command_line: str = "", name: str = "aries") -> dict:
    if not kernel:
        raise ValueError("kernel payload must not be empty")
    if len(name.encode("ascii")) >= HEADER_NAME_SIZE:
        raise ValueError("board name must be shorter than 16 ASCII bytes")
    name_bytes = name.encode("ascii").ljust(HEADER_NAME_SIZE, b"\0")
    cmdline, extra_cmdline = encode_cmdline(command_line)

    kernel_address = BASE + KERNEL_OFFSET
    ramdisk_address = BASE + RAMDISK_OFFSET if ramdisk else 0
    tags_address = BASE + TAGS_OFFSET
    # Legacy boot header: fields through os_version, then name/cmdline/id/extra.
    header = bytearray()
    header += MAGIC
    header += struct.pack(
        "<10I",
        len(kernel), kernel_address,
        len(ramdisk), ramdisk_address,
        0, 0,  # no second-stage loader
        tags_address, PAGE_SIZE,
        0, 0,  # no appended DTB, no OS-version encoding
    )
    header += name_bytes
    header += cmdline
    header += image_id([kernel, ramdisk, b"", b""])
    header += extra_cmdline
    if len(header) != HEADER_SIZE:
        raise AssertionError(f"header size {len(header)} != expected {HEADER_SIZE}")

    image = bytearray(header)
    image += bytes(align(len(image)) - len(image))
    kernel_offset = len(image)
    image += kernel
    image += bytes(align(len(image)) - len(image))
    ramdisk_offset = len(image)
    image += ramdisk
    image += bytes(align(len(image)) - len(image))

    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(image)
    return {
        "header_version": 0,
        "page_size": PAGE_SIZE,
        "base": hex(BASE),
        "kernel_address": hex(kernel_address),
        "kernel_offset": kernel_offset,
        "kernel_size": len(kernel),
        "ramdisk_address": hex(ramdisk_address),
        "ramdisk_offset": ramdisk_offset,
        "ramdisk_size": len(ramdisk),
        "tags_address": hex(tags_address),
        "image_size": len(image),
        "image_sha256": hashlib.sha256(image).hexdigest(),
        "kernel_payload_executable": False,
    }


def inspect(data: bytes) -> dict:
    if len(data) < PAGE_SIZE or data[:8] != MAGIC:
        raise ValueError("missing Android boot magic or truncated first page")
    fields = struct.unpack_from("<10I", data, 8)
    kernel_size, kernel_address, ramdisk_size, ramdisk_address, second_size, second_address, tags_address, page_size, dt_size, os_version = fields
    if page_size != PAGE_SIZE:
        raise ValueError(f"unexpected Aries page size: {page_size}")
    if second_size or dt_size:
        raise ValueError("unexpected second-stage or appended-DTB payload")
    kernel_start = PAGE_SIZE
    ramdisk_start = align(kernel_start + kernel_size, page_size)
    if kernel_start + kernel_size > len(data) or ramdisk_start + ramdisk_size > len(data):
        raise ValueError("section extends beyond image size")
    if kernel_address != BASE + KERNEL_OFFSET or tags_address != BASE + TAGS_OFFSET:
        raise ValueError("kernel/tags addresses do not match Aries defaults")
    if ramdisk_size and ramdisk_address != BASE + RAMDISK_OFFSET:
        raise ValueError("ramdisk address does not match Aries BoardConfig")
    if not ramdisk_size and ramdisk_address != 0:
        raise ValueError("empty ramdisk must have a zero load address")
    kernel = data[kernel_start:kernel_start + kernel_size]
    ramdisk = data[ramdisk_start:ramdisk_start + ramdisk_size]
    header = data[:HEADER_SIZE]
    matching_image_id_components = next(
        (
            len(parts)
            for parts in (
                [kernel, ramdisk, b"", b""],
                [kernel, ramdisk, b""],
            )
            if header[576:608] == image_id(parts)
        ),
        None,
    )
    if matching_image_id_components is None:
        raise ValueError("boot image ID does not match its kernel/ramdisk sections")
    expected_size = align(ramdisk_start + ramdisk_size, page_size)
    if len(data) != expected_size:
        raise ValueError(f"unexpected trailing or missing bytes: {len(data)} != {expected_size}")
    kernel_padding = data[kernel_start + kernel_size:ramdisk_start]
    ramdisk_padding = data[ramdisk_start + ramdisk_size:expected_size]
    if any(kernel_padding) or any(ramdisk_padding):
        raise ValueError("non-zero bytes found in page-alignment padding")
    board_name = header[48:64].split(b"\0", 1)[0].decode("ascii", "replace")
    cmdline = header[64:64 + CMDLINE_SIZE].split(b"\0", 1)[0]
    extra = header[608:608 + EXTRA_CMDLINE_SIZE].split(b"\0", 1)[0]
    return {
        "header_version": 0,
        "board_name": board_name,
        "page_size": page_size,
        "kernel_address": hex(kernel_address),
        "kernel_size": kernel_size,
        "ramdisk_address": hex(ramdisk_address),
        "ramdisk_size": ramdisk_size,
        "second_stage_address": hex(second_address),
        "second_stage_size": second_size,
        "tags_address": hex(tags_address),
        "image_id_components": matching_image_id_components,
        "cmdline": (cmdline + extra).decode("ascii", "replace"),
        "kernel_sha256": hashlib.sha256(kernel).hexdigest(),
        "ramdisk_sha256": hashlib.sha256(ramdisk).hexdigest(),
        "image_size": len(data),
        "padding_valid": len(data) % page_size == 0,
        "kernel_payload_executable": False,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    build_parser = sub.add_parser("build", help="package a kernel payload in an Aries boot image")
    build_parser.add_argument("--kernel", required=True, type=Path)
    build_parser.add_argument("--ramdisk", type=Path)
    build_parser.add_argument("--cmdline", default="")
    build_parser.add_argument("--name", default="aries")
    build_parser.add_argument("-o", "--output", required=True, type=Path)
    inspect_parser = sub.add_parser("inspect", help="inspect an Aries v0 boot image")
    inspect_parser.add_argument("image", type=Path)
    args = parser.parse_args()
    if args.action == "build":
        report = build(
            args.kernel.read_bytes(),
            args.ramdisk.read_bytes() if args.ramdisk else b"",
            args.output,
            args.cmdline,
            args.name,
        )
    else:
        report = inspect(args.image.read_bytes())
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
