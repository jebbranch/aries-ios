#!/usr/bin/env python3
"""Replay the pinned clock-input contract using synthetic Apple device trees.

This host-only audit emits JSON, never a boot image or device-tree file. All
addresses and frequencies supplied by the fixtures are synthetic software-test
inputs. They do not describe Aries hardware or authorize any MMIO access.
"""

import argparse
from dataclasses import dataclass
import json
from math import gcd
from pathlib import Path
import struct

from flatten_iphone_kernelcache import flatten
from patch_aries_kernelcache import EXPECTED_SOURCE_SHA256


PLATFORM_ENTRY = 0x8036ED06
TIMEBASE_ENTRY = 0x800DE7D0
PANIC_ENTRIES = (0x80026D80, 0x80027096, 0x8002712A)
CLOCK_INFO = 0x80456A80
RTCLOCK_POINTER = 0x803D20B4
RTCLOCK_DATA = 0x803EA2B8
SYNTHETIC_ARGS = 0x82010000
SYNTHETIC_TREE = 0x82012000
SYNTHETIC_RETURN = 0x82001000
SYNTHETIC_SOC_BASE = 0x12300000
SYNTHETIC_SOC_TYPE = b"aries-synthetic-io\0"
FREQUENCY_PROPERTIES = ("timebase-frequency", "bus-frequency", "clock-frequency")
CASES = ("null", "root-only", "arm-io-without-cpu", "cpu-without-frequencies",
         "complete-three-frequencies")
MAX_ADT_BYTES = 0x10000


@dataclass(frozen=True)
class SyntheticNode:
    name: str
    properties: tuple[tuple[str, bytes], ...] = ()
    children: tuple["SyntheticNode", ...] = ()


@dataclass(frozen=True)
class SyntheticFrequencies:
    timebase_hz: int = 6_750_000
    bus_hz: int = 100_000_000
    cpu_hz: int = 400_000_000

    def properties(self) -> tuple[tuple[str, bytes], ...]:
        values = (self.timebase_hz, self.bus_hz, self.cpu_hz)
        if any(type(value) is not int or not 1 <= value <= 0xFFFFFFFF for value in values):
            raise ValueError("synthetic frequencies must be nonzero unsigned LE32 values")
        return tuple((name, struct.pack("<I", value))
                     for name, value in zip(FREQUENCY_PROPERTIES, values))


def encode_synthetic_adt(root: SyntheticNode) -> bytes:
    """Encode only the small, unflagged ADT subset used by these fixtures."""
    def emit(node: SyntheticNode, depth: int) -> bytes:
        if depth > 16:
            raise ValueError("synthetic ADT nesting exceeds the audit bound")
        try:
            node_name = node.name.encode("ascii")
        except UnicodeEncodeError as error:
            raise ValueError("synthetic node names must be ASCII") from error
        if not node_name or b"\0" in node_name or len(node_name) > 31:
            raise ValueError("synthetic node name must contain 1..31 non-NUL ASCII bytes")
        properties = (("name", node_name + b"\0"), *node.properties)
        if len({name for name, _ in properties}) != len(properties):
            raise ValueError("duplicate synthetic ADT property")
        result = bytearray(struct.pack("<II", len(properties), len(node.children)))
        for name, value in properties:
            try:
                key = name.encode("ascii")
            except UnicodeEncodeError as error:
                raise ValueError("synthetic property names must be ASCII") from error
            if not key or len(key) > 31 or b"\0" in key or not isinstance(value, bytes):
                raise ValueError("invalid synthetic ADT property")
            result += key.ljust(32, b"\0") + struct.pack("<I", len(value))
            result += value + bytes(-len(value) % 4)
        for child in node.children:
            result += emit(child, depth + 1)
        if len(result) > MAX_ADT_BYTES:
            raise ValueError("synthetic ADT exceeds the audit bound")
        return bytes(result)

    return emit(root, 0)


