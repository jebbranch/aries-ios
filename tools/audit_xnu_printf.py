#!/usr/bin/env python3
"""Host-only bounded original printf audit using a captured vm1 model state.

No image is emitted or device accessed. The actual printf character callback
at 0x8003111C is replaced by a host collector in selected cases; conslog is not
the original printf callback. CP reads are modeled, and the OS-log walk stops
at its first unknown call. A nonzero gate case is deliberately synthetic
sensitivity evidence only.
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
from flatten_iphone_kernelcache import flatten
from patch_aries_kernelcache import EXPECTED_SOURCE_SHA256
import audit_xnu_vm_bootstrap as vm_audit

BASE, SIZE = 0x80000000, 0x03000000
PRINTF, FORMATTER, HELPER = 0x800310B2, 0x80030788, 0x800DA14E
CONSLOG, PRINTF_CALLBACK, OSLOG_WRAPPER, OSLOG = 0x80031160, 0x8003111C, 0x8031073E, 0x8030F414
GATE, THREAD, VERSION = 0x80402E70, 0x804090F0, 0x8039142C
RETURN = 0x82FFF000
REGS = [getattr(arm, f"UC_ARM_REG_R{x}") for x in range(13)]


def word(uc, address):
    return struct.unpack("<I", uc.mem_read(address, 4))[0]


def snapshot_vm1(macho, image, manifest):
    capture = {}
    original_class = unicorn.Uc

    def observe(uc, address, size, data):
        if address == 0x800D8710:
            capture.update(memory=bytes(uc.mem_read(BASE, SIZE)),
                           sp=uc.reg_read(arm.UC_ARM_REG_SP),
                           cpsr=uc.reg_read(arm.UC_ARM_REG_CPSR),
                           gprs=[uc.reg_read(x) for x in REGS])

    def observed_uc(*args, **kwargs):
        machine = original_class(*args, **kwargs)
        machine.hook_add(unicorn.UC_HOOK_CODE, observe)
        return machine

    unicorn.Uc = observed_uc
    try:
        audit = vm_audit.audit(macho, image, manifest)
    finally:
        unicorn.Uc = original_class
    if not audit.get("passed") or not capture:
        raise ValueError("fixed vm1 replay did not pass and capture endpoint")
    cp = [x for x in audit["cp_accesses"]
          if "c13, c0, #4" in x["instruction"]]
    if not cp or int(cp[-1]["value"], 16) != THREAD:
        raise ValueError("unexpected modeled current-thread register")
    capture["vm_audit"] = audit
    return capture


def invoke(capture, name, null_format=False, empty_format=False, gate_override=None, callback_collector=False):
    uc = unicorn.Uc(unicorn.UC_ARCH_ARM, unicorn.UC_MODE_ARM)
    uc.mem_map(BASE, SIZE)
    uc.mem_write(BASE, capture["memory"])
    # vm1's host replay replaced known CP instructions by NOPs. Restore those
    # exact source bytes before this independent original-wrapper walk; this
    # walk models them through the code hook rather than inheriting stale NOPs.
    for address in vm_audit.KNOWN_CP:
        offset = address - 0x80001000
        uc.mem_write(address, capture["source_flat"][offset:offset+4])
    guarded_regions = ((FORMATTER, 0x800311B4), (HELPER, 0x800DA1EE),
                       (OSLOG, 0x8031001E), (OSLOG_WRAPPER, 0x80310770))
    for begin, end in guarded_regions:
        if bytes(uc.mem_read(begin, end-begin)) != capture["source_flat"][begin-0x80001000:end-0x80001000]:
            raise ValueError(f"wrapper audit source code changed at {begin:#x}")
    if gate_override is not None:
        uc.mem_write(GATE, struct.pack("<I", gate_override))
    uc.reg_write(arm.UC_ARM_REG_CPSR, capture["cpsr"])
    uc.reg_write(arm.UC_ARM_REG_C1_C0_2, 0xF << 20)
    uc.reg_write(arm.UC_ARM_REG_FPEXC, 1 << 30)
    for n, reg in enumerate(REGS):
        uc.reg_write(reg, 0x12340000 + n * 0x0101)
    uc.reg_write(arm.UC_ARM_REG_SP, capture["sp"])
    uc.reg_write(arm.UC_ARM_REG_LR, RETURN | 1)
    version = capture["source_flat"][VERSION-0x80001000:].split(b"\0",1)[0]
    format_address = 0 if null_format else VERSION+len(version) if empty_format else VERSION
    uc.reg_write(arm.UC_ARM_REG_R0, format_address)
    for n in range(32):
        uc.reg_write(getattr(arm, f"UC_ARM_REG_D{n}"), 0x0102040810204080 ^ n)
    before = [uc.reg_read(x) for x in REGS]
    d_before = [uc.reg_read(getattr(arm, f"UC_ARM_REG_D{n}")) for n in range(32)]
    count_before, gate_before = word(uc, THREAD + 0x5A0), word(uc, GATE)
    reads, writes, calls, chars, cps, trace, stops, entries = [], [], [], [], [], [], [], {}
    steps, minimum_sp = 0, capture["sp"]
    decoders = {True: Cs(CS_ARCH_ARM, CS_MODE_THUMB), False: Cs(CS_ARCH_ARM, CS_MODE_ARM)}
    decoded = {}
    known_call_targets = {FORMATTER, HELPER, OSLOG_WRAPPER, OSLOG}
    named = {PRINTF: "printf", FORMATTER: "formatter", HELPER: "preempt_helper",
             CONSLOG: "conslog", PRINTF_CALLBACK: "printf_callback",
             OSLOG_WRAPPER: "oslog_wrapper", OSLOG: "oslog_core"}

    def code(machine, pc, size, data):
        nonlocal steps, minimum_sp
        steps += 1
        minimum_sp = min(minimum_sp, machine.reg_read(arm.UC_ARM_REG_SP))
        if pc in named:
            entries[named[pc]] = entries.get(named[pc], 0) + 1
        if pc == RETURN:
            stops.append({"reason": "wrapper returned", "pc": hex(pc)})
            machine.emu_stop()
            return
        if pc == PRINTF_CALLBACK and callback_collector:
            chars.append(machine.reg_read(arm.UC_ARM_REG_R0) & 255)
            machine.reg_write(arm.UC_ARM_REG_PC, machine.reg_read(arm.UC_ARM_REG_LR))
            return
        thumb = bool(machine.query(unicorn.UC_QUERY_MODE) & unicorn.UC_MODE_THUMB)
        key = (pc, thumb)
        if key not in decoded:
            decoded[key] = next(decoders[thumb].disasm(bytes(machine.mem_read(pc, size)), pc, count=1), None)
        item = decoded[key]
        if item is None:
            stops.append({"reason": "undecodable", "pc": hex(pc)})
            machine.emu_stop()
            return
        if pc not in trace:
            trace.append(pc)
        if item.mnemonic in ("mrc", "mcr"):
            op = [x.strip() for x in item.op_str.split(",")]
            cps.append({"pc": hex(pc), "instruction": item.mnemonic + " " + item.op_str})
            if item.mnemonic == "mrc" and (op[0], op[1], *op[3:]) == ("p15", "#0", "c13", "c0", "#4"):
                machine.reg_write(getattr(arm, "UC_ARM_REG_" + op[2].upper()), THREAD)
                machine.reg_write(arm.UC_ARM_REG_PC, (pc + size) | (1 if thumb else 0))
            else:
                stops.append({"reason": "unmodeled CP access", "pc": hex(pc)})
                machine.emu_stop()
        if item.mnemonic in ("bl", "blx"):
            target = int(item.op_str[1:], 16) & ~1 if item.op_str.startswith("#0x") else None
            calls.append({"pc": hex(pc), "target": item.op_str,
                          "r0_r3": [hex(machine.reg_read(x)) for x in REGS[:4]]})
            # Formatter's BLX callback is separately modeled at the sink.
            if not FORMATTER <= pc < PRINTF and target not in known_call_targets:
                stops.append({"reason": "bounded stop before unexpanded call", "pc": hex(pc), "target": item.op_str})
                machine.emu_stop()
        if steps > 200000:
            stops.append({"reason": "instruction budget", "pc": hex(pc)})
            machine.emu_stop()

    def read(machine, access, address, size, value, data):
        if not capture["sp"] - 0x4000 <= address < capture["sp"]:
            row = {"pc": hex(machine.reg_read(arm.UC_ARM_REG_PC)), "address": hex(address),
                   "size": size, "value": hex(int.from_bytes(machine.mem_read(address, size), "little"))}
            if row not in reads:
                reads.append(row)

    def write(machine, access, address, size, value, data):
        if not capture["sp"] - 0x4000 <= address < capture["sp"]:
            writes.append({"pc": hex(machine.reg_read(arm.UC_ARM_REG_PC)), "address": hex(address),
                           "size": size, "value": hex(value)})

    def invalid(machine, access, address, size, value, data):
        stops.append({"reason": "unmapped access", "pc": hex(machine.reg_read(arm.UC_ARM_REG_PC)),
                      "access": access, "address": hex(address), "size": size})
        return False

    uc.hook_add(unicorn.UC_HOOK_CODE, code)
    uc.hook_add(unicorn.UC_HOOK_MEM_READ, read)
    uc.hook_add(unicorn.UC_HOOK_MEM_WRITE, write)
    uc.hook_add(unicorn.UC_HOOK_MEM_INVALID, invalid)
    try:
        uc.emu_start(PRINTF | 1, 0, count=200002)
    except unicorn.UcError as error:
        stops.append({"reason": "unicorn error", "detail": str(error)})
    returned = any(x["reason"] == "wrapper returned" for x in stops)
    return {"case": name, "synthetic_gate_override": gate_override,
            "host_callback_collector_at_8003111c": callback_collector,
            "original_code_byte_guards_passed": [[hex(a), hex(z)] for a,z in guarded_regions],
            "restored_known_cp_nops_to_source_bytes": [hex(x) for x in vm_audit.KNOWN_CP],
            "format": "NULL" if null_format else hex(format_address),
            "entry_cpsr": hex(capture["cpsr"]), "gate": hex(gate_before), "steps": steps,
            "returned": returned, "stops": stops, "entry_counts": entries, "calls": calls,
            "unique_executed_pcs": [hex(x) for x in trace], "cp_accesses": cps,
            "nonstack_reads": reads, "nonstack_writes": writes,
            "characters": bytes(chars).decode("ascii", "backslashreplace"),
            "stack_bytes_below_entry": capture["sp"] - minimum_sp,
            "preempt_count_before_after": [hex(count_before), hex(word(uc, THREAD + 0x5A0))],
            "registers_unchanged": {f"r{i}": uc.reg_read(REGS[i]) == before[i] for i in range(13)},
            "r0_return": hex(uc.reg_read(REGS[0])), "sp_restored": uc.reg_read(arm.UC_ARM_REG_SP) == capture["sp"],
            "lr_restored": uc.reg_read(arm.UC_ARM_REG_LR) == RETURN | 1,
            "d0_d31_preserved": [uc.reg_read(getattr(arm, f"UC_ARM_REG_D{n}")) for n in range(32)] == d_before,
            "final_cpsr": hex(uc.reg_read(arm.UC_ARM_REG_CPSR))}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("macho", type=Path)
    parser.add_argument("--image", type=Path, required=True)
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("-o", "--output", type=Path)
    args = parser.parse_args()
    manifest_path = args.manifest or args.image.with_suffix(".json")
    if args.output:
        for input_path in (args.macho, args.image, manifest_path):
            if (args.output.resolve() == input_path.resolve()
                    or (args.output.exists() and input_path.exists()
                        and args.output.samefile(input_path))):
                parser.error("output must not overwrite any input file")
    macho = args.macho.read_bytes()
    manifest = json.loads(manifest_path.read_text())
    image = args.image.read_bytes()
    flat, meta = flatten(macho, EXPECTED_SOURCE_SHA256)
    cap = snapshot_vm1(macho, image, manifest)
    cap["source_flat"] = flat
    state = {"sp": hex(cap["sp"]), "cpsr": hex(cap["cpsr"]), "current_thread": hex(THREAD),
             "current_thread_cp_encoding": "mrc p15,0,Rt,c13,c0,4 (TPIDRPRW; not TPIDRURO/#3)",
             "thread_fields": {hex(x): hex(struct.unpack_from("<I", cap["memory"], THREAD + x - BASE)[0])
                               for x in (0x58C, 0x590, 0x594, 0x59C, 0x5A0)},
             "printf_gate": hex(struct.unpack_from("<I", cap["memory"], GATE - BASE)[0])}
    cpu = int(state["thread_fields"]["0x59c"], 16)
    state["cpu_plus_38"] = hex(cap["memory"][cpu + 0x38 - BASE]) if BASE <= cpu < BASE + SIZE - 0x38 else None
    decoder = Cs(CS_ARCH_ARM, CS_MODE_THUMB)
    ranges = {"printf": (PRINTF, 0x8003111C), "printf_callback": (PRINTF_CALLBACK, CONSLOG),
              "vprintf": (0x800311B4, 0x8003120A), "oslog_wrapper": (OSLOG_WRAPPER, 0x80310770)}
    static_disassembly = {name: [{"pc": hex(i.address), "bytes": i.bytes.hex(),
                                  "instruction": i.mnemonic + " " + i.op_str}
                                 for i in decoder.disasm(flat[a-0x80001000:z-0x80001000], a)]
                          for name,(a,z) in ranges.items()}
    result = {"source_sha256": meta["source_sha256"], "vm1_image_sha256": hashlib.sha256(image).hexdigest(),
              "scope": "Host-only original wrapper walk from a vm1 model endpoint snapshot; not a device or complete OS-log validation.",
              "model_limitations": cap["vm_audit"]["limitations"], "vm1_endpoint_state": state,
              "static_disassembly": static_disassembly,
              "cases": [invoke(cap, "null format on vm1 model", null_format=True),
                        invoke(cap, "empty format on vm1 model, original callback unmodified", empty_format=True),
                        invoke(cap, "version literal on vm1 model, original callback bounded"),
                        invoke(cap, "version literal on vm1 model, host callback collector", callback_collector=True),
                        invoke(cap, "version literal with synthetic gate=1 and host callback collector", gate_override=1, callback_collector=True)]}
    null, empty, original, collected, suppressed = result["cases"]
    expected_text = flat[VERSION-0x80001000:].split(b"\0", 1)[0].decode("ascii")
    result["checks"] = {
        "original_vm1_replay_passed": cap["vm_audit"]["passed"],
        "current_thread_is_tpidrprw_not_tpidruro": state["current_thread"] == "0x804090f0",
        "null_path_returns_without_global_writes": null["returned"] and not null["nonstack_writes"],
        "empty_format_original_gate_zero_returns_through_oslog": empty["returned"] and empty["entry_counts"].get("oslog_core") == 1 and empty["gate"] == "0x0" and not empty["entry_counts"].get("printf_callback",0) and empty["preempt_count_before_after"] == ["0x0","0x0"] and empty["sp_restored"],
        "original_callback_reached_without_conslog": original["entry_counts"].get("printf_callback") == 1 and not original["entry_counts"].get("conslog",0),
        "original_callback_bounded_before_unexpanded_console": original["stops"] == [
            {"reason": "bounded stop before unexpanded call", "pc": "0x800c022a", "target": "#0x800bfc60"}],
        "original_gate_zero_reaches_oslog_with_collector": (
            collected["gate"] == "0x0" and collected["entry_counts"].get("oslog_core") == 1
            and collected["characters"] == expected_text),
        "oslog_stopped_before_unexpanded_call": collected["stops"] == [
            {"reason": "bounded stop before unexpanded call", "pc": "0x8030f770", "target": "#0x8002f39c"}],
        "synthetic_gate_one_returns_without_oslog": (
            suppressed["returned"] and not suppressed["entry_counts"].get("oslog_wrapper",0)
            and suppressed["characters"] == expected_text),
        "synthetic_return_restores_count_sp_lr_dregs": suppressed["preempt_count_before_after"] == ["0x0","0x0"] and suppressed["sp_restored"] and suppressed["lr_restored"] and suppressed["d0_d31_preserved"],
        "synthetic_return_preserves_r4_r12": all(suppressed["registers_unchanged"][f"r{x}"] for x in range(4,13)),
        "no_unmapped_or_unmodeled_cp_access": all(not any(x["reason"] in ("unmapped access", "unmodeled CP access", "unicorn error") for x in c["stops"]) for c in result["cases"]),
    }
    result["bounded_audit_checks_passed"] = all(result["checks"].values())
    text = json.dumps(result, indent=2) + "\n"
    if args.output:
        args.output.write_text(text)
    else:
        print(text, end="")
    raise SystemExit(0 if result["bounded_audit_checks_passed"] else 1)


if __name__ == "__main__":
    main()
