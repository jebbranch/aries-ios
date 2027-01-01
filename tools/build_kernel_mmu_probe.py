#!/usr/bin/env python3
"""Build the post-MMU probe or a guarded command-panel text candidate."""

import argparse
import hashlib
import json
from pathlib import Path
import struct
import subprocess

import dgt_clock_provider as dgt
import vm_bootstrap as vm
import board_timer as bt
import early_log as elog

from capstone import CS_ARCH_ARM, CS_MODE_ARM, CS_MODE_LITTLE_ENDIAN, Cs

import aries_bootimg as boot
from build_kernel_display_probe import Scanout, build as build_display_probe
from build_kernel_entry_probe import assemble
from flatten_iphone_kernelcache import flatten
from patch_aries_kernelcache import EXPECTED_SOURCE_SHA256, a32_branch

SOURCE = Path(__file__).resolve().parents[1] / "shim" / "aries_ios_mmu_probe.S"
STOCK_SHA256 = "fd2ff865c1c5d781f417c2e8f1707d13992db1ded5ad20c67a7dd950d1ae64ff"
PAGE = 0x1000
KERNEL_LOAD = 0x80208000
TAGS = 0x80200100
RAMDISK_LOAD = 0x82200000
VIRT_BASE = 0x80000000
PHYS_BASE = 0x84000000
MEM_SIZE = 0x03000000
RAM_START, RAM_END = 0x80200000, 0x88E00000
TABLE_BASE = 0x85400000
TABLE_VA = VIRT_BASE + TABLE_BASE - PHYS_BASE
HIGH_VECTOR_PTE_OFFSET = 0x93C0
PRE_CALLBACK_OFFSET = 0x240
MMU_CALLBACK_OFFSET = 0x400
MMU_EXIT_OFFSET = 0x600
STATE_OFFSET = 0x780
BOOT_ARGS_OFFSET = 0x800
MARKER_OFFSET = 0x700
XNU_CONTINUE = 0x8000733C
POST_MMU_CONTINUE = 0x800074B8
ARM_INIT_ENTRY = 0x800D6150
ARM_INIT_ENTRY_BYTES = bytes.fromhex("f0 b5 03 af 2d e9 00 0d")
ARM_INIT_HOOK_OFFSET = 0xC70
ARM_INIT_PROGRESS_SITE = 0x800D61AE
ARM_INIT_PROGRESS_BYTES = bytes.fromhex("4b f6 8e 60 c0 f2 2f 00")
ARM_INIT_PROGRESS_THUNK_OFFSET = 0xE40
ARM_INIT_PROGRESS_HOOK_OFFSET = 0xE80
ARM_INIT_PROGRESS_LINE = 0x8512A330
ARM_INIT_CPU_STATE_SITE = 0x800D63E2
ARM_INIT_CPU_STATE_BYTES = bytes.fromhex("41 f2 9a 30 c0 f2 36 00")
ARM_INIT_CPU_STATE_THUNK_OFFSET = 0xF00
ARM_INIT_CPU_STATE_HOOK_OFFSET = 0xF80
ARM_INIT_CPU_STATE_LINE = 0x85132A30
XNU_VECTOR_PAGE = 0x80004000
XNU_VECTOR_CAVE_OFFSET = 0x180
XNU_VECTOR_CAVE_PREFIX = b"Octopus "
XNU_VECTOR_SLOTS = (
    (0x04, bytes.fromhex("24 f0 8f e2"), "undef"),
    (0x0C, bytes.fromhex("3c f0 8f e2"), "prefetch_abort"),
    (0x10, bytes.fromhex("48 f0 8f e2"), "data_abort"),
)
EXCEPTION_ABT_STACK_TOP = 0x902A2F00
EXCEPTION_UND_STACK_TOP = 0x902A2E00
EXCEPTION_PANIC_STACK_TOP = 0x902A3000
PANIC_HOOKS = (
    (0x80026D80, bytes.fromhex("83 b0 f0 b5"), 0x180, "panic"),
    (0x80027096, bytes.fromhex("f0 b5 03 af"), 0x190, "panic_with_options"),
)
EXCEPTION_SELF_TEST_UDF = struct.pack("<I", 0xE7F005FA)
EXCEPTION_SELF_TEST_INPUT_MARKER = "aries.xnu_exception=und2"
EXCEPTION_ARMED_INPUT_MARKER = "aries.xnu_exception=exc2"
EXCEPTION_REGISTERS_SELF_TEST_INPUT_MARKER = "aries.xnu_exception=und3"
EXCEPTION_REGISTERS_ARMED_INPUT_MARKER = "aries.xnu_exception=exc3"
EXCEPTION_SELF_TEST_REGISTERS = (0x01234567, 0x89ABCDEF, 0x13579BDF)
GENERIC_TIMER_INPUT_MARKER = "aries.xnu_timer=cnt1"
GENERIC_TIMER_PROBE_OFFSET = 0x340
EXCEPTION_FRAMEBUFFER_VA = 0x90000000
EXCEPTION_DATA_PAGE_VA = 0x902A2000
EXCEPTION_PRE_CPSR_VA = EXCEPTION_DATA_PAGE_VA + 0x980 + 44
EXCEPTION_SOURCE = Path(__file__).resolve().parents[1] / "shim" / "aries_xnu_exception_report.S"
PRE_PATCH = (0x800072FC, 0xE3A0B000, VIRT_BASE + PRE_CALLBACK_OFFSET)
KRAIT_PATCH = (0x80007378, 0xEE7FBF70, 0x8000744C)
MMU_PATCH = (0x800074B4, 0xEE112F50, VIRT_BASE + MMU_CALLBACK_OFFSET)
MARKERS = tuple(
    f"aries.xnu={suffix}".encode("ascii")
    for suffix in ("pre", "m01", "m02", "m03", "m04", "m05", "mm1")
)
CONSOLE_MARKERS = MARKERS + (b"aries.xnu=map",)
CONSOLE_INPUT_MARKER = "aries.xnu_console=con2"
BOARD_CLOCK_MARKER = "aries.xnu_clock=irq3"
PANIC_LOG_MARKER = "aries.xnu_log=plg1"
PRINTF_LOG_MARKER = "aries.xnu_log=prl1"
PRINTF_ENTRY_MARKER = "aries.xnu_log=prl2"
PRINTF_SCTLR_MARKER = "aries.xnu_log=prl3"
CONSOLE_PROGRESS_INPUT_MARKER = "aries.xnu_console=con3"
CONSOLE_CPU_STATE_INPUT_MARKER = "aries.xnu_console=con4"
CONSOLE_TABLE_ENTRIES = {
    0x047: 0x0471041E,  # Strongly-ordered, shareable, privileged RW, XN.
    0x051: 0x0511041E,
    0x851: 0x89110416,  # Normal non-cacheable, shareable, privileged RW, XN.
    0x852: 0x89210416,
    0x853: 0x89310416,
}


def console_table_entries(exception_report: bool = False) -> dict[int, int]:
    """Diagnostic FB aliases survive arm_init's removal of PA identity slots."""
    return {((index - 0x851 + 0x900) if exception_report and index >= 0x851 else index): value
            for index, value in CONSOLE_TABLE_ENTRIES.items()}


def patch_plan() -> tuple[dict, ...]:
    return tuple({
        "vm_address": address,
        "expected_word": expected,
        "replacement_word": a32_branch(address, target),
        "target_vm_address": target,
    } for address, expected, target in (PRE_PATCH, KRAIT_PATCH, MMU_PATCH))


def thumb_branch_w(source: int, target: int) -> bytes:
    """Encode an unconditional Thumb-2 B.W, preserving Thumb state."""
    if source & 1 or target & 1:
        raise ValueError("Thumb branch addresses must be halfword aligned")
    offset = target - (source + 4)
    if offset & 1 or not -(1 << 24) <= offset < (1 << 24):
        raise ValueError("Thumb B.W target is out of range or unaligned")
    sign = (offset >> 24) & 1
    i1 = (offset >> 23) & 1
    i2 = (offset >> 22) & 1
    j1 = 1 ^ (i1 ^ sign)
    j2 = 1 ^ (i2 ^ sign)
    first = 0xF000 | (sign << 10) | ((offset >> 12) & 0x03FF)
    second = 0x9000 | (j1 << 13) | (j2 << 11) | ((offset >> 1) & 0x07FF)
    return struct.pack("<HH", first, second)


