#!/usr/bin/env python3
"""Feed bounded prl3 window snapshots to the separate host1 raw FIQ fixture.

This is data-driven composition of two host models, not a joint vector/MMU
replay. No boot image, vector, device allocation or renderer is produced. The
FIQ entry CPSR and raw LR are explicit host inputs, not hardware predictions.
"""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import struct
import subprocess

from capstone import Cs, CS_ARCH_ARM, CS_MODE_ARM
from unicorn import arm_const as arm

import audit_xnu_fiq_window as window
import fiq_capture_model as model

MASK32 = 0xFFFFFFFF
REQUIRED_SOURCE_CHECKS = (
    "reached_exact_end_exclusive", "exact_instruction_path", "original_f_guard_bytes",
    "vm_success_already_written", "window_input_is_a32_svc_i1_f0",
    "controller_return_full_context_preserved", "exact_25_stack_writes",
    "writes_only_controller_stack_80_bytes", "no_private_region_writes",
    "no_translation_register_access", "no_page_table_or_high_vector_memory_access",
    "mapping_bytes_unchanged", "mapping_descriptor_words_unchanged",
    "logger_init_and_printf_unreached_on_exact_path", "joint_f0_diagnostic_exact",
    "joint_controller_context_restored", "joint_printf_was_not_called",
)


def word(value, name):
    if type(value) is not int or not 0 <= value <= MASK32:
        raise ValueError(f"{name} must be an unsigned 32-bit integer")
    return value


def validate_boundaries(boundaries):
    if not isinstance(boundaries, list) or not boundaries:
        raise ValueError("a nonempty dynamic boundary list is required")
    for index, boundary in enumerate(boundaries):
        if not isinstance(boundary, dict):
            raise ValueError(f"boundary {index} must be an object")
        for field in ("pc", "cpsr", "sp", "lr"):
            word(boundary.get(field), f"boundary {index} {field}")
        if boundary["pc"] & 3:
            raise ValueError("window boundary PC must be A32 word aligned")
        gprs = boundary.get("gprs")
        if not isinstance(gprs, list) or len(gprs) != 13:
            raise ValueError("each boundary requires r0-r12 in gprs")
        for value in gprs:
            word(value, "GPR")
        if boundary["cpsr"] & 0x3F != 0x13:
            raise ValueError("unmodified window snapshots must be A32 SVC")


def validate_window(report):
    """Validate the supplied audit's contract, not authenticate a JSON file.

    The producing window auditor independently pins the actual image bytes.
    A JSON consumer cannot establish that an externally supplied JSON is true.
    """
    if not isinstance(report, dict) or report.get("image_sha256") != window.EXPECTED_IMAGE_SHA256:
        raise ValueError("capture sweep requires the pinned prl3 window audit")
    checks = report.get("checks")
    if report.get("passed") is not True or not isinstance(checks, dict) or not checks or any(
            value is not True for value in checks.values()) or any(
            checks.get(name) is not True for name in REQUIRED_SOURCE_CHECKS):
        raise ValueError("window audit has not passed every source check")
    boundaries = report.get("boundaries")
    validate_boundaries(boundaries)
    if (report.get("start_pc_inclusive"), report.get("end_pc_exclusive"),
            report.get("boundary_count")) != (window.START, window.END, len(boundaries)):
        raise ValueError("window endpoints or boundary count changed")
    if tuple(item["pc"] for item in boundaries) != window.EXPECTED_PATH:
        raise ValueError("window dynamic instruction path changed")
    guard = report.get("guard", {})
    if (guard.get("pc"), guard.get("bytes"), guard.get("expected_bytes")) != (
            window.GUARD, window.GUARD_BYTES.hex(), window.GUARD_BYTES.hex()):
        raise ValueError("original F guard is not the pinned instruction sequence")
    return boundaries


