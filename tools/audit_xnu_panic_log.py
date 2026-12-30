#!/usr/bin/env python3
"""Replay a pinned real timebase-helper panic through the final log image.

The host starts the original invalid-constant helper with synthetic 0/1 input;
the original panic call, capture, formatter, screen sink and nine-line reporter
then execute from the supplied image. This does not prove arm_init reachability,
Krait privilege/MMU/cache behavior, panel refresh or the full printf wrapper.
No device operations are performed.
"""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import struct

from capstone import Cs, CS_ARCH_ARM, CS_MODE_ARM, CS_MODE_THUMB
from unicorn import (Uc, UcError, UC_ARCH_ARM, UC_MODE_ARM, UC_MODE_THUMB, UC_HOOK_CODE,
                     UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_HOOK_MEM_INVALID, UC_QUERY_MODE)
from unicorn import arm_const as arm

import aries_bootimg as boot
from flatten_iphone_kernelcache import flatten
from patch_aries_kernelcache import EXPECTED_SOURCE_SHA256
import early_log as elog

BASE, HIGH, FB, SCRATCH = 0x80001000, 0xFFFF0000, 0x90000000, 0x902A2000
RECORD, FRAME = 0x902A2980, 0x902A2FC0
CONTROL, END = 0x813F4000, 0x813FB000
HELPER, PANIC, FORMATTER = 0x800DE7D0, 0x80026D80, 0x80030788
FORMAT = 0x80399293
FORMAT_BYTES = b'"rtclock timebase_callback: invalid constant %ld / %ld"'
NATIVE_TEXT = b'"rtclock timebase_callback: invalid constant 0 / 1"'
DISPLAY = ((0x0510000C, 4, 1), (0x04700090, 4, 1))
REPORT_OFFSETS = (0x8730, 0x10E30, 0x19530, 0x21C30, 0x2A330, 0x32A30,
                  0x3B130, 0x43830, 0x4BF30)


