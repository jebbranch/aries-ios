#!/usr/bin/env python3
"""Read structural metadata from a 32-bit ARM Mach-O kernelcache."""

import argparse
import json
import re
import struct
from pathlib import Path


MH_MAGIC = 0xFEEDFACE
CPU_TYPE_ARM = 12
CPU_SUBTYPE_ARM_V7S = 11
LC_SEGMENT = 1
LC_UNIXTHREAD = 5
LC_UUID = 0x1B
LC_VERSION_MIN_IPHONEOS = 0x25
ARM_THREAD_STATE = 1


def inspect_macho(data: bytes) -> dict:
    if len(data) < 28:
        raise ValueError("file is shorter than a 32-bit Mach-O header")
    fields = struct.unpack_from("<7I", data, 0)
    magic, cpu_type, cpu_subtype, file_type, ncmds, sizeofcmds, flags = fields
    if magic != MH_MAGIC:
        raise ValueError(f"unexpected Mach-O magic: 0x{magic:08x}")
    if cpu_type != CPU_TYPE_ARM:
        raise ValueError(f"unexpected CPU type: {cpu_type}")
    if 28 + sizeofcmds > len(data):
        raise ValueError("load-command table runs beyond end of file")

    result = {
        "cpu_type": cpu_type,
        "cpu_subtype": cpu_subtype & 0x00FFFFFF,
        "file_type": file_type,
        "flags": flags,
        "segments": [],
        "entry": None,
        "uuid": None,
        "minimum_ios": None,
    }
    offset = 28
    for _ in range(ncmds):
        if offset + 8 > len(data):
            raise ValueError("truncated load command header")
        command, size = struct.unpack_from("<II", data, offset)
        if size < 8 or offset + size > 28 + sizeofcmds:
            raise ValueError("invalid load command size")

        if command == LC_SEGMENT:
            if size < 56:
                raise ValueError("truncated LC_SEGMENT")
            name = data[offset + 8:offset + 24].split(b"\0", 1)[0].decode("ascii", "replace")
            vmaddr, vmsize, fileoff, filesize, maxprot, initprot, nsects, segflags = struct.unpack_from(
                "<8I", data, offset + 24
            )
            result["segments"].append({
                "name": name,
                "vmaddr": vmaddr,
                "vmsize": vmsize,
                "fileoff": fileoff,
                "filesize": filesize,
                "maxprot": maxprot,
                "initprot": initprot,
                "nsects": nsects,
                "flags": segflags,
            })
        elif command == LC_UNIXTHREAD:
            if size < 84:
                raise ValueError("truncated ARM LC_UNIXTHREAD")
            flavor, count = struct.unpack_from("<II", data, offset + 8)
            if flavor == ARM_THREAD_STATE and count >= 17:
                result["entry"] = struct.unpack_from("<I", data, offset + 16 + 15 * 4)[0]
        elif command == LC_UUID and size >= 24:
            result["uuid"] = data[offset + 8:offset + 24].hex()
        elif command == LC_VERSION_MIN_IPHONEOS and size >= 16:
            version, sdk = struct.unpack_from("<II", data, offset + 8)
            result["minimum_ios"] = {
                "version": f"{version >> 16}.{(version >> 8) & 0xff}.{version & 0xff}",
                "sdk": f"{sdk >> 16}.{(sdk >> 8) & 0xff}.{sdk & 0xff}",
            }
        offset += size

    if offset != 28 + sizeofcmds:
        raise ValueError("load-command byte count does not match sizeofcmds")
    if result["entry"] is not None:
        containing = [
            segment for segment in result["segments"]
            if segment["vmaddr"] <= result["entry"] < segment["vmaddr"] + segment["vmsize"]
        ]
        if not containing:
            raise ValueError("entry point is outside all declared segments")
        result["entry_file_offset"] = (
            containing[0]["fileoff"] + result["entry"] - containing[0]["vmaddr"]
        )
    return result


def inspect_file(path: Path) -> dict:
    data = path.read_bytes()
    summary = inspect_macho(data)
    summary["path"] = str(path)
    summary["size"] = len(data)
    summary["kernel_version"] = next(
        (
            match.group(0).decode("ascii", "replace")
            for match in re.finditer(rb"Darwin Kernel Version [^\x00\n]+", data)
        ),
        None,
    )
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("macho", type=Path)
    parser.add_argument("--expect-subtype", type=lambda value: int(value, 0))
    parser.add_argument("--expect-entry", type=lambda value: int(value, 0))
    args = parser.parse_args()
    summary = inspect_file(args.macho)
    if args.expect_subtype is not None and summary["cpu_subtype"] != args.expect_subtype:
        raise SystemExit(f"expected CPU subtype {args.expect_subtype}, got {summary['cpu_subtype']}")
    if args.expect_entry is not None and summary["entry"] != args.expect_entry:
        raise SystemExit(f"expected entry 0x{args.expect_entry:x}, got {summary['entry']!r}")
    print(json.dumps(summary, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
