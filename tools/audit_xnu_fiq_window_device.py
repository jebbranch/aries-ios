#!/usr/bin/env python3
"""Final fw1 image joint replay. Explicit model entry is never hardware FIQ."""
import argparse
import hashlib
import json
from pathlib import Path
import struct

from unicorn import (Uc, UC_ARCH_ARM, UC_MODE_ARM, UC_HOOK_CODE, UC_HOOK_MEM_WRITE)
from unicorn import arm_const as arm

import audit_xnu_printf_log as joint
from build_fiq_window_probe import BASE, BASE_SHA256, GUARD
from patch_aries_kernelcache import a32_branch
import fiq_window as fw


def word(machine, address):
    return struct.unpack("<I", machine.mem_read(address, 4))[0]


def snapshot(machine, pc):
    return {"pc": pc, "gprs": [machine.reg_read(getattr(arm, f"UC_ARM_REG_R{i}")) for i in range(13)],
            "sp": machine.reg_read(arm.UC_ARM_REG_SP), "lr": machine.reg_read(arm.UC_ARM_REG_LR),
            "cpsr_api_raw": machine.reg_read(arm.UC_ARM_REG_CPSR)}


def raster(before, vectors, lines):
    result = bytearray(before)
    mapping, glyphs = vectors[0x800:0x840], vectors[0x840:0x980]
    for index, line in enumerate(lines):
        for y in range(16):
            row = bytearray()
            for char in line:
                bits = glyphs[mapping[ord(char)-32]*8+y//2]
                for x in range(8):
                    row += bytes([255 if bits & (0x80 >> x) else 0])*6
                row += bytes(6)
            offset = 0x8730+index*0x8700+y*2160
            result[offset:offset+len(row)] = row
    return bytes(result)


class Observer:
    marker = fw.MARKER
    report_entries = (fw.FINISH_WINDOW, fw.ENTRY)

    def __init__(self, variant):
        self.variant = variant
        self.draws, self.gate_writes, self.active, self.private_writes = [], [], [], []
        self.hits, self.entry, self.returned, self.before = set(), None, None, None
        self.injected, self.raw_input, self.start, self.resume = False, None, None, None
        self.initial_gate = None

    def validate(self, image, manifest, payload):
        if manifest.get("fw1_base_image_sha256") != BASE_SHA256:
            raise ValueError("missing pinned base image provenance")
        self.code_page = payload[fw.VA-BASE:fw.VA-BASE+0x1000]
        self.templates = payload[fw.TEMPLATES-BASE:fw.TEMPLATES-BASE+0x1000]
        self.details = fw.manifest(self.code_page, self.templates)
        self.vectors = payload[0x3000:0x4000]
        expected = {fw.START: fw.ARM_WINDOW, fw.END: fw.FINISH_WINDOW, 0x813F603C: fw.F1_SKIP}
        for va, target in expected.items():
            if payload[va-BASE:va-BASE+4] != struct.pack("<I", a32_branch(va, target)):
                raise ValueError("fw1 branch changed")
        if (payload[fw.GUARD-BASE:fw.GUARD-BASE+12] != GUARD or
            self.vectors[0x1C:0x20] != struct.pack("<I", a32_branch(0xFFFF001C, 0xFFFF01C0)) or
            self.vectors[0x1C0:0x1C8] != bytes.fromhex("04f01fe5")+struct.pack("<I", fw.ENTRY) or
            payload[fw.GATE-BASE:fw.GATE-BASE+0x1000] != bytes(0x1000)):
            raise ValueError("fw1 original guard/vector/fresh gate changed")
        self.image_hash = hashlib.sha256(image).hexdigest()

    def attach(self, machine):
        self.initial_gate = bytes(machine.mem_read(fw.GATE, 0x1000))
        def writes(m, access, address, size, value, data):
            if address <= fw.GATE < address+size:
                self.gate_writes.append((m.reg_read(arm.UC_ARM_REG_PC), address, size, value))
            if fw.RECORD <= address < fw.STACK_TOP:
                self.private_writes.append((m.reg_read(arm.UC_ARM_REG_PC), address, size, value))
        machine.hook_add(UC_HOOK_MEM_WRITE, writes)

    def code(self, machine, pc, size):
        self.hits.add(pc)
        if pc == fw.START:
            self.before = bytes(machine.mem_read(0x90000000, 0x2A2000))
            # Same explicit F input as the previous bounded-window model.
            cpsr = machine.reg_read(arm.UC_ARM_REG_CPSR)
            machine.reg_write(arm.UC_ARM_REG_CPSR, (cpsr | 0x40) if self.variant == "F1" else (cpsr & ~0x40))
            self.start = snapshot(machine, pc)
        if pc == fw.RESUME:
            self.resume = snapshot(machine, pc)
            if self.variant == "synthetic raw" and not self.injected:
                self.injected = True
                saved = machine.reg_read(arm.UC_ARM_REG_CPSR)
                self.raw_input = [((saved & ~0x3F) | 0x11), saved, pc+4]+[
                    machine.reg_read(getattr(arm, f"UC_ARM_REG_R{i}")) for i in range(3)]
                machine.reg_write(arm.UC_ARM_REG_CPSR, self.raw_input[0])
                machine.reg_write(arm.UC_ARM_REG_SPSR, saved)
                machine.reg_write(arm.UC_ARM_REG_LR, pc+4)
                machine.reg_write(arm.UC_ARM_REG_PC, 0xFFFF001C)
                return "redirect"
        if word(machine, fw.GATE) == fw.ARMED:
            self.active.append({**snapshot(machine, pc),
                "private_hex": bytes(machine.mem_read(fw.RECORD, 160)).hex()})
        if pc == 0x813F6000:
            self.entry = snapshot(machine, pc)
        if pc == fw.END:
            self.returned = snapshot(machine, pc)
        if pc == fw.DRAW_LINE:
            text = bytes(machine.mem_read(machine.reg_read(arm.UC_ARM_REG_R0), 32)).split(b"\0", 1)[0].decode()
            self.draws.append(text)
        if pc in {fw.VA+o for o in self.details["delay_offsets"]}:
            machine.reg_write(arm.UC_ARM_REG_R3, 1)
        if pc == fw.HALT:
            return "fw1 terminal"

    def finish(self, machine, result, payload, cpvalues):
        record = bytes(machine.mem_read(fw.RECORD, 64))
        fields = fw.decode(record)
        title = "FW1 RAW" if self.variant == "synthetic raw" else "FW1 RETURN"
        expected_lines = [title.ljust(31)]+[(label+":").ljust(8)+f"{word(machine, address):08X}"+" "*15
                                                    for label, address in fw.FIELDS]
        actual_pixels = bytes(machine.mem_read(0x90000000, 0x2A2000))
        pixel_ok = (actual_pixels == raster(self.before, self.vectors, expected_lines)) if self.variant != "F1" else False
        coarse = (word(machine, int(result["active_l1"], 16)-0x04000000+0x813*4)&0xFFFFFC00)-0x04000000
        ptes = [word(machine, coarse+0x3D0+i*4) for i in range(8)]
        expected_ptes = [0x853F4612+i*0x1000 for i in range(6)]+[0x853FA413, 0x853FB413]
        gate_values = [w[3] for w in self.gate_writes]
        checks = {
            "terminal_once": len(result["stops"]) == 1 and result["stops"][0]["reason"] == "fw1 terminal",
            "fresh_zero_gate_at_joint_start": self.initial_gate == bytes(0x1000),
            "exact_gate_write_lifecycle": gate_values == [0, fw.ARMED, 0] or
                (self.variant == "F1" and gate_values == [0, fw.ARMED, 0, 0]),
            "first_gate_write_is_wrapper_disarm": bool(self.gate_writes) and self.gate_writes[0][0] == fw.ARM_WINDOW+0x18,
            "gate_disarmed_at_terminal": word(machine, fw.GATE) == 0,
            "vm_endpoint_0_8_800d8710": [word(machine, 0x902A2060+i*4) for i in range(3)] == [0, 8, 0x800D8710],
            "eight_active_page_descriptors": ptes == expected_ptes,
            "high_vector_survives": bytes(machine.mem_read(0xFFFF0000, 0x1000)) == self.vectors,
            "exact_original_high_vector_pte_update": result["high_vector_runtime_writes"] == [
                {"pc": "0x800d7fc0", "address": "0x814093c0", "size": 4, "value": "0x84004612"}],
            "rox_code_pages_unchanged": result["appended_pages_unchanged"],
            "no_forbidden_entry": not result["forbidden_entries_executed"],
            "no_original_printf": all(v["va_hits"] == v["pa_alias_hits"] == 0 for v in result["log_entry_observations"]["counts"].values()),
            "dgt_write_contract": [(int(x["address"], 16), int(x["value"], 16)) for x in result["mmio"] if x["kind"] == "write"] == list(joint.EXPECTED_DGT_WRITES),
            "display_write_contract": [(int(x["address"], 16), int(x["value"], 16)) for x in result["mmio"] if x["kind"] == "display refresh write"] == list(joint.EXPECTED_DISPLAY_WRITES)*2,
        }
        if self.variant == "F1":
            checks.update(f1_skip_reached=fw.F1_SKIP in self.hits,
                f1_fails_without_renderer=not self.draws and fields["state"] == 3 and fields["error"] == 7 and fields["commit"] == 0,
                f1_stage5=fields["controller_stage"] == 5)
        else:
            checks.update(all_23_actual_draws=self.draws == expected_lines,
                independent_visible_pixels=pixel_ok,
                stack_low24_canary=bytes(machine.mem_read(fw.STACK_BOTTOM, 24)) == struct.pack("<6I", *([fw.CANARY_A]*6)),
                record_canaries=(fields["canary_a"], fields["canary_b"]) == (fw.CANARY_A, fw.CANARY_B),
                error_zero=fields["error"] == 0)
            if self.variant == "synthetic raw":
                checks.update(actual_vector_path={0xFFFF001C, 0xFFFF01C0, fw.ENTRY}.issubset(self.hits),
                    six_raw_readback_exact=[fields[n] for n in fw.RECORD_FIELDS[3:9]] == self.raw_input,
                    raw_completion=fields["state"] == 2 and fields["commit"] == fw.CAPTURED)
            else:
                def comparable(s):
                    return {k: v for k,v in s.items() if k != "pc"}
                checks.update(controller_full_gpr_context_preserved=comparable(self.entry) == comparable(self.returned),
                    original_f0_stage2=fields["controller_stage"] == 2,
                    pre_equals_controller_mrs=fields["pre_svc_cpsr"] == fields["controller_cpsr"],
                    six_raw_remain_empty=all(fields[n] == 0 for n in fw.RECORD_FIELDS[3:9]),
                    return_completion=fields["state"] == 4 and fields["commit"] == fw.RETURNED)
        result.update(scope="Final fw1 pages/vector/VM in one synthetic host instance; no hardware FIQ/MMU proof",
            endpoint="fw1 terminal", variant=self.variant, checks=checks, passed=all(checks.values()),
            raw_record={k: hex(v) for k,v in fields.items()}, screen_rows=[s.rstrip() for s in self.draws],
            active_boundaries=self.active, gate_writes=self.gate_writes, active_ptes=[hex(v) for v in ptes],
            raw_model_input=self.raw_input, private_write_count=len(self.private_writes),
            visible_pixels_sha256=hashlib.sha256(actual_pixels).hexdigest(),
            final_image_sha256=self.image_hash,
            extra_limitations=["F0/F1 and raw exception entry are explicit synthetic inputs.",
                "Active interval includes wrapper tail and finish prefix, beyond the old 32-instruction subpath.",
                "API CPSR snapshots retain Unicorn ITSTATE observation differences; not hardware SPSR claims.",
                "Gate freshness before replay start rests on static complete loader copy and page-table guards.",
                "No first-event, cross-CPU exclusion, actual interrupt routing or absence proof."])
        return result


def audit(macho, image, manifest, variant="F0"):
    return joint.audit(macho, image, manifest, extension=Observer(variant))


def sweep_boundaries(image, manifest, report, *, observer_va=fw.VA):
    """Each active F0 model boundary drives exact final vector/capture bytes.

    Rendering is excluded here and covered by the single-instance raw replay.
    API ITSTATE is retained in source snapshots; the separate synthetic saved
    input explicitly clears it, rather than claiming hardware equivalence.
    """
    import aries_bootimg as boot
    payload_at = boot.PAGE_SIZE+int(manifest["ios_kernel_source_pa"], 16)-0x80208000
    payload = image[payload_at:]
    # SL1 relocates the observer one page lower and retains the same ABI.
    if (observer_va not in (fw.VA, fw.VA-0x1000) or
            struct.unpack_from("<I", payload, 0x31C4)[0] != observer_va):
        raise ValueError("sweep must use the image's actual high-vector observer")
    delta = observer_va-fw.VA
    terminals = (fw.REPORT+delta, fw.FAILURE_STRIPE+delta, fw.HALT+delta)
    results = []
    for index, sample in enumerate(report["active_boundaries"]):
        machine = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        machine.mem_map(observer_va, 0x1000)
        machine.mem_write(observer_va, payload[observer_va-BASE:observer_va-BASE+0x1000])
        machine.mem_map(fw.GATE, 0x1000)
        machine.mem_map(0xFFFF0000, 0x1000)
        machine.mem_write(0xFFFF0000, payload[0x3000:0x4000])
        machine.mem_map(0x902A2000, 0x1000)
        machine.mem_write(fw.RECORD, bytes.fromhex(sample["private_hex"]))
        machine.mem_write(fw.GATE, struct.pack("<I", fw.ARMED))
        saved = sample["cpsr_api_raw"] & ~0x0600FC00
        entry = (saved & ~0x3F) | 0x11
        raw = [entry, saved, sample["pc"]+4]+sample["gprs"][:3]
        machine.reg_write(arm.UC_ARM_REG_CPSR, entry)
        machine.reg_write(arm.UC_ARM_REG_SPSR, saved)
        machine.reg_write(arm.UC_ARM_REG_LR, raw[2])
        machine.reg_write(arm.UC_ARM_REG_SP, 0x76543000)
        for i, value in enumerate(raw[3:]):
            machine.reg_write(getattr(arm, f"UC_ARM_REG_R{i}"), value)
        writes, stopped = [], []
        machine.hook_add(UC_HOOK_MEM_WRITE, lambda m,a,p,s,v,d: writes.append((p,s,v)))
        def stop(m, pc, size, data):
            if pc in terminals:
                stopped.append(pc)
                m.emu_stop()
        machine.hook_add(UC_HOOK_CODE, stop)
        machine.emu_start(0xFFFF001C, 0, count=1000)
        expected = [(fw.GATE, 4, 0), (fw.RECORD+4, 4, 1)]+[
            (fw.RECORD+0xC+i*4, 4, value) for i,value in enumerate(raw)]+[
            (fw.RECORD+4, 4, 2), (fw.RECORD+8, 4, fw.CAPTURED)]
        results.append({"index": index, "source_pc": sample["pc"],
            "source_cpsr_api_raw": sample["cpsr_api_raw"], "explicit_saved_model_input": saved,
            "passed": stopped == [terminals[0]] and writes == expected,
            "writes": writes})
    return {"passed": bool(results) and all(r["passed"] for r in results), "cases": results,
        "scope": "Separate final-byte fixtures; no hardware injection and no renderer in this sweep"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("macho", type=Path)
    parser.add_argument("--image", required=True, type=Path)
    parser.add_argument("-o", "--output", required=True, type=Path)
    args = parser.parse_args()
    image, manifest = args.image.read_bytes(), json.loads(args.image.with_suffix(".json").read_text())
    reports = [audit(args.macho.read_bytes(), image, manifest, variant) for variant in ("F0", "F1", "synthetic raw")]
    sweep = sweep_boundaries(image, manifest, reports[0])
    result = {"passed": all(r["passed"] for r in reports) and sweep["passed"],
              "image_sha256": hashlib.sha256(image).hexdigest(), "reports": reports,
              "boundary_capture_sweep": sweep}
    args.output.write_text(json.dumps(result, indent=2)+"\n")
    print(json.dumps({"passed": result["passed"], "checks": [{"variant": r["variant"], "failed": [k for k,v in r["checks"].items() if not v]} for r in reports]}, indent=2))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