def capture_inputs(boundary, index):
    """One replay snapshot plus four explicitly modified sensitivity inputs."""
    shared = boundary["gprs"][:8]
    bank = boundary["gprs"][8:] + [boundary["sp"], boundary["lr"]]
    base = {"window_index": index, "window_pc": boundary["pc"],
            "kind": "window_replay_snapshot", "saved_cpsr": boundary["cpsr"],
            "host_entry_cpsr": 0x600001D1,
            "host_raw_lr": (boundary["pc"] + 4) & MASK32,
            "shared": shared, "svc_bank": bank}
    yield base
    # The four rows cover both T states, both F states and different flags.
    # They deliberately modify the snapshot and are never labeled observed.
    for name, tf, flags, raw_lr, raw in (
            ("arm_f0_zero", 0, 0, 0, (0, 0, 0)),
            ("arm_f1_ones", 0x40, 0xF0000000, MASK32, (MASK32,) * 3),
            ("thumb_f0_pointer", 0x20, 0xA0000000, 0x813F6004,
             (0x902A2C60, 0x813F4700, 0xFFFFFFFF)),
            ("thumb_f1_mixed", 0x60, 0x50000000, 0x80000002,
             (0, MASK32, 0x13579BDF))):
        changed = dict(base)
        changed.update(kind="host_sensitivity_" + name,
                       saved_cpsr=(boundary["cpsr"] & ~0xF8000060) | flags | tf,
                       host_entry_cpsr=flags | 0x1D1, host_raw_lr=raw_lr,
                       shared=list(raw) + shared[3:])
        yield changed


def expected_payload(case):
    return (case["host_entry_cpsr"], case["saved_cpsr"],
            case["host_raw_lr"], *case["shared"][:3])


def expected_writes(case):
    payload = expected_payload(case)
    return [(model.RECORD + 4, 4, 1),
            *((model.RECORD + 12 + 4 * i, 4, value) for i, value in enumerate(payload)),
            (model.RECORD + 4, 4, 2), (model.RECORD + 8, 4, model.COMMITTED)]


def fixture(page, case):
    # A missing STR cannot accidentally agree with the expected raw field.
    record = bytearray(model.initial_record())
    struct.pack_into("<6I", record, 12, *(value ^ MASK32 for value in expected_payload(case)))
    result = model.Fixture(page, record=bytes(record), shared=case["shared"])
    result.svc_bank = case["svc_bank"][:]
    for index, value in enumerate(result.svc_bank, 8):
        result.uc.reg_write(getattr(arm, f"UC_ARM_REG_R{index}"), value)
    return result


def enter(fix, case, stop_before=None):
    return fix.enter(entry=case["host_entry_cpsr"], saved=case["saved_cpsr"],
                     lr=case["host_raw_lr"], stop_before=stop_before)


def data_page(fix):
    return bytes(fix.uc.mem_read(model.DATA, model.PAGE))


def exact_page(before, writes):
    result = bytearray(before)
    for address, size, value in writes:
        if size != 4 or not model.DATA <= address <= model.DATA + model.PAGE - 4:
            return None
        struct.pack_into("<I", result, address - model.DATA, value)
    return bytes(result)


def acceptance(fix, case, before):
    raw = fix.record()
    expected = expected_writes(case)
    checks = {
        "completion_shape": model.complete(raw),
        "six_raw_fields_exact": struct.unpack_from("<6I", raw, 12) == expected_payload(case),
        "nine_writes_exact": fix.writes == expected,
        "three_record_reads_exact": fix.reads == [(model.RECORD + offset, 4) for offset in (0, 4, 8)],
        "entire_data_page_exact": data_page(fix) == exact_page(before, expected),
        "shared_and_svc_bank_preserved": fix.preserved(),
        "terminal_halt": fix.stopped_at == model.CODE + model.HALT_OFFSET,
    }
    return {"checks": checks, "passed": all(checks.values()),
            "raw_record": model.decode(raw), "writes": fix.writes}