def replay(macho: bytes, image: bytes, manifest: dict) -> dict:
    """Run the emitted bytes, refusing unbound or unexpectedly modified inputs."""
    import panic_log as plog

    source, meta = flatten(macho, EXPECTED_SOURCE_SHA256)
    image_sha = hashlib.sha256(image).hexdigest()
    if manifest["image_sha256"] != image_sha:
        raise ValueError("panic log manifest is not bound to this image")
    inspected = boot.inspect(image)
    marker = plog.MARKER
    if marker not in inspected["cmdline"].split():
        raise ValueError("image does not carry the panic log marker")
    kernel = image[boot.PAGE_SIZE:boot.PAGE_SIZE + inspected["kernel_size"]]
    offset = int(manifest["ios_kernel_source_pa"], 16) - 0x80208000
    payload = kernel[offset:]
    if len(payload) != END - BASE:
        raise ValueError("unexpected panic-log payload extent")
    if source[FORMAT-BASE:FORMAT-BASE+len(FORMAT_BYTES)+1] != FORMAT_BYTES+b"\0":
        raise ValueError("fixed panic format changed")
    originals = ((HELPER, 0x800DE88C), (FORMATTER, 0x800310B2),
                 (FORMAT, FORMAT+len(FORMAT_BYTES)+1))
    for begin, end in originals:
        if payload[begin-BASE:end-BASE] != source[begin-BASE:end-BASE]:
            raise ValueError(f"original helper/formatter/format changed at {begin:#x}")
    high_page = payload[0x3000:0x4000]
    log_page = payload[elog.VA-BASE:elog.VA-BASE+0x1000]
    control_page = payload[CONTROL-BASE:CONTROL-BASE+0x1000]
    # Verify the controller's ABI and immutable labels, as well as the sink ABI.
    control_manifest = plog.manifest(control_page)
    elog.manifest(log_page)

    machine = Uc(UC_ARCH_ARM, UC_MODE_ARM)
    machine.mem_map(0x80000000, 0x1400000)
    machine.mem_write(BASE, payload)
    machine.mem_map(HIGH, 0x1000)
    machine.mem_write(HIGH, high_page)
    machine.mem_map(FB, 0x300000)
    machine.mem_write(FB, bytes([0x55]) * 0x300000)
    machine.mem_write(RECORD, bytes(0x80))
    machine.mem_map(0x82000000, 0x20000)
    machine.mem_write(0x82011000, struct.pack("<II", 0, 1))
    for address in (0x05100000, 0x04700000):
        machine.mem_map(address, 0x1000)
    machine.reg_write(arm.UC_ARM_REG_CPSR, 0x60000093)
    machine.reg_write(arm.UC_ARM_REG_C1_C0_2, 0xF << 20)
    machine.reg_write(arm.UC_ARM_REG_FPEXC, 1 << 30)
    machine.reg_write(arm.UC_ARM_REG_SP, 0x82010000)
    machine.reg_write(arm.UC_ARM_REG_LR, 0x82001001)
    machine.reg_write(arm.UC_ARM_REG_R0, 0x82011000)
    # Canary values make accidental SIMD or integer modifications detectable.
    for n in range(1, 13):
        machine.reg_write(getattr(arm, f"UC_ARM_REG_R{n}"), 0x12340000+n*0x0101)
    for n in range(32):
        machine.reg_write(getattr(arm, f"UC_ARM_REG_D{n}"),
                          0x0123456789ABCDEF ^ n*0x0102040801020408)
    d_before = [machine.reg_read(getattr(arm, f"UC_ARM_REG_D{n}")) for n in range(32)]
    decoders = {False: Cs(CS_ARCH_ARM, CS_MODE_ARM),
                True: Cs(CS_ARCH_ARM, CS_MODE_THUMB)}
    decoded, counts = {}, Counter()
    trace, writes, bad_writes, mmio, chars, native_calls = [], Counter(), [], [], [], []
    mmio_reads = []
    helper_panic = None
    controller_before = None
    controller_return = None
    returned = None
    halt = None
    faults = []
    steps = 0

    def word(address):
        return struct.unpack("<I", machine.mem_read(address, 4))[0]

    def code(uc, address, size, data):
        nonlocal steps, helper_panic, controller_before, controller_return, returned, halt
        steps += 1
        counts[address] += 1
        if address == PANIC:
            helper_panic = {
                "pc": hex(address), "caller_lr": hex(uc.reg_read(arm.UC_ARM_REG_LR)),
                "r0_r3": [hex(uc.reg_read(getattr(arm, f"UC_ARM_REG_R{n}"))) for n in range(4)],
                "cpsr": hex(uc.reg_read(arm.UC_ARM_REG_CPSR)),
            }
        if address == CONTROL:
            controller_before = {
                "gprs": [uc.reg_read(getattr(arm, f"UC_ARM_REG_R{n}")) for n in range(13)],
                "lr": uc.reg_read(arm.UC_ARM_REG_LR),
                "sp": uc.reg_read(arm.UC_ARM_REG_SP),
                "cpsr": uc.reg_read(arm.UC_ARM_REG_CPSR),
                "frame": bytes(uc.mem_read(FRAME, 64)),
                "record": bytes(uc.mem_read(RECORD, 28)),
            }
            controller_return = controller_before["lr"] & ~1
        elif controller_return is not None and address == controller_return and returned is None:
            returned = {
                "gprs": [uc.reg_read(getattr(arm, f"UC_ARM_REG_R{n}")) for n in range(13)] == controller_before["gprs"],
                "lr": uc.reg_read(arm.UC_ARM_REG_LR) == controller_before["lr"],
                "sp": uc.reg_read(arm.UC_ARM_REG_SP) == controller_before["sp"],
                "cpsr": uc.reg_read(arm.UC_ARM_REG_CPSR) == controller_before["cpsr"],
                "capture_frame": bytes(uc.mem_read(FRAME, 64)) == controller_before["frame"],
                "capture_record": bytes(uc.mem_read(RECORD, 28)) == controller_before["record"],
                "d0_d31": [uc.reg_read(getattr(arm, f"UC_ARM_REG_D{n}")) for n in range(32)] == d_before,
            }
        if address == FORMATTER:
            cursor = uc.reg_read(arm.UC_ARM_REG_R1)
            args = word(cursor)
            fmt = uc.reg_read(arm.UC_ARM_REG_R0)
            native_calls.append({"format": hex(fmt), "cursor": hex(cursor),
                                 "args": hex(args), "first_two_args": [hex(word(args)), hex(word(args+4))],
                                 "callback": hex(uc.reg_read(arm.UC_ARM_REG_R2)),
                                 "radix": uc.reg_read(arm.UC_ARM_REG_R3),
                                 "sp_aligned": uc.reg_read(arm.UC_ARM_REG_SP) % 8 == 0})
        if address == elog.PUTC:
            chars.append(uc.reg_read(arm.UC_ARM_REG_R0) & 255)
        # Decode just the appended/high code used for CPU reads and long waits.
        if CONTROL <= address < END or HIGH <= address < HIGH+0x800:
            if address not in decoded:
                thumb = bool(uc.query(UC_QUERY_MODE) & UC_MODE_THUMB)
                decoded[address] = next(decoders[thumb].disasm(bytes(uc.mem_read(address, size)), address, count=1), None)
            ins = decoded[address]
            if ins is None:
                faults.append({"reason": "undecodable", "pc": hex(address)})
                uc.emu_stop()
                return
            if ins.mnemonic == "mrc":
                operands = ins.op_str.split(", ")
                if (operands[0], operands[1], *operands[3:]) != ("p15", "#0", "c0", "c0", "#5"):
                    faults.append({"reason": "unexpected CP read", "pc": hex(address), "instruction": ins.op_str})
                    uc.emu_stop()
                    return
                uc.reg_write(getattr(arm, f"UC_ARM_REG_{operands[2].upper()}"), 0)
                uc.reg_write(arm.UC_ARM_REG_PC, address+size)
            elif ins.mnemonic == "mcr":
                faults.append({"reason": "unexpected CP write", "pc": hex(address)})
                uc.emu_stop()
            elif ins.mnemonic == "mov" and ins.op_str in ("r2, #0x1000000", "r3, #0x1000000"):
                # Model only the pre-existing fixed display hold loops.
                reg = arm.UC_ARM_REG_R2 if ins.op_str.startswith("r2") else arm.UC_ARM_REG_R3
                uc.reg_write(reg, 1)
                uc.reg_write(arm.UC_ARM_REG_PC, address+size)
            elif ins.mnemonic == "b" and ins.op_str == f"#0x{address:x}":
                halt = address
                uc.emu_stop()
        if steps < 20 or address in (HELPER, PANIC, CONTROL, FORMATTER):
            trace.append(hex(address))

    def store(uc, access, address, size, value, data):
        if 0x82000000 <= address and address+size <= 0x82020000:
            category = "original_helper_stack"
        elif SCRATCH <= address and address+size <= SCRATCH+0x1000:
            category = "capture_report_stack"
        elif elog.DATA <= address and address+size <= elog.DATA+0x1000:
            category = "log_data"
        elif FB <= address and address+size <= SCRATCH:
            category = "visible_framebuffer"
        elif (address, size, value) in DISPLAY:
            category = "display_mmio"
            mmio.append((address, size, value))
            if uc.reg_read(arm.UC_ARM_REG_CPSR) & 0x9F != 0x93:
                bad_writes.append({"reason": "unmasked display write", "address": hex(address)})
        else:
            category = "unexpected"
            bad_writes.append({"address": hex(address), "size": size, "value": hex(value),
                               "pc": hex(uc.reg_read(arm.UC_ARM_REG_PC))})
            uc.emu_stop()
        writes[category] += 1

    def invalid(uc, access, address, size, value, data):
        faults.append({"reason": "unmapped", "address": hex(address), "size": size,
                       "access": access, "pc": hex(uc.reg_read(arm.UC_ARM_REG_PC))})
        return False

    def mmio_read(uc, access, address, size, value, data):
        mmio_reads.append({"address": hex(address), "size": size,
                           "pc": hex(uc.reg_read(arm.UC_ARM_REG_PC))})
        uc.emu_stop()

    machine.hook_add(UC_HOOK_CODE, code)
    machine.hook_add(UC_HOOK_MEM_WRITE, store)
    machine.hook_add(UC_HOOK_MEM_INVALID, invalid)
    for begin in (0x05100000, 0x04700000):
        machine.hook_add(UC_HOOK_MEM_READ, mmio_read, begin=begin, end=begin+0xFFF)
    try:
        machine.emu_start(HELPER | 1, 0, count=20_000_000)
    except UcError as error:
        faults.append({"reason": "unicorn", "message": str(error),
                       "pc": hex(machine.reg_read(arm.UC_ARM_REG_PC))})

    raw_chars = bytes(chars)
    expected_text = (b"ARIES: captured XNU panic text follows\n" + NATIVE_TEXT +
                     b"\nARIES: panic formatter returned\n")
    expected_rows, row, column = {}, 10, 0
    for ch in expected_text:
        if ch == 10:
            row += 1
            column = 0
        else:
            expected_rows.setdefault(row, bytearray()).append(ch)
            column += 1
            if column == 72:
                row += 1
                column = 0
    transcript = []
    for n in range(48):
        value = bytes(machine.mem_read(elog.DATA+elog.TEXT+n*elog.STRIDE, elog.STRIDE)).split(b"\0", 1)[0]
        transcript.append(value)
    transcript_ok = all(transcript[n] == bytes(expected_rows.get(n, b"")) for n in range(48))
    # All visible pixels have an independent final reference: init black, log
    # ASCII rows, then the original nine-row large-font captured report.
    reference = bytearray(SCRATCH-FB)
    for n, text in expected_rows.items():
        for y in range(16):
            raster = bytearray()
            for ch in bytes(text).ljust(72):
                bits = log_page[0xC00+(ch-32)*8+y//2]
                for x in range(8):
                    raster.extend(bytes([255 if bits & (0x80 >> x) else 0])*3)
                raster.extend(bytes(6))
            start = (32+n*24+y)*2160
            reference[start:start+2160] = raster
    cpsr = word(RECORD+16)
    report_lines = ["PANIC", "PC: 80026D80", "LR: 800DE88B", f"CPSR: {cpsr:08X}",
                    "FSR: N/A", "FAR: N/A", "R0: 80399293", "R1: 00000000", "R2: 00000001"]
    font_map, font_data = high_page[0x800:0x840], high_page[0x840:0x980]
    for offset, text in zip(REPORT_OFFSETS, report_lines):
        for y in range(16):
            raster = bytearray()
            for ch in text.ljust(31):
                glyph = font_map[ord(ch)-32]
                bits = font_data[glyph*8+y//2]
                for x in range(8):
                    raster.extend(bytes([255 if bits & (0x80 >> x) else 0])*6)
                raster.extend(bytes(6))
            start = offset+y*2160
            reference[start:start+len(raster)] = raster
    pixels = bytes(machine.mem_read(FB, SCRATCH-FB))
    native_panic_calls = [c for c in native_calls if int(c["format"], 16) == FORMAT]
    log_state = {name: word(elog.DATA+offset) for name, offset in elog.STATE_FIELDS}
    panic_state = {name: word(plog.STATE+offset) for name, offset in plog.STATE_FIELDS}
    expected_log_state = {"magic": 0x31474F4C, "busy": 0, "row": 13, "column": 0,
                          "accepted_characters": 123, "newlines": 3, "refreshes": 4,
                          "scrolls": 0, "redraw_all": 0, "row_dirty": 0}
    expected_panic_state = {
        "magic": 0x31474C50, "busy": 0, "status": 3, "format": FORMAT,
        "arg1": 0, "arg2": 1, "formatter_returned": 1, "accepted": 1,
        "source_frame": FRAME, "source_kind": 4, "characters_before": 39,
        "characters_after": 90, "newlines": 3, "refreshes": 4,
    }
    checks = {
        "original_helper_reached_panic": helper_panic is not None and helper_panic["caller_lr"] == "0x800de88b",
        "actual_register_args": helper_panic is not None and helper_panic["r0_r3"][:3] == ["0x80399293", "0x0", "0x1"],
        "controller_return_preserves_frame_record_and_context": returned is not None and all(returned.values()),
        "one_native_panic_formatter_call": len(native_panic_calls) == 1,
        "all_three_formatter_calls_ordered": [int(c["format"], 16) for c in native_calls] ==
            [0x813F4800, FORMAT, 0x813F4840],
        "native_format_args_callback_aligned": len(native_panic_calls) == 1 and
            native_panic_calls[0]["first_two_args"] == ["0x0", "0x1"] and
            native_panic_calls[0]["callback"] == hex(elog.HOOK | 1) and
            native_panic_calls[0]["radix"] == 16 and native_panic_calls[0]["sp_aligned"],
        "every_sink_byte_exact": raw_chars == expected_text,
        "log_state_complete": log_state == expected_log_state,
        "panic_state_complete": panic_state == expected_panic_state,
        "all_transcript_rows_exact": transcript_ok,
        "entire_visible_framebuffer_exact": pixels == bytes(reference),
        "capture_first_words_exact": struct.unpack("<4I", machine.mem_read(RECORD, 16)) == (1, 4, PANIC, 0x800DE88B),
        "capture_original_args_exact": struct.unpack("<3I", machine.mem_read(RECORD+48, 12)) == (FORMAT, 0, 1),
        "captured_original_cpsr_exact": cpsr == 0x800000B3,
        "capture_frame_intact_at_end": controller_before is not None and
            bytes(machine.mem_read(FRAME, 64)) == controller_before["frame"],
        "original_source_and_control_code_unchanged": bytes(machine.mem_read(BASE, CONTROL-BASE)) == payload[:CONTROL-BASE] and
            bytes(machine.mem_read(CONTROL, 0x1000)) == control_page and
            bytes(machine.mem_read(elog.VA, 0x1000)) == log_page,
        "high_vector_unchanged": bytes(machine.mem_read(HIGH, 0x1000)) == high_page,
        "only_expected_writes": not bad_writes,
        "display_mmio_pairs_only": len(mmio) == 10 and
            all(tuple(mmio[n:n+2]) == DISPLAY for n in range(0, len(mmio), 2)),
        "no_mmio_reads": not mmio_reads,
        "original_report_halted": halt is not None and HIGH <= halt < HIGH+0x800,
        "no_model_faults": not faults,
    }
    return {
        "scope": "host-only original helper 0/1 input; final-image panic capture, native formatter, log sink and original nine-line report",
        "limitations": ["Not a full arm_init replay or hardware execution proof.",
                        "MPIDR is synthetically CPU0; display hold loops are accelerated.",
                        "MMU/cache/permission and real display bus effects are not modeled.",
                        "No complete printf wrapper, scheduler, IRQ or natural successful boot log claim."],
        "source_sha256": meta["source_sha256"], "image_sha256": image_sha,
        "panic_controller": control_manifest,
        "original_ranges_verified": [{"begin": hex(a), "end_exclusive": hex(b)} for a, b in originals],
        "helper_input": {"entry": hex(HELPER), "constants": [0, 1]},
        "helper_panic": helper_panic, "controller_return_checks": returned,
        "native_formatter_calls": native_calls,
        "log_state": log_state, "panic_state": panic_state,
        "sink_text": raw_chars.decode("ascii", errors="replace"),
        "expected_sink_text": expected_text.decode("ascii"),
        "report_lines": report_lines,
        "display_writes": [[hex(a), s, v] for a, s, v in mmio],
        "mmio_reads": mmio_reads,
        "write_counts": dict(writes), "unexpected_writes": bad_writes,
        "steps": steps, "halt_pc": hex(halt) if halt else None,
        "faults": faults, "trace": trace,
        "framebuffer_sha256": hashlib.sha256(pixels).hexdigest(),
        "checks": checks, "all_passed": all(checks.values()),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kernelcache", type=Path)
    parser.add_argument("--image", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("-o", "--output", type=Path, required=True)
    args = parser.parse_args()
    result = replay(args.kernelcache.read_bytes(), args.image.read_bytes(),
                    json.loads(args.manifest.read_text()))
    args.output.write_text(json.dumps(result, indent=2)+"\n")
    print(json.dumps({"all_passed": result["all_passed"], "image_sha256": result["image_sha256"],
                      "steps": result["steps"], "checks": result["checks"], "faults": result["faults"]}, indent=2))
    if not result["all_passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
