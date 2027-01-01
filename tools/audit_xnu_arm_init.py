#!/usr/bin/env python3
"""AI1 and MB1 host replay. No device access, no seed/guard/register dumps."""
import argparse
from collections import Counter, deque
import ctypes
import json
from pathlib import Path
import struct

from capstone import CS_ARCH_ARM, CS_MODE_ARM, CS_MODE_THUMB, Cs
from unicorn import (Uc, UcError, UC_ARCH_ARM, UC_MODE_ARM, UC_MODE_THUMB, UC_QUERY_MODE,
                     UC_HOOK_CODE, UC_HOOK_MEM_INVALID, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE,
                     UC_MEM_READ_UNMAPPED, UC_MEM_WRITE_UNMAPPED)
from unicorn import arm_const as arm

import aries_bootimg as boot
import arm_init as ai
import vm_mem_bootstrap as mb
import audit_xnu_vm_mem as mem
import audit_xnu_board_clock as board
import board_timer as bt
import dgt_clock_provider as dgt
import vm_bootstrap as vm
from build_arm_init_probe import section, PAYLOAD
from build_kernel_entry_probe import make_table_model
from build_kernel_mmu_probe import console_table_entries
from patch_aries_kernelcache import EXPECTED_SOURCE_SHA256

BASE = ai.BASE
CPU = 0x803EA000
FB = 0x90000000
PITCH = 2160
STOP = ai.REPORT + 0x100
PANIC_STOP = 0xFFFF0644
GUARD = 0x80456000
ENTROPY = 0x803EA91C
VARIANTS = ("original", "write trace", "F0", "alternate SP", "raw wrap",
            "vm rejection", "CPU1", "tree changed", "empty input", "short input", "zero input",
            "wrong PA", "token changed", "callback changed", "missing clear", "wrong guard",
            "arm caller changed", "machine caller changed", "size changed", "label changed")
ERRORS = {"CPU1": 2, "tree changed": 6, "empty input": 7, "wrong PA": 11,
          "token changed": 20, "callback changed": 21, "missing clear": 36, "wrong guard": 35,
          "arm caller changed": 33, "machine caller changed": 34, "size changed": 38,
          "label changed": 30}
MILESTONES = (0x800D6150, 0x800D6424, 0x800D73F4, 0x800D8710, 0x800D8714,
              0x800D5B1C, 0x800D5C9A, 0x800D5CF0, 0x800D5D02, 0x800D5D8E, 0x800D5DD2,
              0x800D5DD6, 0x800D5DDE, 0x800D5E42, 0x800D5E52, 0x800D5E68, 0x800D873A,
              0x800D874C, 0x800D8766, 0x800D8782, 0x800D8786, 0x800C7EC6, 0x800C7F52,
              0x800C804E, 0x800C8074, 0x800C80B0, 0x800C80C6, 0x800D878A, 0x800D879A,
              0x800D879C, 0x800DB92A, 0x800DBA0A, 0x800DBA0C, 0x8003CBD0, 0x8003CBF0,
              0x8003CC06, 0x8003CC34, 0x8003CC50, 0x8003CC6C, 0x8003CC8A,
              0x8003CD08, ai.ENDPOINT, ai.CODE+0x800, ai.REPORT)
FORBIDDEN = (0x80007FC8, 0x8000800C, 0x8000803C, 0x80008058, 0x800079E0, 0x800079E8,
             0x800D5C04, 0x800D5C0C, 0x800D5CCE, 0x800D8D24, 0x802580CE, 0x8003CD18,
             bt.GET, bt.SET, 0x800310B2, 0x800311B4, 0x8036FD38, 0x80031160, 0x80030788)
# Only the additional memory tracing run rewrites the seven host IT blocks.
# BHS skips the same three instructions as ITTT LO, BEQ skips each ITT NE.
IT_BRANCHES = ((0x800D8B98, "3ebf", "03d2"),
               *((pc, "1cbf", "03d0") for pc in (0x80008FEE, 0x80008FFC, 0x8000900A,
                                                   0x80009018, 0x80009026)),
               (0x80009034, "1cbf", "02d0"))


def put(m, addr, v):
    m.mem_write(addr, struct.pack("<I", v))


def word(m, addr):
    return struct.unpack("<I", m.mem_read(addr, 4))[0]