def decode_synthetic_adt(blob: bytes) -> SyntheticNode:
    """Strict bounded decoder for audit fixtures, not a general firmware parser."""
    if len(blob) > MAX_ADT_BYTES:
        raise ValueError("synthetic ADT exceeds the audit bound")
    nodes = 0

    def read(offset: int, depth: int) -> tuple[SyntheticNode, int]:
        nonlocal nodes
        nodes += 1
        if depth > 16 or nodes > 128 or offset + 8 > len(blob):
            raise ValueError("invalid or truncated synthetic ADT node")
        count, children = struct.unpack_from("<II", blob, offset)
        offset += 8
        if not 1 <= count <= 128 or children > 128:
            raise ValueError("invalid synthetic ADT counts")
        properties = []
        names = set()
        for _ in range(count):
            if offset + 36 > len(blob):
                raise ValueError("truncated synthetic ADT property")
            raw_name = blob[offset:offset + 32]
            size, = struct.unpack_from("<I", blob, offset + 32)
            terminator = raw_name.find(b"\0")
            if terminator <= 0 or any(raw_name[terminator:]) or size & 0x80000000:
                raise ValueError("invalid synthetic ADT name or flagged length")
            try:
                name = raw_name[:terminator].decode("ascii")
            except UnicodeDecodeError as error:
                raise ValueError("synthetic property name is not ASCII") from error
            if name in names:
                raise ValueError("duplicate synthetic ADT property")
            names.add(name)
            offset += 36
            end = offset + size
            padded_end = (end + 3) & ~3
            if padded_end > len(blob) or any(blob[end:padded_end]):
                raise ValueError("truncated value or nonzero synthetic ADT padding")
            properties.append((name, blob[offset:end]))
            offset = padded_end
        if properties[0][0] != "name":
            raise ValueError("synthetic fixture must put the node name first")
        value = properties.pop(0)[1]
        if not 2 <= len(value) <= 32 or value[-1:] != b"\0" or b"\0" in value[:-1]:
            raise ValueError("invalid synthetic node-name string")
        try:
            name = value[:-1].decode("ascii")
        except UnicodeDecodeError as error:
            raise ValueError("synthetic node name is not ASCII") from error
        child_nodes = []
        for _ in range(children):
            child, offset = read(offset, depth + 1)
            child_nodes.append(child)
        return SyntheticNode(name, tuple(properties), tuple(child_nodes)), offset

    root, end = read(0, 0)
    if end != len(blob):
        raise ValueError("trailing bytes after synthetic ADT")
    return root


def validate_synthetic_contract(root: SyntheticNode, *, require_frequencies: bool = False) -> None:
    """Reject malformed fixture fields before the original unchecked readers."""
    if root.name != "device-tree":
        raise ValueError("synthetic root must be named device-tree")
    found_arm_io = found_cpu = False

    def walk(node: SyntheticNode) -> None:
        nonlocal found_arm_io, found_cpu
        properties = dict(node.properties)
        if len(properties) != len(node.properties):
            raise ValueError("duplicate synthetic ADT property")
        if node.name == "arm-io":
            if found_arm_io:
                raise ValueError("synthetic fixture must have only one arm-io node")
            found_arm_io = True
            if properties.get("device_type") != SYNTHETIC_SOC_TYPE:
                raise ValueError("arm-io must declare the audit's synthetic device_type")
            ranges = properties.get("ranges", b"")
            if len(ranges) != 12:
                raise ValueError("synthetic ranges must contain three LE32 cells")
            child, parent, size = struct.unpack("<III", ranges)
            if parent != SYNTHETIC_SOC_BASE or not size or max(child, parent) + size > 1 << 32:
                raise ValueError("invalid synthetic ranges; no hardware range is accepted")
        if properties.get("device_type") == b"cpu\0":
            if found_cpu:
                raise ValueError("synthetic fixture must have only one matching CPU")
            found_cpu = True
            for name in FREQUENCY_PROPERTIES:
                value = properties.get(name)
                if value is None and not require_frequencies:
                    continue
                if value is None or len(value) != 4 or struct.unpack("<I", value)[0] == 0:
                    raise ValueError(f"{name} must be a nonzero four-byte LE32 value")
        for child in node.children:
            walk(child)

    walk(root)
    if require_frequencies and not (found_arm_io and found_cpu):
        raise ValueError("complete synthetic contract requires arm-io and CPU nodes")
    # Also check wire-level constraints, including canonical property names.
    if decode_synthetic_adt(encode_synthetic_adt(root)) != root:
        raise ValueError("synthetic ADT did not round-trip")