def console_input_marker(
    arm_init_progress: bool, arm_init_cpu_state: bool,
    exception_report: bool = False, exception_self_test: bool = False,
    exception_registers: bool = False,
    generic_timer_probe: bool = False,
    dgt_clock_provider: bool = False,
    vm_bootstrap: bool = False,
    board_clock: bool = False,
    panic_log: bool = False,
    printf_log: bool = False,
    printf_entry_diagnostics: bool = False,
    printf_sctlr_diagnostics: bool = False,
    fiq_self_test: bool = False,
) -> str:
    if fiq_self_test:
        return "aries.xnu_fiq=fiq1"
    if printf_sctlr_diagnostics:
        return PRINTF_SCTLR_MARKER
    if printf_entry_diagnostics:
        return PRINTF_ENTRY_MARKER
    if printf_log:
        return PRINTF_LOG_MARKER
    if panic_log:
        return PANIC_LOG_MARKER
    if board_clock:
        return BOARD_CLOCK_MARKER
    if vm_bootstrap:
        return vm.MARKER
    if dgt_clock_provider:
        return dgt.MARKER
    if generic_timer_probe:
        return GENERIC_TIMER_INPUT_MARKER
    if exception_report:
        if exception_registers:
            return (EXCEPTION_REGISTERS_SELF_TEST_INPUT_MARKER if exception_self_test
                    else EXCEPTION_REGISTERS_ARMED_INPUT_MARKER)
        return EXCEPTION_SELF_TEST_INPUT_MARKER if exception_self_test else EXCEPTION_ARMED_INPUT_MARKER
    if arm_init_cpu_state:
        return CONSOLE_CPU_STATE_INPUT_MARKER
    if arm_init_progress:
        return CONSOLE_PROGRESS_INPUT_MARKER
    return CONSOLE_INPUT_MARKER


def generic_timer_expected(prefix: bytes) -> dict:
    """Freeze read/fault/completion PCs from the assembled diagnostic itself."""
    decoder = Cs(CS_ARCH_ARM, CS_MODE_ARM | CS_MODE_LITTLE_ENDIAN)
    instructions = list(decoder.disasm(
        prefix[GENERIC_TIMER_PROBE_OFFSET:MMU_CALLBACK_OFFSET],
        PHYS_BASE + GENERIC_TIMER_PROBE_OFFSET,
    ))
    reads = [item for item in instructions if item.mnemonic in ("mrc", "mrrc")]
    if [(item.mnemonic, item.op_str) for item in reads] != [
        ("mrc", "p15, #0, r0, c14, c0, #0"),
        ("mrrc", "p15, #0, r4, r5, c14"),
        ("mrrc", "p15, #0, r6, r7, c14"),
    ]:
        raise ValueError("unexpected generic timer read instructions")
    completions = [item for item in instructions if item.mnemonic == "udf"]
    if len(completions) != 1 or completions[0].op_str != "#0x5a":
        raise ValueError("generic timer probe requires one completion UDF")
    if sum(item.mnemonic == "isb" for item in instructions) != 2 or any(
        item.mnemonic in ("mcr", "mcrr") for item in instructions
    ):
        raise ValueError("unexpected generic timer ordering or control writes")
    return {
        "entry_pc": hex(PHYS_BASE + GENERIC_TIMER_PROBE_OFFSET),
        "reads": [{"register": name, "pc": hex(item.address),
                   "udf_exception_lr": hex(item.address + 4)}
                  for name, item in zip(("CNTFRQ", "CNTPCT first", "CNTPCT second"), reads)],
        "completion_pc": hex(completions[0].address),
        "completion_exception_lr": hex(completions[0].address + 4),
        "kind": "UDF",
        "cpsr_comparison": "exact equality between UDF PRE snapshot and captured SPSR",
        "fsr": "N/A", "far": "N/A",
        "registers": {"r0": "raw CNTFRQ metadata, not calibrated Hz",
                      "r1": "low 32 bits of (second CNTPCT - first CNTPCT) modulo 2^64",
                      "r2": "high 32 bits of that modulo-2^64 difference"},
        "cntfrq_failure_sentinel": "0x434e5431",
        "fixed_delay_iterations": 65536,
        "arm_init_continues": False,
        "scope": "readability and two-sample change only; no monotonicity, calibration or interrupt proof",
    }


