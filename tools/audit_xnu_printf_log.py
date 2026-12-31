#!/usr/bin/env python3
"""Replay the adapter-called original printf screen candidate in one instance.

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
import printf_log as plog
import printf_report as prep
import early_log as elog
import audit_xnu_printf_literal as literal
from capstone.arm import ARM_INS_BL, ARM_INS_BLX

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
SCTLR_SAMPLE_PC = 0x84000520
SCTLR_SAMPLE_END = 0x8400053C
SCTLR_SAMPLE_MAILBOX = vm.DATA + 0xD4
SCTLR_SAMPLE_COOKIE = 0x334C5443
# Existing MRC followed by the exact two stores emitted by prl3. No additional
# CP access is admitted by this prelude, and the original first TST is excluded.
SCTLR_SAMPLE_BYTES = bytes.fromhex(
    "104f11ee d46002e3 2a6049e3 004086e5 437405e3 4c7343e3 047086e5"
)
SCTLR_CHECKS = (
    "sctlr_prelude_exact_instructions", "sctlr_prelude_exact_two_writes",
    "sctlr_prelude_context_restored", "sctlr_snapshot_survives",
    "sctlr_snapshot_no_later_writes", "sctlr_report_26_rows_independent_pixels",
)


def audit(macho, image, manifest, fault=None, sctlr_model_input=None, extension=None):
    flat, metadata = flatten(macho, EXPECTED_SOURCE_SHA256)
    result = {
        "source_sha256": metadata["source_sha256"],
        "scope": "host-only fixed-source audit; no device access",
        "endpoint": "terminal prl1 raw report, after one adapter printf(_version)",
        "start": "original Thumb arm_init 0x800d6151; preceding A32 entry is not replayed",
        "limitations": [
            "Synthetic MIDR, CLIDR, CCSIDR, DFR0 and debug ID values are model inputs.",
            "CP14/CP15 instructions use same-length NOPs and logged register modeling.",
            "ATS/PAR is synthesized as VA + 0x04000000, not an MMU translation proof.",
            "Shared backing models the linear VA/PA aliases; XN/AP, cache coherence, interrupts and hardware frequency are not modeled.",
            "An equivalent host-only BHS replaces ITTT LO at 0x800d8b98 to avoid Unicorn leaking IT state across return; no such patch is emitted in the image.",
            "Fixed display delay loops are advanced arithmetically; display behavior is not proved by this replay.",
        ],
    }
    if manifest is None:
        raise ValueError("an image replay requires its JSON manifest")
    return replay(flat, image, manifest, result, fault, sctlr_model_input, extension)


def replay(flat, image, manifest, result, fault=None, sctlr_model_input=None, extension=None):
    from unicorn import (Uc, UcError, UC_ARCH_ARM, UC_MODE_ARM, UC_MODE_THUMB,
                         UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE,
                         UC_HOOK_MEM_INVALID, UC_QUERY_MODE)
    from unicorn import arm_const as arm

    image_sha = hashlib.sha256(image).hexdigest()
    if manifest["image_sha256"] != image_sha:
        raise ValueError("image SHA-256 differs from its manifest")
    inspected = boot.inspect(image)
    printf_manifest = manifest.get("console", {}).get("printf_log", {})
    entry_diagnostics = printf_manifest.get("entry_diagnostics_enabled", False)
    sctlr_diagnostics = printf_manifest.get("sctlr_diagnostics_enabled", False)
    if sctlr_diagnostics and not entry_diagnostics:
        raise ValueError("SCTLR sampling requires the existing entry diagnostics")
    if sctlr_model_input is not None and (not sctlr_diagnostics or
            not isinstance(sctlr_model_input, int) or not 0 <= sctlr_model_input <= MASK32):
        raise ValueError("SCTLR model input requires prl3 and an unsigned word")
    marker = extension.marker if extension else ("aries.xnu_log=prl3" if sctlr_diagnostics else
              "aries.xnu_log=prl2" if entry_diagnostics else plog.MARKER)
    if marker not in inspected["cmdline"].split():
        raise ValueError("image is not the bounded printf screen candidate")
    kernel = image[boot.PAGE_SIZE:boot.PAGE_SIZE + inspected["kernel_size"]]
    offset = int(manifest["ios_kernel_source_pa"], 16) - 0x80208000
    payload = kernel[offset:]
    if len(payload) != 0x813FC000 - BASE:
        raise ValueError("unexpected printf payload extent")
    control_page = payload[plog.VA-BASE:plog.VA-BASE+0x1000]
    report_page = payload[prep.VA-BASE:prep.VA-BASE+0x1000]
    log_page = payload[elog.VA-BASE:elog.VA-BASE+0x1000]
    diagnostic_copy_pc = None
    if entry_diagnostics:
        vm_page = payload[vm.VA-BASE:vm.VA-BASE+0x1000]
        copy_bytes = bytes.fromhex("0f008ce8")  # STMIA r12, {r0-r3}, no writeback
        if vm_page.count(copy_bytes) != 1:
            raise ValueError("entry diagnostic copy instruction is not unique")
        diagnostic_copy_pc = vm.VA + vm_page.index(copy_bytes)
    controller_meta = plog.manifest(control_page, entry_diagnostics=entry_diagnostics,
                                    sctlr_diagnostics=sctlr_diagnostics)
    # SL1 occupies the old report page with a relocated terminal observer.
    # Its extension checks the actual page against a fresh assembly below.
    if not extension or marker != "aries.xnu_sink=sl1":
        prep.manifest(report_page, entry_diagnostics=entry_diagnostics,
                      sctlr_diagnostics=sctlr_diagnostics)
    report_fields = prep.fields(entry_diagnostics, sctlr_diagnostics)
    result["endpoint"] = "terminal " + ("prl3" if sctlr_diagnostics else "prl2" if entry_diagnostics else "prl1") + " raw report after guarded adapter printf attempt"
    if extension:
        extension.validate(image, manifest, payload)
    else:
        elog.manifest(log_page)
    hook_bytes = bytes.fromhex("dff800f0") + struct.pack("<I", elog.PUTC)
    if payload[plog.HOOK-BASE:plog.HOOK-BASE+8] != hook_bytes:
        raise ValueError("printf callback is not the frozen Thumb-to-A32 hook")
    if payload[plog.VERSION-BASE:plog.VERSION-BASE+len(plog.VERSION_BYTES)] != plog.VERSION_BYTES:
        raise ValueError("native version literal changed")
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
    if fault == "callback disabled":
        # Preserve the guarded callback trampoline; suppress its actual A32
        # target in host memory. No image/manifest mutation is saved.
        uc.mem_write(elog.PUTC, bytes.fromhex("1eff2fe1"))
    elif fault == "controller disabled":
        uc.mem_write(plog.ENTRY, bytes.fromhex("1eff2fe1"))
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
    if sctlr_model_input is not None:
        cpvalues[("p15", "0", "c1", "c0", "0")] = sctlr_model_input
    initial_cpvalues = {":".join(k): hex(v) for k, v in cpvalues.items()}
    regs = {f"r{i}": getattr(arm, f"UC_ARM_REG_R{i}") for i in range(13)}
    regs.update(sp=arm.UC_ARM_REG_SP, lr=arm.UC_ARM_REG_LR,
                pc=arm.UC_ARM_REG_PC, ip=arm.UC_ARM_REG_R12,
                fp=arm.UC_ARM_REG_R11, sl=arm.UC_ARM_REG_R10, sb=arm.UC_ARM_REG_R9)
    decoders = {False: Cs(CS_ARCH_ARM, CS_MODE_ARM), True: Cs(CS_ARCH_ARM, CS_MODE_THUMB)}
    cpinst, decoded = {}, {}
    candidates = [(a, a >= 0x80010000) for a in KNOWN_CP]
    if sctlr_diagnostics:
        if bytes(uc.mem_read(SCTLR_SAMPLE_PC, len(SCTLR_SAMPLE_BYTES))) != SCTLR_SAMPLE_BYTES:
            raise ValueError("prl3 existing SCTLR read/store block changed")
        candidates.append((SCTLR_SAMPLE_PC, False))
    # The new path executes original printf TPIDRPRW reads that vm1 never
    # reached. Add only that exact, already audited CP encoding from pinned
    # original Thumb code; no new system register is inferred or supplied.
    for begin, end in literal.REGIONS:
        for item in decoders[True].disasm(flat[begin-BASE:end-BASE], begin):
            if item.mnemonic in ("mrc", "mcr"):
                op = [x.strip() for x in item.op_str.split(",")]
                if item.mnemonic == "mrc" and (op[0],op[1],*op[3:]) == ("p15","#0","c13","c0","#4"):
                    candidates.append((item.address, True))
    # Appended executable code has known A32 entry ranges and literal pools;
    # CP-register encodings in these ranges are installed only as encountered.
    for page in (dgt.VA, vm.VA, plog.VA, elog.VA):
        for start, end in ((0, 0x400), (0x400, 0x700), (0x700, 0xA00)):
            candidates.extend((i.address, False) for i in decoders[False].disasm(
                bytes(uc.mem_read(page+start, end-start)), page+start)
                              if i.mnemonic in ("mrc", "mcr"))
    for address, thumb in dict.fromkeys(candidates):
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
    mmio_values = {0x0200A088: 0}
    trace = deque(maxlen=100)
    counts = Counter()
    cp_trace, calls, mmio, page_writes, delays, stops, checkpoints = [], [], [], [], [], [], []
    high_writes, unexpected_mmio = [], []
    diagnostic_copy_writes = []
    sctlr_prelude = None
    sctlr_later_writes = []
    transparent_snapshots = {}
    transparent_checks = []
    log_entries = {address + alias: name for name, address in LOG_ENTRIES.items()
                   for alias in (0, 0x04000000)}
    log_hits = []
    steps = 0
    stopped = False
    printf_window = False
    reporter_entered = False
    rejected_fetches = []
    endpoint_snapshot = normalized_snapshot = controller_snapshot = None
    restored_snapshot = controller_after = None
    controller_return_pc = None
    callback_chars, oslog_chars, msgbuf_writes = [], [], []
    printf_entries = []
    minimum_stack = None
    stack_canary_address = None
    stack_canary = bytes((i*37+19) & 255 for i in range(64))
    protected_scratch = None
    scratch_before_init = None
    scratch_preserved = None
    precontroller_pixels = None
    canary_word = None

    def snapshot():
        return {"gpr": [uc.reg_read(regs[f"r{i}"]) for i in range(13)],
                "sp": uc.reg_read(regs["sp"]), "lr": uc.reg_read(regs["lr"]),
                "cpsr": uc.reg_read(arm.UC_ARM_REG_CPSR),
                "d": [uc.reg_read(getattr(arm, f"UC_ARM_REG_D{i}")) for i in range(32)],
                "fpscr": uc.reg_read(arm.UC_ARM_REG_FPSCR),
                "fpexc": uc.reg_read(arm.UC_ARM_REG_FPEXC)}

    def stop(reason, pc, **details):
        nonlocal stopped
        stopped = True
        stops.append({"reason": reason, "pc": hex(pc), **details})
        # Persistent latch matters for a BL inside an IT block: Unicorn may
        # defer emu_stop/PC writes until a callee fetch. The next hook rejects
        # that fetch before tracing it or executing any original instruction.
        uc.reg_write(regs["pc"], 0x82FFF100)
        uc.emu_stop()

    def u32(address):
        return struct.unpack("<I", uc.mem_read(address, 4))[0]

    def code(machine, address, size, data):
        nonlocal steps, printf_window, reporter_entered, endpoint_snapshot
        nonlocal normalized_snapshot, controller_snapshot, restored_snapshot, controller_after
        nonlocal controller_return_pc, minimum_stack, stack_canary_address
        nonlocal protected_scratch, scratch_before_init, scratch_preserved, canary_word
        nonlocal precontroller_pixels
        if stopped:
            rejected_fetches.append(hex(address))
            machine.reg_write(regs["pc"], 0x82FFF100)
            machine.emu_stop()
            return
        if extension:
            reason = extension.code(machine, address, size)
            if reason == "redirect":
                return  # Explicit model input changed PC; do not inspect stale PC.
            if reason:
                stop(reason, address)
                return
            if address in extension.report_entries:
                reporter_entered = True
        steps += 1
        counts[address] += 1
        if address == 0x800D8710:
            endpoint_snapshot = snapshot()
        if address == vm.VA+0x400:
            normalized_snapshot = snapshot()
            # Synthetic canary lies 8 KiB below the observed original stack;
            # it is installed only after VM, before controller stack activity.
            stack_canary_address = normalized_snapshot["sp"] - 0x2000
            machine.mem_write(stack_canary_address, stack_canary)
            canary_word = u32(0x80456000)
        if address == plog.ENTRY:
            if fault == "entry F0":
                # Host sensitivity input at controller boundary only. It is
                # not a device observation or a global F-write model.
                machine.reg_write(arm.UC_ARM_REG_CPSR, machine.reg_read(arm.UC_ARM_REG_CPSR) & ~0x40)
            precontroller_pixels = bytes(machine.mem_read(0x90000000, 0x2A2000))
            printf_window = True
            controller_snapshot = snapshot()
            controller_return_pc = controller_snapshot["lr"] & ~1
            minimum_stack = controller_snapshot["sp"]
            protected_scratch = bytes(machine.mem_read(vm.DATA, 0x100))
        if controller_return_pc is not None and address == controller_return_pc:
            controller_after = snapshot()
            if bytes(machine.mem_read(vm.DATA, 0x100)) != protected_scratch:
                stop("VM state changed by controller or callback", address)
                return
        if address == elog.INIT:
            scratch_before_init = bytes(machine.mem_read(vm.DATA, 0x1000))
        if address == prep.VA:
            reporter_entered = True
            restored_snapshot = snapshot()
        if printf_window and not reporter_entered:
            minimum_stack = min(minimum_stack, machine.reg_read(regs["sp"]))
        if address == plog.PRINTF & ~1:
            scratch_preserved = (scratch_before_init is not None and
                                 bytes(machine.mem_read(vm.DATA, 0x1000)) == scratch_before_init)
            printf_entries.append({"r0_r3": [machine.reg_read(regs[f"r{i}"]) for i in range(4)],
                                   "lr": machine.reg_read(regs["lr"]),
                                   "sp": machine.reg_read(regs["sp"]),
                                   "cpsr": machine.reg_read(arm.UC_ARM_REG_CPSR)})
        if address == plog.HOOK:
            callback_chars.append(machine.reg_read(regs["r0"]) & 255)
        if address == 0x802986BC:
            context = machine.reg_read(regs["r1"])
            if (u32(literal.MSGBUFP) != literal.MSGBUF or u32(literal.MSGBUF) != 0x63061
                    or u32(literal.MSGBUF+4) != literal.BUFFER_SIZE
                    or u32(literal.MSGBUF+16) != literal.BUFFER
                    or not 0 <= u32(literal.MSGBUF+8) < literal.BUFFER_SIZE
                    or not 0 <= u32(literal.MSGBUF+12) < literal.BUFFER_SIZE
                    or not controller_snapshot["sp"]-0x2000 <= context <= controller_snapshot["sp"]-8
                    or u32(context) != 0x10 or u32(context+4) != 0):
                stop("unverified original msgbuf callback context", address)
                return
            oslog_chars.append(machine.reg_read(regs["r0"]) & 255)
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
            stop("undecodable", address)
            return
        if printf_window and not reporter_entered and address < 0x813F4000:
            if not any(a <= address and address+size <= z for a, z in literal.REGIONS):
                stop("unexpanded printf instruction", address)
                return
            source_bytes = flat[address-BASE:address-BASE+size]
            actual_bytes = bytes(machine.mem_read(address, size))
            expected = hook_bytes[:size] if address == plog.HOOK else source_bytes
            # Known CP encodings have already become same-length host NOPs.
            if address not in cpinst and actual_bytes != expected:
                stop("original printf instruction bytes changed", address)
                return
            if item.id in (ARM_INS_BL, ARM_INS_BLX):
                direct = item.op_str.startswith("#0x")
                target = (int(item.op_str[1:], 16) if direct else machine.reg_read(regs[item.op_str])) & ~1
                indirect = dict(literal.INDIRECT)
                indirect[0x800307BA] = plog.HOOK
                allowed = target in literal.CALL_TARGETS if direct else indirect.get(address) == target
                if not allowed:
                    stop("unexpanded printf call", address, target=hex(target))
                    return
        if not bool(machine.query(UC_QUERY_MODE) & UC_MODE_THUMB) and item.mnemonic == "b" and item.op_str == f"#0x{address:x}" and prep.VA <= address < prep.VA+0x900:
            stop("terminal report", address)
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
            stop("forbidden timer or panic", address)
            return
        if address in (0x800D6424, 0x800D642C, 0x800D6EC2, 0x800D73F4, 0x800D7BD2, 0x800D8710):
            checkpoints.append({"pc": hex(address), "sp": hex(machine.reg_read(regs["sp"]))})
        if address in (vm.VA+0xA00, dgt.VA+0xA00):
            if address == dgt.VA+0xA00:
                stop("dgt failure report", address)
                return
        if item.mnemonic in ("bl", "blx"):
            calls.append({"pc": hex(address), "target": item.op_str,
                          "r0_r3": [hex(machine.reg_read(regs[f"r{i}"])) for i in range(4)]})
        if item.mnemonic in ("mrc", "mcr"):
            if address not in cpinst:
                stop("unmodeled CP instruction", address, instruction=line)
                return
            op = [x.strip() for x in item.op_str.split(",")]
            key = (op[0], op[1].lstrip("#"), op[3], op[4], op[5].lstrip("#"))
            if "c15" in key or "c14" in key:
                stop("forbidden platform or architected timer CP access", address, instruction=line)
                return
            if item.mnemonic == "mcr":
                cpvalues[key] = machine.reg_read(regs[op[2]])
            else:
                if key == ("p15", "0", "c7", "c4", "0"):
                    cpvalues[key] = ((cpvalues[("p15", "0", "c7", "c8", "0")] & 0xFFFFF000)
                                     + 0x04000000) & MASK32
                if key not in cpvalues:
                    stop("unmodeled CP register", address, instruction=line)
                    return
                cp_read_value = cpvalues[key]
                if (fault == "entry CPU1" and plog.VA <= address < plog.VA+0xC00
                        and key == ("p15", "0", "c0", "c0", "5")):
                    cp_read_value = 1
                machine.reg_write(regs[op[2]], cp_read_value)
            cp_trace.append({"instruction": line, "value": hex(machine.reg_read(regs[op[2]]) if item.mnemonic == "mrc" else cpvalues[key])})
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
        # The logger/report hold loops are fixed register-only waits, modeled
        # arithmetically after verifying their actual backward BNE bytes.
        if (not thumb and (elog.VA <= address < elog.VA+0x980 or prep.VA <= address < prep.VA+0x900)
                and item.mnemonic == "subs" and item.op_str in ("r2, r2, #1", "r3, r3, #1")):
            branch = next(decoders[False].disasm(bytes(machine.mem_read(address+4, 4)), address+4, count=1), None)
            register = item.op_str.split(",")[0]
            if branch and branch.mnemonic == "bne" and branch.op_str == f"#0x{address:x}":
                iterations = machine.reg_read(regs[register])
                if iterations == 0x01000000:
                    delays.append({"pc": hex(address), "iterations": iterations})
                    machine.reg_write(regs[register], 0)
                    cpsr = machine.reg_read(arm.UC_ARM_REG_CPSR)
                    machine.reg_write(arm.UC_ARM_REG_CPSR, (cpsr & 0x0FFFFFFF) | 0x60000000)
                    machine.reg_write(regs["pc"], address+8)
        # INIT clears 0x2a2000 bytes in a fixed word loop (690176 stores).
        # Its finite image-defined bound exceeds the other-path loop budget.
        loop_budget = 800000 if elog.INIT <= address < elog.INIT+0x100 else 200000
        if counts[address] > loop_budget:
            stop("loop budget", address)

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
        if (sctlr_diagnostics and address < SCTLR_SAMPLE_MAILBOX + 8
                and address + size > SCTLR_SAMPLE_MAILBOX):
            sctlr_later_writes.append({"pc": hex(machine.reg_read(regs["pc"])),
                                       "address": hex(address), "size": size,
                                       "value": hex(value)})
        if address <= 0x814093C0 < address+size or address <= 0x854093C0 < address+size:
            high_writes.append({"pc": hex(machine.reg_read(regs["pc"])), "address": hex(address), "size": size, "value": hex(value)})
        if dgt.VA <= address < dgt.VA+0x6000 or dgt.PA <= address < dgt.PA+0x6000:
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
        if printf_window and not reporter_entered:
            pc = machine.reg_read(regs["pc"])
            if literal.BUFFER <= address < literal.BUFFER+literal.BUFFER_SIZE:
                msgbuf_writes.append({"address": hex(address), "size": size, "value": hex(value)})
            stack_top = controller_snapshot["sp"] + 64
            allowed = any(a <= address and address+size <= z for a, z in (
                (stack_top-0x2000, stack_top),
                (elog.DATA, elog.DATA+0x1000),
                (0x90000000, 0x902A2000),
                (literal.THREAD+0x5A0, literal.THREAD+0x5A4),
                (literal.CONSOLE_LOCK, literal.CONSOLE_LOCK+4),
                (literal.OSLOG_LOCK, literal.OSLOG_LOCK+4),
                (literal.MSGBUF+8, literal.MSGBUF+12),
                (literal.BUFFER, literal.BUFFER+literal.BUFFER_SIZE),
                (0x0510000C, 0x05100010), (0x04700090, 0x04700094),
            ))
            if (entry_diagnostics and pc == diagnostic_copy_pc and size == 4
                    and vm.DATA+0xC4 <= address < vm.DATA+0xD4):
                diagnostic_copy_writes.append({"address": address, "value": value})
                allowed = True
            if not allowed:
                stop("unverified printf/controller write", pc, address=hex(address), size=size)

    def invalid(machine, access, address, size, value, data):
        stop("unmapped memory", machine.reg_read(regs["pc"]), address=hex(address), size=size, access=access)
        return False

    if sctlr_diagnostics:
        # The existing replay begins after the real prefix sampling point. Run
        # only its unchanged MRC and new stores in this same instance, before
        # installing the arm_init hooks. Never prefill either mailbox word.
        # This bounded synthetic prelude is not a replay of the A32/MMU boot.
        before = snapshot()
        before_pc = uc.reg_read(regs["pc"])
        context = uc.context_save()
        sampled_value = cpvalues[("p15", "0", "c1", "c0", "0")]
        sample_pcs, sample_writes = [], []
        mailbox_before = list(struct.unpack("<2I", uc.mem_read(SCTLR_SAMPLE_MAILBOX, 8)))

        def sample_code(machine, address, size, data):
            expected_pc = SCTLR_SAMPLE_PC + len(sample_pcs)*4
            if address != expected_pc or address >= SCTLR_SAMPLE_END or size != 4:
                raise ValueError(f"unexpected SCTLR prelude instruction at {address:#x}")
            sample_pcs.append(address)
            if address == SCTLR_SAMPLE_PC:
                item = cpinst[address]
                if item.mnemonic != "mrc" or item.op_str != "p15, #0, r4, c1, c0, #0":
                    raise ValueError("SCTLR prelude CP whitelist changed")
                machine.reg_write(regs["r4"], sampled_value)

        def sample_write(machine, access, address, size, value, data):
            sample_writes.append({"pc": machine.reg_read(regs["pc"]),
                                  "address": address, "size": size, "value": value})

        hooks = [uc.hook_add(UC_HOOK_CODE, sample_code),
                 uc.hook_add(UC_HOOK_MEM_WRITE, sample_write)]
        try:
            uc.emu_start(SCTLR_SAMPLE_PC, SCTLR_SAMPLE_END, count=8)
            sample_end_pc = uc.reg_read(regs["pc"])
        finally:
            for hook in hooks:
                uc.hook_del(hook)
            uc.context_restore(context)
        expected_writes = [
            {"pc": SCTLR_SAMPLE_PC+12, "address": SCTLR_SAMPLE_MAILBOX,
             "size": 4, "value": sampled_value},
            {"pc": SCTLR_SAMPLE_PC+24, "address": SCTLR_SAMPLE_MAILBOX+4,
             "size": 4, "value": SCTLR_SAMPLE_COOKIE},
        ]
        sctlr_prelude = {
            "scope": "Separate seven-instruction prefix block in the same UC instance, followed by the original arm_init replay; not a complete pre-MMU/A32 boot replay.",
            "model_input": "SCTLR is supplied by the existing synthetic CP15 model, not measured on Krait; NMFI does not change Unicorn F-write semantics.",
            "start_pc": hex(SCTLR_SAMPLE_PC), "end_pc": hex(SCTLR_SAMPLE_END),
            "original_bytes": SCTLR_SAMPLE_BYTES.hex(),
            "cp_accesses": [{"pc": hex(SCTLR_SAMPLE_PC),
                             "instruction": "mrc p15, #0, r4, c1, c0, #0",
                             "value": hex(sampled_value)}],
            "sampled_sctlr": hex(sampled_value), "sampled_nmfi_bit27": (sampled_value >> 27) & 1,
            "mailbox_before": [hex(v) for v in mailbox_before],
            "executed_pcs": [hex(pc) for pc in sample_pcs],
            "writes": [{**v, "pc": hex(v["pc"]), "address": hex(v["address"]),
                        "value": hex(v["value"])} for v in sample_writes],
            "exact_instructions": sample_pcs == list(range(SCTLR_SAMPLE_PC, SCTLR_SAMPLE_END, 4))
                                  and sample_end_pc == SCTLR_SAMPLE_END,
            "exact_two_writes": sample_writes == expected_writes,
            "startup_context_restored": snapshot() == before and uc.reg_read(regs["pc"]) == before_pc,
        }
        if not all(sctlr_prelude[k] for k in ("exact_instructions", "exact_two_writes", "startup_context_restored")):
            raise ValueError("SCTLR sampling prelude did not preserve its exact bounded contract")
        result["start"] = "separate prefix sampling prelude 0x84000520..0x8400053c, then original Thumb arm_init 0x800d6151"
        result["limitations"].append("Only the existing SCTLR MRC and its two diagnostic stores are replayed before arm_init, with startup CPU context restored; preceding A32 entry and intervening prefix execution are not replayed.")

    uc.hook_add(UC_HOOK_CODE, code)
    uc.hook_add(UC_HOOK_MEM_READ, timer_read, begin=0x02000000, end=0x020FFFFF)
    uc.hook_add(UC_HOOK_MEM_READ, unexpected_read, begin=0x04700000, end=0x04700FFF)
    uc.hook_add(UC_HOOK_MEM_READ, unexpected_read, begin=0x05100000, end=0x05100FFF)
    uc.hook_add(UC_HOOK_MEM_WRITE, write)
    uc.hook_add(UC_HOOK_MEM_INVALID, invalid)
    if extension:
        extension.attach(uc)
    try:
        uc.emu_start(0x800D6151, 0, count=15_000_000)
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
        appended_pages_unchanged=bytes(uc.mem_read(dgt.VA, 0x6000)) == initial_pages,
        active_l1=hex(active_table), provider_l1=hex(slot_813),
        forbidden_entries_executed=[hex(a) for a in FORBIDDEN if counts[a]],
        timer_samples_remaining={hex(a): len(q) for a, q in queues.items()},
    )
    if extension:
        return extension.finish(uc, result, payload, cpvalues)
    expected = vm.manifest(payload[vm.VA-BASE:vm.VA-BASE+0x1000])["success"]
    timer_writes = [(int(x["address"], 16), int(x["value"], 16)) for x in mmio if x["kind"] == "write"]
    display_writes = [(int(x["address"], 16), int(x["value"], 16)) for x in mmio if x["kind"] == "display refresh write"]
    result["mmio_contract"] = {
        "dgt_write_sequence_exact": timer_writes == list(EXPECTED_DGT_WRITES),
        "display_write_sequence_exact": display_writes == list(EXPECTED_DISPLAY_WRITES)*(2 if fault in ("entry F0", "entry CPU1", "controller disabled", "callback disabled") else 4),
        "unexpected_accesses": unexpected_mmio,
        "expected_dgt_writes": [{"address": hex(a), "value": hex(v)} for a, v in EXPECTED_DGT_WRITES],
    }
    exact_expected = {name: (int(value, 16) if isinstance(value, str) and value.startswith("0x") else value)
                      for name, value in expected.items() if name in values and name != "AVAIL"}
    state = {name: u32(plog.STATE+offset) for name, offset in plog.STATE_FIELDS}
    controller_preserved = (controller_snapshot is not None and controller_after is not None and
                            controller_snapshot == controller_after)
    caller_preserved = (normalized_snapshot is not None and restored_snapshot is not None and
                        normalized_snapshot == restored_snapshot)
    # The original Thumb hook veneer only normalizes T before the A32 frame.
    veneer_preserved = (endpoint_snapshot is not None and normalized_snapshot is not None and
                        all(endpoint_snapshot[k] == normalized_snapshot[k] for k in endpoint_snapshot if k != "cpsr") and
                        endpoint_snapshot["cpsr"] & ~0x20 == normalized_snapshot["cpsr"] & ~0x20)
    transcript = bytes(uc.mem_read(elog.DATA+elog.TEXT, elog.ROWS*elog.STRIDE))
    body = plog.VERSION_BYTES[:-1]
    expected_transcript = body[:72]+b"\0"+body[72:]+bytes(73-31)+bytes((elog.ROWS-2)*elog.STRIDE)
    # Independent pixel reference from the pinned font bytes, not a second
    # execution of the renderer. Start with INIT's cleared visible region.
    reference = bytearray(0x2A2000) if scratch_before_init is not None else bytearray(precontroller_pixels or bytes(0x2A2000))
    def draw_text(text, x, y, font, font_map=None, double=False):
        for ch in text:
            index = ch-32
            if font_map is not None:
                index = font_map[index] if 0 <= index < 64 else 0
            elif not 0 <= index < 95:
                index = ord("?")-32
            for gy in range(8):
                bits = font[index*8+gy]
                for yy in range(2):
                    for gx in range(8):
                        pixel = b"\xff\xff\xff" if bits & (0x80 >> gx) else b"\0\0\0"
                        for xx in range(2 if double else 1):
                            offset = ((y+gy*2+yy)*720+x+gx*(2 if double else 1)+xx)*3
                            reference[offset:offset+3] = pixel
            x += 18 if double else 10
    if scratch_before_init is not None:
        draw_text(body[:72], 0, 32, log_page[0xC00:0xEF8])
        draw_text(body[72:], 0, 56, log_page[0xC00:0xEF8])
    high = payload[0x3000:0x4000]
    draw_text(prep.LABEL.encode("ascii"), 16, 0, high[0x840:], high[0x800:0x840], True)
    for i, (name, address, _) in enumerate(report_fields):
        line = (name+":").ljust(8)+f"{u32(address):08X}"+" "*15
        draw_text(line.encode("ascii"), 16, prep.FIRST_Y+i*prep.LINE_HEIGHT,
                  high[0x840:], high[0x800:0x840], True)
    pixels = bytes(uc.mem_read(0x90000000, len(reference)))
    ptes = [u32((slot_813 & 0xFFFFFC00)-0x04000000+0x3D0+i*4) for i in range(8)]
    checks = {
        "terminal_report_reached": len(stops) == 1 and stops[0]["reason"] == "terminal report",
        "report_pass_word": u32(vm.DATA+0xC0) == 1,
        "vm_frozen_fields": all(values[name] == value for name, value in exact_expected.items()),
        "vm_allocator_range": values["AVAIL"] % 0x1000 == 0 and 0x8540A000 <= values["AVAIL"] < 0x87000000,
        "six_rox_two_rwnx_ptes": ptes == [0x853F4612,0x853F5612,0x853F6612,0x853F7612,0x853F8612,0x853F9612,0x853FA413,0x853FB413],
        "original_continuations_preserved": len(transparent_checks) == 2 and all(all(c["checks"].values()) for c in transparent_checks),
        "hook_veneer_only_changes_T": veneer_preserved,
        "controller_complete_context_restored": controller_preserved,
        "vm_caller_complete_context_restored": caller_preserved,
        "controller_success_state": all(state.get(k) == v for k,v in controller_meta["success"].items()),
        "printf_called_once_with_native_version": (len(printf_entries) == 1 and
            printf_entries[0]["r0_r3"][0] == plog.VERSION and
            plog.VA <= printf_entries[0]["lr"] < plog.VA+0xC00),
        "original_printf_callback_103_characters": bytes(callback_chars) == body,
        "original_oslog_callback_103_characters": bytes(oslog_chars) == body,
        "original_msgbuf_103_single_byte_writes": len(msgbuf_writes) == 103 and all(x["size"] == 1 for x in msgbuf_writes),
        "original_msgbuf_native_text": bytes(uc.mem_read(literal.BUFFER, len(body))) == body,
        "transcript_exact_two_rows_and_empty_remainder": transcript == expected_transcript,
        "framebuffer_independent_pixel_reference": pixels == bytes(reference),
        "vm_scratch_preserved_by_init": scratch_preserved is True,
        "stack_canary_preserved": stack_canary_address is not None and bytes(uc.mem_read(stack_canary_address,len(stack_canary))) == stack_canary,
        "original_stack_canary_word_unchanged": canary_word is not None and u32(0x80456000) == canary_word,
        "stack_below_frozen_8k_budget": minimum_stack is not None and controller_snapshot["sp"]-minimum_stack < 0x2000-len(stack_canary),
        "appended_code_pages_unchanged": not page_writes and result["appended_pages_unchanged"],
        "dgt_mmio_sequence_exact": result["mmio_contract"]["dgt_write_sequence_exact"],
        "display_mmio_sequence_exact": result["mmio_contract"]["display_write_sequence_exact"],
        "no_unexpected_mmio": not unexpected_mmio,
        "all_modeled_timer_samples_consumed": all(not queue for queue in queues.values()),
        "no_later_platform_timer_or_panic": not result["forbidden_entries_executed"] and not counts[0x800D8714] and not counts[0x800D8786],
    }
    if sctlr_diagnostics:
        report_start = prep.FIRST_Y*720*3
        report_end = (prep.FIRST_Y+(len(report_fields)-1)*prep.LINE_HEIGHT+16)*720*3
        checks.update(
            sctlr_prelude_exact_instructions=sctlr_prelude["exact_instructions"],
            sctlr_prelude_exact_two_writes=sctlr_prelude["exact_two_writes"],
            sctlr_prelude_context_restored=sctlr_prelude["startup_context_restored"],
            sctlr_snapshot_survives=list(struct.unpack("<2I", uc.mem_read(SCTLR_SAMPLE_MAILBOX, 8)))
                                    == [sampled_value, SCTLR_SAMPLE_COOKIE],
            sctlr_snapshot_no_later_writes=not sctlr_later_writes,
            sctlr_report_26_rows_independent_pixels=len(report_fields) == 26
                and pixels[report_start:report_end] == bytes(reference[report_start:report_end]),
        )
        result["sctlr_sampling_prelude"] = {
            **sctlr_prelude, "later_mailbox_writes": sctlr_later_writes,
            "final_mailbox_words": [hex(u32(SCTLR_SAMPLE_MAILBOX+i*4)) for i in range(2)],
            "report_rows": len(report_fields),
            "diagnostic_only": "Neither raw SCTLR nor its cookie is added to the original 28 functional PASS guards.",
        }
    diagnostic_values = [u32(vm.DATA+0xC4+i*4) for i in range(4)] if entry_diagnostics else None
    if entry_diagnostics:
        expected_raw = controller_snapshot["cpsr"] if controller_snapshot else None
        expected_mpidr = 0xFFFFFFFF if fault == "entry F0" else (1 if fault == "entry CPU1" else 0)
        expected_stage = 2 if fault == "entry F0" else (3 if fault == "entry CPU1" else 4)
        expected_diagnostic = ([0, 0, 0, 0] if fault == "controller disabled" else
                               [expected_raw, expected_mpidr, expected_stage, 0x32474944])
        checks["entry_diagnostic_exact"] = diagnostic_values == expected_diagnostic
        checks["entry_diagnostic_copy_exact_four_words"] = diagnostic_copy_writes == [
            {"address": vm.DATA+0xC4+i*4, "value": value} for i, value in enumerate(diagnostic_values)]
        checks["entry_diagnostic_private_slots_match_mailbox"] = (controller_snapshot is not None and
            diagnostic_values == list(struct.unpack("<4I", uc.mem_read(controller_snapshot["sp"]-80,16))))
        result["entry_diagnostic"] = {"raw_words": [hex(x) for x in diagnostic_values],
            "expected_words": [hex(x) if x is not None else None for x in expected_diagnostic],
            "model_input": "controller F-bit boundary injection" if fault == "entry F0" else
                           ("controller MPIDR boundary input" if fault == "entry CPU1" else "ordinary host model")}
    result.update(synthetic_fault=fault, checks=checks, passed=all(checks.values()),
                  controller_state={k:hex(v) for k,v in state.items()},
                  callback_characters=bytes(callback_chars).decode("ascii", "backslashreplace"),
                  oslog_characters=bytes(oslog_chars).decode("ascii", "backslashreplace"),
                  printf_entries=printf_entries,
                  msgbuf_writes=msgbuf_writes, controller_stack_bytes=(controller_snapshot["sp"]-minimum_stack if minimum_stack is not None else None),
                  stack_canary_address=hex(stack_canary_address) if stack_canary_address is not None else None,
                  snapshots={"original_thumb":endpoint_snapshot,"normalized_a32":normalized_snapshot,
                             "controller_before":controller_snapshot,"controller_after":controller_after,"restored_caller":restored_snapshot},
                  transcript_hex=transcript.hex(), framebuffer_sha256=hashlib.sha256(pixels).hexdigest(),
                  independent_framebuffer_sha256=hashlib.sha256(reference).hexdigest(),
                  report_pass=u32(vm.DATA+0xC0), code_fetches_rejected_after_stop=rejected_fetches)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("macho", type=Path)
    parser.add_argument("--image", type=Path, required=True)
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("-o", "--output", type=Path)
    args = parser.parse_args()
    manifest_path = args.manifest or args.image.with_suffix(".json")
    if args.output:
        for p in (args.macho, args.image, manifest_path):
            if (args.output.resolve() == p.resolve() or
                    (args.output.exists() and p.exists() and args.output.samefile(p))):
                parser.error("output must not overwrite any input file")
    macho, image = args.macho.read_bytes(), args.image.read_bytes()
    manifest = json.loads(manifest_path.read_text())
    positive = audit(macho, image, manifest)
    entry_diagnostics = manifest.get("console", {}).get("printf_log", {}).get("entry_diagnostics_enabled", False)
    sctlr_diagnostics = manifest.get("console", {}).get("printf_log", {}).get("sctlr_diagnostics_enabled", False)
    faults = ["callback disabled", "controller disabled"]
    if entry_diagnostics:
        faults += ["entry F0", "entry CPU1"]
    negatives = [audit(macho, image, manifest, fault) for fault in faults]
    negative_checks = {case["synthetic_fault"]:
                       (not case["passed"] and case["report_pass"] == 0 and
                        len(case["stops"]) == 1 and case["stops"][0]["reason"] == "terminal report")
                       for case in negatives}
    if entry_diagnostics:
        for case in negatives:
            f = case["synthetic_fault"]
            negative_checks[f] = (negative_checks[f] and
                case["checks"]["entry_diagnostic_exact"] and
                case["checks"]["entry_diagnostic_copy_exact_four_words"] and
                case["checks"]["entry_diagnostic_private_slots_match_mailbox"])
            if f in ("entry F0", "entry CPU1"):
                negative_checks[f] = (negative_checks[f] and not case["printf_entries"] and
                    case["controller_state"]["magic"] == "0x0" and
                    case["checks"]["controller_complete_context_restored"] and
                    case["checks"]["vm_caller_complete_context_restored"] and
                    case["checks"]["display_mmio_sequence_exact"] and
                    case["checks"]["framebuffer_independent_pixel_reference"])
    if sctlr_diagnostics:
        for case in negatives:
            f = case["synthetic_fault"]
            negative_checks[f] = negative_checks[f] and all(case["checks"][k] for k in SCTLR_CHECKS)
    report = {"scope": "host-only single-instance candidate replay; negative mutations remain in memory",
              "positive": positive, "negative_cases": negatives,
              "negative_checks": negative_checks,
              "passed": positive["passed"] and all(negative_checks.values())}
    text = json.dumps(report, indent=2) + "\n"
    if args.output:
        args.output.write_text(text)
    else:
        print(text, end="")
    raise SystemExit(0 if report["passed"] else 1)


if __name__ == "__main__":
    main()
