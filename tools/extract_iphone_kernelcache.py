#!/usr/bin/env python3
"""Extract a plaintext IMG3 complzss ARM kernelcache for offline inspection.

This tool only reads local firmware files and writes a local Mach-O. It does not
communicate with or modify an Android device.
"""
import argparse
import hashlib
import struct
import zlib


def img3_data(blob: bytes) -> bytes:
    if blob[:4] != b"3gmI":
        raise ValueError("not an IMG3 file")
    off = 20
    while off + 12 <= len(blob):
        magic, total, length = struct.unpack_from("<4sII", blob, off)
        if magic == b"ATAD":
            return blob[off + 12:off + 12 + length]
        if total < 12:
            raise ValueError("invalid IMG3 tag size")
        off += total
    raise ValueError("no ATAD tag")


def lzss_decode(src: bytes, out_len: int) -> bytes:
    ring = bytearray(b" " * 4096)
    ring_pos = 4096 - 18
    out = bytearray()
    pos = flags = 0
    while pos < len(src) and len(out) < out_len:
        flags >>= 1
        if not flags & 0x100:
            flags = src[pos] | 0xFF00
            pos += 1
        if flags & 1:
            value = src[pos]
            pos += 1
            out.append(value)
            ring[ring_pos] = value
            ring_pos = (ring_pos + 1) & 0xFFF
        else:
            if pos + 1 >= len(src):
                raise ValueError("truncated LZSS back-reference")
            first, second = src[pos], src[pos + 1]
            pos += 2
            ref = first | ((second & 0xF0) << 4)
            length = (second & 0x0F) + 3
            for index in range(length):
                value = ring[(ref + index) & 0xFFF]
                out.append(value)
                ring[ring_pos] = value
                ring_pos = (ring_pos + 1) & 0xFFF
    if len(out) != out_len:
        raise ValueError(f"short LZSS output: {len(out)} != {out_len}")
    return bytes(out)


def extract(input_path: str, output_path: str) -> None:
    payload = img3_data(open(input_path, "rb").read())
    if payload[:8] != b"complzss":
        raise ValueError("IMG3 ATAD is not complzss")
    checksum, uncompressed_len, compressed_len = struct.unpack_from(">III", payload, 8)
    macho = lzss_decode(payload[0x180:0x180 + compressed_len], uncompressed_len)
    if zlib.adler32(macho) & 0xFFFFFFFF != checksum:
        raise ValueError("LZSS Adler-32 mismatch")
    if macho[:4] != b"\xCE\xFA\xED\xFE":
        raise ValueError("output is not a 32-bit little-endian Mach-O")
    open(output_path, "wb").write(macho)
    print(f"wrote {output_path} ({len(macho)} bytes, sha256={hashlib.sha256(macho).hexdigest()})")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("input_img3")
    parser.add_argument("output_macho")
    args = parser.parse_args()
    extract(args.input_img3, args.output_macho)


if __name__ == "__main__":
    main()
