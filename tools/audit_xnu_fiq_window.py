#!/usr/bin/env python3
"""Host-only exact prl3 VM-complete -> F0 rejection window evidence.

The fixed artifact is unchanged. A synthetic F0 is supplied after the existing
VM checks, before the first window instruction. No hardware exception, MMU
permission, routing or asynchronous exclusion is modeled.
"""
import argparse
import hashlib
import json
from pathlib import Path
import struct
from unittest.mock import patch

from capstone import Cs, CS_ARCH_ARM, CS_MODE_ARM
import unicorn
from unicorn import arm_const as arm

import aries_bootimg as boot
import audit_xnu_printf_log as joint
import early_log as elog
import printf_log as plog
import vm_bootstrap as vm

EXPECTED_IMAGE_SHA256 = "361290fabf8e74eadbdc91132d52ec1324d714b4e42a0301aab512f8ae9c905e"
START, END = 0x813F57D0, 0x813F57F4
PRIVATE_START, PRIVATE_END = 0x902A2C60, 0x902A2D00
GUARD, GUARD_BYTES = 0x813F6030, bytes.fromhex("df100ce2d30051e3b002001a")
EXPECTED_PATH = (tuple(range(START, END, 4)) + tuple(range(plog.ENTRY, GUARD + 12, 4))
                 + (0x813F6B00, 0x813F6B04, 0x813F6B08)
                 + tuple(range(0x813F6540, 0x813F6554, 4)))
REGS = tuple(getattr(arm, f"UC_ARM_REG_R{i}") for i in range(13))
MAPPING_RANGES = ((0x81400000, 0x100000), (0xFFFF0000, 0x1000))


def context(machine):
    return {"gprs": [machine.reg_read(r) for r in REGS],
            "sp": machine.reg_read(arm.UC_ARM_REG_SP),
            "lr": machine.reg_read(arm.UC_ARM_REG_LR),
            "cpsr": machine.reg_read(arm.UC_ARM_REG_CPSR)}


def full_context(machine):
    return {**context(machine), "fpscr": machine.reg_read(arm.UC_ARM_REG_FPSCR),
            "fpexc": machine.reg_read(arm.UC_ARM_REG_FPEXC),
            "dregs": [machine.reg_read(getattr(arm, f"UC_ARM_REG_D{i}")) for i in range(32)]}


def overlaps(address, size, begin, end):
    return address < end and begin < address + size


