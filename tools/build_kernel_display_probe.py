#!/usr/bin/env python3
"""Build a stock Aries RAM carrier that tests an evidenced ABOOT scanout."""

import argparse
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import struct
import subprocess

import aries_bootimg as boot
from build_kernel_entry_probe import PAGE, STOCK_SHA256, assemble

SOURCE = Path(__file__).resolve().parents[1] / "shim" / "aries_display_probe.S"
PIXEL_BYTES = {
    "rgb565": 2, "bgr565": 2, "rgb888": 3, "bgr888": 3,
    "rgbx8888": 4, "bgrx8888": 4, "xrgb8888": 4, "xbgr8888": 4,
}
X, Y, WIDTH, HEIGHT = (16, 16, 64, 32)
KERNEL_LOAD = boot.BASE + boot.KERNEL_OFFSET
TAGS = boot.BASE + boot.TAGS_OFFSET
RAMDISK_LOAD = boot.BASE + boot.RAMDISK_OFFSET


@dataclass(frozen=True)
class Scanout:
    physical_base: int
    reserved_bytes: int
    width: int
    height: int
    row_bytes: int
    pixel_format: str
    evidence: str
    stock_probe_sha256: str | None = None

    @classmethod
    def read(cls, path: Path) -> "Scanout":
        data = json.loads(path.read_text())
        if not isinstance(data, dict):
            raise ValueError("scanout profile must be an object")
        for key in ("physical_base", "reserved_bytes", "width", "height", "row_bytes"):
            if isinstance(data.get(key), str):
                data[key] = int(data[key], 0)
        try:
            return cls(**data)
        except TypeError as error:
            raise ValueError(f"invalid scanout profile fields: {error}") from error

    def definitions(self, protected: tuple[tuple[int, int], ...]) -> dict[str, int]:
        fields = (self.physical_base, self.reserved_bytes, self.width, self.height, self.row_bytes)
        if any(type(value) is not int or value <= 0 for value in fields):
            raise ValueError("scanout address, size and geometry must be positive integers")
        if not isinstance(self.evidence, str) or not self.evidence.strip():
            raise ValueError("cite same-ABOOT evidence for active scanout and reserved physical range")
        if not isinstance(self.pixel_format, str) or self.pixel_format not in PIXEL_BYTES:
            raise ValueError("expected an opaque linear RGB scanout format")
        if self.stock_probe_sha256 is not None and (
            not isinstance(self.stock_probe_sha256, str)
            or len(self.stock_probe_sha256) != 64
            or any(c not in "0123456789abcdef" for c in self.stock_probe_sha256)
        ):
            raise ValueError("stock_probe_sha256 must be a lowercase SHA-256 digest")
        bpp = PIXEL_BYTES[self.pixel_format]
        if self.width < X + WIDTH or self.height < Y + HEIGHT:
            raise ValueError("scanout is too small for the bounded marker")
        if self.physical_base % 4 or self.row_bytes % 4 or self.row_bytes < self.width * bpp:
            raise ValueError("scanout base and pitch must be word-aligned, with a complete row")
        if self.row_bytes * self.height > self.reserved_bytes:
            raise ValueError("the visible plane exceeds its reserved physical range")
        end = self.physical_base + self.reserved_bytes
        if not (self.physical_base < end <= 1 << 32):
            raise ValueError("scanout range exceeds the A32 physical address space")
        if any(self.physical_base < right and left < end for left, right in protected):
            raise ValueError("scanout range overlaps boot payload, tags, or XNU workspace")
        return {
            "FB_MARK_ADDRESS": self.physical_base + Y * self.row_bytes + X * bpp,
            "FB_ROW_BYTES": self.row_bytes,
            "FB_HALF_WORDS": WIDTH // 2 * bpp // 4,
        }

    def report(self) -> dict:
        return {
            "physical_base": hex(self.physical_base),
            "reserved_bytes": self.reserved_bytes,
            "width": self.width,
            "height": self.height,
            "row_bytes": self.row_bytes,
            "pixel_format": self.pixel_format,
            "evidence": self.evidence,
            "stock_probe_sha256": self.stock_probe_sha256,
        }


def build(stock: bytes, screen: Scanout, clang: str) -> tuple[bytes, dict]:
    if hashlib.sha256(stock).hexdigest() != STOCK_SHA256:
        raise ValueError("expected the known stock Aries RAM boot image")
    original = boot.inspect(stock)
    if (original["image_id_components"], original["ramdisk_size"] > 0) != (3, True):
        raise ValueError("expected the stock three-part legacy image with a ramdisk")
    protected = ((boot.BASE, RAMDISK_LOAD + boot.align(original["ramdisk_size"], PAGE)),)
    definitions = screen.definitions(protected)
    kernel_size = original["kernel_size"]
    prefix = assemble(clang, {
        "ZIMAGE_TOTAL_SIZE": PAGE + kernel_size,
        "KERNEL_LOAD": KERNEL_LOAD,
        "STOCK_ENTRY": KERNEL_LOAD + PAGE,
        "TAGS_ADDRESS": TAGS,
        **definitions,
    }, SOURCE, b".text.aries_display_probe")
    if struct.unpack_from("<12I", prefix) != (
        (0xE1A00000,) * 8 + (0xEA000002, 0x016F2818, 0, PAGE + kernel_size)
    ):
        raise ValueError("unexpected A32 display prefix header")
    header = bytearray(stock[:boot.PAGE_SIZE])
    ramdisk_offset = boot.align(boot.PAGE_SIZE + kernel_size)
    ramdisk = stock[ramdisk_offset:ramdisk_offset + original["ramdisk_size"]]
    kernel = prefix + stock[boot.PAGE_SIZE:boot.PAGE_SIZE + kernel_size]
    struct.pack_into("<I", header, 8, len(kernel))
    header[576:608] = boot.image_id([kernel, ramdisk, b""])
    result = bytes(header) + prefix + stock[boot.PAGE_SIZE:]
    inspected = boot.inspect(result)
    return result, {
        **inspected,
        "stock_image_sha256": STOCK_SHA256,
        "image_sha256": hashlib.sha256(result).hexdigest(),
        "screen": screen.report(),
        "marker": {"rect": [X, Y, WIDTH, HEIGHT], "pattern": "checker (opaque white/black)"},
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stock", type=Path)
    parser.add_argument("--screen-profile", type=Path, required=True)
    parser.add_argument("-o", "--output", type=Path, required=True)
    parser.add_argument("--clang", default="clang")
    args = parser.parse_args()
    if args.output.resolve() in (args.stock.resolve(), args.screen_profile.resolve()):
        parser.error("output must be separate from the stock image and screen profile")
    try:
        image, report = build(args.stock.read_bytes(), Scanout.read(args.screen_profile), args.clang)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_bytes(image)
    except (OSError, ValueError, struct.error, subprocess.CalledProcessError) as error:
        parser.exit(1, f"build_kernel_display_probe: {error}\n")
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
