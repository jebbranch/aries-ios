#!/usr/bin/env python3
"""Produce a stock-only command-panel profile from the pinned local ABOOT.

The output describes statically audited code, not a passed on-device display
test. No firmware bytes are emitted, changed, downloaded, or sent to a device.
"""

import argparse
import hashlib
import json
from pathlib import Path
import struct

from capstone import Cs, CS_ARCH_ARM, CS_MODE_ARM
from build_kernel_display_probe import ABOOT_SHA256, ARIES_COMMAND_MODE, Scanout

LOAD_BASE = 0x88F00000
MBN_HEADER_BYTES = 40
# Selected metadata checks tie the address model to the decoded instruction
# stream. The whole-file digest is required before any profile is produced.
INSTRUCTION_CHECKS = {
    0x88F018B8: ("movw", "r3, #0x1054"),
    0x88F018C0: ("beq", "#0x88f01708"),
    0x88F01730: ("movt", "r2, #0x8910"),
    0x88F15660: ("mov", "r2, #0x2d0"),
    0x88F15670: ("mov", "r2, #0x500"),
    0x88F0C674: ("movw", "r0, #0x123f"),
    0x88F0C68C: ("movt", "ip, #0x8910"),
    0x88F0C6A0: ("str", "ip, [r2, #8]"),
    0x88F0C794: ("str", "r2, [r3, #0xc]"),
    0x88F0B0F0: ("bl", "#0x88f0c79c"),
    0x88F0B10C: ("str", "r2, [r3, #0x90]"),
    0x88F00A1C: ("cmp", "r0, #0x6d"),
    0x88F00A44: ("mov", "r0, #1"),
    0x88F11DC4: ("bl", "#0x88f0196c"),
    0x88F11DE4: ("blx", "r5"),
}


def audit(data: bytes) -> tuple[dict, dict]:
    if len(data) != 4194304 or hashlib.sha256(data).hexdigest() != ABOOT_SHA256:
        raise ValueError("expected the pinned 4 MiB installed Aries ABOOT copy")
    header = struct.unpack_from("<10I", data)
    if header != (5, 3, 0, LOAD_BASE, 0x1208D4, 0x1208D4, 0x890208D4, 0, 0x890208D4, 0):
        raise ValueError("unexpected ABOOT MBN layout")
    decoder = Cs(CS_ARCH_ARM, CS_MODE_ARM)
    checks = []
    for address, expected in INSTRUCTION_CHECKS.items():
        offset = MBN_HEADER_BYTES + address - LOAD_BASE
        instructions = list(decoder.disasm(data[offset:offset + 4], address))
        if len(instructions) != 1 or (instructions[0].mnemonic, instructions[0].op_str) != expected:
            raise ValueError(f"ABOOT display instruction check failed at {address:#x}")
        checks.append({"va": hex(address), "file_offset": hex(offset), "instruction": " ".join(expected)})
    screen = Scanout(
        0x89100000, 2160 * 1280, 720, 1280, 2160, "rgb888",
        "Installed ABOOT fe8d8bb0: Mi-Two branch 0x88f018b8 -> 0x88f01708; "
        "panel setup 0x88f15650; DMA config 0x88f0c640; refresh 0x88f0b0e8. "
        "Static stock-control candidate only; not visually verified. See docs/aries-aboot-display.md.",
        refresh_mode=ARIES_COMMAND_MODE, aboot_sha256=ABOOT_SHA256,
    )
    screen.definitions(())
    return screen.report(), {
        "aboot_sha256": ABOOT_SHA256,
        "partition_bytes": len(data),
        "load_base": hex(LOAD_BASE),
        "mbn_header_bytes": MBN_HEADER_BYTES,
        "image_bytes": header[4],
        "checks": checks,
        "profile": screen.report(),
        "visually_verified": False,
        "xnu_refresh_supported": False,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("aboot", type=Path, help="authorized local copy; never a device path")
    parser.add_argument("--profile-output", type=Path, required=True)
    args = parser.parse_args()
    if args.aboot.resolve() == args.profile_output.resolve():
        parser.error("profile must not replace the ABOOT copy")
    try:
        profile, report = audit(args.aboot.read_bytes())
        args.profile_output.parent.mkdir(parents=True, exist_ok=True)
        args.profile_output.write_text(json.dumps(profile, indent=2, sort_keys=True) + "\n")
    except (OSError, ValueError, struct.error) as error:
        parser.exit(1, f"audit_aries_aboot_display: {error}\n")
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