class WindowTrace:
    """Observe real machine instructions; END is excluded, before diag copy.

    Hooks run before the existing joint replay hooks. The only supplied input
    is F0 at START. Thus even the VM preparation stores run with synthetic F0.
    """
    def __init__(self, mapping_ranges=(), force_f0=True):
        self.mapping_ranges, self.force_f0 = mapping_ranges, force_f0
        self.boundaries, self.writes, self.reads = [], [], []
        self.active = self.finished = False
        self.before = self.after = None
        self.start_context = self.end_context = self.controller_context = None
        self.controller_full = self.end_full = None
        self.mapping_words_before = self.mapping_words_after = None
        self.vm_at_start = None
        self.last_pc = None

    def mapping_hashes(self, machine):
        return {hex(a): {"size": size,
                        "sha256": hashlib.sha256(bytes(machine.mem_read(a, size))).hexdigest()}
                for a, size in self.mapping_ranges}

    def mapping_words(self, machine):
        if not self.mapping_ranges:
            return None
        def word(address):
            return struct.unpack("<I", machine.mem_read(address, 4))[0]
        # This base is the VM endpoint's pinned synthetic TTBR model, not a
        # fresh hardware CP15 read. All descriptor values below are live RAM.
        table = 0x81404000
        slot = word(table + 0x813*4)
        coarse = (slot & 0xFFFFFC00) - 0x04000000
        return {"active_l1_pa_model": 0x85404000, "active_l1_va_alias": table,
                "l1_813_address": table + 0x813*4, "l1_813_value": slot,
                "appended_page_ptes": [{"va": 0x813F4000+i*0x1000,
                    "pte_address": coarse+0x3D0+i*4, "pte_value": word(coarse+0x3D0+i*4)}
                    for i in range(8)],
                "high_l1_address": table+0xFFF*4, "high_l1_value": word(table+0xFFF*4),
                "high_vector_pte_address": 0x814093C0, "high_vector_pte_value": word(0x814093C0),
                "scope": "Live emulated RAM words; no MMU translation/permissions proof."}

    def code(self, machine, pc, size, _):
        if pc == START:
            if self.active or self.finished:
                raise ValueError("window START executed more than once")
            if self.force_f0:
                machine.reg_write(arm.UC_ARM_REG_CPSR,
                                  machine.reg_read(arm.UC_ARM_REG_CPSR) & ~0x40)
            self.active = True
            self.start_context = context(machine)
            self.vm_at_start = list(struct.unpack("<3I", machine.mem_read(vm.DATA + 0x60, 12)))
            self.before = self.mapping_hashes(machine)
            self.mapping_words_before = self.mapping_words(machine)
        if pc == END and self.active:
            self.end_context, self.after = context(machine), self.mapping_hashes(machine)
            self.end_full = full_context(machine)
            self.mapping_words_after = self.mapping_words(machine)
            self.active, self.finished = False, True
        if self.active and pc == plog.ENTRY:
            self.controller_context = context(machine)
            self.controller_full = full_context(machine)
        if self.active:
            raw = bytes(machine.mem_read(pc, size))
            ins = next(Cs(CS_ARCH_ARM, CS_MODE_ARM).disasm(raw, pc, count=1), None)
            if not ins or size != 4:
                raise ValueError("window contains undecodable or non-A32 instruction")
            self.last_pc = pc
            self.boundaries.append({"pc": pc, "size": size, "bytes": raw.hex(),
                                    "instruction": f"{ins.mnemonic} {ins.op_str}".rstrip(),
                                    **context(machine)})

    def memory(self, machine, access, address, size, value, _):
        if self.active:
            item = {"pc": self.last_pc, "address": address, "size": size,
                    "value": value if access == unicorn.UC_MEM_WRITE else
                             int.from_bytes(machine.mem_read(address, size), "little")}
            (self.writes if access == unicorn.UC_MEM_WRITE else self.reads).append(item)

    def attach(self, machine):
        machine.hook_add(unicorn.UC_HOOK_CODE, self.code)
        machine.hook_add(unicorn.UC_HOOK_MEM_READ | unicorn.UC_HOOK_MEM_WRITE, self.memory)

    def report(self, controller_page):
        path = tuple(b["pc"] for b in self.boundaries)
        cp = [b for b in self.boundaries if b["instruction"].split()[0] in
              ("mrc", "mcr", "mrrc", "mcrr", "mrs", "msr")]
        translation = [b for b in cp if b["instruction"].startswith(("mrc", "mcr", "mrrc", "mcrr"))]
        private_writes = [w for w in self.writes if overlaps(w["address"], w["size"], PRIVATE_START, PRIVATE_END)]
        pte_accesses = [w for w in self.reads + self.writes if any(
            overlaps(w["address"], w["size"], a, z) for a, z in
            ((0x81400000, 0x81500000), (0x85400000, 0x85500000), (0xFFFF0000, 0xFFFF1000)))]
        actual_guard = controller_page[GUARD-plog.VA:GUARD-plog.VA+len(GUARD_BYTES)]
        expected_writes = []
        if self.controller_context:
            entry = self.controller_context
            sp, saved_cpsr = entry["sp"], entry["cpsr"]
            def expected(pc, address, value):
                expected_writes.append({"pc": pc, "address": address, "size": 4, "value": value})
            for i in range(4):
                expected(START+4+i*4, sp-80+i*4, 0)
            for i, value in enumerate(entry["gprs"] + [entry["lr"]]):
                expected(plog.ENTRY, sp-56+i*4, value)
            expected(plog.ENTRY+8, sp-64, saved_cpsr)
            expected(plog.ENTRY+8, sp-60, entry["lr"])
            for offset, slot, value in ((0x10, 0, saved_cpsr), (0x18, 1, 0xFFFFFFFF),
                                        (0x20, 2, 1), (0x2C, 3, 0x32474944)):
                expected(plog.ENTRY+offset, sp-80+slot*4, value)
            expected(0x813F6B04, sp-72, 2)
        checks = {"reached_exact_end_exclusive": self.finished,
                  "exact_instruction_path": path == EXPECTED_PATH,
                  "original_f_guard_bytes": actual_guard == GUARD_BYTES,
                  "vm_success_already_written": self.vm_at_start == [0, 8, 0x800D8710],
                  "window_input_is_a32_svc_i1_f0": bool(self.start_context) and
                    self.start_context["cpsr"] & 0xFF == 0x93,
                  "controller_return_full_context_preserved": bool(self.end_full) and
                    self.controller_full == self.end_full,
                  "exact_25_stack_writes": bool(expected_writes) and self.writes == expected_writes,
                  "writes_only_controller_stack_80_bytes": bool(self.controller_context) and all(
                    self.controller_context["sp"]-80 <= w["address"] and
                    w["address"]+w["size"] <= self.controller_context["sp"] for w in self.writes),
                  "no_private_region_writes": not private_writes,
                  "no_translation_register_access": not translation,
                  "no_page_table_or_high_vector_memory_access": not pte_accesses,
                  "mapping_bytes_unchanged": self.before == self.after,
                  "mapping_descriptor_words_unchanged": self.mapping_words_before == self.mapping_words_after,
                  "logger_init_and_printf_unreached_on_exact_path": not any(
                      b["pc"] in (elog.INIT, plog.PRINTF & ~1) for b in self.boundaries)}
        nonzero_itstate = [{"boundary_index": i, "pc": b["pc"], "cpsr_api_raw": b["cpsr"],
                            "itstate_api_raw": ((b["cpsr"] >> 8) & 0xFC) | ((b["cpsr"] >> 25) & 3)}
                           for i, b in enumerate(self.boundaries) if b["cpsr"] & 0x0600FC00]
        mrs_before = next((b for b in self.boundaries if b["pc"] == plog.ENTRY+4), None)
        mrs_after = next((b for b in self.boundaries if b["pc"] == plog.ENTRY+8), None)
        return {"start_pc_inclusive": START, "end_pc_exclusive": END,
                "end_meaning": "controller returned; VM diagnostic copy and caller restore have not executed",
                "boundary_count": len(self.boundaries), "boundaries": self.boundaries,
                "cpsr_observation": {"boundary_cpsr_source": "Unmodified Unicorn reg_read(CPSR) API value at each code hook; not hardware CPSR.",
                    "nonzero_itstate_api_boundaries": nonzero_itstate,
                    "controller_mrs": {"pc": plog.ENTRY+4,
                        "hook_cpsr_api_raw": mrs_before["cpsr"] if mrs_before else None,
                        "executed_mrs_result_in_next_r12": mrs_after["gprs"][12] if mrs_after else None},
                    "limitation": "Unicorn may expose nonzero API ITSTATE bits in A32 hooks although executed MRS omits them. Values remain unnormalized; boundary states are model data, not ARM hardware exception-entry claims."},
                "reads": self.reads, "writes": self.writes, "expected_writes": expected_writes,
                "system_register_instructions": cp, "translation_register_accesses": translation,
                "page_table_or_high_vector_accesses": pte_accesses,
                "private_region": {"start": PRIVATE_START, "end_exclusive": PRIVATE_END,
                    "writes": private_writes,
                    "scope": "No writes by this exact F0 path only; initialization, terminal report and asynchronous ownership are outside the window."},
                "guard": {"pc": GUARD, "bytes": actual_guard.hex(),
                          "expected_bytes": GUARD_BYTES.hex(), "required_low_mask": "(CPSR & 0xdf) == 0xd3"},
                "mapping_bytes_before": self.before, "mapping_bytes_after": self.after,
                "mapping_words_before": self.mapping_words_before, "mapping_words_after": self.mapping_words_after,
                "controller_entry_context": self.controller_context,
                "controller_full_context_before": self.controller_full, "controller_full_context_after": self.end_full,
                "start_context": self.start_context, "end_context": self.end_context,
                "checks": checks, "passed": all(checks.values())}