def payload_stores(page):
    if len(page) != model.PAGE or page[0xF00:0xF00 + len(model.MARKER)] != model.MARKER:
        raise ValueError("an explicit host1 model page is required")
    decoder = Cs(CS_ARCH_ARM, CS_MODE_ARM)
    decoder.detail = True
    size, = struct.unpack_from("<I", page, model.BODY_SIZE_OFFSET)
    if size > model.HALT_OFFSET:
        raise ValueError("host1 body exceeds its terminal boundary")
    stores = [instruction for instruction in decoder.disasm(page[:size], model.CODE)
              if instruction.mnemonic == "str" and len(instruction.operands) == 2
              and 12 <= instruction.operands[1].mem.disp <= 32]
    if len(stores) != 6 or sorted(i.operands[1].mem.disp for i in stores) != list(range(12, 36, 4)):
        raise ValueError("host1 six payload stores could not be identified")
    return stores


def run_cases(boundaries, page):
    """Run isolated host fixtures from validated-shaped boundary inputs.

    This lower-level function also accepts explicit firmware-free test inputs.
    It makes no image provenance claim. sweep() checks the pinned audit first.
    """
    validate_boundaries(boundaries)
    stores = payload_stores(page)
    captures, nested, omissions, preclaims = [], [], [], []
    for index, boundary in enumerate(boundaries):
        cases = list(capture_inputs(boundary, index))
        for case in cases:
            fix = fixture(page, case)
            before = data_page(fix)
            enter(fix, case)
            captures.append({"input": case, **acceptance(fix, case, before)})
        # Snapshot-dependent raw fields and bank values are retained through
        # each inner prefix. The model is stopped before constructing reentry.
        case = cases[0]
        reference = fixture(page, case)
        enter(reference, case)
        for capture_index, pc in enumerate(reference.trace):
            fix = fixture(page, case)
            enter(fix, case, stop_before=pc)
            prefix = fix.record()
            before = data_page(fix)
            old_saved = fix.uc.reg_read(arm.UC_ARM_REG_CPSR)
            prefix_stopped_at = fix.stopped_at
            write_start = len(fix.writes)
            fix.enter(entry=0xA00001D1, saved=old_saved, lr=(pc + 4) & MASK32)
            record = fix.record()
            delta = fix.writes[write_start:]
            expected_delta = [(model.RECORD + 8, 4, 0), (model.RECORD + 4, 4, 3)]
            checks = {
                "outer_prefix_stopped_at_requested_boundary": prefix_stopped_at == pc,
                "saved_mode_is_fiq": old_saved & 0x1F == 0x11,
                "rejected_without_completion": not model.complete(record) and
                    model.decode(record)["state"] == 3 and model.decode(record)["commit"] == 0,
                "only_two_invalidation_writes": delta == expected_delta,
                "prefix_payload_unchanged": record[12:] == prefix[12:],
                "entire_data_page_exact": data_page(fix) == exact_page(before, expected_delta),
                "shared_and_svc_bank_preserved": fix.preserved(),
                "terminal_halt_without_outer_resume": fix.stopped_at == model.CODE + model.HALT_OFFSET,
            }
            nested.append({"window_index": index, "capture_index": capture_index,
                           "capture_pc": pc, "prefix_had_completion": model.complete(prefix),
                           "constructed_saved_cpsr": old_saved,
                           "checks": checks, "passed": all(checks.values())})
        for instruction in stores:
            faulty = bytearray(page)
            offset = instruction.address - model.CODE
            faulty[offset:offset + 4] = bytes.fromhex("0000a0e1")
            fix = fixture(bytes(faulty), case)
            before = data_page(fix)
            enter(fix, case)
            result = acceptance(fix, case, before)
            checks = {"cookie_still_completes": model.complete(fix.record()),
                      "full_acceptance_rejects": not result["passed"],
                      "raw_field_mismatch_detected": not result["checks"]["six_raw_fields_exact"],
                      "write_omission_detected": not result["checks"]["nine_writes_exact"]}
            omissions.append({"window_index": index, "omitted_store_pc": instruction.address,
                              "payload_offset": instruction.operands[1].mem.disp,
                              "checks": checks, "passed": all(checks.values())})
        # Find the actual BUSY store in the executed code, rather than assume
        # a claim offset. Ordinary stores leave this documented counterexample.
        claim_pc = next((pc for pc in reference.trace
                         if page[pc - model.CODE:pc - model.CODE + 4] == bytes.fromhex("04c08be5")), None)
        if claim_pc is None:
            raise ValueError("host1 preclaim boundary was not executed")
        fix = fixture(page, case)
        enter(fix, case, stop_before=claim_pc)
        before = data_page(fix)
        fix.trace.clear()
        fix.reads.clear()
        fix.writes.clear()
        second = dict(case, host_raw_lr=case["host_raw_lr"] ^ 0x10000)
        enter(fix, second)
        result = acceptance(fix, second, before)
        checks = {"second_svc_writer_can_complete": result["passed"],
                  "first_raw_lr_replaced": model.decode(fix.record())["lr_fiq"] != case["host_raw_lr"]}
        preclaims.append({"window_index": index, "preclaim_pc": claim_pc,
                          "first_host_raw_lr": case["host_raw_lr"],
                          "second_host_raw_lr": second["host_raw_lr"],
                          "checks": checks, "passed": all(checks.values())})
    groups = {"captures": captures, "modeled_fiq_reentries": nested,
              "omitted_payload_stores": omissions, "preclaim_second_svc_counterexamples": preclaims}
    return {"model_page_sha256": hashlib.sha256(page).hexdigest(),
            "window_boundary_count": len(boundaries),
            "counts": {name: len(rows) for name, rows in groups.items()},
            **groups, "passed": all(row["passed"] for rows in groups.values() for row in rows)}


