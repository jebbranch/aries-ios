#!/usr/bin/env python3
"""Audit the fixed inline-VM candidate on the host, without device access.

The optional image replay uses synthetic CPU/system-register and timer inputs.
It does not emulate Krait MMU permissions, cache coherence or interrupts.
"""
import argparse
from collections import Counter, deque
import ctypes
import hashlib
import json
from pathlib import Path
import struct

from capstone import CS_ARCH_ARM, CS_MODE_ARM, CS_MODE_THUMB, Cs

import aries_bootimg as boot
from build_kernel_entry_probe import make_table_model
from build_kernel_mmu_probe import console_table_entries
import dgt_clock_provider as dgt
from flatten_iphone_kernelcache import flatten
from patch_aries_kernelcache import EXPECTED_SOURCE_SHA256
import vm_bootstrap as vm

BASE = 0x80001000
KNOWN_CP = (
    0x80007800, 0x80007808, 0x80007814, 0x8000781C, 0x80007910,
    0x80007998, 0x800079B0, 0x80007A00, 0x80007A08, 0x80007FF8,
    0x80032254, 0x800322D2, 0x800D056A, 0x800D06FA, 0x800D5654,
    0x800D56C6, 0x800D56DC, 0x800D56E2, 0x800D56EA, 0x800D5744,
    0x800D574C, 0x800D5EDC, 0x800D5EE0, 0x800D63AE, 0x800D63BA,
    0x800D63BE, 0x800D63C2, 0x800D6EDE, 0x800D6EE2, 0x800D6EE6,
    0x800D6EEA, 0x800DA152, 0x800DB0DE, 0x800DB5C2,
)
FORBIDDEN = (0x8000800C, 0x8000803C, 0x80008058, 0x80007FC8)
PANICS = (0x80026D80, 0x80027096, 0x8002712A)
# Fixed 14G61 symbol entries. Observe executed PCs, including the shared PA
# alias, rather than infer execution from BL/BLX operands (which omit tails).
LOG_ENTRIES = {
    "_printf": 0x800310B2,
    "_vprintf": 0x800311B4,
    "_kprintf": 0x8036FD38,
    "_conslog_putc": 0x80031160,
    "__doprnt_log": 0x80030788,
}
MASK32 = 0xFFFFFFFF
EXPECTED_DGT_WRITES = (
    (0x0200A02C, 0), (0x0200A034, 3), (0x0200A030, 0),
    (0x0200A024, MASK32), (0x0200A02C, 1),
)
EXPECTED_DISPLAY_WRITES = ((0x0510000C, 1), (0x04700090, 1))


def audit(macho, image=None, manifest=None):
    flat, metadata = flatten(macho, EXPECTED_SOURCE_SHA256)
    result = {
        "source_sha256": metadata["source_sha256"],
        "scope": "host-only fixed-source audit; no device access",
        "endpoint": "0x800d8710",
        "limitations": [
            "Synthetic MIDR, CLIDR, CCSIDR, DFR0 and debug ID values are model inputs.",
            "CP14/CP15 instructions use same-length NOPs and logged register modeling.",
            "ATS/PAR is synthesized as VA + 0x04000000, not an MMU translation proof.",
            "Shared backing models the linear VA/PA aliases; XN/AP, cache coherence, interrupts and hardware frequency are not modeled.",
            "An equivalent host-only BHS replaces ITTT LO at 0x800d8b98 to avoid Unicorn leaking IT state across return; no such patch is emitted in the image.",
            "Fixed display delay loops are advanced arithmetically; display behavior is not proved by this replay.",
        ],
    }
    if image is None:
        result.update(mode="static", hooks=[dict(address=hex(a), expected=e.hex(),
                                               actual=flat[a-BASE:a-BASE+len(e)].hex())
                                           for a, e, _, _ in vm.PATCHES])
        if any(x["expected"] != x["actual"] for x in result["hooks"]):
            raise ValueError("fixed VM hook bytes changed")
        result["passed"] = True
        return result
    if manifest is None:
        raise ValueError("an image replay requires its JSON manifest")
    return replay(flat, image, manifest, result)