def patch_flat(
    flat: bytes, console: bool = False, arm_init_progress: bool = False,
    arm_init_cpu_state: bool = False, exception_report: bool = False,
    exception_self_test: bool = False, exception_page: bytes | None = None,
    board_clock: bool = False,
    fiq_self_test: bool = False, arm_init: bool = False,
) -> tuple[bytes, tuple[dict, ...]]:
    if arm_init and (not exception_report or board_clock or fiq_self_test):
        raise ValueError("arm_init requires exclusive ownership of the IRQ/FIQ vector stops")
    if fiq_self_test and not exception_report:
        raise ValueError("FIQ self-test requires the exception vector page")
    if board_clock and not exception_report:
        raise ValueError("board clock requires the exception vector page")
    if exception_report and not console:
        raise ValueError("XNU exception reporting requires the guarded console mappings")
    if exception_self_test and not exception_report:
        raise ValueError("exception self-test requires the XNU exception reporter")
    if arm_init_cpu_state and not arm_init_progress:
        raise ValueError("arm_init CPU-state progress requires the first progress hook")
    if arm_init_progress and not console:
        raise ValueError("arm_init progress requires the XNU console mappings")
    result = bytearray(flat)
    plan = patch_plan()
    for item in plan:
        offset = item["vm_address"] - (VIRT_BASE + PAGE)
        observed, = struct.unpack_from("<I", result, offset)
        if observed != item["expected_word"]:
            raise ValueError(
                f"unexpected instruction at 0x{item['vm_address']:08x}: 0x{observed:08x}"
            )
        struct.pack_into("<I", result, offset, item["replacement_word"])
    continuation_offset = 0x8000744C - (VIRT_BASE + PAGE)
    continuation, = struct.unpack_from("<I", result, continuation_offset)
    if continuation != 0xF57FF06F:
        raise ValueError("unexpected instruction after the guarded Krait c15 bypass")
    pre_continue, = struct.unpack_from("<I", result, 0x8000733C - (VIRT_BASE + PAGE))
    if pre_continue != 0xE3A0B000:
        raise ValueError("unexpected XNU instruction after the pre-MMU checkpoint")
    mmu_continue, = struct.unpack_from("<I", result, 0x800074B8 - (VIRT_BASE + PAGE))
    if mmu_continue != 0xE3A0300F:
        raise ValueError("unexpected XNU instruction after the post-MMU checkpoint")
    extended_plan = list(plan)
    if exception_report:
        if exception_page is None or len(exception_page) != PAGE:
            raise ValueError("exception reporting requires an assembled 4 KiB vector page")
        vector_offset = XNU_VECTOR_PAGE - (VIRT_BASE + PAGE)
        if bytes(result[vector_offset + 0x100:vector_offset + 0x108]) != XNU_VECTOR_CAVE_PREFIX:
            raise ValueError("unexpected data in the pinned high-vector page")
        if any(result[vector_offset + 0x108:vector_offset + PAGE]):
            raise ValueError("high-vector exception code cave is not zero-filled")
        vector_slots = XNU_VECTOR_SLOTS + (((0x18, bytes.fromhex("60f08fe2"), "irq"),)
                                         if board_clock else ())
        if arm_init:
            if any(exception_page[0x480:0x500]):
                raise ValueError("AI1 reporter overlaps the native lowGlo fields")
            vector_slots += ((0x18, bytes.fromhex("60f08fe2"), "irq"),
                             (0x1C, bytes.fromhex("6cf08fe2"), "fiq"))
        if fiq_self_test:
            vector_slots += ((0x1C, bytes.fromhex("6cf08fe2"), "fiq"),)
        for slot, expected, name in vector_slots:
            observed = bytes(result[vector_offset + slot:vector_offset + slot + 4])
            if observed != expected:
                raise ValueError(f"unexpected XNU {name} vector at 0x{XNU_VECTOR_PAGE + slot:08x}: {observed.hex()}")
            replacement = exception_page[slot:slot + 4]
            result[vector_offset + slot:vector_offset + slot + 4] = replacement
            extended_plan.append({
                "vm_address": XNU_VECTOR_PAGE + slot,
                "expected_bytes": expected.hex(),
                "replacement_bytes": replacement.hex(),
                "kind": f"guarded high-vector {name} branch to standalone reporter",
                "runtime_vector_vm_address": hex(0xFFFF0000 + slot),
                "handler_vector_page_offset": hex({0x04: 0x200, 0x0C: 0x230, 0x10: 0x260,
                                                   0x18: 0x1C0, 0x1C: 0x1C0}[slot]),
            })
        result[vector_offset + XNU_VECTOR_CAVE_OFFSET:vector_offset + PAGE] = exception_page[XNU_VECTOR_CAVE_OFFSET:]
        extended_plan.append({
            "vm_address": XNU_VECTOR_PAGE + XNU_VECTOR_CAVE_OFFSET,
            "original_cave_bytes": "all zero after the preserved Octopus string",
            "kind": "guarded 0x80004000 code cave for UND/ABT capture, formatter, and report data",
            "runtime_high_vector_alias": "0xffff0180",
            "runtime_linear_identity_alias": "0x84004180",
            "font_map_high_va": "0xffff0800",
            "font_data_high_va": "0xffff0840",
            "exception_record_va": "0x902a2980",
            "private_data_page_va": "0x902a2000",
            "private_data_page_pa": "0x893a2000",
            "emergency_stack_tops": {
                "abt": hex(EXCEPTION_ABT_STACK_TOP),
                "und": hex(EXCEPTION_UND_STACK_TOP),
                "panic": hex(EXCEPTION_PANIC_STACK_TOP),
            },
        })
        for address, expected, veneer, name in PANIC_HOOKS:
            offset = address - (VIRT_BASE + PAGE)
            observed = bytes(result[offset:offset + len(expected)])
            if observed != expected:
                raise ValueError(f"unexpected Thumb {name} prologue at 0x{address:08x}: {observed.hex()}")
            target = XNU_VECTOR_PAGE + veneer
            replacement = thumb_branch_w(address, target)
            result[offset:offset + len(replacement)] = replacement
            extended_plan.append({
                "vm_address": address,
                "expected_bytes": expected.hex(),
                "replacement_bytes": replacement.hex(),
                "target_vm_address": target,
                "kind": f"guarded Thumb {name} entry to standalone high-vector report",
                "entry_pc_meaning": "hooked panic entry; LR is the original caller return address",
            })
    if console:
        hook_offset = ARM_INIT_ENTRY - (VIRT_BASE + PAGE)
        observed = bytes(result[hook_offset:hook_offset + len(ARM_INIT_ENTRY_BYTES)])
        if observed != ARM_INIT_ENTRY_BYTES:
            raise ValueError(
                f"unexpected Thumb arm_init prologue at 0x{ARM_INIT_ENTRY:08x}: {observed.hex()}"
            )
        hook_target = PHYS_BASE + ARM_INIT_HOOK_OFFSET
        replacement = bytes.fromhex("df f8 00 f0") + struct.pack("<I", hook_target)
        result[hook_offset:hook_offset + len(replacement)] = replacement
        extended_plan.append({
            "vm_address": ARM_INIT_ENTRY,
            "expected_word": int.from_bytes(ARM_INIT_ENTRY_BYTES[:4], "little"),
            "replacement_word": int.from_bytes(replacement[:4], "little"),
            "target_vm_address": hook_target,
            "runtime_identity_target_pa": hook_target,
            "kind": "Thumb LDR.W PC literal to identity-mapped A32 console hook",
            "expected_bytes": ARM_INIT_ENTRY_BYTES.hex(),
            "replacement_bytes": replacement.hex(),
            "emulated_prologue": "push {r4-r7,lr}; add r7,sp,#0xc; push.w {r8,r10,r11}",
            "resume_vm_address": "0x800d6158",
        })
    if arm_init_progress:
        hook_offset = ARM_INIT_PROGRESS_SITE - (VIRT_BASE + PAGE)
        observed = bytes(result[hook_offset:hook_offset + len(ARM_INIT_PROGRESS_BYTES)])
        if observed != ARM_INIT_PROGRESS_BYTES:
            raise ValueError(
                "unexpected Thumb arm_init continuation at "
                f"0x{ARM_INIT_PROGRESS_SITE:08x}: {observed.hex()}"
            )
        hook_target = VIRT_BASE + ARM_INIT_PROGRESS_THUNK_OFFSET
        replacement = thumb_branch_w(ARM_INIT_PROGRESS_SITE, hook_target)
        result[hook_offset:hook_offset + len(replacement)] = replacement
        extended_plan.append({
            "vm_address": ARM_INIT_PROGRESS_SITE,
            "expected_word": int.from_bytes(ARM_INIT_PROGRESS_BYTES[:4], "little"),
            "replacement_word": int.from_bytes(replacement[:4], "little"),
            "expected_bytes": ARM_INIT_PROGRESS_BYTES.hex(),
            "replacement_bytes": replacement.hex(),
            "target_vm_address": hook_target,
            "runtime_identity_target_pa": PHYS_BASE + ARM_INIT_PROGRESS_THUNK_OFFSET,
            "kind": "Thumb B.W to mapped Thumb trampoline and A32 post-platform hook",
            "emulated_instructions": [
                "movw r0, #0xbe8e",
                "movt r0, #0x2f",
            ],
            "resume_vm_address": "0x800d61b6",
            "checkpoint": "after first platform-dependent arm_init call returns and 0x800d61ac store completes",
            "thumb_trampoline_vm_address": hex(hook_target),
            "a32_hook_pa": hex(PHYS_BASE + ARM_INIT_PROGRESS_HOOK_OFFSET),
        })
    if arm_init_cpu_state:
        hook_offset = ARM_INIT_CPU_STATE_SITE - (VIRT_BASE + PAGE)
        observed = bytes(result[hook_offset:hook_offset + len(ARM_INIT_CPU_STATE_BYTES)])
        if observed != ARM_INIT_CPU_STATE_BYTES:
            raise ValueError(
                "unexpected Thumb arm_init CPU-state continuation at "
                f"0x{ARM_INIT_CPU_STATE_SITE:08x}: {observed.hex()}"
            )
        hook_target = VIRT_BASE + ARM_INIT_CPU_STATE_THUNK_OFFSET
        replacement = thumb_branch_w(ARM_INIT_CPU_STATE_SITE, hook_target) + bytes.fromhex("00 bf 00 bf")
        result[hook_offset:hook_offset + len(replacement)] = replacement
        extended_plan.append({
            "vm_address": ARM_INIT_CPU_STATE_SITE,
            "expected_word": int.from_bytes(ARM_INIT_CPU_STATE_BYTES[:4], "little"),
            "replacement_word": int.from_bytes(replacement[:4], "little"),
            "expected_bytes": ARM_INIT_CPU_STATE_BYTES.hex(),
            "replacement_bytes": replacement.hex(),
            "kind": "Thumb B.W to mapped Thumb CPU-state trampoline and A32 screen hook",
            "target_vm_address": hook_target,
            "thumb_trampoline_vm_address": hex(hook_target),
            "a32_hook_pa": hex(PHYS_BASE + ARM_INIT_CPU_STATE_HOOK_OFFSET),
            "runtime_identity_target_pa": PHYS_BASE + ARM_INIT_CPU_STATE_THUNK_OFFSET,
            "emulated_instructions": ["movw r0, #0x139a", "movt r0, #0x36"],
            "resume_vm_address": "0x800d63ea",
            "checkpoint": "after CPU data helper and TTBR0/TTBR1/TTBCR saves, before boot-argument parsing",
        })
    return bytes(result), tuple(extended_plan)


def loader_definitions(image_span: int, source_offset: int, payload_size: int) -> dict[str, int]:
    return {
        "ZIMAGE_TOTAL_SIZE": image_span,
        "TAGS_ADDRESS": TAGS,
        "PAYLOAD_ADDRESS": KERNEL_LOAD + source_offset,
        "KERNEL_WORD_COUNT": payload_size // 4,
        "STOCK_ENTRY": KERNEL_LOAD + PAGE,
        "VIRT_BASE": VIRT_BASE,
        "PHYS_BASE": PHYS_BASE,
        "MEM_SIZE": MEM_SIZE,
        "TABLE_BASE": TABLE_BASE,
        "TABLE_VA": TABLE_VA,
        "IOS_ENTRY_PHYS": PHYS_BASE + 0x7084,
        "STATE_OFFSET": STATE_OFFSET,
        "BOOT_ARGS_OFFSET": BOOT_ARGS_OFFSET,
        "PRE_CALLBACK_OFFSET": PRE_CALLBACK_OFFSET,
        "MMU_CALLBACK_OFFSET": MMU_CALLBACK_OFFSET,
        "MMU_EXIT_OFFSET": MMU_EXIT_OFFSET,
        "XNU_CONTINUE_PHYS": PHYS_BASE + (XNU_CONTINUE - VIRT_BASE),
        "XNU_MMU_CONTINUE_PHYS": PHYS_BASE + (POST_MMU_CONTINUE - VIRT_BASE),
        "HIGH_VECTOR_PTE_OFFSET": HIGH_VECTOR_PTE_OFFSET,
        "MARKER_OFFSET": MARKER_OFFSET,
    }


