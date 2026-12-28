#!/usr/bin/env python3
"""Apply a guarded Krait-entry bypass patch to the iPhone 5 iOS 10 kernelcache."""

import argparse
import hashlib
import json
import struct
from pathlib import Path

from inspect_kernelcache import inspect_macho

CPU_TYPE_ARM = 12
CPU_SUBTYPE_ARM_V7S = 11
MH_EXECUTE = 2
EXPECTED_SOURCE_SHA256 = "bbc90ec2bd9ce1cc43c6a98b47d39348d63443b5d6c22293f23a1f43bebe4b46"
KERNEL_VM_BASE = 0x80001000
ENTRY = 0x80007084
PATCH_ADDRESS = 0x80007378
PATCH_ORIGINAL = 0xEE7FBF70  # MRC p15, op1=3, r11, c15, c0, opc2=3
PATCH_TARGET = 0x8000744C
TARGET_WORD = 0xF57FF06F  # ISB SY, immediately after the Apple c15 block


def a32_branch(source: int, target: int) -> int:
    displacement = target - (source + 8)
    if displacement & 3:
        raise ValueError("A32 branch target is not word-aligned")
    immediate = displacement // 4
    if not -(1 << 23) <= immediate < (1 << 23):
        raise ValueError("A32 branch target is out of range")
    return 0xEA000000 | (immediate & 0x00FFFFFF)


def patch(data: bytes, expected_sha256: str | None = EXPECTED_SOURCE_SHA256) -> tuple[bytes, dict]:
    source_sha256 = hashlib.sha256(data).hexdigest()
    if expected_sha256 is not None and source_sha256 != expected_sha256.lower():
        raise ValueError("input SHA-256 does not match the pinned iPhone 5 kernelcache")
    info = inspect_macho(data)
    if (info["cpu_type"], info["cpu_subtype"], info["file_type"], info["entry"]) != (
        CPU_TYPE_ARM, CPU_SUBTYPE_ARM_V7S, MH_EXECUTE, ENTRY,
    ):
        raise ValueError("input is not the expected iPhone 5 ARM V7S kernelcache")

    text = next(
        (s for s in info["segments"] if s["name"] == "__TEXT"),
        None,
    )
    if text is None or not (
        text["vmaddr"] <= PATCH_ADDRESS
        and PATCH_ADDRESS + 4 <= text["vmaddr"] + text["filesize"]
        and text["vmaddr"] <= PATCH_TARGET
        and PATCH_TARGET + 4 <= text["vmaddr"] + text["filesize"]
    ):
        raise ValueError("patch site and continuation are not file-backed __TEXT addresses")

    patch_offset = text["fileoff"] + PATCH_ADDRESS - text["vmaddr"]
    target_offset = text["fileoff"] + PATCH_TARGET - text["vmaddr"]
    observed, = struct.unpack_from("<I", data, patch_offset)
    target_word, = struct.unpack_from("<I", data, target_offset)
    if observed != PATCH_ORIGINAL:
        raise ValueError(f"unexpected instruction at patch site: 0x{observed:08x}")
    if target_word != TARGET_WORD:
        raise ValueError(f"unexpected continuation instruction: 0x{target_word:08x}")

    replacement = a32_branch(PATCH_ADDRESS, PATCH_TARGET)
    result = bytearray(data)
    struct.pack_into("<I", result, patch_offset, replacement)
    result = bytes(result)
    return result, {
        "source_sha256": source_sha256,
        "patched_sha256": hashlib.sha256(result).hexdigest(),
        "patch_vm_address": hex(PATCH_ADDRESS),
        "patch_file_offset": hex(patch_offset),
        "original_instruction": hex(observed),
        "replacement_instruction": hex(replacement),
        "continuation_vm_address": hex(PATCH_TARGET),
        "continuation_instruction": hex(target_word),
        "bypassed_range": f"{hex(PATCH_ADDRESS)}..{hex(PATCH_TARGET - 4)}",
        "entry": hex(info["entry"]),
        "patch_hypothesis": "skip iPhone 5 Apple p15,c15 CPU setup on Krait; generic XNU setup continues at ISB SY",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("macho", type=Path)
    parser.add_argument("-o", "--output", type=Path, required=True)
    parser.add_argument("--expect-sha256", default=EXPECTED_SOURCE_SHA256)
    args = parser.parse_args()
    if args.macho.resolve() == args.output.resolve():
        parser.error("use a different output path for the patched kernelcache")
    try:
        result, report = patch(args.macho.read_bytes(), args.expect_sha256)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_bytes(result)
    except (OSError, ValueError, struct.error) as error:
        parser.exit(1, f"patch_aries_kernelcache: {error}\n")
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