def synthetic_tree(case: str, frequencies: SyntheticFrequencies = SyntheticFrequencies()):
    if case not in CASES:
        raise ValueError("unknown synthetic clock-contract case")
    if case == "null":
        return None
    children = []
    if case != "root-only":
        children.append(SyntheticNode("arm-io", (
            ("device_type", SYNTHETIC_SOC_TYPE),
            ("ranges", struct.pack("<III", 0, SYNTHETIC_SOC_BASE, 0x1000)),
        )))
    if case in ("cpu-without-frequencies", "complete-three-frequencies"):
        properties = (("device_type", b"cpu\0"),)
        if case == "complete-three-frequencies":
            properties += frequencies.properties()
        children.append(SyntheticNode("cpus", children=(SyntheticNode("cpu0", properties),)))
    root = SyntheticNode("device-tree", children=tuple(children))
    validate_synthetic_contract(root, require_frequencies=case == "complete-three-frequencies")
    return root


def _machine(flat: bytes):
    # Pure codec tests and module import need neither Unicorn nor firmware.
    from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB
    from unicorn.arm_const import UC_ARM_REG_CPSR, UC_ARM_REG_C1_C0_2, UC_ARM_REG_FPEXC
    uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
    uc.mem_map(0x80000000, 0x1400000)
    uc.mem_write(0x80001000, flat)
    uc.mem_map(0x82000000, 0x20000)
    uc.reg_write(UC_ARM_REG_CPSR, 0xD3)
    uc.reg_write(UC_ARM_REG_C1_C0_2, 0xF << 20)
    uc.reg_write(UC_ARM_REG_FPEXC, 1 << 30)
    return uc


def _invoke(uc, entry: int, r0: int, r1: int = 0) -> dict:
    from unicorn import UC_HOOK_CODE
    from unicorn.arm_const import (UC_ARM_REG_SP, UC_ARM_REG_LR, UC_ARM_REG_PC,
                                   UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2)
    uc.reg_write(UC_ARM_REG_SP, SYNTHETIC_ARGS)
    uc.reg_write(UC_ARM_REG_LR, SYNTHETIC_RETURN | 1)
    uc.reg_write(UC_ARM_REG_R0, r0)
    uc.reg_write(UC_ARM_REG_R1, r1)
    result = {}

    def stop(machine, address, size, data):
        result.update(stop="return" if address == SYNTHETIC_RETURN else "panic", pc=hex(address),
                      registers={name: f"0x{machine.reg_read(register):08x}" for name, register in (
                          ("r0", UC_ARM_REG_R0), ("r1", UC_ARM_REG_R1),
                          ("r2", UC_ARM_REG_R2), ("lr", UC_ARM_REG_LR))})
        machine.emu_stop()

    hooks = [uc.hook_add(UC_HOOK_CODE, stop, begin=address, end=address)
             for address in (SYNTHETIC_RETURN, *PANIC_ENTRIES)]
    try:
        uc.emu_start(entry | 1, 0, count=500_000)
    finally:
        for hook in hooks:
            uc.hook_del(hook)
    if not result:
        raise ValueError(f"bounded synthetic replay did not stop: {uc.reg_read(UC_ARM_REG_PC):#x}")
    return result