def raster(lines, vectors, *, diagnostic=False, rows=None):
    expected = rows if rows is not None else (42 if diagnostic else 32)
    if len(lines) != expected or not all(len(line) <= 31 and all(32 <= ord(c) < 96 for c in line)
                                   for line in lines):
        raise ValueError("invalid report dimensions or characters")
    pixels = bytearray((832 if diagnostic or (rows or 0) > 32 else 640) * PITCH)
    for row, text in enumerate(lines):
        for dy in range(16):
            cursor = (16 + row*19 + dy)*PITCH + 48
            for c in text:
                glyph = vectors[0x800+ord(c)-32]
                if c != " " and not glyph:
                    raise ValueError("missing report glyph")
                bits = vectors[0x840+8*glyph+dy//2]
                for x in range(8):
                    if bits & (128 >> x):
                        pixels[cursor:cursor+6] = b"\xff"*6
                    cursor += 6
                cursor += 6
    return pixels


def expected_shadow(source):
    if len(source) != ai.PAGE:
        raise ValueError("expected one low-vector page")
    expected = bytearray(source)
    expected[0x80:0x88] = b"XSOMNNUR"
    expected[0x90:0xa0] = struct.pack("<4I", *([0x51A1CAFE]*4))
    struct.pack_into("<II", expected, 0x25c, 0x843E9000, 0x843D5C98)
    return expected


def context(m):
    return ([m.reg_read(getattr(arm, f"UC_ARM_REG_R{i}")) for i in range(13)],
            m.reg_read(arm.UC_ARM_REG_SP), m.reg_read(arm.UC_ARM_REG_LR),
            m.reg_read(arm.UC_ARM_REG_CPSR) & 0xF80F03FF,
            [m.reg_read(getattr(arm, f"UC_ARM_REG_D{i}")) for i in range(32)])


MB_VARIANTS = mem.GOOD + VARIANTS[5:] + tuple(mem.BROKEN) + tuple(mem.SILENT) + (mem.PANIC,) + tuple(mem.CACHE_CASES)


def replay(image, manifest, variant="original", *, vm_mem=False, vm_mem_diag=False,
           vm_mem_dyn=False, queue_experiment=None):
    # A separate host-only queue study may observe the original code past the
    # frozen MB2 rejection. It has a separate verdict; default replay is intact.
    if queue_experiment is not None and (not vm_mem_diag or variant != "original"):
        raise ValueError("offline queue experiment requires the original MB2 model")
    if vm_mem_dyn:
        import vm_mem_dynamic as dynamic
        diagnostic = None
    else:
        dynamic = None
        if vm_mem_diag:
            import vm_mem_diagnostic as diagnostic
        else:
            diagnostic = None
    vm_mem = vm_mem or vm_mem_diag or vm_mem_dyn
    probe = dynamic or diagnostic or (mb if vm_mem else ai)
    allowed = (dynamic.GOOD + tuple(dynamic.BROKEN)) if vm_mem_dyn else (MB_VARIANTS if vm_mem else VARIANTS)
    if variant not in allowed:
        raise ValueError(f"unknown {probe.TITLE[:3]} model variant")
    extra_cp = dynamic.EXTRA_CP if vm_mem_dyn else mem.EXTRA_CP
    memory = mem.Trace(variant, diagnostic=diagnostic, dynamic=dynamic) if vm_mem else None
    good = variant in (dynamic.GOOD if vm_mem_dyn else mem.GOOD if vm_mem else VARIANTS[:5])
    if (ai.sha(image) != manifest["image_sha256"] or manifest["checkpoint"] != probe.CHECKPOINT
            or manifest["source_kernelcache_sha256"] != EXPECTED_SOURCE_SHA256
            or boot.inspect(image)["cmdline"].split()[-1] != probe.MARKER):
        raise ValueError("arm_init image identity mismatch")
    kernel = image[boot.PAGE_SIZE:boot.PAGE_SIZE+manifest["kernel_size"]]
    payload = image[PAYLOAD:boot.PAGE_SIZE+manifest["kernel_size"]]
    if len(payload) != ai.END-BASE or section(image, ai.TREE, 208) != ai.tree(section(image, ai.SEED, 64)):
        raise ValueError("AI1 payload or ADT mismatch")
    full_trace = variant == "write trace"
    render = True if vm_mem_dyn else variant in (mem.RENDER if vm_mem else ("original", "F0", "token changed"))
    if diagnostic and variant in mem.CACHE_CASES:
        render = True
    if queue_experiment is not None:
        render = False
    report_bytes = len(probe.FIELDS) * 4
    clear_height = 832 if (diagnostic or vm_mem_dyn) else 640
    late_panic = variant == mem.PANIC
    panic = variant in ("short input", "zero input") or late_panic
    panic_lr = 0x800419CD if late_panic else 0x800C815D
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
    uc.mem_map_ptr(0xFFFF0000, 0x1000, 7, pointer+0x4000)
    uc.mem_write(0x80000000, kernel[:0x1000])
    uc.mem_write(BASE, payload)
    if variant == "dirty RAM":
        uc.mem_write(0x8540A000, b"\xa5"*(0x87000000-0x8540A000))
    initial_sections = make_table_model(0x80000000, 0x84000000, 0x03000000, 0x84007084)
    initial_sections.update(console_table_entries(True))
    initial_sections.update(dgt.TABLE_ENTRIES)
    for slot, value in initial_sections.items():
        uc.mem_write(0x81400000 + slot*4, struct.pack("<I", value))
    uc.mem_write(0x814093C0, struct.pack("<I", 0x84004412))
    uc.reg_write(arm.UC_ARM_REG_CPSR, 0x60000193)
    uc.reg_write(arm.UC_ARM_REG_C1_C0_2, 0xF << 20)
    uc.reg_write(arm.UC_ARM_REG_FPEXC, 1 << 30)
    uc.reg_write(arm.UC_ARM_REG_SP, 0x803E1FF0 if variant == "alternate SP" else 0x803E6FB0)
    uc.reg_write(arm.UC_ARM_REG_LR, 0x82001001)
    uc.reg_write(arm.UC_ARM_REG_R0, 0x80000800)
    cpvalues = {
        ("p15", "0", "c13", "c0", "3"): 0,
        ("p15", "0", "c0", "c0", "0"): 0x511F06F0,
        ("p15", "0", "c0", "c0", "5"): 0x80000000,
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
    regs = {f"r{i}": getattr(arm, f"UC_ARM_REG_R{i}") for i in range(13)}
    regs.update(sp=arm.UC_ARM_REG_SP, lr=arm.UC_ARM_REG_LR,
                pc=arm.UC_ARM_REG_PC, ip=arm.UC_ARM_REG_R12,
                fp=arm.UC_ARM_REG_R11, sl=arm.UC_ARM_REG_R10, sb=arm.UC_ARM_REG_R9)
    decoders = {False: Cs(CS_ARCH_ARM, CS_MODE_ARM), True: Cs(CS_ARCH_ARM, CS_MODE_THUMB)}
    cpinst, decoded = {}, {}
    candidates = [(a, a >= 0x80010000) for a in board.KNOWN_CP]
    if vm_mem:
        candidates.extend((addr, True) for addr in mb.THREAD_READS)
        candidates.extend((addr, False) for addr in extra_cp)
    # Appended executable code has known A32 entry ranges and literal pools;
    # CP-register encodings in these ranges are installed only as encountered.
    for page in (dgt.VA, vm.VA, bt.VA, ai.CODE):
        spans = ((0, 0x400), (0x400, 0x680)) if vm_mem_dyn and page == bt.VA else (
                (0, 0x400), (0x400, 0x700), (0x700, 0xA00))
        for start, end in spans:
            candidates.extend((i.address, False) for i in decoders[False].disasm(
                bytes(uc.mem_read(page+start, end-start)), page+start)
                              if i.mnemonic in ("mrc", "mcr"))
    for address, thumb in candidates:
        item = next(decoders[thumb].disasm(bytes(uc.mem_read(address, 4)), address, count=1), None)
        if item is None or item.mnemonic not in ("mrc", "mcr"):
            raise ValueError(f"known CP instruction changed at {address:#x}")
        if vm_mem and (address in mb.THREAD_READS or address in extra_cp):
            expected = (extra_cp.get(address) or f"p15, #0, {mb.THREAD_READS[address]}, c13, c0, #4")
            if item.mnemonic != "mrc" or item.op_str != expected:
                raise ValueError(f"MB1 system register changed at {address:#x}")
        cpinst[address] = item
        uc.mem_write(address, bytes.fromhex("aff30080") if thumb else bytes.fromhex("0000a0e1"))
    if full_trace:
        for address, before, after in IT_BRANCHES:
            if uc.mem_read(address, 2) != bytes.fromhex(before):
                raise ValueError(f"trace-only IT preimage changed at {address:#x}")
            uc.mem_write(address, bytes.fromhex(after))
    initial_code = uc.mem_read(dgt.VA, 6*ai.PAGE)
    # The existing arm_init entry banner saves the boot arguments pointer once.
    expected_prefix = bytearray(kernel[:4096])
    struct.pack_into("<I", expected_prefix, 0x7f4, ai.ARGS)
    if variant == "tree changed":
        struct.pack_into("<I", expected_prefix, 0x830, 0)
    initial_tree = section(image, ai.TREE, 208)
    original_page = section(image, 0x80003000)
    # Paint over a nonzero background so a missing clear is detectable.
    if render or panic:
        uc.mem_write(FB, b"\x55"*(PITCH*1280))
    # Pre-arm_init state initialized by the loader before the entry banner.
    put(uc, dgt.DATA+0x980, 0)
    put(uc, dgt.DATA+0x9ac, 0)
    raw = (1000, 1020, 6020, 6751020, 6751021)
    if variant == "raw wrap":
        raw = tuple((x-6751021) & board.MASK32 for x in raw)
    queues = {0x0208A028: deque(v for x in raw for v in (x, x)), 0x0200A028: deque(raw[1:3])}
    mmio_values = {0x0200A088: 0}
    writes, reg_reads, clock_reads, clean, copied, cleared = [], [], [], [], [], []
    stores, stages, commits, aliases, delays, sites = [], [], [], [], [], []
    vector_writes, init_stages = [], []
    prefix_writes, code_writes, shadow_writes, fb_errors = [], [], [], []
    snapshots, restored, evidence = {}, {}, {}
    counts, history, stop = Counter(), deque(maxlen=10), []
    interrupt_mask_lost = False
    steps = 0
    injected = False
    trace_pc = 0
    at_report = lower_screen = None
    milestones = (MILESTONES[:-3] + (mb.START, ai.CODE+0x800, mb.ENTER, ai.ENDPOINT,
                  mb.PAGES, mb.QUEUED) + (0x800C7EC6, 0x800C80C6)*8 +
                  (mb.ENDPOINT, mb.TERMINAL, ai.REPORT)) if vm_mem else MILESTONES
    checkpoints = set(milestones)
    first_check = mb.START if vm_mem else ai.ENDPOINT
    watch = {0x800D6424: (0x800D642C, 0x2BCB0A), 0x800D73F4: (0x800D73F8, 0xED14),
             0x800D8710: (0x800D8714, 1), 0x800D8782: (0x800D8786, 1)}
    changed = {"tree changed": (ai.ARGS+0x30, 0),
               "token changed": (ai.SHADOW+0x90, 0), "callback changed": (CPU+0x80, 0),
               "missing clear": (ai.SEED+60, 1), "size changed": (0x80407B78, 0)}
    forbidden = FORBIDDEN
    if vm_mem:
        forbidden = tuple(pc for pc in FORBIDDEN if pc not in (0x802580CE, 0x8003CD18)) + (
            0x8003EDF6, 0x8003EEA0, 0x8003F288, 0x8004084C, 0x80008070, 0x8009A6B2)
    failures = set(forbidden + board.PANICS + (dgt.VA+0xa00, vm.VA+0xa00, STOP, PANIC_STOP))

    if vm_mem:
        failures.update((mem.EARLY_STOP, mem.SILENT_STOP))

    def reg(name):
        return uc.reg_read(regs[name])

    def u32(address):
        return word(uc, address)

    def translate(va):
        n = cpvalues[("p15", "0", "c2", "c0", "2")] & 7
        one = bool(n and va >= (1 << (32-n)))
        ttbr = cpvalues[("p15", "0", "c2", "c0", "1" if one else "0")]
        table = ttbr & ~((1 << (14 if one else 14-n))-1)
        index = va >> 20 if one else (va >> 20) & ((1 << (12-n))-1)
        first = u32(table + index*4)
        if first & 3 == 2 and not first & (1 << 18):
            return (first & 0xfff00000) | (va & 0xfffff)
        if first & 3 == 1:
            second = u32((first & 0xfffffc00) + ((va >> 12) & 255)*4)
            if second & 2:
                return (second & 0xfffff000) | (va & 0xfff)
            if second & 3 == 1:
                return (second & 0xffff0000) | (va & 0xffff)
        return None

    def model_cp(pc, item):
        nonlocal injected
        op = [s.strip() for s in item.op_str.split(",")]
        key = (op[0], op[1].lstrip("#"), op[3], op[4], op[5].lstrip("#"))
        if "c15" in key or "c14" in key:
            raise ValueError("unapproved system register")
        if item.mnemonic == "mcr":
            cpvalues[key] = reg(op[2])
            if pc == 0x80002938:
                clean.append(cpvalues[key])
        else:
            if key == ("p15", "0", "c7", "c4", "0"):
                pa = translate(cpvalues[("p15", "0", "c7", "c8", "0")])
                cpvalues[key] = pa & 0xfffff000 if pa is not None else 1
            if key not in cpvalues:
                raise ValueError("unmodeled MRC")
            value = cpvalues[key]
            if vm_mem and key == mem.CCSIDR:
                selector = cpvalues.get(mem.CSSELR)
                if vm_mem_dyn and selector == 2 and variant in dynamic.CACHE_GEOMETRY:
                    value = dynamic.CACHE_GEOMETRY[variant][0]
                    injected = True
                if variant in mem.CACHE_CASES and selector == 2:
                    value = mem.CACHE_CASES[variant][0]
                    injected = True
                if queue_experiment is not None and selector == 2:
                    value = queue_experiment.ccsidr
                memory.cache_reads.append((pc, selector, value))
            uc.reg_write(regs[op[2]], value)

    def mutate(pc):
        # Perturb only a named test, at its consumer. Never fix up execution.
        if pc == 0x800D8710 and variant == "vm rejection":
            put(uc, dgt.DATA+4, 1)
        elif pc == ai.CODE and variant == "CPU1":
            cpvalues[("p15", "0", "c0", "c0", "5")] |= 1
        elif pc == ai.CODE and variant in ("tree changed", "empty input"):
            if variant == "empty input":
                uc.mem_write(ai.SEED, bytes(64))
            else:
                put(uc, *changed[variant])
        elif pc == 0x800D5D8E and variant == "wrong PA":
            uc.reg_write(regs["r2"], reg("r2") + 4)
        elif pc == 0x800D8782 and variant in ("token changed", "callback changed"):
            put(uc, *changed[variant])
        elif pc == 0x800D8786 and variant in ("short input", "zero input"):
            if variant == "short input":
                put(uc, ai.SEED-4, 60)
            else:
                uc.mem_write(ai.SEED, bytes(64))
        elif pc == first_check and variant in ("missing clear", "size changed"):
            put(uc, *changed[variant])
        elif pc == first_check and variant == "wrong guard":
            put(uc, reg("sp")+0x84, u32(GUARD) ^ 1)
        elif pc == first_check and variant in ("arm caller changed", "machine caller changed"):
            put(uc, u32(ai.STATE+0x14) - (4 if variant == "arm caller changed" else 24), 0)
        elif pc == first_check and variant == "label changed":
            uc.reg_write(regs["r0"], reg("r0")+1)
        else:
            return False
        return True

    def code(m, pc, size, _):
        nonlocal steps, injected, trace_pc, interrupt_mask_lost, at_report, lower_screen
        steps += 1
        trace_pc = pc
        counts[pc] += 1
        if pc not in decoded:
            thumb = bool(m.query(UC_QUERY_MODE) & UC_MODE_THUMB)
            ins = cpinst.get(pc) or next(decoders[thumb].disasm(bytes(m.mem_read(pc, size)), pc, count=1), None)
            if not ins or (ins.mnemonic.startswith(("mcr", "mrc", "mrrc", "mcrr")) and pc not in cpinst):
                raise ValueError(f"unknown opcode or system register at {pc:#x}")
            decoded[pc] = ins
        # Each clear-loop instruction runs once per framebuffer word. MB2's
        # 832 rows need 449280 visits; keep the old bound for every other PC.
        visit_budget = max(400000, clear_height*PITCH//4) if pc in (
            ai.REPORT+0x14, ai.REPORT+0x18, ai.REPORT+0x1C) else 400000
        if steps > (7500000 if vm_mem_dyn else 6000000 if vm_mem else 4000000) or counts[pc] > visit_budget:
            raise ValueError("loop budget")
        history.append(pc)
        if pc in checkpoints:
            sites.append(pc)
        if pc == 0x80026D80 and late_panic:
            evidence["input_panic"] = reg("lr") == panic_lr and counts[0x800419C8] == 1
        elif pc == 0x80026D80 and panic:
            evidence["input_panic"] = (reg("lr") == 0x800C815D and reg("r0") == 0x803978F9
                and reg("r1") == 64 and reg("r2") == (60 if variant == "short input" else 0))
        elif pc in failures or (pc == ai.REPORT and not render):
            stop.append(pc)
            m.emu_stop()
            return
        if (vm_mem and 0xC0000000 <= pc < 0xFFFF0000) or ai.SHADOW <= pc < ai.END or 0x853fa000 <= pc < 0x853fc000:
            raise ValueError("ran non-executable private data")
        if pc in cpinst:
            model_cp(pc, cpinst[pc])
        if pc == 0x800D8710 and variant == "F0":
            m.reg_write(arm.UC_ARM_REG_CPSR, m.reg_read(arm.UC_ARM_REG_CPSR) & ~0x40)
        if pc in (0x800D8710, ai.CODE, 0x800D5D8E, 0x800D8782, 0x800D8786, first_check):
            injected |= mutate(pc)
        if vm_mem and variant in mem.SILENT and pc in (mb.RETURN, mb.ENDPOINT, 0x800D8710):
            injected |= memory.bad_table(pc, cpvalues, m, put, translate)
        if vm_mem and pc in memory.points:
            injected |= memory.on_pc(m, pc, reg, u32, put, translate, context)
        if queue_experiment is not None and pc in (mb.PAGES, mb.ENDPOINT):
            action = queue_experiment.on_pc(m, pc, translate)
            if action == "stop":
                stop.append(pc)
                m.emu_stop()
            # At A, the experiment replays the overwritten MOVW and resumes
            # Thumb at PAGES+4. At B it stops before the old terminal hook.
            return
        if pc in watch:
            end, r0 = watch[pc]
            gprs, sp, lr, flags, fp = context(m)
            gprs[0] = r0
            snapshots[end] = (gprs, sp, 0x800D8787 if pc == 0x800D8782 else lr, flags, fp)
        if pc in snapshots:
            restored[pc] = context(m) == snapshots[pc]
        if counts[0x800D8710] and at_report is None:
            if not (m.reg_read(arm.UC_ARM_REG_CPSR) & 0x80):
                interrupt_mask_lost = True
        if pc == 0x800D5DDE:
            evidence["clean_args"] = (reg("r0"), reg("r1")) == (ai.SHADOW, ai.PAGE)
        elif pc == 0x800D873A:
            evidence["pe_args"] = (reg("r0"), reg("r1")) == (1, CPU)
        elif pc == 0x800D874C:
            evidence["clock_source"] = (reg("r0"), reg("r4")) == (CPU, bt.RTCLOCK_DATA)
        elif pc == 0x800C7F52 and not counts[ai.ENDPOINT]:
            evidence["original_property"] = reg("r0") == ai.SEED-36
        elif pc == 0x800C7FDA:
            evidence["original_copy"] = m.mem_read(ENTROPY, 64) == initial_tree[0x90:]
        elif pc == 0x800C8052:
            evidence["clock_units"] = reg("r0") + (reg("r1") << 32) == 4*((raw[-1]-raw[0]) & board.MASK32)
        elif pc == 0x800D879A:
            evidence["protect_word"] = reg("r1") == GUARD and reg("r0") != 0 and not reg("r0") & 0xff00
        elif pc == 0x800DB92A:
            evidence["arm_link"] = reg("lr") == 0x800D87A1
        elif pc == 0x8003CBD0:
            evidence["machine_link"] = reg("lr") == 0x800DBA11
        elif pc == ai.ENDPOINT:
            evidence["guard_saved"] = u32(GUARD) == u32(reg("sp")+0x84) != 0
            evidence["label"] = reg("r0") == 0x80392F7A and reg("lr") == 0x8003CC8F
        elif pc == ai.REPORT:
            at_report = m.mem_read(probe.STATE, report_bytes)
            lower_screen = m.mem_read(FB+PITCH*clear_height, PITCH*(1280-clear_height))
        if pc in (ai.REPORT+0xc0, 0xffff0620, 0xffff063c) or 0x84000c70 <= pc < 0x84000d00:
            item = decoded[pc]
            if item.mnemonic == "subs" and item.op_str == "r3, r3, #1":
                branch = next(decoders[False].disasm(bytes(m.mem_read(pc+4, 4)), pc+4))
                if branch.mnemonic == "bne" and branch.op_str == f"#{pc:#x}":
                    delays.append((pc, reg("r3")))
                    m.reg_write(regs["r3"], 1)  # execute the real last SUBS/BNE

    def timer_read(m, access, address, size, value, _):
        if size != 4 or address not in {*queues, *mmio_values}:
            raise ValueError("unexpected MMIO read")
        if vm_mem and translate(address) != address:
            raise ValueError("timer read lost its identity mapping")
        reg_reads.append(address)
        if address in queues:
            if not queues[address]:
                raise ValueError("extra DGT read")
            sample = queues[address].popleft()
            if address == 0x0208A028:
                clock_reads.append(sample)
        else:
            sample = mmio_values[address]
        put(m, address, sample)

    def write(m, access, address, size, value, _):
        if address < 0x80000000:
            if size != 4 or (address, value) not in board.EXPECTED_DGT_WRITES + board.EXPECTED_DISPLAY_WRITES:
                raise ValueError("unexpected MMIO write")
            if vm_mem and translate(address) != address:
                raise ValueError("peripheral write lost its identity mapping")
            writes.append((address, value))
            if address < 0x02100000:
                mmio_values[address] = value
            return
        if FB <= address < FB+PITCH*1280:
            if vm_mem and at_report is not None:
                page = address & ~4095
                if page not in memory.display_pages:
                    if translate(page) != 0x89100000+page-FB:
                        raise ValueError("report framebuffer translation changed")
                    memory.display_pages.add(page)
            if at_report is not None and address+size > FB + PITCH*clear_height:
                fb_errors.append(trace_pc)
            return
        va = address-0x4000000 if 0x84000000 <= address < 0x87000000 else address
        if 0xffff0000 <= va < 0xffff1000 or 0x80004000 <= va < 0x80005000:
            vector_writes.append((trace_pc, address, size, value))
        if va < BASE:
            prefix_writes.append((trace_pc, va, size))
        if dgt.VA <= va < ai.SHADOW:
            code_writes.append(trace_pc)
        if ai.SHADOW <= va < ai.TREE:
            shadow_writes.append((va, size))
        if ai.TREE <= va < ai.STATE:
            cleared.append((trace_pc, va, size, value == 0))
        if ENTROPY <= va < ENTROPY+64 and counts[0x800C7F52]:
            copied.append((trace_pc, va, size))
        if vm_mem:
            if va == ai.STATE+4:
                init_stages.append(value)
            if counts[mb.START]:
                memory.write(trace_pc, va, size, value)
        if va == probe.STATE+4:
            stages.append(value)
        if va == probe.STATE+0x78:
            commits.append((trace_pc, value == 0, value == (mb.COOKIE if vm_mem else 0x3149414B)))
        if CPU+0x74 <= va <= CPU+0x88 and counts[0x800D874C]:
            stores.append((trace_pc, va-CPU, value, size))

    def invalid(m, access, address, size, value, _):
        if vm_mem and access not in (UC_MEM_READ_UNMAPPED, UC_MEM_WRITE_UNMAPPED):
            return False
        pa = translate(address)
        if pa is None or not 0x84000000 <= pa < 0x87000000:
            return False
        va, pa = address & ~4095, pa & ~4095
        if vm_mem and (not 0xC0000000 <= va < 0xFFFF0000 or not mb.PA_START <= pa < 0x87000000):
            raise ValueError("unexpected MB1 dynamic alias")
        if vm_mem:
            first = u32(0x81404000 + (va >> 20)*4)
            l2 = first & ~1023
            if (first & 1023 != 1 or not 0x84000000 <= l2 < 0x87000000 or
                    u32(l2 + ((va >> 12) & 255)*4) != pa+0x413):
                raise ValueError("MB1 dynamic mapping is not a privileged RW/XN small page")
        m.mem_map_ptr(va, 4096, 3 if vm_mem else 7, pointer+pa-0x84000000)
        aliases.append((va, pa))
        return True

    uc.hook_add(UC_HOOK_CODE, code)
    uc.hook_add(UC_HOOK_MEM_READ, timer_read, begin=0x02000000, end=0x05100FFF)
    if diagnostic:
        def diagnostic_read(m, access, address, size, value, _):
            memory.read(trace_pc, address, size)
        for lo, hi in ((mem.GEOMETRY, mem.REFILL+3), (mem.COLOR_MASK, mem.COLOR_MASK+3),
                       (mb.ARRAY, mb.ARRAY+mb.COUNT*mb.STRIDE-1)):
            uc.hook_add(UC_HOOK_MEM_READ, diagnostic_read, begin=lo, end=hi)
    if full_trace and not vm_mem:
        uc.hook_add(UC_HOOK_MEM_WRITE, write)
    else:
        # Unicorn 2.1.4 loses a native IT return if we trace the low-vector
        # bcopy destination directly. Verify that page independently below.
        for lo, hi in ((0x02000000, 0x05100fff), (0x80000000, 0x80000fff),
                       (0x80004000, 0x80004fff), (0x84004000, 0x84004fff), (0xffff0000, 0xffff0fff),
                       (CPU, CPU+0xfff), (dgt.VA, ai.SHADOW-1), (ai.TREE, ai.END-1),
                       (0x84000000, 0x84000fff), (dgt.PA, 0x853fbfff), (FB, dgt.DATA+4095)):
            uc.hook_add(UC_HOOK_MEM_WRITE, write, begin=lo, end=hi)
        if full_trace:
            for lo, hi in mem.TRACE_RANGES:
                uc.hook_add(UC_HOOK_MEM_WRITE, write, begin=lo, end=hi)
        if vm_mem_dyn:
            for lo, hi in ((dynamic.DESC, dynamic.DESC + dynamic.COUNT * dynamic.STRIDE - 1),
                           (dynamic.QUEUE & ~0xfff, (dynamic.QUEUE & ~0xfff) + 0xfff)):
                uc.hook_add(UC_HOOK_MEM_WRITE, write, begin=lo, end=hi)
    uc.hook_add(UC_HOOK_MEM_INVALID, invalid)
    try:
        uc.emu_start(0x800D6151, 0, count=7600000 if vm_mem_dyn else 6100000 if vm_mem else 4100000)
    except (UcError, ValueError) as exc:
        return dict(variant=variant, passed=False, error=str(exc), recent_pcs=list(map(hex, history)),
                    steps=steps, checks={})
    words = struct.unpack(f"<{len(probe.FIELDS)}I", uc.mem_read(probe.STATE, report_bytes))
    init_words = struct.unpack("<31I", uc.mem_read(ai.STATE, 124))
    vm_fail = variant == "vm rejection"
    end = (vm.VA+0xa00 if vm_fail else PANIC_STOP if panic else STOP if render else ai.REPORT)
    if queue_experiment is not None:
        end = mb.ENDPOINT
    if vm_mem and variant in mem.SILENT:
        end = mem.SILENT[variant]
    table = cpvalues[("p15", "0", "c2", "c0", "1" if vm_mem else "0")] & 0xffffc000
    coarse = u32(table+0x813*4) & ~0x3ff
    expected_stores = [(0x800D874E, 0x7C, 0, 4), (0x800D8752, 0x74, bt.GET, 4),
                       (0x800D8756, 0x78, bt.SET, 4), (0x800D875A, 0x80, dgt.VA+0x700, 4),
                       (0x800D8760, 0x84, 0, 4), (0x800D8766, 0x88, 0, 4)]
    # Two native stores must remain data even when read through the high alias.
    vectors = bytearray(section(image, 0x80004000))
    static_start = u32(ai.ARGS+16)
    static_end = u32(0x80437E28 if vm_mem else 0x80437E5C)
    vector_hole = not any(vectors[0x480:0x500])
    struct.pack_into("<II", vectors, 0x4b4, static_start, (static_end-static_start) & board.MASK32)
    expected_vector_writes = [(0x800D816A, 0x800044B4, 4, static_start),
                              (0x800D816E, 0x800044B8, 4, static_end-static_start)]
    if vm_mem and counts[0x8003D6B8]:
        for pc, addr, value in mem.LOW_GLO:
            expected_vector_writes.append((pc, addr, 4, value))
            if addr == 0x800044C4 and variant == "low globals":
                value = 0  # Explicit test mutation after the original store.
            struct.pack_into("<I", vectors, addr-0x80004000, value)
    checks = {
        "reserved_low_globals": vector_hole,
        "native_static_fields": (static_start, static_end) == (0x85400000, 0x85445000) and vector_writes == expected_vector_writes,
        "shared_high_vector": uc.mem_read(0xffff0000, ai.PAGE) == vectors,
        "expected_stop": stop == [end],
        "fault_injected_only_as_requested": injected == (not good or bool(
            vm_mem_dyn and variant in dynamic.CACHE_GEOMETRY)),
        "irq_masked_from_vm": not interrupt_mask_lost,
        "no_forbidden_execution": not any(counts[p] for p in forbidden),
        "only_expected_panic": sum(counts[p] for p in board.PANICS) == int(panic),
        "dgt_and_display_only": writes == list(board.EXPECTED_DISPLAY_WRITES)
                                  + list(board.EXPECTED_DGT_WRITES) + list(board.EXPECTED_DISPLAY_WRITES)*(render or panic),
        "no_code_writes": not code_writes and uc.mem_read(dgt.VA, 6*ai.PAGE) == initial_code,
        "prefix_intact": uc.mem_read(0x80000000, 4096) == expected_prefix,
        "no_alias_of_private_data": all(not 0x853f4000 <= pa < 0x853fc000 for _,pa in aliases),
        "only_entry_save_in_prefix": prefix_writes == [(0x84000C78, 0x800007F4, 4)],
        "tables": table == 0x85404000 and 0x8540A000 <= coarse < 0x87000000 and
                  all(u32(coarse+((va >> 12) & 255)*4) == va+0x4000000+(0x612 if va < ai.SHADOW else 0x413)
                      for va in range(dgt.VA, ai.END, ai.PAGE)) and u32(0x814093c0) == 0x84004612,
    }
    if queue_experiment is not None:
        checks.update(queue_experiment.checks(uc, memory, counts, reg, translate))
    elif good:
        checks.update(
            original_path=tuple(sites) == milestones,
            dgt_read_order=reg_reads == [0x0200A088, 0x0200A02C, 0x0200A088, 0x0200A02C, 0x0200A034]
                          + [0x0208A028]*4 + [0x0200A028] + [0x0208A028]*2 + [0x0200A028] + [0x0208A028]*4,
            banner_delays=len(delays) == 2+render and all(n == 0x1000000 for _, n in delays),
            veneer_counts=all(counts[addr] == counts[ai.VENEERS+i*8] == counts[target] ==
                              (mb.MAP_COUNT if addr == mb.RETURN else 1)
                              for i, (addr, _, target, _) in enumerate(probe.SITES)),
            four_contexts=len(restored) == 4 and all(restored.values()),
            original_installer=stores == expected_stores,
            full_copy=uc.mem_read(ai.SHADOW, ai.PAGE) == expected_shadow(original_page),
            untouched_source=uc.mem_read(0x80003000, ai.PAGE) == original_page,
            low_page_clean=clean == list(range(ai.SHADOW, ai.TREE, 64))+list(range(CPU, CPU+0x2b4, 64)),
            adt_intact_except_input=uc.mem_read(ai.TREE, 208) == initial_tree[:0x90]+bytes(64),
            consumed_in_place=cleared == [(0x800C8118, ai.SEED+i, 4, True) for i in range(0,64,4)],
            copied_once=copied == [(0x800C80F2, ENTROPY+i, 4) for i in range(0,64,4)],
            clock_samples=not any(queues.values()) and clock_reads == [x for sample in raw for x in (sample, sample)]
                          and counts[dgt.VA+0x700] == 4,
            vm_validation=[u32(dgt.DATA+i) for i in (0,4,0x60,0x64,0x68)] == [6,0,0,8,0x800D8710],
            stages=(init_stages if vm_mem else stages) == list(range(9)),
            screen=all(probe.screen_checks(words).values()),
            sp_case=init_words[5] == (0x803e1f80 if variant == "alternate SP" else 0x803e6f40),
            cpu_case=init_words[4] == 0x80000000,
            f_case=bool(init_words[29] & 64) == (variant != "F0"),
            evidence_complete=len(evidence) == 11,
            **evidence)
        if not vm_mem:
            checks["completion"] = len(commits) == 2 and commits[0][1] and commits[1] == (ai.CODE+0xaac, False, True)
        if full_trace:
            touched = Counter(a+i-ai.SHADOW for a,n in shadow_writes for i in range(n))
            required = Counter(i for i in range(4096) if not 0x90 <= i < 0xa0)
            # 0x90-byte aligned copy: 80008FD0 writes through +7F, then
            # 80008FE0 stores the last 32 bytes starting at +70.
            required.update(range(0x70, 0x80))
            required.update(range(0x80, 0x88))
            required.update(range(0x25c, 0x264))
            checks["exact_shadow_write_counts"] = touched == required
    else:
        checks["no_success_cookie"] = not words[probe.FIELDS.index("COMMIT")] and not any(c[2] for c in commits)
        checks["screen_rejected"] = not all(probe.screen_checks(words).values())
        if vm_fail:
            checks["vm_stops_early"] = u32(dgt.DATA+0x60) == 1 and not counts[ai.CODE]
        elif panic:
            checks["panic_input_check"] = evidence.get("input_panic", False) and not counts[mb.ENDPOINT if late_panic else 0x800D879A]
            record = dgt.DATA+0x980
            names = ("PANIC", "PC: 80026D80", f"LR: {panic_lr:08X}", f"CPSR: {u32(record+16):08X}", "FSR: N/A", "FAR: N/A")
            line_offsets = (0xa60, 0xaa0, 0xbe0, 0xae0, 0xb00, 0xb20)
            checks.update(
                post_vm_panic=struct.unpack("<4I", uc.mem_read(record, 16)) == (1, 4, 0x80026D80, panic_lr),
                panic_messages=all(uc.mem_read(dgt.DATA+off,32) == name.encode().ljust(31)+b"\0"
                                   for off,name in zip(line_offsets,names)),
                panic_draw=counts[0xffff0678] == 6 and not counts[ai.REPORT] and len(delays) == 4,
                skip_runtime_fields=counts[0xffff0468] == counts[0xffff0500] == 1 and
                                    not any(0xffff0480 <= pc < 0xffff0500 for pc in counts))
        elif variant in ERRORS:
            checks["exact_error"] = words[0] == ERRORS[variant] and words[1] < 8
    if vm_mem and queue_experiment is None:
        checks.update(memory.checks(counts, aliases, words, stages, commits, translate))
        if diagnostic:
            checks.update(memory.diagnostic_checks(counts, words, stages))
    if render:
        lines = [probe.TITLE] + [(k+":").ljust(10)+f"{v:08X}" for k,v in zip(probe.FIELDS, words)]
        expected = raster(lines, section(image, 0x80004000), diagnostic=bool(diagnostic),
                          rows=len(probe.FIELDS) + 1)
        checks.update(
            display_delay=delays[-1:] == [(ai.REPORT+0xc0, 0x1000000)],
            lines=counts[0xFFFF01B0] == len(probe.FIELDS)+1 and counts[0xFFFF01A0] == len(probe.FIELDS),
            report_stable=at_report == uc.mem_read(probe.STATE, report_bytes),
            report_pixels=uc.mem_read(FB, len(expected)) == expected,
            paint_bounded=not fb_errors and uc.mem_read(FB+len(expected), len(lower_screen)) == lower_screen)
    result = dict(variant=variant, passed=all(checks.values()), steps=steps, checks=checks,
                  stop=list(map(hex, stop)), distinct_pcs=len(counts), modeled_it_blocks=len(IT_BRANCHES) if full_trace else 0,
                  mmio_reads=len(reg_reads), mmio_writes=len(writes))
    if queue_experiment is not None:
        result.update(queue_experiment.result())
        return result
    if vm_mem:
        if render and checks["report_pixels"] and (good or diagnostic):
            result["screen"] = lines
        result.update(returns=len(memory.mappings), labels=len(memory.labels), aliases=len(aliases),
                      progress=stages, error_code=words[0], stage=words[1], slot=words[29])
        if diagnostic:
            result["diagnostic"] = dict(
                vm_completed=all(diagnostic.screen_checks(words).values()),
                failure_capture_completed=all(diagnostic.diagnostic_checks(words).values()),
                fields=dict(zip(diagnostic.FIELDS[31:], words[31:])),
                observed_writes=[dict(pc=hex(pc), offset=hex(off), size=sz, value=hex(val))
                                 for pc, off, sz, val in memory.diagnostic_stores],
                observed_reads=[dict(pc=hex(pc), address=hex(va), size=sz)
                                for pc, va, sz in memory.diagnostic_reads])
        if variant in mem.CACHE_CASES or variant == "original":
            result["cache_input"] = dict(kind="synthetic host input, not a device measurement",
                clidr=hex(cpvalues[("p15", "1", "c0", "c0", "1")]),
                reads=[dict(pc=hex(pc), selector=selector, ccsidr=hex(raw))
                       for pc, selector, raw in memory.cache_reads], snapshot=memory.cache_snapshot,
                first_link_failure=memory.link_failure)
    if not result["passed"]:
        result["diagnostics"] = dict(recent_pcs=list(map(hex,history)), restored=restored,
                absent=[hex(a) for a in milestones if a not in sites],
                repeated={hex(a):n for a,n in Counter(sites).items() if n>1}, stage_count=len(stages),
                prefix_write_sites=list(map(hex, sorted({p[0] for p in prefix_writes}))),
                clean_count=len(clean), copy_count=len(copied), aliases=len(aliases), report_delay_count=len(delays),
                lines=(counts[0xffff01b0],counts[0xffff01a0]), commits=commits[:4],
                state_pcs=sorted(set(pc for pc, _, _ in memory.state_stores)),
                state_offsets=sorted(set(off for _, off, _ in memory.state_stores)),
                display_pages=sorted(memory.display_pages)[:3] + sorted(memory.display_pages)[-3:],
                display_count=len(memory.display_pages),
                dynamic_events=memory.dynamic_events[:4],
                extra_aliases=sorted(p for v, p in aliases if v >= 0xC005B000))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path)
    parser.add_argument("--vm-mem-bootstrap", action="store_true", help="replay MB1 instead of AI1")
    parser.add_argument("--vm-mem-diagnostic", action="store_true", help="replay independent MB2 failure diagnostics")
    parser.add_argument("--vm-mem-dynamic", action="store_true", help="replay MB3 dynamic queue validation")
    parser.add_argument("--variant", action="append")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    image = args.image.read_bytes()
    manifest = json.loads(args.image.with_suffix(".json").read_text())
    results = []
    if args.vm_mem_diagnostic and args.vm_mem_dynamic:
        parser.error("choose one VM diagnostic mode")
    vm_mem = args.vm_mem_bootstrap or args.vm_mem_diagnostic or args.vm_mem_dynamic
    if args.vm_mem_dynamic:
        import vm_mem_dynamic as dynamic
        default_variants = dynamic.GOOD + tuple(dynamic.BROKEN)
    else:
        dynamic = None
        default_variants = MB_VARIANTS if vm_mem else VARIANTS
    for name in args.variant or default_variants:
        entry = replay(image, manifest, name, vm_mem=vm_mem, vm_mem_diag=args.vm_mem_diagnostic,
                       vm_mem_dyn=args.vm_mem_dynamic)
        results.append(entry)
        print(name, entry["steps"], "OK" if entry["passed"] else
              [k for k,v in entry["checks"].items() if not v], flush=True)
        if not entry["passed"]:
            print(entry.get("error"), entry.get("recent_pcs"), entry.get("diagnostics"), flush=True)
    if args.vm_mem_diagnostic:
        import vm_mem_diagnostic as diagnostic
    report = dict(image_sha256=ai.sha(image),
                  scope=dynamic.SCOPE if args.vm_mem_dynamic else
                        diagnostic.SCOPE if args.vm_mem_diagnostic else mb.SCOPE if vm_mem else ai.SCOPE,
                  cases=results,
                  checks=sum(len(x["checks"]) for x in results),
                  passed=all(x["passed"] for x in results))
    if args.output:
        args.output.write_text(json.dumps(report, indent=2)+"\n")
    print("checks", report["checks"], "passed", report["passed"])
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