def trace_pages(vm_page, controller_page, initial=None):
    """Firmware-free exact two-page local fixture, with explicit synthetic state.

    This helper supplies VM success words and a private stack; it does not
    establish that the real earlier VM path reached START. audit() does that
    with the existing full joint replay and the pinned artifact.
    """
    machine = unicorn.Uc(unicorn.UC_ARCH_ARM, unicorn.UC_MODE_ARM)
    machine.mem_map(vm.VA, 0x2000)
    machine.mem_write(vm.VA, vm_page)
    machine.mem_write(plog.VA, controller_page)
    machine.mem_map(vm.DATA, 0x1000)
    machine.mem_write(vm.DATA + 0x60, struct.pack("<3I", 0, 8, 0x800D8710))
    machine.mem_map(0x803E0000, 0x3000)
    initial = initial or {"gprs": [0x100+i for i in range(13)], "sp": 0x803E1F00,
                          "lr": 0x11111111, "cpsr": 0x60000193}
    machine.reg_write(arm.UC_ARM_REG_CPSR, initial["cpsr"])
    for reg, value in zip(REGS, initial["gprs"]):
        machine.reg_write(reg, value)
    machine.reg_write(arm.UC_ARM_REG_SP, initial["sp"])
    machine.reg_write(arm.UC_ARM_REG_LR, initial["lr"])
    tracer = WindowTrace()
    tracer.attach(machine)
    # END must receive a hook, but is never executed by this local fixture.
    machine.hook_add(unicorn.UC_HOOK_CODE, lambda m, a, s, d: m.emu_stop(), begin=END, end=END)
    machine.emu_start(START, 0, count=1000)
    return tracer.report(controller_page)


