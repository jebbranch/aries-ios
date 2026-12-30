#!/usr/bin/env python3
"""Replay pinned startup input handling and enumerate bounded direct panic sites.

Runs only on the host. The emulator supplies synthetic memory, registers, and
enabled VFP; it does not model Krait MMU/cache, clock hardware, or exception
delivery. CFG edges include both sides of conditionals and do not enter callees.
"""

import argparse
import json
from pathlib import Path
import re
import struct

from capstone import CS_ARCH_ARM, CS_MODE_LITTLE_ENDIAN, CS_MODE_THUMB, Cs
from capstone.arm import ARM_REG_PC

from flatten_iphone_kernelcache import flatten
from patch_aries_kernelcache import EXPECTED_SOURCE_SHA256

PANIC_TARGETS = (0x80026D80, 0x80027096, 0x8002712A)
CONDITIONAL_BRANCHES = {
    "beq", "bne", "bcs", "bhs", "bcc", "blo", "bmi", "bpl", "bvs", "bvc",
    "bhi", "bls", "bge", "blt", "bgt", "ble", "cbz", "cbnz",
}
PANIC_FORMATS = {
    0x800D83E6: 0x80398012,
    0x800D87BC: 0x80397FD1,
    0x800D87CA: 0x803983E5,
    0x800D87D8: 0x803CFA09,
    0x800D87F0: 0x803CD31C,
    0x800D880E: 0x803CD355,
}


def thumb_cfg(code: bytes, base: int, entry: int, end: int,
              noreturn=PANIC_TARGETS) -> dict:
    """Follow direct edges, skipping literal pools; retain unresolved exits."""
    if entry & 1 or end & 1 or not base <= entry < end <= base + len(code):
        raise ValueError("CFG bounds must be aligned and covered by input bytes")
    decoder = Cs(CS_ARCH_ARM, CS_MODE_THUMB | CS_MODE_LITTLE_ENDIAN)
    decoder.detail = True
    pending, seen, states, calls, exits = [(entry, 0)], {}, set(), {}, []
    while pending:
        address, it_slots = pending.pop()
        while entry <= address < end and (address, it_slots) not in states:
            states.add((address, it_slots))
            item = next(decoder.disasm(code[address - base:min(address + 4, end) - base],
                                       address, count=1), None)
            if item is None:
                exits.append({"address": hex(address), "reason": "undecodable"})
                break
            seen[address] = item
            # A fresh single-instruction disassembly loses Thumb IT state.
            # Keep both the executed and skipped paths for predicated control
            # transfers; otherwise IT; BX/POP/LDM PC would hide fallthrough.
            predicated = it_slots > 0
            it_slots = max(0, it_slots - 1)
            targets = re.findall(r"#0x([0-9a-f]+)", item.op_str)
            target = int(targets[-1], 16) if targets else None
            mnemonic = item.mnemonic.removesuffix(".w")
            if mnemonic.startswith("it") and set(mnemonic[1:]) <= {"t", "e"}:
                it_slots = len(mnemonic) - 1
            if mnemonic in ("bl", "blx"):
                calls[address] = {"address": hex(address),
                                  "target": hex(target) if target is not None else item.op_str,
                                  "bytes": item.bytes.hex()}
                if target in noreturn and not predicated:
                    break
            elif mnemonic == "b" or mnemonic in CONDITIONAL_BRANCHES:
                if target is None:
                    exits.append({"address": hex(address), "reason": "unresolved branch"})
                    break
                if entry <= target < end:
                    pending.append((target, 0))
                else:
                    exits.append({"address": hex(address), "reason": "branch outside bounds",
                                  "target": hex(target)})
                if mnemonic == "b" and not predicated:
                    break
            elif mnemonic in ("tbb", "tbh", "bx") or ARM_REG_PC in item.regs_access()[1]:
                exit_record = {"address": hex(address), "reason": "indirect or return",
                               "instruction": item.mnemonic + " " + item.op_str}
                if predicated:
                    exit_record["conditional"] = True
                exits.append(exit_record)
                if not predicated:
                    break
            next_address = address + item.size
            if next_address == end:
                exits.append({"address": hex(address), "reason": "fallthrough outside bounds",
                              "target": hex(end)})
                break
            address = next_address
    return {
        "scope": [hex(entry), hex(end)],
        "instruction_addresses": [hex(address) for address in sorted(seen)],
        "calls": [calls[address] for address in sorted(calls)],
        "exits": exits,
    }


