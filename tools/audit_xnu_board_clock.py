#!/usr/bin/env python3
"""Replay the final board-clock image through original arm_init on the host.

The optional image replay uses synthetic CPU/system-register and timer inputs.
With --exercise-irqs it also models two IRQ17 exception entries and executes the
real original deadline consumer. It does not prove hardware interrupt delivery.
The original callee bodies and original callback installation stores execute,
apart from the image's explicit bounded cpu_machine_idle_init omission.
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
import board_timer as bt
import board_irq as irq
import early_log as elog
from build_kernel_mmu_probe import BOARD_CLOCK_MARKER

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
KNOWN_CP += (0x80002938, 0x80007944, 0x8000803C, 0x80008058,
             0x800D5B26, 0x800D410C, 0x800D873E,
             0x800D5EFE, 0x800D5F6A, 0x800D5FD2, 0x800D6052,
             0x800D608E, 0x800D60B6)
FORBIDDEN = (0x8000800C, 0x80008050, 0x80008070, 0x80007FC8, 0x800DB92A)
PANICS = (0x80026D80, 0x80027096, 0x8002712A)
MASK32 = 0xFFFFFFFF
EXPECTED_DGT_WRITES = (
    (0x0200A02C, 0), (0x0200A034, 3), (0x0200A030, 0),
    (0x0200A024, MASK32), (0x0200A02C, 1),
)
EXPECTED_DISPLAY_WRITES = ((0x0510000C, 1), (0x04700090, 1))


def audit(macho, image=None, manifest=None, exercise_irqs=False):
    flat, metadata = flatten(macho, EXPECTED_SOURCE_SHA256)
    result = {
        "source_sha256": metadata["source_sha256"],
        "scope": "host-only fixed-source audit; no device access",
        "endpoint": f"{irq.PATCHES[1][0]:#010x} via final image interworking hook to {irq.COMPLETE:#010x}",
        "limitations": [
            "Synthetic MIDR, CLIDR, CCSIDR, DFR0 and debug ID values are model inputs.",
            "CP14/CP15 instructions use same-length NOPs and logged register modeling.",
            "ATS/PAR and later aliases use a host short-descriptor page walk; this does not prove hardware translation or permissions.",
            "Shared backing models the linear VA/PA aliases; XN/AP, cache coherence, hardware interrupt routing and hardware frequency are not modeled.",
            "An equivalent host-only BHS replaces ITTT LO at 0x800d8b98 to avoid Unicorn leaking IT state across return; no such patch is emitted in the image.",
            "Fixed display delay loops are advanced arithmetically; display behavior is not proved by this replay.",
            "The image deliberately omits idle/sleep/SMP reset-vector initialization and does not validate complete arm_init.",
            "With --exercise-irqs, stable synthetic timer pairs and explicit banked IRQ entries model delivery; hardware routing is not proved.",
        ],
        "bounded_original_path": {
            "idle_helper": "0x800d5b1c cpu_machine_idle_init(from_boot=1)",
            "idle_global": "0x80456118 gPhysBase=0x84000000",
            "idle_original_contract": "800d5c9a translates gPhysBase as a VA, then 800d5cce ml_io_map maps the result; vector copies would overwrite this candidate's prefix page",
            "idle_zero_input_observation": "runtime VA84000000 L1=0; original pmap lookup returns0; original map would create C0000000 PTE0000001F",
            "entropy_helper": "0x800c7ec6 from original call0x800d8786",
            "entropy_empty_input_observation": "zero DeviceTree reaches panic call800c8158, required64 bytes, supplied0",
            "entropy_panic_format_va": "0x803978f9",
            "entropy_panic_format": flat[0x803978F9-BASE:0x803978F9-BASE+80].split(b"\0", 1)[0].decode("ascii"),
            "scope": "observed integration blockers justify explicit idle omission and stopping before entropy initialization; neither path is validated by the final success",
        },
    }
    if image is None:
        hooks = tuple(dgt.PATCHES) + tuple(vm.PATCHES) + tuple(irq.PATCHES) + (irq.IDLE_SETUP_SKIP,)
        result.update(mode="static", hooks=[dict(address=hex(a), expected=e.hex(),
                                               actual=flat[a-BASE:a-BASE+len(e)].hex())
                                           for a, e, _, _ in hooks])
        if any(x["expected"] != x["actual"] for x in result["hooks"]):
            raise ValueError("fixed board-clock hook bytes changed")
        bt.patch_source_table(flat)
        elog.patch_sink(flat)
        result["passed"] = True
        return result
    if manifest is None:
        raise ValueError("an image replay requires its JSON manifest")
    return replay(flat, image, manifest, result, exercise_irqs)


def replay(flat, image, manifest, result, exercise_irqs=False):
    from unicorn import (Uc, UcError, UC_ARCH_ARM, UC_MODE_ARM, UC_MODE_THUMB,
                         UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE,
                         UC_HOOK_MEM_INVALID, UC_QUERY_MODE)
    from unicorn import arm_const as arm

    image_sha = hashlib.sha256(image).hexdigest()
    if manifest["image_sha256"] != image_sha:
        raise ValueError("image SHA-256 differs from its manifest")
    inspected = boot.inspect(image)
    if BOARD_CLOCK_MARKER not in inspected["cmdline"].split():
        raise ValueError("image is not the board-clock candidate")
    kernel = image[boot.PAGE_SIZE:boot.PAGE_SIZE + inspected["kernel_size"]]
    offset = int(manifest["ios_kernel_source_pa"], 16) - 0x80208000
    payload = kernel[offset:]
    if len(payload) != 0x813FC000 - BASE:
        raise ValueError("unexpected board payload extent")
    skip_address, _, skip_bytes, _ = irq.IDLE_SETUP_SKIP
    if payload[skip_address-BASE:skip_address-BASE+4] != skip_bytes:
        raise ValueError("bounded CPU idle setup omission differs from its guarded patch")
    if payload[0x800D874C-BASE:0x800D876A-BASE] != flat[0x800D874C-BASE:0x800D876A-BASE]:
        raise ValueError("original six callback installation stores were modified")
    original_ranges = ((0x80007FF8, 0x80008140, "clock/decrementer/interrupt dispatchers"),
                       (0x800D5F54, 0x800D6082, "timer_resync_deadlines"))
    for begin, end, name in original_ranges:
        if payload[begin-BASE:end-BASE] != flat[begin-BASE:end-BASE]:
            raise ValueError(f"original {name} bytes were modified")
    result["original_code_ranges_verified"] = [
        {"begin": hex(begin), "end_exclusive": hex(end), "name": name}
        for begin, end, name in original_ranges]
    expected_source_fields = tuple(value for _, _, _, value in bt.SOURCE_FIELDS)
    if struct.unpack_from("<6I", payload, bt.RTCLOCK_DATA+0x20-BASE) != expected_source_fields:
        raise ValueError("original callback source table differs from board contract")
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
    for page in (dgt.VA, vm.VA, bt.VA, irq.VA, elog.VA):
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
    initial_pages = bytes(uc.mem_read(dgt.VA, 0x6000))
    queues = {0x0208A028: deque(v for x in (1000, 1020, 6020, 6751020) for v in (x, x)),
              0x0200A028: deque((1020, 6020))}
    mmio_values = {0x0200A088: 0, 0x02000000: 1, 0x02002000: 1,
                   0x02000080: 0x00020000, 0x02002004: 0xF0,
                   0x02000004: 0, 0x02000100: 0xFFFF, 0x02000200: 0,
                   0x02000300: 0, 0x0200040C: 0xA0A0A0A0,
                   0x02000410: 0xA0A0A0A0, 0x02000C04: 0}
    trace = deque(maxlen=100)
    counts = Counter()
    cp_trace, calls, mmio, page_writes, delays, stops, checkpoints = [], [], [], [], [], [], []
    translations, dynamic_aliases = [], []
    high_writes, unexpected_mmio = [], []
    transparent_snapshots = {}
    transparent_checks = []
    installer_writes, printf_characters = [], []
    live_timer = {"active": False, "raw": 6751020, "global_reads": 0,
                  "local_reads": 0, "delivered": 0, "fired_match": None}
    injected_irqs, irq_returns, consumer_entries = [], [], []
    pending_irq_return = None
    cpu_at_installer = None
    steps = 0

    def u32(address):
        return struct.unpack("<I", uc.mem_read(address, 4))[0]

    def translate(va):
        """Model ARM short descriptors from the actual runtime table bytes.

        Access permissions, domain checking and cache attributes are not modeled.
        Unmapped descriptors produce a PAR fault instead of inventing a PA.
        """
        n = cpvalues[("p15", "0", "c2", "c0", "2")] & 7
        use_one = bool(n and va >= (1 << (32-n)))
        ttbr = cpvalues[("p15", "0", "c2", "c0", "1" if use_one else "0")]
        alignment = 14 if use_one else 14-n
        base = ttbr & ~((1 << alignment)-1)
        index = (va >> 20) if use_one else ((va >> 20) & ((1 << (12-n))-1))
        first = u32(base + index*4)
        record = {"va": hex(va), "ttbr": hex(ttbr), "l1": hex(first)}
        if first & 3 == 2 and not first & (1 << 18):
            pa = (first & 0xFFF00000) | (va & 0xFFFFF)
        elif first & 3 == 1:
            second = u32((first & 0xFFFFFC00) + ((va >> 12) & 0xFF)*4)
            record["l2"] = hex(second)
            if second & 2:
                pa = (second & 0xFFFFF000) | (va & 0xFFF)
            elif second & 3 == 1:
                pa = (second & 0xFFFF0000) | (va & 0xFFFF)
            else:
                pa = None
        else:
            pa = None
        record["pa"] = hex(pa) if pa is not None else None
        translations.append(record)
        return pa

    def code(machine, address, size, data):
        nonlocal steps, cpu_at_installer, pending_irq_return
        steps += 1
        counts[address] += 1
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
        if pending_irq_return and address == pending_irq_return["pc"]:
            before = pending_irq_return
            check = {
                "pc": hex(address),
                "gpr": [machine.reg_read(regs[f"r{i}"]) for i in range(13)] == before["gpr"],
                "sp": machine.reg_read(regs["sp"]) == before["sp"],
                "lr": machine.reg_read(regs["lr"]) == before["lr"],
                "cpsr": machine.reg_read(arm.UC_ARM_REG_CPSR) == before["cpsr"],
                "d0_d31": [machine.reg_read(getattr(arm, f"UC_ARM_REG_D{i}")) for i in range(32)] == before["d"],
            }
            irq_returns.append(check)
            pending_irq_return = None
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
            stop = {"reason": "forbidden timer or panic", "pc": hex(address)}
            if address in PANICS:
                stop["caller_lr"] = hex(machine.reg_read(regs["lr"]))
                stop["r0_r3"] = [hex(machine.reg_read(regs[f"r{i}"])) for i in range(4)]
                try:
                    stop["format"] = bytes(machine.mem_read(machine.reg_read(regs["r0"]), 192)).split(b"\0", 1)[0].decode("ascii")
                except (UcError, UnicodeDecodeError):
                    pass
            stops.append(stop)
            machine.emu_stop()
            return
        if address in (0x800D6424, 0x800D642C, 0x800D6EC2, 0x800D73F4, 0x800D7BD2, 0x800D8710):
            checkpoints.append({"pc": hex(address), "sp": hex(machine.reg_read(regs["sp"]))})
        if address == 0x800D874C:
            cpu_at_installer = machine.reg_read(regs["r0"])
        if address == elog.PUTC:
            printf_characters.append(machine.reg_read(regs["r0"]) & 0xFF)
        if address == irq.COMPLETE:
            if exercise_irqs:
                live_timer["active"] = True
            else:
                stops.append({"reason": "original arm_init final board hook", "pc": hex(address)})
                machine.emu_stop()
                return
        if address == 0x800D5F54:
            cpu = u32(cpvalues[("p15", "0", "c13", "c0", "4")] + 0x59C)
            consumer_entries.append({"pc": hex(address), "cpu_data": hex(cpu),
                                     "deadline_lo": hex(u32(cpu+0x108)),
                                     "deadline_hi": hex(u32(cpu+0x10C)),
                                     "idle_deadline_lo": hex(u32(cpu+0xD8)),
                                     "idle_deadline_hi": hex(u32(cpu+0xDC)),
                                     "flags": hex(u32(cpu+0x110))})
        if (exercise_irqs and irq.COMPLETE <= address < irq.FAIL
                and live_timer["active"] and not pending_irq_return):
            cpsr = machine.reg_read(arm.UC_ARM_REG_CPSR)
            match = mmio_values.get(0x0200A024)
            if (not cpsr & 0x80 and mmio_values[0x02000100] & 0x20000
                    and live_timer["delivered"] < 2 and live_timer["fired_match"] != match):
                pending_irq_return = {
                    "pc": address, "cpsr": cpsr,
                    "gpr": [machine.reg_read(regs[f"r{i}"]) for i in range(13)],
                    "sp": machine.reg_read(regs["sp"]), "lr": machine.reg_read(regs["lr"]),
                    "d": [machine.reg_read(getattr(arm, f"UC_ARM_REG_D{i}")) for i in range(32)],
                }
                live_timer["fired_match"] = match
                live_timer["raw"] = (match + 10) & MASK32
                live_timer["delivered"] += 1
                injected_irqs.append({"interrupted_pc": hex(address), "cpsr": hex(cpsr),
                                      "match": hex(match), "raw": hex(live_timer["raw"]),
                                      "token": 17})
                machine.reg_write(arm.UC_ARM_REG_CPSR, (cpsr & ~0x3F) | 0x92)
                machine.reg_write(arm.UC_ARM_REG_SPSR, cpsr)
                machine.reg_write(regs["lr"], address + 4)
                machine.reg_write(regs["pc"], irq.IRQ_ENTRY)
                return
        if address in (vm.VA+0xA00, dgt.VA+0xA00, irq.REPORT):
            stops.append({"reason": ("board IRQ report" if address == irq.REPORT else
                                      "vm report" if address == vm.VA+0xA00 else "dgt failure report"),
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
                    pa = translate(cpvalues[("p15", "0", "c7", "c8", "0")])
                    cpvalues[key] = (pa & 0xFFFFF000) if pa is not None else 1
                if key not in cpvalues:
                    stops.append({"reason": "unmodeled CP register", "instruction": line})
                    machine.emu_stop()
                    return
                machine.reg_write(regs[op[2]], cpvalues[key])
            cp_trace.append({"instruction": line, "value": hex(cpvalues[key])})
        # Fixed display waits have no memory/call side effects. Derive their
        # branches from actual image bytes rather than hard-coding loop PCs.
        delay_reg = ("r3" if 0x84000C70 <= address < 0x84000D00 else
                     "r2" if elog.VA+0x400 <= address < elog.VA+0x700 else None)
        if not thumb and delay_reg and item.mnemonic == "subs" and item.op_str == f"{delay_reg}, {delay_reg}, #1":
            branch = next(decoders[False].disasm(bytes(machine.mem_read(address+4, 4)), address+4, count=1), None)
            if branch and branch.mnemonic == "bne" and branch.op_str == f"#0x{address:x}":
                delays.append({"pc": hex(address), "iterations": machine.reg_read(regs[delay_reg])})
                machine.reg_write(regs[delay_reg], 0)
                cpsr = machine.reg_read(arm.UC_ARM_REG_CPSR)
                machine.reg_write(arm.UC_ARM_REG_CPSR, (cpsr & 0x0FFFFFFF) | 0x60000000)
                machine.reg_write(regs["pc"], address+8)
        # The logger clears the 720x1280 RGB888 framebuffer word by word.
        # Execute those writes rather than replacing a memory-changing loop.
        budget = 1_000_000 if elog.VA <= address < elog.VA + 0x100 else 200000
        if counts[address] > budget:
            stops.append({"reason": "loop budget", "pc": hex(address)})
            machine.emu_stop()

    def timer_read(machine, access, address, size, value, data):
        if size != 4:
            raise ValueError("non-word MMIO read")
        if live_timer["active"] and address in queues:
            name = "global_reads" if address == 0x0208A028 else "local_reads"
            live_timer[name] += 1
            if live_timer[name] & 1:
                live_timer["raw"] = (live_timer["raw"] + 1) & MASK32
            supplied = live_timer["raw"]
        elif address == 0x0200200C and exercise_irqs:
            supplied = 17
        elif address in queues:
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
        if dgt.VA <= address < 0x813FA000 or dgt.PA <= address < 0x853FA000:
            page_writes.append({"address": hex(address), "size": size, "value": hex(value)})
        if cpu_at_installer is not None and address in [cpu_at_installer + o for _, _, o, _ in bt.SOURCE_FIELDS]:
            installer_writes.append({"pc": hex(machine.reg_read(regs["pc"])), "address": hex(address), "value": hex(value)})
        if 0x02000000 <= address < 0x02100000:
            if size != 4:
                raise ValueError("non-word timer write")
            if 0x02000180 <= address < 0x02000200:
                enabled = address - 0x80
                mmio_values[enabled] = mmio_values.get(enabled, 0) & ~value
            elif 0x02000100 <= address < 0x02000180:
                mmio_values[address] = mmio_values.get(address, 0) | value
            elif 0x02000280 <= address < 0x02000300:
                pending = address - 0x80
                mmio_values[pending] = mmio_values.get(pending, 0) & ~value
            else:
                mmio_values[address] = value
            mmio.append({"kind": "write", "address": hex(address), "value": hex(value)})
        elif 0x04700000 <= address < 0x04701000 or 0x05100000 <= address < 0x05101000:
            if size != 4 or (address, value) not in EXPECTED_DISPLAY_WRITES:
                unexpected_mmio.append({"kind": "write", "address": hex(address), "size": size, "value": hex(value)})
                raise ValueError(f"unmodeled display MMIO write {address:#x}")
            mmio.append({"kind": "display refresh write", "address": hex(address), "value": hex(value)})

    def invalid(machine, access, address, size, value, data):
        # Original cpu mode setup creates a new VA alias for the vector page.
        # Map only aliases backed by a present descriptor into the known RAM.
        pa = translate(address)
        if pa is not None and 0x84000000 <= pa < 0x87000000:
            va_page, pa_page = address & ~0xFFF, pa & ~0xFFF
            machine.mem_map_ptr(va_page, 0x1000, 7, pointer+pa_page-0x84000000)
            dynamic_aliases.append({"va": hex(va_page), "pa": hex(pa_page)})
            return True
        stops.append({"reason": "unmapped memory", "address": hex(address), "size": size, "access": access})
        return False

    uc.hook_add(UC_HOOK_CODE, code)
    uc.hook_add(UC_HOOK_MEM_READ, timer_read, begin=0x02000000, end=0x020FFFFF)
    uc.hook_add(UC_HOOK_MEM_READ, unexpected_read, begin=0x04700000, end=0x04700FFF)
    uc.hook_add(UC_HOOK_MEM_READ, unexpected_read, begin=0x05100000, end=0x05100FFF)
    uc.hook_add(UC_HOOK_MEM_WRITE, write)
    uc.hook_add(UC_HOOK_MEM_INVALID, invalid)
    try:
        uc.emu_start(0x800D6151, 0, count=10_000_000)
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
        cp_accesses=cp_trace, mmio=mmio, accelerated_display_delays=delays,
        modeled_translations=translations, dynamic_ram_aliases=dynamic_aliases,
        checkpoints=checkpoints, transparent_continuations=transparent_checks,
        screen_fields={k: f"0x{v:08x}" for k, v in values.items()},
        undisplayed={hex(o): hex(u32(dgt.DATA+o)) for o in (0xAC, 0xB0, 0xB4, 0xB8)},
        high_vector_runtime_writes=high_writes, provider_runtime_writes=page_writes,
        appended_pages_unchanged=bytes(uc.mem_read(dgt.VA, 0x6000)) == initial_pages,
        active_l1=hex(active_table), provider_l1=hex(slot_813),
        forbidden_entries_executed=[hex(a) for a in FORBIDDEN if counts[a]],
        timer_samples_remaining={hex(a): len(q) for a, q in queues.items()},
    )
    if cpu_at_installer is None:
        callbacks = {}
    else:
        callbacks = {name: u32(cpu_at_installer + cpu_offset)
                     for name, _, cpu_offset, _ in bt.SOURCE_FIELDS}
    coarse_va = (slot_813 & 0xFFFFFC00) - 0x04000000
    ptes = {hex(a): u32(coarse_va + ((a >> 12) & 0xFF) * 4)
            for a in range(0x813F4000, 0x813FC000, 0x1000)}
    expected_ptes = {hex(a): a + 0x04000000 + (0x612 if a < 0x813FA000 else 0x413)
                     for a in range(0x813F4000, 0x813FC000, 0x1000)}
    expected_installer = [(0x800D874E, 0x7C, 0), (0x800D8752, 0x74, bt.GET),
                          (0x800D8756, 0x78, bt.SET), (0x800D875A, 0x80, dgt.VA+0x700),
                          (0x800D8760, 0x84, 0), (0x800D8766, 0x88, 0)]
    actual_installer = [(int(x["pc"], 16), int(x["address"], 16)-cpu_at_installer,
                         int(x["value"], 16)) for x in installer_writes] if cpu_at_installer else []
    timer_writes = [(int(x["address"], 16), int(x["value"], 16)) for x in mmio
                    if x["kind"] == "write" and 0x0200A000 <= int(x["address"], 16) < 0x0200B000]
    gic_writes = [(int(x["address"], 16), int(x["value"], 16)) for x in mmio
                  if x["kind"] == "write" and 0x02000000 <= int(x["address"], 16) < 0x02003000]
    expected_gic_writes = [(0x02000180, MASK32)] + [(0x02000400+i*4, 0xF0F0F0F0) for i in range(4)] + [
        (0x02000410, 0xA0A0A0A0), (0x02000C04, 8),
        (0x02000280, 0x20000), (0x02002004, 0xF0)]
    if exercise_irqs:
        expected_gic_writes += [(a, v) for _ in range(2) for a, v in (
            (0x02000100, 0x20000), (0x02002010, 17), (0x02000180, 0x20000))]
    sgi_reads = [(i, int(x["value"], 16)) for i, x in enumerate(mmio)
                 if x["kind"] == "read" and int(x["address"], 16) == 0x0200040C]
    sgi_writes = [i for i, x in enumerate(mmio)
                  if x["kind"] == "write" and
                  0x02000400 <= int(x["address"], 16) <= 0x0200040C]
    pre_sgi_sample_exact = (
        len(sgi_reads) == 2 and len(sgi_writes) == 4
        and sgi_reads[0][0] < min(sgi_writes) <= max(sgi_writes) < sgi_reads[1][0]
        and [v for _, v in sgi_reads] == [0xA0A0A0A0, 0xF0F0F0F0]
        and u32(irq.DATA + 0x494) == 0xA0A0A0A0
    )
    mmio_contract = {
        "initial_dgt_writes_exact": timer_writes[:5] == list(EXPECTED_DGT_WRITES),
        "later_dgt_writes_match_only": all(a == 0x0200A024 for a, _ in timer_writes[5:]),
        "later_match_write_count": len(timer_writes[5:]),
        "gic_writes_exact": gic_writes == expected_gic_writes,
        "pre_sgi_sample_exact": pre_sgi_sample_exact,
        "unexpected_accesses": unexpected_mmio,
        "gic_input_scope": "single implemented bank, CTLR1/1, GROUP00020000, no inherited active IDs; these are synthetic inputs",
    }
    expected_logger_bytes = "".join(text for _, text in elog.STATUS).encode("ascii")
    result.update(
        appended_pages_unchanged=bytes(uc.mem_read(dgt.VA, 0x6000)) == initial_pages,
        original_installer_cpu_data=hex(cpu_at_installer) if cpu_at_installer else None,
        original_installer_writes=installer_writes,
        original_installer_stores_exact=actual_installer == expected_installer,
        installed_callbacks={k: hex(v) for k, v in callbacks.items()},
        appended_page_ptes={k: hex(v) for k, v in ptes.items()},
        all_appended_page_permissions_match=ptes == expected_ptes,
        printf_sink_characters=len(printf_characters),
        printf_sink_bytes_hex=bytes(printf_characters).hex(),
        logger_state={name: hex(u32(elog.DATA+offset)) for name, offset in elog.STATE_FIELDS},
        model_endpoint_scope=("original arm_init, two real timer_resync_deadlines calls and synthetic IRQ entry/return"
                              if exercise_irqs else
                              "original arm_init and GIC setup only; no deadline, IRQ injection or exception return in this replay"),
        synthetic_irq_entries=injected_irqs, synthetic_irq_return_checks=irq_returns,
        original_deadline_consumer_entries=consumer_entries,
        irq_fields={name: hex(u32(irq.DATA+offset)) for name, offset in irq.STATE_FIELDS},
        mmio_contract=mmio_contract,
        labeled_log_text_exact=bytes(printf_characters) == expected_logger_bytes,
        labeled_log_text=bytes(printf_characters).decode("ascii", errors="replace"),
    )
    expected_stop = ([{"reason": "board IRQ report", "pc": hex(irq.REPORT)}] if exercise_irqs else
                     [{"reason": "original arm_init final board hook", "pc": hex(irq.COMPLETE)}])
    irq_checks = (len(consumer_entries) == 2 and len(injected_irqs) == 2
                  and len(irq_returns) == 2
                  and all(all(v for k, v in check.items() if k != "pc") for check in irq_returns)
                  and u32(irq.DATA+0x408) == 2 and u32(irq.DATA+0x40C) == 2
                  and u32(irq.DATA+0x46C) == 2 and u32(irq.DATA+0xC0) == 0)
    result["passed"] = (
        stops == expected_stop
        and result["original_installer_stores_exact"]
        and ptes == expected_ptes
        and u32(dgt.DATA) == 6 and u32(dgt.DATA+4) == 0
        and u32(dgt.DATA+0x60) == 0 and u32(dgt.DATA+0x64) == 8
        and u32(dgt.DATA+0x400) == 0 and u32(dgt.DATA+0x404) == (3 if exercise_irqs else 1)
        and (irq_checks if exercise_irqs else True)
        and len(transparent_checks) == 2
        and all(all(c["checks"].values()) for c in transparent_checks)
        and not page_writes and result["appended_pages_unchanged"]
        and not result["forbidden_entries_executed"]
        and not unexpected_mmio
        and mmio_contract["initial_dgt_writes_exact"]
        and mmio_contract["later_dgt_writes_match_only"]
        and mmio_contract["gic_writes_exact"]
        and mmio_contract["pre_sgi_sample_exact"]
        and len(timer_writes[5:]) == (3 if exercise_irqs else 0)
        and all(not queue for queue in queues.values())
        and u32(elog.DATA) == 0x31474F4C
        and result["labeled_log_text_exact"]
    )
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("macho", type=Path)
    parser.add_argument("--image", type=Path)
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--exercise-irqs", action="store_true",
                        help="execute real deadline consumer and two synthetic IRQ entries")
    parser.add_argument("-o", "--output", type=Path)
    args = parser.parse_args()
    if args.manifest and not args.image:
        parser.error("--manifest requires --image")
    if args.exercise_irqs and not args.image:
        parser.error("--exercise-irqs requires --image")
    manifest_path = args.manifest or (args.image.with_suffix(".json") if args.image else None)
    report = audit(args.macho.read_bytes(), args.image.read_bytes() if args.image else None,
                   json.loads(manifest_path.read_text()) if manifest_path else None,
                   args.exercise_irqs)
    text = json.dumps(report, indent=2) + "\n"
    if args.output:
        args.output.write_text(text)
    else:
        print(text, end="")
    raise SystemExit(0 if report["passed"] else 1)


if __name__ == "__main__":
    main()
