#!/usr/bin/env python3
"""Bounded host replay of the original fixed-version printf literal path.

The original console and OS-log run together from an existing vm1 model
snapshot. No image is emitted and no device is accessed. CP reads retain
explicit host modeling. The caller return address is a host sentinel outside
the kernel image.
Synthetic negative cases test the audit boundaries; an in-image caller stops
before the unexpanded OS-log encoder.
"""
import argparse
import hashlib
import json
from pathlib import Path
import struct
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import unicorn
from unicorn import arm_const as arm
from capstone import Cs, CS_ARCH_ARM, CS_MODE_ARM, CS_MODE_THUMB
from capstone.arm import ARM_INS_BL, ARM_INS_BLX
from audit_xnu_printf import (
    snapshot_vm1,
    BASE,
    SIZE,
    PRINTF,
    FORMATTER,
    HELPER,
    THREAD,
    VERSION,
    REGS,
)
from flatten_iphone_kernelcache import flatten
from patch_aries_kernelcache import EXPECTED_SOURCE_SHA256
import audit_xnu_vm_bootstrap as vm_audit

EXPECTED_VM1_SHA256 = "28187ca17a2ae21929e1f7c9c201c0417f2fe2a909f6a2618142ece27b07a70b"
RETURN, HALT, BUDGET = 0x82FFF000, 0x82FFF100, 500000
CONSOLE, CONSOLE_LOCK, OSLOG_LOCK = 0x800BFA9A, 0x80436950, 0x80407BA4
MSGBUFP, MSGBUF, BUFFER, BUFFER_SIZE = 0x803F8F50, 0x803F8F28, 0x80450E3C, 0x1000
REGIONS = (
    (PRINTF, 0x80031160),
    (FORMATTER, PRINTF),
    (HELPER, 0x800DA1EE),
    (0x800BFFE8, 0x800C0236),
    (0x800BFC60, 0x800BFDBC),
    (CONSOLE, 0x800BFAD2),
    (0x8030F414, 0x8030F8B8),
    (0x8030FFE0, 0x8031001E),
    (0x8031073E, 0x80310770),
    (0x8002F39C, 0x8002FE7A),
    (0x802986BC, 0x802987C2),
    (0x802980D8, 0x8029814A),
    (0x80008078, 0x80008088),
    (0x8030D91C, 0x8030D9B8),
    (0x800097B0, 0x80009888),
)
CALL_TARGETS = {
    FORMATTER,
    HELPER,
    0x800BFC60,
    0x8031073E,
    0x8030F414,
    0x8002F39C,
    0x802980D8,
    0x80008078,
    0x8030D91C,
    0x800097B0,
}
INDIRECT = {
    0x800307BA: 0x8003111C,
    0x800BFD66: CONSOLE,
    0x800BFD7C: CONSOLE,
    0x8002F3D0: 0x802986BC,
}


def word(machine, address):
    return int.from_bytes(machine.mem_read(address, 4), "little")