def audit(macho, image, manifest):
    image_sha = hashlib.sha256(image).hexdigest()
    if image_sha != EXPECTED_IMAGE_SHA256 or manifest.get("image_sha256") != image_sha:
        raise ValueError("window audit requires the exact pinned prl3 image and manifest")
    inspected = boot.inspect(image)
    payload_offset = inspected["page_size"] + int(manifest["ios_kernel_source_pa"], 16) - int(inspected["kernel_address"], 16)
    payload = image[payload_offset:]
    controller = payload[plog.VA-joint.BASE:plog.VA-joint.BASE+0x1000]
    tracer = WindowTrace(MAPPING_RANGES)
    real_uc = unicorn.Uc
    def observed_uc(*args, **kwargs):
        machine = real_uc(*args, **kwargs)
        tracer.attach(machine)
        return machine
    with patch.object(unicorn, "Uc", observed_uc):
        prior = joint.audit(macho, image, manifest, fault="entry F0")
    result = tracer.report(controller)
    result.update(image_sha256=image_sha, source_sha256=prior["source_sha256"],
                  scope="Host-only exact prl3 window, reached by the existing earlier joint VM replay; F0 explicitly supplied at START.",
                  provenance={"earlier_replay_start": "0x800d6151", "synthetic_fault": prior["synthetic_fault"],
                              "vm_screen_fields": prior["screen_fields"], "joint_entry_diagnostic": prior["entry_diagnostic"],
                              "joint_stops": prior["stops"], "joint_report_pass": prior["report_pass"],
                              "joint_printf_entries": prior["printf_entries"]},
                  not_validated=["hardware FIQ delivery, banks or routing", "first event or nested exclusion",
                    "MMU permissions/cache coherence", "private-region asynchronous ownership", "printf execution or F0 safety"],
                  limitations=prior["limitations"])
    result["checks"]["joint_f0_diagnostic_exact"] = prior["checks"]["entry_diagnostic_exact"]
    result["checks"]["joint_controller_context_restored"] = prior["checks"]["controller_complete_context_restored"]
    result["checks"]["joint_printf_was_not_called"] = not prior["printf_entries"] and prior["report_pass"] == 0
    result["passed"] = all(result["checks"].values())
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("macho", type=Path)
    parser.add_argument("--image", required=True, type=Path)
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("-o", "--output", type=Path)
    args = parser.parse_args()
    paths = (args.macho, args.image, args.manifest or args.image.with_suffix(".json"))
    if args.output and any(args.output.resolve() == p.resolve() for p in paths):
        parser.error("output must not overwrite an input")
    result = audit(paths[0].read_bytes(), paths[1].read_bytes(), json.loads(paths[2].read_text()))
    text = json.dumps(result, indent=2) + "\n"
    if args.output:
        args.output.write_text(text)
    else:
        print(text, end="")
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