def emulate_inputs(flat: bytes) -> dict:
    # Lazy import keeps the static CFG utility usable without Unicorn.
    from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_CODE
    from unicorn.arm_const import (UC_ARM_REG_CPSR, UC_ARM_REG_C1_C0_2,
                                   UC_ARM_REG_FPEXC, UC_ARM_REG_SP, UC_ARM_REG_LR,
                                   UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2,
                                   UC_ARM_REG_PC)

    def machine():
        uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        uc.mem_map(0x80000000, 0x1400000)
        uc.mem_write(0x80001000, flat)
        uc.mem_map(0x82000000, 0x20000)
        uc.reg_write(UC_ARM_REG_CPSR, 0xD3)
        uc.reg_write(UC_ARM_REG_C1_C0_2, 0xF << 20)
        uc.reg_write(UC_ARM_REG_FPEXC, 1 << 30)
        return uc

    def invoke(uc, entry, r0, r1=0):
        result = {}
        uc.reg_write(UC_ARM_REG_SP, 0x82010000)
        uc.reg_write(UC_ARM_REG_LR, 0x82001001)
        uc.reg_write(UC_ARM_REG_R0, r0)
        uc.reg_write(UC_ARM_REG_R1, r1)

        def stop(machine, address, size, data):
            result.update(stop="return" if address == 0x82001000 else "panic",
                          pc=hex(address),
                          registers={name: f"0x{machine.reg_read(reg):08x}" for name, reg in (
                              ("r0", UC_ARM_REG_R0), ("r1", UC_ARM_REG_R1),
                              ("r2", UC_ARM_REG_R2), ("lr", UC_ARM_REG_LR))})
            machine.emu_stop()

        hooks = [uc.hook_add(UC_HOOK_CODE, stop, begin=address, end=address)
                 for address in (0x82001000, *PANIC_TARGETS)]
        try:
            uc.emu_start(entry | 1, 0, count=500_000)
        finally:
            for hook in hooks:
                uc.hook_del(hook)
        if not result:
            raise ValueError(f"bounded emulation did not stop at return/panic: {uc.reg_read(UC_ARM_REG_PC):#x}")
        return result

    uc = machine()
    # Same initialized words as the carrier; the remaining boot_args are zero.
    uc.mem_write(0x82010000, struct.pack("<5I", 0, 0x80000000, 0x84000000,
                                       0x03000000, 0x85400000))
    platform = invoke(uc, 0x8036ED06, 0, 0x82010000)
    frequency = struct.unpack("<I", uc.mem_read(0x80456AA4, 4))[0]
    initialized = struct.unpack("<I", uc.mem_read(0x80454AA8, 4))[0]
    uc.mem_write(0x82011000, struct.pack("<II", frequency, 1))
    callback = invoke(uc, 0x800DE7D0, 0x82011000)
    if (platform["stop"], frequency, initialized, callback["stop"],
        callback["registers"]["r1"], callback["registers"]["r2"], callback["registers"]["lr"]) != (
        "return", 0, 1, "panic", "0x00000000", "0x00000001", "0x800de88b",
    ):
        raise ValueError("pinned null-tree behavior differs from the frozen offline model")

    cases = []
    for numerator, denominator in ((0, 1), (1, 0), (5, 5), (2, 3), (1, 1),
                                    (100000, 1), (24000000, 1), (4, 4)):
        model = machine()
        model.mem_write(0x82011000, struct.pack("<II", numerator, denominator))
        outcome = invoke(model, 0x800DE7D0, 0x82011000)
        expected = "return" if 1 <= denominator <= 4 and numerator >= denominator else "panic"
        if outcome["stop"] != expected:
            raise ValueError("timebase guard failed a synthetic boundary case")
        cases.append({"synthetic_numerator": numerator, "synthetic_denominator": denominator,
                      **outcome})
    return {"platform_with_null_tree": platform, "platform_initialized": initialized,
            "clock_numerator_after_platform": frequency, "callback_from_zero_field": callback,
            "synthetic_guard_cases": cases}


def audit(macho: bytes) -> dict:
    flat, metadata = flatten(macho, EXPECTED_SOURCE_SHA256)
    base = int(metadata["load_base"], 16)
    cfg = thumb_cfg(flat, base, 0x800D6150, 0x800D88A0)
    panics = []
    for call in cfg["calls"]:
        if call["target"] not in {hex(target) for target in PANIC_TARGETS}:
            continue
        address = int(call["address"], 16)
        fmt = PANIC_FORMATS.get(address)
        panics.append({**call, "format_address": hex(fmt) if fmt else None,
                       "format": flat[fmt - base:fmt - base + 512].split(b"\0", 1)[0].decode("ascii")
                       if fmt else None})
    if {int(call["address"], 16) for call in panics} != set(PANIC_FORMATS):
        raise ValueError("pinned arm_init direct panic sites differ from the frozen six-call set")
    return {"source_sha256": metadata["source_sha256"],
            "scope": "pinned arm_init direct CFG; conditional edges are possibilities, not observed paths",
            "emulation": emulate_inputs(flat), "arm_init_direct_panics": panics,
            "cfg": cfg,
            "limitations": ["synthetic registers and memory, VFP explicitly enabled",
                            "no Krait MMU/cache, timer, interrupt, or exception-delivery model",
                            "CFG does not enter callees; indirect branches remain explicit exits",
                            "synthetic accepted frequencies do not establish an Aries clock frequency"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("macho", type=Path)
    args = parser.parse_args()
    print(json.dumps(audit(args.macho.read_bytes()), indent=2))


if __name__ == "__main__":
    main()