def _timebase(uc, numerator: int, denominator: int) -> dict:
    uc.mem_write(0x82011000, struct.pack("<II", numerator, denominator))
    result = _invoke(uc, TIMEBASE_ENTRY, 0x82011000)
    fields = struct.unpack("<4I", uc.mem_read(RTCLOCK_DATA, 16))
    conversion = dict(zip(("sec_divisor", "usec_divisor", "ns_numerator", "ns_denominator"), fields))
    valid = 1 <= denominator <= 4 and numerator >= denominator
    if result["stop"] != ("return" if valid else "panic"):
        raise ValueError("original timebase guard differs from the synthetic contract")
    if valid:
        factor = gcd(numerator, denominator * 1_000_000_000)
        expected = (numerator // denominator, numerator // denominator // 1_000_000,
                    denominator * 1_000_000_000 // factor, numerator // factor)
        if fields != expected:
            raise ValueError("original timebase conversion fields differ from exact synthetic arithmetic")
    return {"synthetic_input": {"numerator": numerator, "denominator": denominator},
            **result, "conversion_fields": conversion if valid else None,
            "usec_divisor_is_zero": conversion["usec_divisor"] == 0 if valid else None,
            "integer_microtime_divisor_is_exact": (
                numerator % (denominator * 1_000_000) == 0 if valid else None)}


def audit(macho: bytes) -> dict:
    flat, metadata = flatten(macho, EXPECTED_SOURCE_SHA256)
    base = int(metadata["load_base"], 16)
    if struct.unpack_from("<I", flat, RTCLOCK_POINTER - base)[0] != RTCLOCK_DATA:
        raise ValueError("pinned RTClockData pointer differs from the frozen source")
    expected_clocks = {
        "null": (0, 0, 0, 0), "root-only": (0, 0, 0, 0),
        "arm-io-without-cpu": (100_000_000, 400_000_000, 0, 24_000_000),
        "cpu-without-frequencies": (0, 0, 24_000_000, 24_000_000),
        "complete-three-frequencies": (100_000_000, 400_000_000, 6_750_000, 6_750_000),
    }
    cases = []
    for case in CASES:
        uc = _machine(flat)
        tree = synthetic_tree(case)
        args = bytearray(0x13C)
        struct.pack_into("<5I", args, 0, 0, 0x80000000, 0x84000000, 0x03000000, 0x85400000)
        if tree is not None:
            blob = encode_synthetic_adt(tree)
            uc.mem_write(SYNTHETIC_TREE, blob)
            struct.pack_into("<II", args, 0x30, SYNTHETIC_TREE, len(blob))
        uc.mem_write(SYNTHETIC_ARGS, bytes(args))
        platform = _invoke(uc, PLATFORM_ENTRY, 0, SYNTHETIC_ARGS)
        values = tuple(struct.unpack("<I", uc.mem_read(CLOCK_INFO + offset, 4))[0]
                       for offset in (0, 4, 8, 0x24))
        if platform["stop"] != "return" or values != expected_clocks[case]:
            raise ValueError(f"pinned platform result differs for synthetic case {case}")
        cases.append({"synthetic_case": case, "platform": platform,
                      "clock_fields": dict(zip(("bus_clock_rate_hz", "cpu_clock_rate_hz",
                                                "dec_clock_rate_hz", "timebase_frequency_hz"), values)),
                      "timebase_callback": _timebase(uc, values[3], 1)})
    helpers = [_timebase(_machine(flat), numerator, denominator)
               for numerator, denominator in ((24_000_000, 1), (6_750_000, 1),
                                               (32_768, 1), (100_000, 1),
                                               (27_000_000, 1), (27_000_000, 4))]
    return {
        "source_sha256": metadata["source_sha256"], "synthetic_only": True,
        "purpose": "host-only software contract audit; no hardware profile or boot candidate",
        "synthetic_soc_base": hex(SYNTHETIC_SOC_BASE),
        "original_entries": {"platform": hex(PLATFORM_ENTRY), "timebase": hex(TIMEBASE_ENTRY)},
        "rtclock_data": hex(RTCLOCK_DATA), "platform_cases": cases,
        "synthetic_conversion_cases": helpers,
        "limitations": [
            "All fixture ranges and frequencies are synthetic; none selects a real Aries clock.",
            "Original code runs with synthetic registers, stack and memory, with VFP enabled.",
            "Only original platform and callback functions are replayed; not complete arm_init.",
            "No Krait MMU/cache, hardware clock, counter, interrupt or exception-delivery model.",
            "Software acceptance and nonzero conversion fields do not establish hardware compatibility.",
            "A zero usec divisor is reported; this audit does not validate all later consumers.",
            "Fractional-MHz sources leave an inexact integer microtime divisor; rational ns fields can still be exact.",
        ],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("macho", type=Path)
    args = parser.parse_args()
    print(json.dumps(audit(args.macho.read_bytes()), indent=2))


if __name__ == "__main__":
    main()
