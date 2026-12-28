#!/usr/bin/env python3
"""Flatten a 32-bit ARM iPhone kernelcache's loadable Mach-O segments offline."""

import argparse
import hashlib
import json
import struct
from pathlib import Path

from inspect_kernelcache import inspect_macho

MH_EXECUTE = 2
CPU_TYPE_ARM = 12
CPU_SUBTYPE_ARM_V7S = 11


def flatten(data: bytes, expected_sha256: str | None = None) -> tuple[bytes, dict]:
    source_sha256 = hashlib.sha256(data).hexdigest()
    if expected_sha256 is not None and source_sha256 != expected_sha256.lower():
        raise ValueError("input SHA-256 does not match the expected firmware artifact")
    info = inspect_macho(data)
    if info["cpu_type"] != CPU_TYPE_ARM or info["cpu_subtype"] != CPU_SUBTYPE_ARM_V7S:
        raise ValueError("expected a 32-bit ARM V7S Mach-O kernelcache")
    if info["file_type"] != MH_EXECUTE or info["entry"] is None:
        raise ValueError("expected an executable Mach-O with a thread entry point")

    segments = []
    for item in info["segments"]:
        vmaddr, vmsize = item["vmaddr"], item["vmsize"]
        fileoff, filesize = item["fileoff"], item["filesize"]
        if not vmsize:
            continue
        if filesize > vmsize:
            raise ValueError(f"segment {item['name']} has filesize greater than vmsize")
        if fileoff + filesize > len(data):
            raise ValueError(f"segment {item['name']} extends beyond the input file")
        if vmaddr + vmsize > 0x1_0000_0000:
            raise ValueError(f"segment {item['name']} exceeds the 32-bit address space")
        segments.append({
            "name": item["name"],
            "vmaddr": vmaddr,
            "vmsize": vmsize,
            "fileoff": fileoff,
            "filesize": filesize,
        })

    if not segments:
        raise ValueError("Mach-O has no non-empty loadable segments")
    segments.sort(key=lambda item: item["vmaddr"])
    for previous, current in zip(segments, segments[1:]):
        previous_end = previous["vmaddr"] + previous["vmsize"]
        if current["vmaddr"] < previous_end:
            raise ValueError(f"virtual segments overlap: {previous['name']} and {current['name']}")

    base = segments[0]["vmaddr"]
    end = max(item["vmaddr"] + item["vmsize"] for item in segments)
    entry = info["entry"] & ~1
    entry_segment = next(
        (item for item in segments if item["vmaddr"] <= entry < item["vmaddr"] + item["vmsize"]),
        None,
    )
    if entry_segment is None or entry >= entry_segment["vmaddr"] + entry_segment["filesize"]:
        raise ValueError("kernel entry is not covered by file-backed segment bytes")

    image = bytearray(end - base)
    for item in segments:
        destination = item["vmaddr"] - base
        source_start = item["fileoff"]
        source_end = source_start + item["filesize"]
        image[destination:destination + item["filesize"]] = data[source_start:source_end]

    result = bytes(image)
    return result, {
        "source_sha256": source_sha256,
        "flat_sha256": hashlib.sha256(result).hexdigest(),
        "cpu_type": info["cpu_type"],
        "cpu_subtype": info["cpu_subtype"],
        "entry_address": hex(info["entry"]),
        "entry_offset": hex(entry - base),
        "load_base": hex(base),
        "load_end_exclusive": hex(end),
        "flat_size": len(result),
        "segments": [
            {
                **item,
                "vmaddr": hex(item["vmaddr"]),
                "vmsize": hex(item["vmsize"]),
                "fileoff": hex(item["fileoff"]),
                "filesize": hex(item["filesize"]),
                "flat_offset": hex(item["vmaddr"] - base),
                "zero_fill": item["vmsize"] - item["filesize"],
            }
            for item in segments
        ],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("macho", type=Path)
    parser.add_argument("-o", "--output", type=Path, required=True)
    parser.add_argument("--expect-sha256")
    args = parser.parse_args()
    if args.macho.resolve() == args.output.resolve():
        parser.error("use a different path for the flattened output")
    try:
        flat, report = flatten(args.macho.read_bytes(), args.expect_sha256)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_bytes(flat)
    except (OSError, ValueError, struct.error) as error:
        parser.exit(1, f"flatten_iphone_kernelcache: {error}\n")
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