def replay(flat, image, manifest, result):
    from unicorn import (Uc, UcError, UC_ARCH_ARM, UC_MODE_ARM, UC_MODE_THUMB,
                         UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE,
                         UC_HOOK_MEM_INVALID, UC_QUERY_MODE)
    from unicorn import arm_const as arm

    image_sha = hashlib.sha256(image).hexdigest()
    if manifest["image_sha256"] != image_sha:
        raise ValueError("image SHA-256 differs from its manifest")
    inspected = boot.inspect(image)
    if vm.MARKER not in inspected["cmdline"].split():
        raise ValueError("image is not the bounded VM candidate")
    kernel = image[boot.PAGE_SIZE:boot.PAGE_SIZE + inspected["kernel_size"]]
    offset = int(manifest["ios_kernel_source_pa"], 16) - 0x80208000
    payload = kernel[offset:]
    if len(payload) != vm.VA + 0x1000 - BASE:
        raise ValueError("unexpected VM payload extent")
    uc = Uc(UC_ARCH_ARM, UC_MODE_ARM)
    # Linear aliases share actual host backing, including boot/page-table writes.
    backing = ctypes.create_string_buffer(0x03000000)
    pointer = ctypes.addressof(backing)
    uc.mem_map_ptr(0x80000000, len(backing), 7, pointer)
    uc.mem_map_ptr(0x84000000, len(backing), 7, pointer)
    uc.mem_map(0x90000000, 0x2A3000)
    uc.mem_map(0x02000000, 0x100000)
    uc.mem_map(0x04700000, 0x1000)
    uc.mem_map(0x05100000, 0x1000)
    uc.mem_map(0xFFFF0000, 0x1000)
    uc.mem_write(0x80000000, kernel[:0x1000])
    uc.mem_write(BASE, payload)
    uc.mem_write(0xFFFF0000, payload[0x3000:0x4000])
    args = struct.pack("<5I", 0, 0x80000000, 0x84000000, 0x03000000, 0x85400000)
    uc.mem_write(0x80000800, args + bytes(0x13C-len(args)))
    initial_sections = make_table_model(0x80000000, 0x84000000, 0x03000000, 0x84007084)
    initial_sections.update(console_table_entries(True))
    initial_sections.update(dgt.TABLE_ENTRIES)
    for slot, value in initial_sections.items():
        uc.mem_write(0x81400000 + slot*4, struct.pack("<I", value))
    uc.mem_write(0x814093C0, struct.pack("<I", 0x84004412))
    uc.reg_write(arm.UC_ARM_REG_CPSR, 0x60000193)
    uc.reg_write(arm.UC_ARM_REG_C1_C0_2, 0xF << 20)
    uc.reg_write(arm.UC_ARM_REG_FPEXC, 1 << 30)
    uc.reg_write(arm.UC_ARM_REG_SP, 0x803E1FF0)
    uc.reg_write(arm.UC_ARM_REG_LR, 0x82001001)
    uc.reg_write(arm.UC_ARM_REG_R0, 0x80000800)
    cpvalues = {
        ("p15", "0", "c13", "c0", "3"): 0,
        ("p15", "0", "c0", "c0", "0"): 0x511F06F0,
        ("p15", "0", "c0", "c0", "5"): 0,
        ("p15", "0", "c2", "c0", "0"): 0x8540006A,
        ("p15", "0", "c2", "c0", "1"): 0x8540006A,
        ("p15", "0", "c2", "c0", "2"): 2,
        ("p15", "0", "c1", "c0", "0"): 0x30003C05,
        ("p15", "0", "c10", "c2", "0"): 0x1F08022A,
        ("p15", "0", "c10", "c2", "1"): 0x01210121,
        ("p15", "1", "c0", "c0", "1"): 0x0A200023,
        ("p15", "1", "c0", "c0", "0"): 0xF00FE01A,
        ("p15", "0", "c0", "c1", "2"): 0,
        ("p14", "0", "c0", "c0", "0"): 0,
    }
    initial_cpvalues = {":".join(k): hex(v) for k, v in cpvalues.items()}
    regs = {f"r{i}": getattr(arm, f"UC_ARM_REG_R{i}") for i in range(13)}
    regs.update(sp=arm.UC_ARM_REG_SP, lr=arm.UC_ARM_REG_LR,
                pc=arm.UC_ARM_REG_PC, ip=arm.UC_ARM_REG_R12,
                fp=arm.UC_ARM_REG_R11, sl=arm.UC_ARM_REG_R10, sb=arm.UC_ARM_REG_R9)
    decoders = {False: Cs(CS_ARCH_ARM, CS_MODE_ARM), True: Cs(CS_ARCH_ARM, CS_MODE_THUMB)}
    cpinst, decoded = {}, {}
    candidates = [(a, a >= 0x80010000) for a in KNOWN_CP]
    # Appended executable code has known A32 entry ranges and literal pools;
    # CP-register encodings in these ranges are installed only as encountered.
    for page in (dgt.VA, vm.VA):
        for start, end in ((0, 0x400), (0x400, 0x700), (0x700, 0xA00)):
            candidates.extend((i.address, False) for i in decoders[False].disasm(
                bytes(uc.mem_read(page+start, end-start)), page+start)
                              if i.mnemonic in ("mrc", "mcr"))
    for address, thumb in candidates:
        item = next(decoders[thumb].disasm(bytes(uc.mem_read(address, 4)), address, count=1), None)
        if item is None or item.mnemonic not in ("mrc", "mcr"):
            raise ValueError(f"known CP instruction changed at {address:#x}")
        cpinst[address] = item
        uc.mem_write(address, bytes.fromhex("aff30080") if thumb else bytes.fromhex("0000a0e1"))
    if bytes(uc.mem_read(0x800D8B98, 2)) != bytes.fromhex("3ebf"):
        raise ValueError("host-only IT model workaround guard failed")
    uc.mem_write(0x800D8B98, bytes.fromhex("03d2"))
    # Record the model-mutated bytes before execution to detect runtime writes.
    initial_pages = bytes(uc.mem_read(dgt.VA, 0x2000))
    queues = {0x0208A028: deque(v for x in (1000, 1020, 6020, 6751020) for v in (x, x)),
              0x0200A028: deque((1020, 6020))}
    mmio_values = {0x0200A088: 0}
    trace = deque(maxlen=100)
    counts = Counter()
    cp_trace, calls, mmio, page_writes, delays, stops, checkpoints = [], [], [], [], [], [], []
    high_writes, unexpected_mmio = [], []
    transparent_snapshots = {}
    transparent_checks = []
    log_entries = {address + alias: name for name, address in LOG_ENTRIES.items()
                   for alias in (0, 0x04000000)}
    log_hits = []
    steps = 0

    def u32(address):
        return struct.unpack("<I", uc.mem_read(address, 4))[0]

    def code(machine, address, size, data):
        nonlocal steps
        steps += 1
        counts[address] += 1
        if address in log_entries and len(log_hits) < 64:
            log_hits.append({"name": log_entries[address], "pc": hex(address),
                             "lr": hex(machine.reg_read(regs["lr"])),
                             "sp": hex(machine.reg_read(regs["sp"])),
                             "cpsr": hex(machine.reg_read(arm.UC_ARM_REG_CPSR)),
                             "r0_r3": [hex(machine.reg_read(regs[f"r{i}"])) for i in range(4)]})
        thumb = bool(machine.query(UC_QUERY_MODE) & UC_MODE_THUMB)
        if address not in decoded:
            decoded[address] = cpinst.get(address) or next(decoders[thumb].disasm(
                bytes(machine.mem_read(address, size)), address, count=1), None)
        item = decoded[address]
        if item is None:
            stops.append({"reason": "undecodable", "pc": hex(address)})
            machine.emu_stop()
            return
        line = f"{address:08x}: {item.mnemonic} {item.op_str}"
        trace.append(line)
        for start, end, name, low_word in (
                (0x800D6424, 0x800D642C, "original helper continuation", 0xCB0A),
                (0x800D73F4, 0x800D73F8, "VM prebuild", 0xED14)):
            if address == start:
                transparent_snapshots[name] = {
                    "gpr": [machine.reg_read(regs[f"r{i}"]) for i in range(13)],
                    "sp": machine.reg_read(regs["sp"]), "lr": machine.reg_read(regs["lr"]),
                    "apsr": machine.reg_read(arm.UC_ARM_REG_CPSR) & 0xF8000000,
                    "d": [machine.reg_read(getattr(arm, f"UC_ARM_REG_D{i}")) for i in range(32)],
                }
            if address == end and name in transparent_snapshots:
                before = transparent_snapshots[name]
                actual = [machine.reg_read(regs[f"r{i}"]) for i in range(13)]
                expected = list(before["gpr"])
                expected[0] = (0x002B0000 if start == 0x800D6424 else 0) | low_word
                checks = {"gpr": actual == expected,
                          "sp": machine.reg_read(regs["sp"]) == before["sp"],
                          "lr": machine.reg_read(regs["lr"]) == before["lr"],
                          "apsr": machine.reg_read(arm.UC_ARM_REG_CPSR) & 0xF8000000 == before["apsr"],
                          "d0_d31": [machine.reg_read(getattr(arm, f"UC_ARM_REG_D{i}")) for i in range(32)] == before["d"]}
                transparent_checks.append({"name": name, "checks": checks, "gpr_mismatches": [{"register": f"r{i}", "expected": hex(b), "actual": hex(a)} for i, (a, b) in enumerate(zip(actual, expected)) if a != b]})
        if address in FORBIDDEN or address in PANICS:
            stops.append({"reason": "forbidden timer or panic", "pc": hex(address)})
            machine.emu_stop()
            return
        if address in (0x800D6424, 0x800D642C, 0x800D6EC2, 0x800D73F4, 0x800D7BD2, 0x800D8710):
            checkpoints.append({"pc": hex(address), "sp": hex(machine.reg_read(regs["sp"]))})
        if address in (vm.VA+0xA00, dgt.VA+0xA00):
            stops.append({"reason": "vm report" if address == vm.VA+0xA00 else "dgt failure report",
                          "pc": hex(address)})
            machine.emu_stop()
            return
        if item.mnemonic in ("bl", "blx"):
            calls.append({"pc": hex(address), "target": item.op_str,
                          "r0_r3": [hex(machine.reg_read(regs[f"r{i}"])) for i in range(4)]})
        if item.mnemonic in ("mrc", "mcr"):
            if address not in cpinst:
                stops.append({"reason": "unmodeled CP instruction", "instruction": line})
                machine.emu_stop()
                return
            op = [x.strip() for x in item.op_str.split(",")]
            key = (op[0], op[1].lstrip("#"), op[3], op[4], op[5].lstrip("#"))
            if "c15" in key or "c14" in key:
                stops.append({"reason": "forbidden platform or architected timer CP access", "instruction": line})
                machine.emu_stop()
                return
            if item.mnemonic == "mcr":
                cpvalues[key] = machine.reg_read(regs[op[2]])
            else:
                if key == ("p15", "0", "c7", "c4", "0"):
                    cpvalues[key] = ((cpvalues[("p15", "0", "c7", "c8", "0")] & 0xFFFFF000)
                                     + 0x04000000) & MASK32
                if key not in cpvalues:
                    stops.append({"reason": "unmodeled CP register", "instruction": line})
                    machine.emu_stop()
                    return
                machine.reg_write(regs[op[2]], cpvalues[key])
            cp_trace.append({"instruction": line, "value": hex(cpvalues[key])})
        # Initial console's two fixed waits have no memory/call side effects.
        # Derive loop PCs from the actual prefix rather than fixed addresses.
        if not thumb and 0x84000C70 <= address < 0x84000D00 and item.mnemonic == "subs" and item.op_str == "r3, r3, #1":
            branch = next(decoders[False].disasm(bytes(machine.mem_read(address+4, 4)), address+4, count=1), None)
            if branch and branch.mnemonic == "bne" and branch.op_str == f"#0x{address:x}":
                delays.append({"pc": hex(address), "iterations": machine.reg_read(regs["r3"])})
                machine.reg_write(regs["r3"], 0)
                cpsr = machine.reg_read(arm.UC_ARM_REG_CPSR)
                machine.reg_write(arm.UC_ARM_REG_CPSR, (cpsr & 0x0FFFFFFF) | 0x60000000)
                machine.reg_write(regs["pc"], address+8)
        if counts[address] > 200000:
            stops.append({"reason": "loop budget", "pc": hex(address)})
            machine.emu_stop()

    def timer_read(machine, access, address, size, value, data):
        if size != 4:
            raise ValueError("non-word MMIO read")
        if address in queues:
            if not queues[address]:
                raise ValueError(f"extra timer read {address:#x}")
            supplied = queues[address].popleft()
        elif address in mmio_values:
            supplied = mmio_values[address]
        else:
            raise ValueError(f"unmodeled MMIO read {address:#x}")
        machine.mem_write(address, struct.pack("<I", supplied))
        mmio.append({"kind": "read", "address": hex(address), "value": hex(supplied)})

    def unexpected_read(machine, access, address, size, value, data):
        unexpected_mmio.append({"kind": "read", "address": hex(address), "size": size})
        raise ValueError(f"unmodeled display MMIO read {address:#x}")

    def write(machine, access, address, size, value, data):
        if address <= 0x814093C0 < address+size or address <= 0x854093C0 < address+size:
            high_writes.append({"pc": hex(machine.reg_read(regs["pc"])), "address": hex(address), "size": size, "value": hex(value)})
        if dgt.VA <= address < vm.VA+0x1000 or dgt.PA <= address < vm.PA+0x1000:
            page_writes.append({"address": hex(address), "size": size, "value": hex(value)})
        if 0x02000000 <= address < 0x02100000:
            if size != 4:
                raise ValueError("non-word timer write")
            mmio_values[address] = value
            mmio.append({"kind": "write", "address": hex(address), "value": hex(value)})
        elif 0x04700000 <= address < 0x04701000 or 0x05100000 <= address < 0x05101000:
            if size != 4 or (address, value) not in EXPECTED_DISPLAY_WRITES:
                unexpected_mmio.append({"kind": "write", "address": hex(address), "size": size, "value": hex(value)})
                raise ValueError(f"unmodeled display MMIO write {address:#x}")
            mmio.append({"kind": "display refresh write", "address": hex(address), "value": hex(value)})

    def invalid(machine, access, address, size, value, data):
        stops.append({"reason": "unmapped memory", "address": hex(address), "size": size, "access": access})
        return False

    uc.hook_add(UC_HOOK_CODE, code)
    uc.hook_add(UC_HOOK_MEM_READ, timer_read, begin=0x02000000, end=0x020FFFFF)
    uc.hook_add(UC_HOOK_MEM_READ, unexpected_read, begin=0x04700000, end=0x04700FFF)
    uc.hook_add(UC_HOOK_MEM_READ, unexpected_read, begin=0x05100000, end=0x05100FFF)
    uc.hook_add(UC_HOOK_MEM_WRITE, write)
    uc.hook_add(UC_HOOK_MEM_INVALID, invalid)
    try:
        uc.emu_start(0x800D6151, 0, count=3_000_000)
    except (UcError, ValueError) as error:
        stops.append({"reason": "emulation error", "error": str(error)})
    values = {name: u32(dgt.DATA+offset) for name, offset in vm.STATE_FIELDS}
    active_table = cpvalues[("p15", "0", "c2", "c0", "0")] & 0xFFFFC000
    table_va = active_table - 0x04000000
    slot_813 = u32(table_va + 0x813*4)
    result.update(
        mode="image replay", image_sha256=image_sha,
        initial_cp15=initial_cpvalues,
        initial_sections={hex(k): hex(v) for k, v in initial_sections.items()},
        initial_high_vector_pte="0x84004412", steps=steps, stops=stops,
        final_pc=hex(uc.reg_read(regs["pc"])), trace=list(trace), calls=calls,
        log_entry_observations={
            "scope": "Executed entry PCs in this bounded synthetic replay only; not a hardware or all-path absence proof.",
            "counts": {name: {"va": hex(address), "va_hits": counts[address],
                              "pa_alias": hex(address + 0x04000000),
                              "pa_alias_hits": counts[address + 0x04000000]}
                       for name, address in LOG_ENTRIES.items()},
            "first_64_hits": log_hits,
            "hits_truncated": sum(counts[a] for a in log_entries) > len(log_hits),
        },
        cp_accesses=cp_trace, mmio=mmio, accelerated_display_delays=delays,
        checkpoints=checkpoints, transparent_continuations=transparent_checks,
        screen_fields={k: f"0x{v:08x}" for k, v in values.items()},
        undisplayed={hex(o): hex(u32(dgt.DATA+o)) for o in (0xAC, 0xB0, 0xB4, 0xB8)},
        high_vector_runtime_writes=high_writes, provider_runtime_writes=page_writes,
        appended_pages_unchanged=bytes(uc.mem_read(dgt.VA, 0x2000)) == initial_pages,
        active_l1=hex(active_table), provider_l1=hex(slot_813),
        forbidden_entries_executed=[hex(a) for a in FORBIDDEN if counts[a]],
        timer_samples_remaining={hex(a): len(q) for a, q in queues.items()},
    )
    expected = vm.manifest(payload[-0x1000:])["success"]
    timer_writes = [(int(x["address"], 16), int(x["value"], 16)) for x in mmio if x["kind"] == "write"]
    display_writes = [(int(x["address"], 16), int(x["value"], 16)) for x in mmio if x["kind"] == "display refresh write"]
    result["mmio_contract"] = {
        "dgt_write_sequence_exact": timer_writes == list(EXPECTED_DGT_WRITES),
        "display_write_sequence_exact": display_writes == list(EXPECTED_DISPLAY_WRITES),
        "unexpected_accesses": unexpected_mmio,
        "expected_dgt_writes": [{"address": hex(a), "value": hex(v)} for a, v in EXPECTED_DGT_WRITES],
    }
    exact_expected = {name: (int(value, 16) if isinstance(value, str) and value.startswith("0x") else value)
                      for name, value in expected.items() if name in values and name != "AVAIL"}
    result["passed"] = (
        stops == [{"reason": "vm report", "pc": hex(vm.VA+0xA00)}]
        and all(values[name] == value for name, value in exact_expected.items())
        and values["AVAIL"] % 0x1000 == 0
        and 0x8540A000 <= values["AVAIL"] < 0x87000000
        and len(transparent_checks) == 2
        and all(all(c["checks"].values()) for c in transparent_checks)
        and not page_writes and result["appended_pages_unchanged"]
        and not result["forbidden_entries_executed"]
        and result["mmio_contract"]["dgt_write_sequence_exact"]
        and result["mmio_contract"]["display_write_sequence_exact"]
        and not unexpected_mmio
        and all(not queue for queue in queues.values())
    )
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("macho", type=Path)
    parser.add_argument("--image", type=Path)
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("-o", "--output", type=Path)
    args = parser.parse_args()
    if args.manifest and not args.image:
        parser.error("--manifest requires --image")
    manifest_path = args.manifest or (args.image.with_suffix(".json") if args.image else None)
    report = audit(args.macho.read_bytes(), args.image.read_bytes() if args.image else None,
                   json.loads(manifest_path.read_text()) if manifest_path else None)
    text = json.dumps(report, indent=2) + "\n"
    if args.output:
        args.output.write_text(text)
    else:
        print(text, end="")
    raise SystemExit(0 if report["passed"] else 1)


if __name__ == "__main__":
    main()