def patch_report(item: dict) -> dict:
    """Serialize mixed word/byte/cave patches without inventing absent fields."""
    report = dict(item)
    for field in ("vm_address", "expected_word", "replacement_word", "target_vm_address",
                  "runtime_identity_target_pa"):
        if field in report:
            report[field] = hex(report[field])
    if "target_vm_address" in item and "runtime_identity_target_pa" not in item:
        report["runtime_identity_target_pa"] = hex(PHYS_BASE + item["target_vm_address"] - VIRT_BASE)
    return report


def build(
    stock: bytes, macho: bytes, clang: str, screen: Scanout | None = None,
    console: bool = False, arm_init_progress: bool = False,
    arm_init_cpu_state: bool = False, exception_report: bool = False,
    exception_self_test: bool = False,
    exception_registers: bool = False,
    generic_timer_probe: bool = False,
    dgt_clock_provider: bool = False,
    vm_bootstrap: bool = False,
    board_clock: bool = False,
    panic_log: bool = False,
    printf_log: bool = False,
    printf_entry_diagnostics: bool = False,
    printf_sctlr_diagnostics: bool = False,
    fiq_self_test: bool = False, arm_init_seed: bytes | None = None,
    vm_mem_bootstrap: bool = False, vm_mem_diag: bool = False,
    vm_mem_dyn: bool = False,
) -> tuple[bytes, dict]:
    vm_mem_bootstrap = vm_mem_bootstrap or vm_mem_diag or vm_mem_dyn
    arm_init = arm_init_seed is not None
    if vm_mem_bootstrap and not arm_init:
        raise ValueError("MB1 requires the private arm_init input")
    if vm_mem_diag and vm_mem_dyn:
        raise ValueError("MB2 and MB3 are separate candidates")
    if arm_init:
        import arm_init as ai
        if vm_mem_dyn:
            import vm_mem_dynamic as probe
        elif vm_mem_diag:
            import vm_mem_diagnostic as probe
        elif vm_mem_bootstrap:
            import vm_mem_bootstrap as probe
        else:
            probe = ai
        if not (console and exception_report and vm_bootstrap and dgt_clock_provider and screen):
            raise ValueError("AI1 requires the console, exception report, DGT, VM and screen profile")
        if any((board_clock, printf_log, panic_log, fiq_self_test, generic_timer_probe,
                arm_init_progress, arm_init_cpu_state, exception_self_test, exception_registers)):
            raise ValueError("AI1 requires exclusive pages and no raw GPR report")
        ai.tree(arm_init_seed)
    if fiq_self_test:
        if not (console and exception_report and exception_registers):
            raise ValueError("FIQ self-test requires --xnu-console, --xnu-exception-report and --exception-registers")
        if any((board_clock, vm_bootstrap, dgt_clock_provider, generic_timer_probe,
                exception_self_test, arm_init_progress, arm_init_cpu_state,
                panic_log, printf_log, printf_entry_diagnostics, printf_sctlr_diagnostics)):
            raise ValueError("FIQ self-test cannot combine with another diagnostic/progress mode")
    if printf_sctlr_diagnostics and not printf_entry_diagnostics:
        raise ValueError("printf SCTLR diagnostics requires --printf-entry-diagnostics")
    if printf_entry_diagnostics and not printf_log:
        raise ValueError("printf entry diagnostics requires --printf-log")
    printf_marker = (PRINTF_SCTLR_MARKER if printf_sctlr_diagnostics else
                     PRINTF_ENTRY_MARKER if printf_entry_diagnostics else PRINTF_LOG_MARKER)
    if printf_log:
        if not (console and exception_report and exception_registers
                and vm_bootstrap and dgt_clock_provider):
            raise ValueError("printf log requires --xnu-console, --xnu-exception-report, "
                             "--exception-registers, --vm-bootstrap and --dgt-clock-provider")
        if any((board_clock, panic_log, generic_timer_probe, exception_self_test,
                arm_init_progress, arm_init_cpu_state)):
            raise ValueError("printf log cannot combine with another diagnostic/progress mode")
    if panic_log:
        if not (console and exception_report and exception_registers):
            raise ValueError("panic log requires --xnu-console, --xnu-exception-report and --exception-registers")
        if any((board_clock, vm_bootstrap, dgt_clock_provider, generic_timer_probe,
                exception_self_test, arm_init_progress, arm_init_cpu_state)):
            raise ValueError("panic log cannot combine with another diagnostic/progress mode")
    if board_clock and not vm_bootstrap:
        raise ValueError("board clock requires --vm-bootstrap")
    if vm_bootstrap and not dgt_clock_provider:
        raise ValueError("VM bootstrap requires --dgt-clock-provider")
    if dgt_clock_provider:
        if not (console and exception_report and (exception_registers or arm_init)):
            raise ValueError("DGT provider requires --xnu-console, --xnu-exception-report and --exception-registers")
        if generic_timer_probe or exception_self_test or arm_init_progress or arm_init_cpu_state:
            raise ValueError("DGT provider cannot combine with another diagnostic/progress mode")
    if generic_timer_probe:
        if not (console and exception_report and exception_registers):
            raise ValueError("generic timer probe requires --xnu-console, --xnu-exception-report and --exception-registers")
        if exception_self_test or arm_init_progress or arm_init_cpu_state:
            raise ValueError("generic timer probe cannot combine with exception self-test or arm_init progress")
    if exception_report and not console:
        raise ValueError("XNU exception reporting requires --xnu-console")
    if exception_self_test and not exception_report:
        raise ValueError("exception self-test requires --xnu-exception-report")
    if exception_registers and not exception_report:
        raise ValueError("exception register rows require --xnu-exception-report")
    if arm_init_cpu_state and not arm_init_progress:
        raise ValueError("arm_init CPU-state progress requires --arm-init-progress")
    if arm_init_progress and not console:
        raise ValueError("arm_init progress requires --xnu-console")
    if hashlib.sha256(stock).hexdigest() != STOCK_SHA256:
        raise ValueError("expected the known stock Aries RAM boot image")
    original = boot.inspect(stock)
    if (original["page_size"], original["image_id_components"]) != (boot.PAGE_SIZE, 3):
        raise ValueError("expected a legacy three-part stock image ID")
    ksize, rsize = original["kernel_size"], original["ramdisk_size"]
    kstart = boot.PAGE_SIZE
    rstart = boot.align(kstart + ksize)
    stock_zimage = stock[kstart:kstart + ksize]
    ramdisk = stock[rstart:rstart + rsize]
    source_offset = boot.align(PAGE + ksize, PAGE)
    flat, info = flatten(macho, EXPECTED_SOURCE_SHA256)
    flat_vm = int(info["load_base"], 16)
    if (flat_vm, int(info["entry_address"], 16), len(flat)) != (
        VIRT_BASE + PAGE, 0x80007084, 0x13F3000,
    ):
        raise ValueError("unexpected iOS flat image layout")
    exception_page = None
    if exception_report:
        exception_page = assemble(
            clang, {**({"XNU_EXCEPTION_REGISTERS": 1} if exception_registers else {}),
                    **({"XNU_DGT_PROVIDER": 1} if dgt_clock_provider else {}),
                    **({"XNU_BOARD_CLOCK": 1} if board_clock else {}),
                    **({"XNU_ARM_INIT": 1} if arm_init else {}),
                    **({"XNU_VM_MEM_DIAG": 1} if vm_mem_diag else {}),
                    **({"XNU_VM_MEM_DYN": 1} if vm_mem_dyn else {}),
                    **({"XNU_PANIC_LOG": 1} if panic_log else {}),
                    **({"XNU_FIQ_SELF_TEST": 1} if fiq_self_test else {}),
                    **({"XNU_PRINTF_LOG": 1} if printf_log else {})},
            EXCEPTION_SOURCE, section=b".text.aries_xnu_exception",
        )
    payload, patches = patch_flat(
        flat, console=console, arm_init_progress=arm_init_progress,
        arm_init_cpu_state=arm_init_cpu_state, exception_report=exception_report,
        exception_self_test=exception_self_test, exception_page=exception_page,
        board_clock=board_clock,
        fiq_self_test=fiq_self_test, arm_init=arm_init,
    )
    fiq_manifest = None
    if fiq_self_test:
        import fiq_selftest as fiq
        fiq_page = fiq.build(clang)
        if len(payload) != fiq.VA - (VIRT_BASE + PAGE) or len(fiq_page) != PAGE:
            raise ValueError("FIQ self-test page must follow the pinned flat image")
        payload += fiq_page
        fiq_manifest = fiq.manifest(fiq_page)
    dgt_page = None
    if dgt_clock_provider:
        dgt_defs = {"XNU_VM_BOOTSTRAP": 1} if vm_bootstrap else {}
        if board_clock:
            dgt_defs.update(XNU_BOARD_CLOCK=1, BOARD_CLOCK_FAILURE_ADDRESS=0x813F79C0)
        dgt_page = assemble(clang, dgt_defs,
                            dgt.SOURCE, section=dgt.SECTION)
        payload, extra_patches = dgt.patch_payload(payload, dgt_page, thumb_branch_w)
        if vm_bootstrap:
            for item in extra_patches:
                if item["vm_address"] == 0x800D6424:
                    item["kind"] = "validate original helper and microtime, restore registers/flags, replay MOVW/MOVT and continue at 0x800d642c"
        patches = (*patches, *extra_patches)
    vm_page = None
    if vm_bootstrap:
        vm_defs = ({"XNU_BOARD_CLOCK": 1, "XNU_SHIM_CODE_END": 0x813FA000,
                    "XNU_SHIM_RESERVED_BYTES": 0x8000} if board_clock else {})
        if arm_init:
            vm_defs = {"XNU_ARM_INIT": 1, "XNU_SHIM_CODE_END": ai.SHADOW,
                       "XNU_SHIM_RESERVED_BYTES": 0x8000}
            if vm_mem_bootstrap:
                vm_defs["XNU_VM_MEM"] = 1
            if vm_mem_dyn:
                vm_defs["XNU_VM_MEM_DYN"] = 1
        if printf_log:
            vm_defs = {"XNU_PRINTF_LOG": 1, "XNU_SHIM_CODE_END": 0x813FA000,
                       "XNU_SHIM_RESERVED_BYTES": 0x8000}
            if printf_entry_diagnostics:
                vm_defs["XNU_PRINTF_ENTRY_DIAGNOSTICS"] = 1
        vm_page = assemble(clang, vm_defs, vm.SOURCE, section=vm.SECTION)
        payload, extra_patches = vm.patch_payload(payload, vm_page, thumb_branch_w)
        if printf_log or arm_init:
            descriptions = {
                0x800D73F4: "prebuild six appended ROX and two RW/XN pages with the original page-granular helper; replay MOVW",
                0x800D7AE8: "exclude the eight reserved shim pages from tail RWNX; replay LDR and add 0x8000",
                0x800D8710: "validate fixed-input VM state, actively call original literal _printf and halt before later arm_init",
            }
            if arm_init:
                descriptions[0x800D8710] = "check live VM and boot inputs, restore caller and resume idle setup"
            for item in extra_patches:
                if item["vm_address"] in descriptions:
                    item["kind"] = descriptions[item["vm_address"]]
        patches = (*patches, *extra_patches)
    ai_manifest = None
    if arm_init:
        payload, edits, ai_manifest = ai.integrate(payload, arm_init_seed, clang, thumb_branch_w, probe=probe)
        patches = (*patches, *edits)
    board_manifest = log_manifest = panic_log_manifest = printf_log_manifest = None
    if printf_log:
        import printf_log as prlog
        import printf_report as prep
        entry_defs = {"XNU_PRINTF_ENTRY_DIAGNOSTICS": 1} if printf_entry_diagnostics else {}
        if printf_sctlr_diagnostics:
            entry_defs["XNU_PRINTF_SCTLR_DIAGNOSTICS"] = 1
        control_page = assemble(clang, entry_defs, prlog.SOURCE, section=prlog.SECTION)
        report_page = assemble(clang, entry_defs, prep.SOURCE, section=prep.SECTION)
        log_page = assemble(clang, {"XNU_PRINTF_LOG": 1}, elog.SOURCE, section=elog.SECTION)
        if (len(payload) != prlog.VA - (VIRT_BASE + PAGE)
                or prep.VA != prlog.VA + PAGE or elog.VA != prep.VA + PAGE
                or any(len(page) != PAGE for page in (control_page, report_page, log_page))):
            raise ValueError("printf log control, report and logger pages must follow the pinned VM page")
        payload, log_patches = prlog.patch_sink(payload)
        payload += control_page + report_page + log_page + bytes(0x3000)
        patches = (*patches, *log_patches)
        printf_log_manifest = prlog.manifest(control_page, entry_diagnostics=printf_entry_diagnostics,
                                             sctlr_diagnostics=printf_sctlr_diagnostics)
        printf_log_manifest.update({
            "report": prep.manifest(report_page, entry_diagnostics=printf_entry_diagnostics,
                                     sctlr_diagnostics=printf_sctlr_diagnostics),
            **({"entry_diagnostics_enabled": True, "entry_diagnostic_mailbox_va": "0x902a20c4",
                "entry_diagnostic_words": ["raw CPSR", "raw MPIDR or ffffffff if unread",
                                            "early stage 0=not entered,2=CPSR reject,3=CPU reject,4=guards passed",
                                            "cookie 32474944"]} if printf_entry_diagnostics else {}),
            **({"sctlr_diagnostics_enabled": True,
                "sctlr_snapshot": {"existing_read_runtime_pc": "0x84000520",
                                   "mailbox_va": "0x902a20d4", "cookie_va": "0x902a20d8",
                                   "cookie": "0x334c5443", "new_cp_accesses": 0,
                                   "scope": "raw value from existing post-MMU read, not controller entry"}}
               if printf_sctlr_diagnostics else {}),
            "code_rox_va": ["0x813f4000", "0x813fa000"],
            "data_rwnx_va": ["0x813fa000", "0x813fc000"],
            "reserved_end_pa": "0x853fc000",
            "call_origin": "adapter actively calls original _printf with fixed literal _version; out-of-image shim caller",
            "natural_boot_log": False,
            "continues_arm_init": False,
        })
        log_manifest = elog.manifest(log_page)
        log_manifest.update({
            "original_sink": hex(prlog.HOOK),
            "callback_contract": "original _printf callback entry replaced by bounded screen PUTC; active fixed-literal invocation only",
            "original_sink_side_effects": "original console/serial side effects replaced in this bounded early candidate",
            "init_clear_bytes": "0x2a2000",
            "preserved_framebuffer_scratch_page": ["0x902a2000", "0x902a3000"],
            "not_validated": ["real panel output in this candidate", "natural startup log reachability",
                              "ordinary in-image caller OS-log encoding paths", "general printf formatting",
                              "SMP, IRQ/FIQ output or complete console semantics"],
        })
    if panic_log:
        import panic_log as plog
        plog.validate_source(payload)
        control_page = assemble(clang, {}, plog.SOURCE, section=plog.SECTION)
        log_page = assemble(clang, {"XNU_PANIC_LOG": 1}, elog.SOURCE, section=elog.SECTION)
        if len(payload) != plog.VA - (VIRT_BASE + PAGE):
            raise ValueError("panic log control must follow the pinned flat image")
        payload, log_patches = elog.patch_sink(payload)
        payload += control_page + bytes(elog.VA - (plog.VA + PAGE)) + log_page + bytes(0x2000)
        patches = (*patches, *log_patches)
        panic_log_manifest = plog.manifest(control_page)
        log_manifest = elog.manifest(log_page)
        log_manifest.update({"init_clear_bytes": "0x2a2000",
                             "data_permissions": "initial 1 MiB section 0x85310402; privileged RW, executable (XN=0); no final per-page protection",
                             "preserved_framebuffer_scratch_page": ["0x902a2000", "0x902a3000"],
                             "not_validated": ["real panel output in this candidate", "complete printf wrapper",
                                               "general panic varargs", "normal boot transcript or scrolling"]})
    if board_clock:
        import board_irq as irq
        timer_page = assemble(clang, {"BOARD_TIMER_FAILURE_ADDRESS": irq.TIMER_FAILURE},
                              bt.SOURCE, section=bt.SECTION)
        irq_page = assemble(clang, {}, irq.SOURCE, section=irq.SECTION)
        log_page = assemble(clang, {}, elog.SOURCE, section=elog.SECTION)
        if len(payload) != bt.VA - (VIRT_BASE + PAGE):
            raise ValueError("board pages must follow the pinned VM page")
        payload, timer_patches = bt.patch_source_table(payload)
        payload, irq_patches = irq.patch_hooks(payload, thumb_branch_w, (0x80000E90, 0x80000EA0))
        payload, log_patches = elog.patch_sink(payload)
        payload += timer_page + irq_page + log_page + bytes(0x3000)
        patches = (*patches, *timer_patches, *irq_patches, *log_patches)
        board_manifest = {"marker": BOARD_CLOCK_MARKER,
                          "timer": bt.manifest(timer_page), "irq": irq.manifest(irq_page),
                          "code_rox_va": ["0x813f4000", "0x813fa000"],
                          "data_rwnx_va": ["0x813fa000", "0x813fc000"],
                          "reserved_end_pa": "0x853fc000"}
        log_manifest = elog.manifest(log_page)
    clock_manifest = dgt.manifest(dgt_page) if dgt_page is not None else None
    if vm_bootstrap:
        clock_manifest.update({
            "marker": printf_marker if printf_log else (BOARD_CLOCK_MARKER if board_clock else vm.MARKER),
            "continues_after_helper_validation": True,
            "success_scope": "intermediate STATE=6/READS=3 at helper validation; later VM code may call clockread again",
        })
    vm_manifest = vm.manifest(vm_page) if vm_page is not None else None
    if board_clock:
        vm_manifest.update({"marker": BOARD_CLOCK_MARKER, "endpoint": "0x800d8710 intermediate check and resume",
                            "continues_after_vm_checks": True,
                            "preserved_rox_va": ["0x813f4000", "0x813fa000"],
                            "preserved_rox_pa": ["0x853f4000", "0x853fa000"],
                            "reserved_rwnx_va": ["0x813fa000", "0x813fc000"],
                            "success_scope": "intermediate STATE=8; six ROX and two RW/XN PTEs checked before board initialization"})
    if printf_log:
        vm_manifest.update({
            "marker": printf_marker,
            "endpoint": "0x800d8710 checked, then bounded active literal _printf and terminal report",
            "continues_after_vm_checks": True,
            "continues_arm_init": False,
            "preserved_rox_va": ["0x813f4000", "0x813fa000"],
            "preserved_rox_pa": ["0x853f4000", "0x853fa000"],
            "reserved_rwnx_va": ["0x813fa000", "0x813fc000"],
            "success_scope": "intermediate STATE=8; six ROX and two RW/XN PTEs checked before the active literal printf controller; no later arm_init continuation",
        })
    if arm_init:
        clock_manifest.update(marker=probe.MARKER)
        vm_manifest.update(marker=probe.MARKER, endpoint="0x800d8710 intermediate check and resume",
                           scope=probe.SCOPE, continues_after_vm_checks=True,
                           preserved_rox_va=ai_manifest["rox_va"], preserved_rox_pa=["0x853f4000", "0x853fa000"],
                           reserved_rwnx_va=ai_manifest["data_rwnx_va"])
    kernel_end = PHYS_BASE + PAGE + len(payload)
    image_span = source_offset + len(payload)
    table_end = TABLE_BASE + 0xA000
    if not (
        RAM_START <= KERNEL_LOAD < KERNEL_LOAD + image_span <= RAMDISK_LOAD
        < RAMDISK_LOAD + rsize <= PHYS_BASE
        < PHYS_BASE + PAGE + len(payload) <= TABLE_BASE
        <= table_end <= PHYS_BASE + MEM_SIZE <= RAM_END
    ):
        raise ValueError("overlapping or out-of-bank physical segments")
    if TABLE_BASE % 0x4000:
        raise ValueError("bootstrap table lacks 16 KiB alignment")
    if not (VIRT_BASE <= TABLE_VA and TABLE_VA + 0xA000 <= VIRT_BASE + MEM_SIZE):
        raise ValueError("table alias lies outside the XNU linear map")
    definitions = loader_definitions(image_span, source_offset, len(payload))
    screen_report = {}
    if screen is not None:
        if screen.refresh_mode != "autonomous" and not (
            console and screen.refresh_mode == "aries-aboot-dsi-cmd-v1"
        ):
            raise ValueError("command-panel refresh is currently limited to the independent stock display control")
        screen_defs = screen.definitions((
            (boot.BASE, RAMDISK_LOAD + boot.align(rsize, PAGE)),
            (PHYS_BASE, PHYS_BASE + MEM_SIZE),
        ))
        if screen.stock_probe_sha256 is None:
            raise ValueError("screen progress requires the observed stock display probe SHA-256")
        _, control = build_display_probe(stock, screen, clang)
        if screen.stock_probe_sha256 != control["image_sha256"]:
            raise ValueError("screen profile does not match the observed stock display probe image")
        if console:
            screen_defs = {key: value for key, value in screen_defs.items() if not key.startswith("FB_")}
        definitions.update(screen_defs)
        if console:
            if screen.refresh_mode != "aries-aboot-dsi-cmd-v1":
                raise ValueError("XNU console requires the exact audited command-panel profile")
            framebuffer_va = EXCEPTION_FRAMEBUFFER_VA if exception_report else 0x85100000
            definitions.update({
                "XNU_CONSOLE": 1,
                "FB_LINE_0": framebuffer_va + 0x8730,
                "FB_LINE_1": framebuffer_va + 0x10e30,
                "FB_LINE_2": framebuffer_va + 0x19530,
                "FB_LINE_3": framebuffer_va + 0x21c30,
                "FB_LINE_4": framebuffer_va + 0x2a330,
                "FB_LINE_5": framebuffer_va + 0x32a30,
                "CONSOLE_TABLE_DSI": CONSOLE_TABLE_ENTRIES[0x047],
                "CONSOLE_TABLE_MDP": CONSOLE_TABLE_ENTRIES[0x051],
                "CONSOLE_TABLE_FB0": CONSOLE_TABLE_ENTRIES[0x851],
                "CONSOLE_TABLE_FB1": CONSOLE_TABLE_ENTRIES[0x852],
                "CONSOLE_TABLE_FB2": CONSOLE_TABLE_ENTRIES[0x853],
            })
            if arm_init_progress:
                definitions["ARM_INIT_PROGRESS"] = 1
            if arm_init_cpu_state:
                definitions["ARM_INIT_CPU_STATE_PROGRESS"] = 1
            if exception_report:
                definitions.update({
                    "XNU_EXCEPTION_REPORT": 1,
                })
            if exception_self_test:
                definitions["XNU_EXCEPTION_SELF_TEST"] = 1
            if exception_registers:
                definitions["XNU_EXCEPTION_REGISTERS"] = 1
            if fiq_self_test:
                definitions["XNU_FIQ_SELF_TEST"] = 1
            if printf_sctlr_diagnostics:
                definitions["XNU_PRINTF_SCTLR_DIAGNOSTICS"] = 1
            if generic_timer_probe:
                definitions["XNU_GENERIC_TIMER_PROBE"] = 1
            if dgt_clock_provider:
                definitions["XNU_DGT_PROVIDER"] = 1
            if vm_bootstrap:
                definitions["XNU_VM_BOOTSTRAP"] = 1
            if board_clock:
                definitions["XNU_BOARD_CLOCK"] = 1
            if arm_init:
                definitions.update(XNU_ARM_INIT=1, ARM_INIT_SEED_SOURCE=KERNEL_LOAD+source_offset+ai.SEED-ai.BASE)
                if vm_mem_bootstrap:
                    definitions["XNU_VM_MEM"] = 1
        screen_lines = [
            "ARIES XNU 10", "MMU ACTIVE", "ARM_INIT 800D6151", "ARM_INIT ENTERED",
        ]
        if arm_init_progress:
            screen_lines.append("ARM_INIT RESUMED")
        if arm_init_cpu_state:
            screen_lines.append("ARM STATE")
        if exception_self_test:
            screen_lines = ["UDF PRE: <live pre-exception CPSR>", "PC: <injection PC>", "EXC LR: <PC+4>",
                            "CPSR: <saved SPSR; must equal PRE>", "FSR: N/A", "FAR: N/A"]
            screen_meaning = (
                "the deliberately injected Undefined Instruction must replace the banner with a readable report "
                "before the original arm_init continuation; captured SPSR must equal the live CPSR snapshot "
                "stored immediately before UDF, without assuming FIQ-mask writability"
            )
        elif exception_report:
            screen_meaning = (
                "the original boot banners continue; Undef/Prefetch/Data Abort and two named panic entries "
                "replace six rows with type, PC, EXC LR (or caller LR), CPSR, FSR/FAR or N/A; "
                "there is no periodic redraw or general hang watchdog"
            )
        elif arm_init_cpu_state:
            screen_meaning = (
                "the sixth line is drawn after the CPU-data helper and TTBR0/TTBR1/TTBCR saves at 0x800d63e2, "
                "before boot-argument parsing; it does not prove later XNU initialization"
            )
        elif arm_init_progress:
            screen_meaning = (
                "the first three lines are post-MMU; ARM_INIT ENTERED is drawn before resuming at 0x800d6158; "
                "ARM_INIT RESUMED is drawn after the boot-args copy, processor helper, and first platform-dependent call return"
            )
        else:
            screen_meaning = (
                "the post-MMU callback rendered through the added XNU mappings; "
                "the fourth line is drawn from the guarded Thumb arm_init entry hook"
            )
        if exception_registers:
            screen_lines.extend([f"R{i}: {value:08X}" if exception_self_test else f"R{i}: <raw saved register>"
                                 for i, value in enumerate(EXCEPTION_SELF_TEST_REGISTERS)])
            screen_meaning += "; three extra rows show the original saved R0/R1/R2 without dereferencing them"
        if generic_timer_probe:
            screen_lines = ["UDF PRE: <live pre-read/completion CPSR>",
                            "PC: <read fault or completion PC>", "EXC LR: <PC+4 for A32 UDF>",
                            "CPSR: <saved SPSR; must equal PRE>", "FSR: N/A", "FAR: N/A",
                            "R0: <raw CNTFRQ or pre-read sentinel>",
                            "R1: <completion delta low; otherwise zero>",
                            "R2: <completion delta high; otherwise zero>"]
            screen_meaning = (
                "after guarded post-MMU console, read CNTFRQ and two CNTPCT samples with two ISBs "
                "and a fixed bounded delay; UDF reports raw CNTFRQ and modulo-2^64 difference, "
                "or the exact failing read; never continue into arm_init; no timer control/MMIO writes; "
                "nonzero difference only establishes different samples, not calibrated or monotonic time"
            )
        if dgt_clock_provider:
            screen_lines = [f"{label}: <raw hex32>" for label, _ in dgt.STATE_FIELDS]
            screen_meaning = (
                "bounded DGT configuration, CPUData clockread installation after runtime initialization, "
                "two original mach_absolute_time calls, original timebase helper return and microtime consumer; "
                "one 21-line success/failure report before parser or timer interrupts"
            )
        if vm_bootstrap:
            screen_lines = [f"{label}: <raw hex32>" for label, _ in vm.STATE_FIELDS]
            screen_meaning = (
                "original timebase helper/consumer checks then original boot-input and VM initialization; "
                "retain execution only for the two reserved shim pages; verify final page-table and clock "
                "state in one concentrated report before later platform/timer initialization"
            )
        if arm_init:
            screen_lines = [probe.TITLE, *probe.FIELDS]
            screen_meaning = probe.SCOPE
        if board_clock:
            screen_lines = ["Original-formatter screen transcript, then a concentrated CPU0 IRQ report"]
            screen_meaning = (
                "fixed-input arm_init reaches 0x800d8786 before the EntropyData consumer; "
                "original CPU0 callback installation and bounded two-event IRQ17 test; "
                "early conslog sink is replaced by a line-buffered screen transcript"
            )
        if panic_log:
            screen_lines = ["Nine-line original panic report, with captured XNU panic text below"]
            screen_meaning = (
                "the original empty-input timebase helper reaches its unchanged 0/1 panic; "
                "the fixed original format and captured register arguments pass through __doprnt_log "
                "and the screen sink, then the original nine-line report halts; no GIC/DGT/VM continuation"
            )
        if printf_log:
            screen_lines = ["ARIES source label, actively requested original XNU version, and concentrated printf report"]
            screen_meaning = (
                "fixed-input VM validation stops at 0x800d8710; an out-of-image shim caller actively calls "
                "original _printf with the fixed percent-free _version literal through the real printf callback "
                "entry replaced by the screen sink; original gate=0 OS-log path returns before the terminal report; "
                "this is not a naturally reached startup log or continuation into later arm_init/GIC/IRQ setup"
            )
        if fiq_self_test:
            screen_lines = ["FIQ TEST", "Raw synthetic FIQ capture, fixture checks and terminal report"]
            screen_meaning = (
                "after post-MMU console, explicitly switch SVC to FIQ mode, construct SPSR/LR and "
                "jump through the real high-vector FIQ slot; capture raw fields and draw a bounded report; "
                "no hardware FIQ delivery, DGT/GIC, printf or arm_init continuation"
            )
        screen_report = {
            "screen_progress": {
                **screen.report(),
                "marker": control["marker"]["rect"],
                "patterns": ({
                    "text": screen_lines,
                    "meaning": screen_meaning,
                    "exception_report": exception_report,
                    "exception_self_test": exception_self_test,
                    "exception_registers": exception_registers,
                    "generic_timer_probe": generic_timer_probe,
                    "dgt_clock_provider": dgt_clock_provider,
                    "vm_bootstrap": vm_bootstrap,
                    "board_clock": board_clock,
                    **({"arm_init": True} if arm_init else {}),
                    **({"printf_log": True} if printf_log else {}),
                    **({"fiq_self_test": True} if fiq_self_test else {}),
                } if console else {
                    "checker": "shim copied XNU and is about to enter",
                    "horizontal": "XNU reached the existing initial-table callback",
                    "vertical": "post-MMU descriptors matched; identity exit restored M/C off",
                }),
            },
        }
    elif console:
        raise ValueError("XNU console requires a same-ABOOT screen profile")
    prefix = assemble(clang, definitions, SOURCE)
    if struct.unpack_from("<12I", prefix) != (
        (0xE1A00000,) * 8 + (0xEA000002, 0x016F2818, 0, image_span)
    ) or struct.unpack_from("<5I", prefix, BOOT_ARGS_OFFSET) != (
        0, VIRT_BASE, PHYS_BASE, MEM_SIZE, TABLE_BASE
    ):
        raise ValueError("loader header or boot-args template mismatch")
    expected_markers = CONSOLE_MARKERS if console else MARKERS
    if any(prefix.count(marker) != 1 for marker in expected_markers):
        raise ValueError("loader marker must appear once and be 13 bytes")
    if any(len(marker) != 13 for marker in expected_markers):
        raise ValueError("loader status markers must be equal length")
    self_test_expected = None
    udf_count = prefix.count(EXCEPTION_SELF_TEST_UDF)
    if exception_report:
        if udf_count != int(exception_self_test or generic_timer_probe):
            raise ValueError("unexpected number of deliberate UDF injection instructions")
        if exception_self_test:
            pc = PHYS_BASE + prefix.index(EXCEPTION_SELF_TEST_UDF)
            self_test_expected = {
                "kind": "UDF", "pc": hex(pc), "exception_lr": hex(pc + 4),
                "pre_cpsr_va": hex(EXCEPTION_PRE_CPSR_VA),
                "cpsr_comparison": "exact equality between UDF PRE snapshot and captured SPSR",
                "fsr": "N/A", "far": "N/A",
            }
            if exception_registers:
                self_test_expected["registers"] = {
                    f"r{i}": f"0x{value:08x}" for i, value in enumerate(EXCEPTION_SELF_TEST_REGISTERS)
                }
    timer_expected = generic_timer_expected(prefix) if generic_timer_probe else None
    kernel = prefix + stock_zimage + bytes(source_offset - PAGE - ksize) + payload
    header = bytearray(stock[:kstart])
    if console:
        if any(header[608:1632]):
            raise ValueError("XNU console requires the pinned short stock cmdline")
        original_cmdline = header[64:576].split(b"\0", 1)[0]
        input_marker = probe.MARKER if arm_init else console_input_marker(
            arm_init_progress, arm_init_cpu_state, exception_report, exception_self_test,
            exception_registers,
            generic_timer_probe,
            dgt_clock_provider,
            vm_bootstrap,
            board_clock,
            panic_log,
            printf_log,
            printf_entry_diagnostics,
            printf_sctlr_diagnostics,
            fiq_self_test,
        )
        cmdline = original_cmdline + b" " + input_marker.encode("ascii")
        if len(cmdline) >= boot.CMDLINE_SIZE:
            raise ValueError("XNU console input marker does not fit the stock cmdline")
        header[64:576] = cmdline.ljust(boot.CMDLINE_SIZE, b"\0")
    struct.pack_into("<I", header, 8, len(kernel))
    header[576:608] = boot.image_id([kernel, ramdisk, b""])
    image = bytes(header) + kernel + bytes(boot.align(len(kernel)) - len(kernel)) + stock[rstart:]
    inspected = boot.inspect(image)
    input_marker = probe.MARKER if arm_init else console_input_marker(
        arm_init_progress, arm_init_cpu_state, exception_report, exception_self_test,
        exception_registers,
        generic_timer_probe,
        dgt_clock_provider,
        vm_bootstrap,
        board_clock,
        panic_log,
        printf_log,
        printf_entry_diagnostics,
        printf_sctlr_diagnostics,
        fiq_self_test,
    )
    expected_cmdline = original["cmdline"] + " " + input_marker if console else original["cmdline"]
    if (inspected["cmdline"], inspected["ramdisk_sha256"]) != (
        expected_cmdline, original["ramdisk_sha256"],
    ):
        raise ValueError("stock ramdisk or command line changed")
    return image, {
        **inspected,
        "image_sha256": hashlib.sha256(image).hexdigest(),
        "stock_image_sha256": STOCK_SHA256,
        "source_kernelcache_sha256": EXPECTED_SOURCE_SHA256,
        "checkpoint": probe.CHECKPOINT if arm_init else "after SCTLR.M/C enable and ISB at VM 0x800074b0",
        "patches": [patch_report(item) for item in patches],
        "ios_entry_pa": hex(PHYS_BASE + 0x7084),
        "ios_kernel_source_pa": hex(KERNEL_LOAD + source_offset),
        "ios_kernel_dest_pa": hex(PHYS_BASE + PAGE),
        "ios_tables_pa": hex(TABLE_BASE),
        "ios_tables_va_alias": hex(TABLE_VA),
        "ios_high_vector_pte_pa": hex(TABLE_BASE + HIGH_VECTOR_PTE_OFFSET),
        "ios_high_vector_pte_va": hex(TABLE_VA + HIGH_VECTOR_PTE_OFFSET),
        "ios_high_vector_pte_expected": hex(PHYS_BASE + 0x4412),
        "ios_kernel_end_pa": hex(kernel_end),
        "stock_fallback_pa": hex(KERNEL_LOAD + PAGE),
        "generated_status_markers": [
            marker.decode() for marker in (CONSOLE_MARKERS if console else MARKERS)
        ],
        "console": ({
            "input_marker": input_marker,
            "continuation_vm": hex(POST_MMU_CONTINUE),
            "continuation_pa": hex(PHYS_BASE + POST_MMU_CONTINUE - VIRT_BASE),
            "arm_init_thumb": hex(ARM_INIT_ENTRY | 1),
            "arm_init_hook_pa": hex(PHYS_BASE + ARM_INIT_HOOK_OFFSET),
            "arm_init_progress_site": hex(ARM_INIT_PROGRESS_SITE) if arm_init_progress else None,
            "arm_init_progress_hook_pa": hex(PHYS_BASE + ARM_INIT_PROGRESS_HOOK_OFFSET) if arm_init_progress else None,
            "arm_init_progress_thunk_va": hex(VIRT_BASE + ARM_INIT_PROGRESS_THUNK_OFFSET) if arm_init_progress else None,
            "arm_init_progress": arm_init_progress,
            "arm_init_cpu_state_site": hex(ARM_INIT_CPU_STATE_SITE) if arm_init_cpu_state else None,
            "arm_init_cpu_state_thunk_va": hex(VIRT_BASE + ARM_INIT_CPU_STATE_THUNK_OFFSET) if arm_init_cpu_state else None,
            "arm_init_cpu_state_hook_pa": hex(PHYS_BASE + ARM_INIT_CPU_STATE_HOOK_OFFSET) if arm_init_cpu_state else None,
            "exception_report": exception_report,
            "exception_self_test": exception_self_test,
            "exception_registers": exception_registers,
            "generic_timer_probe": generic_timer_probe,
            "generic_timer_probe_expected": timer_expected,
            "dgt_clock_provider": clock_manifest,
            "vm_bootstrap": vm_manifest,
            "board_clock": board_manifest,
            **({"arm_init": ai_manifest} if arm_init else {}),
            "early_log": log_manifest,
            "panic_log": panic_log_manifest,
            **({"printf_log": printf_log_manifest} if printf_log else {}),
            **({"fiq_self_test": fiq_manifest} if fiq_self_test else {}),
            "exception_abt_stack_top_va": hex(EXCEPTION_ABT_STACK_TOP) if exception_report else None,
            "exception_und_stack_top_va": hex(EXCEPTION_UND_STACK_TOP) if exception_report else None,
            "exception_panic_stack_top_va": hex(EXCEPTION_PANIC_STACK_TOP) if exception_report else None,
            "exception_report_code_pa": hex(PHYS_BASE + 0x4200) if exception_report else None,
            "exception_report_code_high_va": "0xffff0200" if exception_report else None,
            "exception_self_test_expected": self_test_expected,
            "exception_scope": ("early high-vector A32 LE Undef, PABT, DABT; two named Thumb panic entries; "
                                "requires the retained mappings and working display bus; no general hang watchdog") if exception_report else None,
            "framebuffer_va": hex(EXCEPTION_FRAMEBUFFER_VA if exception_report else 0x85100000),
            "table_entries": {hex(index): hex(value) for index, value in {
                **console_table_entries(exception_report),
                **(dgt.TABLE_ENTRIES if dgt_clock_provider else {}),
            }.items()},
            "exception_vector_patch": exception_report,
        } if console else None),
        **screen_report,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stock", type=Path)
    parser.add_argument("macho", type=Path)
    parser.add_argument("-o", "--output", type=Path, required=True)
    parser.add_argument("--clang", default="clang")
    parser.add_argument("--screen-profile", type=Path, help="scanout profile with a matching visible stock probe")
    parser.add_argument("--xnu-console", action="store_true", help="add the guarded command-panel mappings and continue into Thumb arm_init")
    parser.add_argument(
        "--arm-init-progress", action="store_true",
        help="after the entry hook, mark the return from arm_init's first platform-dependent call and continue XNU",
    )
    parser.add_argument(
        "--arm-init-cpu-state", action="store_true",
        help="after arm_init initializes CPU data and saves TTBRs, draw a sixth line and continue to argument parsing",
    )
    parser.add_argument(
        "--xnu-exception-report", action="store_true",
        help="install guarded Undef/Prefetch/Data Abort and named panic framebuffer reports with private emergency stacks",
    )
    parser.add_argument(
        "--exception-self-test", action="store_true",
        help="after the guarded post-MMU display path, deliberately execute UDF and halt on its register report",
    )
    parser.add_argument(
        "--exception-registers", action="store_true",
        help="add raw saved R0/R1/R2 rows; with self-test, seed three distinct values before UDF",
    )
    parser.add_argument(
        "--generic-timer-probe", action="store_true",
        help="only read CNTFRQ/two CNTPCT samples after post-MMU console, then UDF-report and halt; requires register rows",
    )
    parser.add_argument(
        "--dgt-clock-provider", action="store_true",
        help="bounded CPU0 DGT provider, original timebase helper and consumer report; requires register rows",
    )
    parser.add_argument(
        "--vm-bootstrap", action="store_true",
        help="continue the checked DGT provider through bounded VM initialization; requires --dgt-clock-provider",
    )
    parser.add_argument("--board-clock", action="store_true",
                        help="CPU0 DGT decrementer/IRQ and early log candidate; requires --vm-bootstrap")
    parser.add_argument("--panic-log", action="store_true",
                        help="render the captured fixed timebase panic through original __doprnt_log; requires register rows")
    parser.add_argument("--printf-log", action="store_true",
                        help="after fixed-input VM checks, actively call original _printf with a literal and halt; requires VM/DGT and register rows")
    parser.add_argument("--printf-entry-diagnostics", action="store_true",
                        help="record raw controller entry and early rejection on its private stack; requires --printf-log")
    parser.add_argument("--printf-sctlr-diagnostics", action="store_true",
                        help="save the existing post-MMU SCTLR read without a new CP access; requires --printf-entry-diagnostics")
    parser.add_argument("--fiq-self-test", action="store_true",
                        help="synthetic FIQ vector/capture/display terminal self-test; requires console and register rows")
    args = parser.parse_args()
    inputs = [args.stock, args.macho] + ([args.screen_profile] if args.screen_profile else [])
    if args.output.resolve() in (path.resolve() for path in inputs):
        parser.error("use a different output path from the probe inputs")
    try:
        screen = Scanout.read(args.screen_profile) if args.screen_profile else None
        image, report = build(
            args.stock.read_bytes(), args.macho.read_bytes(), args.clang,
            screen, console=args.xnu_console, arm_init_progress=args.arm_init_progress,
            arm_init_cpu_state=args.arm_init_cpu_state,
            exception_report=args.xnu_exception_report,
            exception_self_test=args.exception_self_test,
            exception_registers=args.exception_registers,
            generic_timer_probe=args.generic_timer_probe,
            dgt_clock_provider=args.dgt_clock_provider,
            vm_bootstrap=args.vm_bootstrap,
            board_clock=args.board_clock,
            panic_log=args.panic_log,
            printf_log=args.printf_log,
            printf_entry_diagnostics=args.printf_entry_diagnostics,
            printf_sctlr_diagnostics=args.printf_sctlr_diagnostics,
            fiq_self_test=args.fiq_self_test,
        )
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_bytes(image)
    except (OSError, ValueError, struct.error, subprocess.CalledProcessError) as error:
        parser.exit(1, f"build_kernel_mmu_probe: {error}\n")
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
