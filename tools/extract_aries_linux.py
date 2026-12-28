#!/usr/bin/env python3
"""Extract Linux Image and IKCONFIG from the pinned, local Aries stock boot.

This is an offline reader. Firmware and extracted bytes belong under out/;
neither a device connection nor an additional decompression package is needed.
"""

import argparse
import hashlib
import json
import lzma
from pathlib import Path
import struct
import zlib

import aries_bootimg as boot
from build_kernel_entry_probe import STOCK_SHA256

XZ_MAGIC = b"\xfd7zXZ\x00"
MAX_IMAGE_BYTES = 64 * 1024 * 1024
MAX_CONFIG_BYTES = 2 * 1024 * 1024


def extract_xz_image(kernel: bytes, max_bytes: int = MAX_IMAGE_BYTES) -> tuple[bytes, dict]:
    if len(kernel) < 48 or struct.unpack_from("<III", kernel, 36) != (
        0x016F2818, 0, len(kernel),
    ):
        raise ValueError("expected a complete position-independent ARM Linux zImage")
    if max_bytes <= 0:
        raise ValueError("image output limit must be positive")
    candidates = []
    offset = kernel.find(XZ_MAGIC)
    while offset >= 0:
        try:
            decoder = lzma.LZMADecompressor(format=lzma.FORMAT_XZ, memlimit=256 * 1024 * 1024)
            image = decoder.decompress(kernel[offset:], max_length=max_bytes + 1)
            if decoder.eof and len(image) <= max_bytes and b"Linux version " in image:
                candidates.append((image, {
                    "xz_offset": hex(offset),
                    "xz_bytes": len(kernel) - offset - len(decoder.unused_data),
                    "xz_trailing_bytes": len(decoder.unused_data),
                }))
        except lzma.LZMAError:
            pass  # A magic sequence may be a literal inside the decompressor.
        offset = kernel.find(XZ_MAGIC, offset + len(XZ_MAGIC))
    if len(candidates) != 1:
        raise ValueError("expected exactly one complete XZ Linux payload within the output limit")
    return candidates[0]


def extract_ikconfig(image: bytes) -> bytes:
    start = image.find(b"IKCFG_ST")
    end = image.find(b"IKCFG_ED", start + 8) if start >= 0 else -1
    if start < 0 or end < 0:
        raise ValueError("embedded IKCONFIG delimiters are missing")
    decoder = zlib.decompressobj(wbits=31)
    try:
        config = decoder.decompress(image[start + 8:end], MAX_CONFIG_BYTES + 1)
    except zlib.error as error:
        raise ValueError("invalid IKCONFIG gzip payload") from error
    if (
        not decoder.eof or decoder.unused_data or decoder.unconsumed_tail
        or len(config) > MAX_CONFIG_BYTES or b"\nCONFIG_" not in config
    ):
        raise ValueError("IKCONFIG is incomplete, oversized, or not a kernel configuration")
    return config


def extract(source: bytes) -> tuple[bytes, bytes, dict]:
    digest = hashlib.sha256(source).hexdigest()
    if digest != STOCK_SHA256:
        raise ValueError("expected the pinned installed Aries stock boot image")
    info = boot.inspect(source)
    kernel = source[boot.PAGE_SIZE:boot.PAGE_SIZE + info["kernel_size"]]
    image, compression = extract_xz_image(kernel)
    config = extract_ikconfig(image)
    banner = image[image.index(b"Linux version "):].split(b"\x00", 1)[0].decode("ascii").strip()
    return image, config, {
        "stock_boot_sha256": digest,
        "zimage_sha256": hashlib.sha256(kernel).hexdigest(),
        "zimage_bytes": len(kernel),
        **compression,
        "image_bytes": len(image),
        "image_sha256": hashlib.sha256(image).hexdigest(),
        "config_bytes": len(config),
        "config_sha256": hashlib.sha256(config).hexdigest(),
        "linux_banner": banner,
        "aboot_scanout_established": False,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path, help="local, pinned installed-android-boot.img")
    parser.add_argument("--output-dir", type=Path, required=True, help="local ignored output directory")
    args = parser.parse_args()
    outputs = [args.output_dir / name for name in ("installed-linux.Image", "installed-linux.config", "linux-extract.json")]
    if args.image.resolve() in (path.resolve() for path in outputs):
        parser.error("output must not replace the input image")
    try:
        image, config, report = extract(args.image.read_bytes())
        args.output_dir.mkdir(parents=True, exist_ok=True)
        outputs[0].write_bytes(image)
        outputs[1].write_bytes(config)
        outputs[2].write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    except (OSError, ValueError) as error:
        parser.exit(1, f"extract_aries_linux: {error}\n")
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