def invoke(capture, fault=None):
    machine = unicorn.Uc(unicorn.UC_ARCH_ARM, unicorn.UC_MODE_ARM)
    machine.mem_map(BASE, SIZE)
    machine.mem_write(BASE, capture["memory"])
    flat = capture["source_flat"]
    # Restore the exact source instructions that the inherited vm1 model
    # temporarily replaced; this walk models TPIDRPRW in its code hook.
    for pc in vm_audit.KNOWN_CP:
        off = pc - 0x80001000
        machine.mem_write(pc, flat[off : off + 4])
    if fault == "msgbuf pointer":
        machine.mem_write(MSGBUFP, struct.pack("<I", 0))
    if fault == "console ready":
        machine.mem_write(0x80454C24, b"\1")
    if fault == "instruction bytes":
        machine.mem_write(PRINTF, b"\0\xbf")
    machine.reg_write(arm.UC_ARM_REG_CPSR, capture["cpsr"])
    machine.reg_write(arm.UC_ARM_REG_C1_C0_2, 0xF << 20)
    machine.reg_write(arm.UC_ARM_REG_FPEXC, 1 << 30)
    for i, r in enumerate(REGS):
        machine.reg_write(r, 0x12340000 + i * 0x101)
    machine.reg_write(arm.UC_ARM_REG_SP, capture["sp"])
    caller_lr = 0x800D6151 if fault == "kernel caller" else RETURN | 1
    machine.reg_write(arm.UC_ARM_REG_LR, caller_lr)
    machine.reg_write(arm.UC_ARM_REG_R0, VERSION)
    for i in range(32):
        machine.reg_write(getattr(arm, f"UC_ARM_REG_D{i}"), 0x0102040810204080 ^ i)
    before = [machine.reg_read(r) for r in REGS]
    d_before = [machine.reg_read(getattr(arm, f"UC_ARM_REG_D{i}")) for i in range(32)]
    fp_before = {
        name: machine.reg_read(getattr(arm, "UC_ARM_REG_" + name))
        for name in ("FPSCR", "FPEXC")
    }
    decoders = {
        True: Cs(CS_ARCH_ARM, CS_MODE_THUMB),
        False: Cs(CS_ARCH_ARM, CS_MODE_ARM),
    }
    for decoder in decoders.values():
        decoder.detail = True
    decoded = {}
    stops = []
    trace = []
    calls = []
    cp = []
    reads = []
    writes = []
    observed_chars = []
    serial_chars = []
    oslog_chars = []
    logwakeup = []
    steps = 0
    min_sp = capture["sp"]
    returned = False
    stop_requested = False
    rejected_fetches = []
    initial = {
        hex(a): hex(word(machine, a))
        for a in (
            THREAD + 0x5A0,
            CONSOLE_LOCK,
            OSLOG_LOCK,
            MSGBUFP,
            MSGBUF + 8,
            0x80402E70,
            0x80429DCC,
            0x80454C24,
            0x80454C28,
        )
    }
    buffer_before = bytes(machine.mem_read(BUFFER, BUFFER_SIZE))

    def stop(reason, pc, **details):
        nonlocal stop_requested
        stop_requested = True
        stops.append({"reason": reason, "pc": hex(pc), **details})
        machine.reg_write(arm.UC_ARM_REG_PC, HALT | 1)
        machine.emu_stop()

    def code(uc, pc, size, data):
        nonlocal steps, min_sp, returned
        if pc == HALT:
            uc.emu_stop()
            return
        # Unicorn may defer a stop/PC write inside an IT block until after
        # fetching a callee. Intercept that fetch before accepting its body,
        # observing it as a return, or allowing any original instruction.
        if stop_requested:
            rejected_fetches.append(hex(pc))
            uc.reg_write(arm.UC_ARM_REG_PC, HALT | 1)
            uc.emu_stop()
            return
        if pc == RETURN:
            returned = True
            stops.append({"reason": "wrapper returned", "pc": hex(pc)})
            uc.emu_stop()
            return
        steps += 1
        if steps > BUDGET:
            stop("instruction budget", pc)
            return
        if (fault == "withheld tail" and pc == 0x800BFFE8) or not any(
            a <= pc and pc + size <= z for a, z in REGIONS
        ):
            stop("unexpanded instruction address", pc)
            return
        off = pc - 0x80001000
        if bytes(uc.mem_read(pc, size)) != flat[off : off + size]:
            stop("instruction differs from fixed source", pc)
            return
        min_sp = min(min_sp, uc.reg_read(arm.UC_ARM_REG_SP))
        if pc not in trace:
            trace.append(pc)
        if pc == 0x8003111C:
            observed_chars.append(uc.reg_read(REGS[0]) & 255)
        if pc == CONSOLE:
            ready = uc.mem_read(0x80454C24, 1)[0]
            ops = word(uc, 0x80454C28)
            if ready != 0 or ops != 0:
                stop("unverified console backend", pc, ready=ready, ops=hex(ops))
                return
            serial_chars.append(uc.reg_read(REGS[2]) & 255)
        if pc == 0x802986BC:
            context = uc.reg_read(REGS[1])
            if (
                word(uc, MSGBUFP) != MSGBUF
                or word(uc, MSGBUF) != 0x63061
                or word(uc, MSGBUF + 4) != BUFFER_SIZE
                or word(uc, MSGBUF + 16) != BUFFER
                or not 0 <= word(uc, MSGBUF + 8) < BUFFER_SIZE
                or not 0 <= word(uc, MSGBUF + 12) < BUFFER_SIZE
                or not capture["sp"] - 0x4000 <= context <= capture["sp"] - 8
                or word(uc, context) != 0x10
                or word(uc, context + 4) != 0
            ):
                stop("unverified msgbuf or callback context", pc)
                return
            oslog_chars.append(uc.reg_read(REGS[0]) & 255)
        if pc == 0x802980D8:
            logwakeup.append(
                {
                    "count": hex(word(uc, THREAD + 0x5A0)),
                    "lock": hex(word(uc, OSLOG_LOCK)),
                    "cpsr": hex(uc.reg_read(arm.UC_ARM_REG_CPSR)),
                }
            )
        thumb = bool(uc.query(unicorn.UC_QUERY_MODE) & unicorn.UC_MODE_THUMB)
        key = (pc, thumb)
        if key not in decoded:
            decoded[key] = next(
                decoders[thumb].disasm(bytes(uc.mem_read(pc, size)), pc, count=1), None
            )
        insn = decoded[key]
        if insn is None:
            stop("undecodable instruction", pc)
            return
        if insn.mnemonic.startswith(
            ("mrc", "mcr", "mrrc", "mcrr", "ldc", "stc", "cdp")
        ):
            op = [x.strip() for x in insn.op_str.split(",")]
            cp.append({"pc": hex(pc), "instruction": insn.mnemonic + " " + insn.op_str})
            if insn.mnemonic == "mrc" and (op[0], op[1], *op[3:]) == (
                "p15",
                "#0",
                "c13",
                "c0",
                "#4",
            ):
                uc.reg_write(getattr(arm, "UC_ARM_REG_" + op[2].upper()), THREAD)
                uc.reg_write(arm.UC_ARM_REG_PC, (pc + size) | (1 if thumb else 0))
                return
            stop("unmodeled coprocessor access", pc)
            return
        if insn.id in (ARM_INS_BL, ARM_INS_BLX):
            target = (
                int(insn.op_str[1:], 16)
                if insn.op_str.startswith("#0x")
                else uc.reg_read(getattr(arm, "UC_ARM_REG_" + insn.op_str.upper()))
            ) & ~1
            calls.append(
                {
                    "pc": hex(pc),
                    "target": hex(target),
                    "r0_r3": [hex(uc.reg_read(r)) for r in REGS[:4]],
                    "lr": hex(uc.reg_read(arm.UC_ARM_REG_LR)),
                }
            )
            direct = insn.op_str.startswith("#0x")
            allowed = target in CALL_TARGETS if direct else INDIRECT.get(pc) == target
            if (fault == "withheld callee" and target == 0x802980D8) or not allowed:
                stop("unexpanded call", pc, target=hex(target))
                return

    def read(uc, access, address, size, value, data):
        if not (BASE <= address and address + size <= BASE + SIZE):
            stop("read outside model RAM", uc.reg_read(arm.UC_ARM_REG_PC))
            return
        if not (capture["sp"] - 0x4000 <= address and address + size <= capture["sp"]):
            row = {
                "pc": hex(uc.reg_read(arm.UC_ARM_REG_PC)),
                "address": hex(address),
                "size": size,
            }
            if row not in reads:
                reads.append(row)

    def write(uc, access, address, size, value, data):
        if capture["sp"] - 0x4000 <= address and address + size <= capture["sp"]:
            return
        pc = uc.reg_read(arm.UC_ARM_REG_PC)
        writes.append(
            {"pc": hex(pc), "address": hex(address), "size": size, "value": hex(value)}
        )
        if not any(
            a <= address and address + size <= z
            for a, z in (
                (THREAD + 0x5A0, THREAD + 0x5A4),
                (CONSOLE_LOCK, CONSOLE_LOCK + 4),
                (OSLOG_LOCK, OSLOG_LOCK + 4),
                (MSGBUF + 8, MSGBUF + 12),
                (BUFFER, BUFFER + BUFFER_SIZE),
            )
        ):
            stop("unverified nonstack write", pc, address=hex(address))

    def invalid(uc, access, address, size, value, data):
        stop(
            "unmapped memory access",
            uc.reg_read(arm.UC_ARM_REG_PC),
            address=hex(address),
        )
        return False

    machine.hook_add(unicorn.UC_HOOK_CODE, code)
    machine.hook_add(unicorn.UC_HOOK_MEM_READ, read)
    machine.hook_add(unicorn.UC_HOOK_MEM_WRITE, write)
    machine.hook_add(unicorn.UC_HOOK_MEM_INVALID, invalid)
    try:
        machine.emu_start(PRINTF | 1, 0, count=BUDGET + 10)
    except unicorn.UcError as error:
        stops.append({"reason": "unicorn error", "detail": str(error)})
    return {
        "synthetic_fault": fault,
        "caller_return_address": hex(caller_lr),
        "rejected_fetches_after_stop_request": rejected_fetches,
        "returned": returned,
        "stops": stops,
        "steps": steps,
        "stack_bytes_below_entry": capture["sp"] - min_sp,
        "initial_words": initial,
        "characters_at_printf_callback": bytes(observed_chars).decode(
            "ascii", "backslashreplace"
        ),
        "characters_at_disabled_serial_callback": bytes(serial_chars).decode(
            "ascii", "backslashreplace"
        ),
        "characters_at_oslog_callback": bytes(oslog_chars).decode(
            "ascii", "backslashreplace"
        ),
        "logwakeup_entries": logwakeup,
        "calls": calls,
        "executed_pcs": [hex(x) for x in trace],
        "cp_accesses": cp,
        "nonstack_reads": reads,
        "nonstack_writes": writes,
        "r0_return": hex(machine.reg_read(REGS[0])),
        "msgbuf_written_prefix": bytes(machine.mem_read(BUFFER, 103)).hex(),
        "msgbuf_rest_unchanged": bytes(
            machine.mem_read(BUFFER + 103, BUFFER_SIZE - 103)
        )
        == buffer_before[103:],
        "msgbuf_write_index": word(machine, MSGBUF + 8),
        "final_count_and_locks": [
            word(machine, a) for a in (THREAD + 0x5A0, CONSOLE_LOCK, OSLOG_LOCK)
        ],
        "final_pc": hex(machine.reg_read(arm.UC_ARM_REG_PC)),
        "sp_restored": machine.reg_read(arm.UC_ARM_REG_SP) == capture["sp"],
        "lr_restored": machine.reg_read(arm.UC_ARM_REG_LR) == RETURN | 1,
        "registers_before_after": {
            f"r{i}": [hex(before[i]), hex(machine.reg_read(r))]
            for i, r in enumerate(REGS)
        },
        "registers_unchanged": {
            f"r{i}": machine.reg_read(r) == before[i] for i, r in enumerate(REGS)
        },
        "d0_d31_preserved": [
            machine.reg_read(getattr(arm, f"UC_ARM_REG_D{i}")) for i in range(32)
        ]
        == d_before,
        "fp_controls_preserved": all(
            machine.reg_read(getattr(arm, "UC_ARM_REG_" + name)) == value
            for name, value in fp_before.items()
        ),
        "entry_cpsr": hex(capture["cpsr"]),
        "final_cpsr": hex(machine.reg_read(arm.UC_ARM_REG_CPSR)),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("macho", type=Path)
    parser.add_argument("--image", required=True, type=Path)
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("-o", "--output", type=Path)
    args = parser.parse_args()
    manifest = args.manifest or args.image.with_suffix(".json")
    if args.output:
        for p in (args.macho, args.image, manifest):
            if args.output.resolve() == p.resolve() or (
                args.output.exists() and p.exists() and args.output.samefile(p)
            ):
                parser.error("output must not overwrite any input file")
    macho = args.macho.read_bytes()
    image = args.image.read_bytes()
    if hashlib.sha256(image).hexdigest() != EXPECTED_VM1_SHA256:
        raise ValueError("unexpected vm1 image SHA-256")
    flat, meta = flatten(macho, EXPECTED_SOURCE_SHA256)
    expected = flat[VERSION - 0x80001000 :].split(b"\0", 1)[0]
    if len(expected) != 103 or b"%" in expected:
        raise ValueError("fixed percent-free version literal changed")
    capture = snapshot_vm1(macho, image, json.loads(manifest.read_text()))
    capture["source_flat"] = flat
    cases = [
        invoke(capture, fault)
        for fault in (
            None,
            "msgbuf pointer",
            "console ready",
            "instruction bytes",
            "withheld callee",
            "withheld tail",
            "kernel caller",
        )
    ]
    good, bad_msg, bad_console, bad_code, bad_call, bad_tail, kernel_caller = cases
    buffer_writes = [
        x
        for x in good["nonstack_writes"]
        if BUFFER <= int(x["address"], 16) < BUFFER + BUFFER_SIZE
    ]
    checks = {
        "joint_original_wrapper_returned": good["returned"]
        and good["stops"] == [{"reason": "wrapper returned", "pc": hex(RETURN)}],
        "both_original_callbacks_observed_literal": all(
            good[k] == expected.decode("ascii")
            for k in (
                "characters_at_printf_callback",
                "characters_at_disabled_serial_callback",
                "characters_at_oslog_callback",
            )
        ),
        "literal_written_to_original_msgbuf": good["msgbuf_written_prefix"]
        == expected.hex()
        and good["msgbuf_write_index"] == 103
        and good["msgbuf_rest_unchanged"],
        "exact_buffer_write_trace": buffer_writes
        == [
            {
                "pc": "0x8029877e",
                "address": hex(BUFFER + i),
                "size": 1,
                "value": hex(byte),
            }
            for i, byte in enumerate(expected)
        ],
        "printf_returns_zero": good["r0_return"] == "0x0",
        "count_and_both_locks_restored": good["final_count_and_locks"] == [0, 0, 0],
        "stack_and_lr_restored": good["sp_restored"] and good["lr_restored"],
        "callee_saved_except_platform_r9_preserved": all(
            good["registers_unchanged"][f"r{i}"] for i in (4, 5, 6, 7, 8, 10, 11)
        ),
        "simd_and_fp_controls_preserved": good["d0_d31_preserved"]
        and good["fp_controls_preserved"],
        "bounded_stack": good["stack_bytes_below_entry"] <= 0x1000,
        "irq_fiq_masks_and_mode_preserved": (int(good["entry_cpsr"], 16) & 0xDF)
        == (int(good["final_cpsr"], 16) & 0xDF),
        "original_gate_unchanged": good["initial_words"]["0x80402e70"] == "0x0"
        and not any(x["address"] == "0x80402e70" for x in good["nonstack_writes"]),
        "bad_msgbuf_stops_before_buffer_write": not bad_msg["returned"]
        and any(
            x["reason"] == "unverified msgbuf or callback context"
            for x in bad_msg["stops"]
        )
        and not any(
            BUFFER <= int(x["address"], 16) < BUFFER + BUFFER_SIZE
            for x in bad_msg["nonstack_writes"]
        ),
        "unready_console_override_rejected": not bad_console["returned"]
        and any(
            x["reason"] == "unverified console backend" for x in bad_console["stops"]
        ),
        "unknown_conditional_call_cannot_execute_callee": not bad_call["returned"]
        and bad_call["stops"]
        == [{"reason": "unexpanded call", "pc": "0x8030f78c", "target": "0x802980d8"}]
        and "0x802980d8" not in bad_call["executed_pcs"]
        and bad_call["final_pc"] == hex(HALT),
        "unknown_tail_cannot_execute_target": not bad_tail["returned"]
        and bad_tail["stops"]
        == [{"reason": "unexpanded instruction address", "pc": "0x800bffe8"}]
        and "0x800bffe8" not in bad_tail["executed_pcs"]
        and bad_tail["final_pc"] == hex(HALT),
        "synthetic_in_image_caller_reaches_unexpanded_encoder": not kernel_caller[
            "returned"
        ]
        and kernel_caller["stops"]
        == [{"reason": "unexpanded instruction address", "pc": "0x8030f8b8"}]
        and kernel_caller["final_pc"] == hex(HALT),
        "changed_instruction_rejected_before_execution": not bad_code["returned"]
        and bad_code["stops"][0]["reason"] == "instruction differs from fixed source"
        and not bad_code["executed_pcs"],
    }
    result = {
        "scope": "Host-only joint original console + OS-log, fixed literal, IRQs masked; no device output or natural call-site evidence.",
        "source_sha256": meta["source_sha256"],
        "vm1_image_sha256": hashlib.sha256(image).hexdigest(),
        "vm1_model_limitations": capture["vm_audit"]["limitations"],
        "instruction_budget_per_case": BUDGET,
        "allowed_code_regions": [[hex(a), hex(z)] for a, z in REGIONS],
        "cases": cases,
        "checks": checks,
        "passed": all(checks.values()),
    }
    output = json.dumps(result, indent=2) + "\n"
    if args.output:
        args.output.write_text(output)
    else:
        print(output, end="")
    if args.output:
        print(
            json.dumps(
                {
                    "passed": result["passed"],
                    "checks": checks,
                    "positive_stops": good["stops"],
                    "steps": good["steps"],
                },
                indent=2,
            )
        )
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