def sweep(report, page):
    boundaries = validate_window(report)
    result = run_cases(boundaries, page)
    result.update(image_sha256=report["image_sha256"],
                  window_start_inclusive=window.START, window_end_exclusive=window.END,
                  scope="Separate host1 fixtures fed with exact window replay snapshots; outer window is never resumed after capture.",
                  input_provenance="Window snapshots originate in the supplied pinned-image auditor JSON. FIQ entry CPSR and raw LR are host constructed; sensitivity rows also modify SPSR/r0-r2.",
                  snapshot_cpsr_semantics="UC_ARM_REG_CPSR snapshot bits, including emulator ITstate bits, are retained verbatim as SPSR model input. No hardware asynchronous-exception correspondence is claimed.",
                  model_addresses={"code": model.CODE, "record": model.RECORD,
                                   "meaning": "Host simulation inputs, not Aries VA/PA allocations"},
                  not_validated=["hardware FIQ delivery or nesting", "first event, freshness, generation or SMP exclusion",
                                 "joint vector/PTE/MMU execution or cache coherence", "record initialization/disarm lifetime",
                                 "display/renderer or asynchronous ownership", "printf execution or F0 safety"],
                  initialization="Host supplies armed state0/commit0 and expected-XOR-FFFFFFFF payload before each independent fixture. No cross-boot freshness claim.",
                  reentry_semantics="Host stops each outer prefix, constructs saved-mode=FIQ, runs a second entry to terminal rejection and never resumes the outer capture.",
                  freshness_counterexample="Ordinary LDR/STR permits a second saved-SVC writer before BUSY to complete; required counterexamples are reported separately.")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("window_json", type=Path)
    parser.add_argument("--clang")
    parser.add_argument("-o", "--output", type=Path)
    args = parser.parse_args()
    if args.output and args.output.resolve() == args.window_json.resolve():
        parser.error("output must not overwrite the window input")
    clang = args.clang or shutil.which("clang")
    if not clang:
        clang = subprocess.check_output(["xcrun", "--find", "clang"], text=True).strip()
    raw = args.window_json.read_bytes()
    result = sweep(json.loads(raw), model.build(clang))
    result["window_json_sha256"] = hashlib.sha256(raw).hexdigest()
    text = json.dumps(result, indent=2) + "\n"
    if args.output:
        args.output.write_text(text)
    else:
        print(text, end="")
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
