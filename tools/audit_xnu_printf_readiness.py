#!/usr/bin/env python3
"""Replay rf1 VM, read-only prerequisites and final reporting in one instance.

The two controller MRCs and its VMRS are explicit host inputs. The original
TPIDRPRW write is observed in this replay; its value is never invented here.
No fixture models hardware FIQ delivery, Krait MMU permissions or first events.
"""
import argparse
import hashlib
import json
from pathlib import Path
import struct

from capstone import Cs, CS_ARCH_ARM, CS_MODE_ARM
from unicorn import UC_HOOK_MEM_WRITE
from unicorn import arm_const as arm

import audit_xnu_printf_log as joint
from audit_xnu_fiq_window_device import raster, snapshot, sweep_boundaries
import build_printf_readiness_probe as build
import fiq_window as fw
import printf_readiness as rd
from patch_aries_kernelcache import a32_branch, EXPECTED_SOURCE_SHA256

VARIANTS = ("F0", "F1", "CPU1", "thread unaligned", "thread below", "thread above",
            "tcount", "pcount", "oscount", "lock", "cb0", "cb1", "FPEXC0", "synthetic raw")
ERRORS = {"F0": 0, "F1": 1, "CPU1": 2, "thread unaligned": 13,
          "thread below": 14, "thread above": 15, "tcount": 16, "pcount": 17,
          "oscount": 18, "lock": 19, "cb0": 20, "cb1": 21, "FPEXC0": 22}
MEMORY_INPUTS = {"pcount": 0x80402E70, "oscount": 0x80436950, "lock": 0x80407BA4,
                 "cb0": 0x8003111C, "cb1": 0x80031120, "vm1": 0x902A2060,
                 "vmstate": 0x902A2064, "pc": 0x902A2068,
                 "dgtstate": 0x902A2000, "dgtstatus": 0x902A2004}
# One snapshot field can have several immediately adjacent pointer guards.
INPUT_ORDER = ((2, "mpidr"), (7, "frame_cpsr"), (8, "vm1"), (9, "vmstate"),
               (10, "pc"), (11, "dgtstate"), (12, "dgtstatus"), (13, "thread"),
               (16, "tcount"), (17, "pcount"), (18, "oscount"), (19, "lock"),
               (20, "cb0"), (21, "cb1"), (22, "fpexc"))
SPECIAL_READS = ((0x813F9878, "mpidr", "mrc", "p15, #0, r8, c0, c0, #5"),
                 (0x813F99BC, "thread", "mrc", "p15, #0, r8, c13, c0, #4"),
                 (0x813F9AD0, "fpexc", "vmrs", "r8, fpexc"))
THREAD_WRITE_PC = 0x80007800


def word(machine, address):
    return struct.unpack("<I", machine.mem_read(address, 4))[0]


def context(machine, pc):
    return {**snapshot(machine, pc),
            "d0_d31": [machine.reg_read(getattr(arm, f"UC_ARM_REG_D{i}")) for i in range(32)],
            "fpscr": machine.reg_read(arm.UC_ARM_REG_FPSCR),
            "fpexc": machine.reg_read(arm.UC_ARM_REG_FPEXC)}


def comparable(sample):
    return None if sample is None else {k: v for k, v in sample.items() if k != "pc"}


def expected_state(inputs, error, details):
    """Independent ABI-level state/write expectation, including unread sentinels."""
    state = dict.fromkeys(rd.STATE_FIELDS, rd.UNKNOWN)
    for name in ("error", "address", "actual", "expected", "done"):
        state[name] = 0
    state.update(cpsr=inputs["cpsr"], entry_sp=inputs["entry_sp"], frame_arg=inputs["frame_arg"])
    for first_error, name in INPUT_ORDER:
        if not error or error >= first_error:
            state[name] = inputs[name]
    if not error:
        state["done"] = rd.DONE
    else:
        spec = details["errors"][error]
        name = spec["name"]
        raw_name = {"thread_alignment": "thread", "thread_min": "thread", "thread_max": "thread",
                    "frame_alignment": "frame_arg", "frame_min": "frame_arg", "frame_max": "frame_arg"}.get(name, name)
        address = (inputs["entry_sp"] - 56 if error == 3 else inputs["frame_arg"] if 4 <= error <= 7
                   else inputs["thread"] + 0x5A0 if error == 16
                   else MEMORY_INPUTS[name] if name in MEMORY_INPUTS else int(spec["read_pc"], 16))
        state.update(error=error, address=address, actual=inputs[raw_name],
                     expected=inputs["entry_sp"] if error == 3 else spec["expected"])
    return state


def expected_data_writes(state, error):
    writes = [(rd.STATE+i*4, 4, rd.UNKNOWN) for i in range(rd.RECORD_WORDS)]
    for name in ("error", "address", "actual", "expected", "done"):
        writes.append((rd.STATE+rd.STATE_FIELDS.index(name)*4, 4, 0))
    for name in ("entry_sp", "frame_arg", "cpsr"):
        writes.append((rd.STATE+rd.STATE_FIELDS.index(name)*4, 4, state[name]))
    for first_error, name in INPUT_ORDER:
        if not error or error >= first_error:
            writes.append((rd.STATE+rd.STATE_FIELDS.index(name)*4, 4, state[name]))
    for name in (("error", "address", "actual", "expected") if error else ("done",)):
        writes.append((rd.STATE+rd.STATE_FIELDS.index(name)*4, 4, state[name]))
    return writes


class Observer:
    marker = rd.MARKER
    report_entries = (fw.FINISH_WINDOW, fw.ENTRY)

    def __init__(self, variant="F0"):
        if variant not in VARIANTS:
            raise ValueError("unknown rf1 explicit model variant")
        self.variant = variant
        self.hits, self.active, self.draws = set(), [], []
        self.gate_writes, self.controller_writes, self.special_reads, self.active_writes = [], [], [], []
        self.thread_writes, self.injected_inputs = [], []
        self.entry = self.returned = self.before = self.initial_gate = None
        self.thread = self.raw_input = self.inputs = None
        self.injected = False

    def validate(self, image, manifest, payload):
        if manifest.get("rf1_base_image_sha256") != build.BASE_SHA256:
            raise ValueError("missing pinned rf1 base provenance")
        if manifest.get("source_kernelcache_sha256") != EXPECTED_SOURCE_SHA256:
            raise ValueError("rf1 original kernelcache identity changed")
        self.code_page = payload[fw.VA-build.BASE:fw.VA-build.BASE+0x1000]
        self.templates = payload[fw.TEMPLATES-build.BASE:fw.TEMPLATES-build.BASE+0x1000]
        self.details = build.observer_manifest(self.code_page, self.templates)
        self.controller = self.details["controller"]
        self.end = int(self.controller["code_range"][1], 16)
        if (manifest["console"]["fiq_window"] != json.loads(json.dumps(self.details)) or
                manifest["console"]["printf_readiness"] != json.loads(json.dumps(self.controller))):
            raise ValueError("rf1 module hashes/ABI differ from manifest")
        self.vectors = payload[0x3000:0x4000]
        for va, target in ((fw.START, fw.ARM_WINDOW), (fw.END, fw.FINISH_WINDOW), (0x813F603C, fw.F1_SKIP)):
            if payload[va-build.BASE:va-build.BASE+4] != struct.pack("<I", a32_branch(va, target)):
                raise ValueError("rf1 retained window branch changed")
        if (payload[build.DISPATCH-build.BASE:build.DISPATCH-build.BASE+4] != build.DISPATCH_AFTER or
                payload[fw.GUARD-build.BASE:fw.GUARD-build.BASE+12] != fw.GUARD_BYTES or
                payload[fw.GATE-build.BASE:fw.GATE-build.BASE+0x1000] != bytes(0x1000) or
                self.vectors[0x1C:0x20] != struct.pack("<I", a32_branch(0xFFFF001C, 0xFFFF01C0)) or
                self.vectors[0x1C0:0x1C8] != bytes.fromhex("04f01fe5")+struct.pack("<I", fw.ENTRY)):
            raise ValueError("rf1 dispatch/original guard/fresh data/vector changed")
        decoder = Cs(CS_ARCH_ARM, CS_MODE_ARM)
        actual_reads = [(i.address, i.mnemonic, i.op_str) for i in decoder.disasm(
            self.templates[0x800:0x800+self.controller["body_size"]], rd.ENTRY)
            if i.mnemonic in ("mrc", "mcr", "mrrc", "mcrr") or i.mnemonic.startswith("v")]
        if actual_reads != [(pc, mnemonic, operands) for pc, _, mnemonic, operands in SPECIAL_READS]:
            raise ValueError("rf1 exact two MRC/one VMRS whitelist changed")
        item = next(decoder.disasm(payload[THREAD_WRITE_PC-build.BASE:THREAD_WRITE_PC-build.BASE+4], THREAD_WRITE_PC))
        if (item.mnemonic, item.op_str) != ("mcr", "p15, #0, r0, c13, c0, #4"):
            raise ValueError("original dynamic TPIDRPRW write changed")
        self.image_hash = hashlib.sha256(image).hexdigest()

    def attach(self, machine):
        self.initial_gate = bytes(machine.mem_read(fw.GATE, 0x1000))
        def writes(m, access, address, size, value, data):
            pc = m.reg_read(arm.UC_ARM_REG_PC)
            if word(m,fw.GATE) == fw.ARMED:
                self.active_writes.append((pc,address,size,value))
            if address <= fw.GATE < address+size:
                self.gate_writes.append((pc, address, size, value))
            if rd.ENTRY <= pc < self.end:
                self.controller_writes.append((pc, address, size, value))
        machine.hook_add(UC_HOOK_MEM_WRITE, writes)

    def _controller_inputs(self, machine):
        if self.thread is None:
            raise ValueError("readiness reached before this replay established TPIDRPRW")
        if self.variant in MEMORY_INPUTS:
            address = MEMORY_INPUTS[self.variant]
            value = word(machine, address) ^ 1
            machine.mem_write(address, struct.pack("<I", value))
            self.injected_inputs.append({"address": hex(address), "value": hex(value)})
        if self.variant == "tcount":
            address = self.thread+0x5A0
            machine.mem_write(address, struct.pack("<I", 1))
            self.injected_inputs.append({"address": hex(address), "value": "0x1"})
        thread = {"thread unaligned": self.thread | 1, "thread below": 0,
                  "thread above": 0x83000000}.get(self.variant, self.thread)
        self.inputs = {"cpsr": machine.reg_read(arm.UC_ARM_REG_CPSR),
                       "entry_sp": machine.reg_read(arm.UC_ARM_REG_SP),
                       "frame_arg": machine.reg_read(arm.UC_ARM_REG_R0),
                       "mpidr": 1 if self.variant == "CPU1" else 0, "thread": thread,
                       "fpexc": 0 if self.variant == "FPEXC0" else machine.reg_read(arm.UC_ARM_REG_FPEXC)}
        self.inputs.update({name: word(machine, address) for name, address in MEMORY_INPUTS.items()})
        self.inputs["frame_cpsr"] = word(machine, self.inputs["frame_arg"])
        self.inputs["tcount"] = word(machine, self.thread+0x5A0)

    def code(self, machine, pc, size):
        self.hits.add(pc)
        if pc == THREAD_WRITE_PC:
            self.thread = machine.reg_read(arm.UC_ARM_REG_R0)
            self.thread_writes.append({"pc": hex(pc), "value": hex(self.thread)})
        if pc == fw.START:
            self.before = bytes(machine.mem_read(0x90000000, 0x2A2000))
            cpsr = machine.reg_read(arm.UC_ARM_REG_CPSR)
            machine.reg_write(arm.UC_ARM_REG_CPSR, (cpsr | 0x40) if self.variant == "F1" else (cpsr & ~0x40))
        if pc == fw.RESUME and self.variant == "synthetic raw" and not self.injected:
            self.injected = True
            saved = machine.reg_read(arm.UC_ARM_REG_CPSR)
            self.raw_input = [((saved & ~0x3F) | 0x11), saved, pc+4]+[
                machine.reg_read(getattr(arm, f"UC_ARM_REG_R{i}")) for i in range(3)]
            machine.reg_write(arm.UC_ARM_REG_CPSR, self.raw_input[0])
            machine.reg_write(arm.UC_ARM_REG_SPSR, saved)
            machine.reg_write(arm.UC_ARM_REG_LR, pc+4)
            machine.reg_write(arm.UC_ARM_REG_PC, 0xFFFF001C)
            return "redirect"
        if pc == rd.ENTRY:
            self._controller_inputs(machine)
            self.entry = context(machine, pc)
        if word(machine, fw.GATE) == fw.ARMED:
            self.active.append({**snapshot(machine, pc),
                                "private_hex": bytes(machine.mem_read(fw.RECORD, 160)).hex()})
        if pc == fw.END:
            self.returned = context(machine, pc)
        if pc == fw.DRAW_LINE:
            text = bytes(machine.mem_read(machine.reg_read(arm.UC_ARM_REG_R0), 32)).split(b"\0", 1)[0].decode()
            self.draws.append(text)
        if pc in {fw.VA+o for o in self.details["delay_offsets"]}:
            machine.reg_write(arm.UC_ARM_REG_R3, 1)
        if pc == 0x813F6000:
            return "rf1 forbidden old printf controller entry"
        for address, name, mnemonic, operands in SPECIAL_READS:
            if pc == address:
                value = self.inputs[name]
                self.special_reads.append({"pc": hex(pc), "instruction": mnemonic+" "+operands,
                                           "value": hex(value), "input": "explicit host model"})
                machine.reg_write(arm.UC_ARM_REG_R8, value)
                machine.reg_write(arm.UC_ARM_REG_PC, pc+4)
                return "redirect"
        if pc == fw.HALT:
            return "rf1 terminal"

    def finish(self, machine, result, payload, cpvalues):
        fields = fw.decode(bytes(machine.mem_read(fw.RECORD, 64)))
        ready = rd.decode(bytes(machine.mem_read(rd.STATE, rd.RECORD_SIZE)))
        title = "RF1 RAW" if self.variant == "synthetic raw" else "RF1 RETURN"
        expected_lines = [title.ljust(31)]+[(label+":").ljust(8)+f"{word(machine,address):08X}"+" "*15
                                                    for label,address in build.FIELDS]
        pixels = bytes(machine.mem_read(0x90000000, 0x2A2000))
        coarse = (word(machine,int(result["active_l1"],16)-0x04000000+0x813*4)&0xFFFFFC00)-0x04000000
        ptes = [word(machine,coarse+0x3D0+i*4) for i in range(8)]
        expected_ptes = [0x853F4612+i*0x1000 for i in range(6)]+[0x853FA413,0x853FB413]
        gates = [w[3] for w in self.gate_writes]
        checks = {
            "terminal_once": len(result["stops"]) == 1 and result["stops"][0]["reason"] == "rf1 terminal",
            "fresh_zero_gate_and_data_at_joint_start": self.initial_gate == bytes(0x1000),
            "exact_gate_lifecycle": gates == [0,fw.ARMED,0]+([0] if self.variant == "F1" else []),
            "first_gate_write_is_wrapper_disarm": bool(self.gate_writes) and self.gate_writes[0][0] == fw.ARM_WINDOW+0x18,
            "gate_disarmed_at_terminal": word(machine,fw.GATE) == 0,
            "vm_endpoint_0_8_800d8710": [word(machine,0x902A2060+i*4) for i in range(3)] == [0,8,0x800D8710],
            "eight_active_page_descriptors": ptes == expected_ptes,
            "high_vector_unchanged": bytes(machine.mem_read(0xFFFF0000,0x1000)) == self.vectors,
            "exact_high_vector_pte_update": result["high_vector_runtime_writes"] == [
                {"pc":"0x800d7fc0","address":"0x814093c0","size":4,"value":"0x84004612"}],
            "rox_code_pages_unchanged": result["appended_pages_unchanged"],
            "no_forbidden_original_entry": not result["forbidden_entries_executed"],
            "no_old_controller_entry": 0x813F6000 not in self.hits,
            "no_original_printf_logger": all(v["va_hits"] == v["pa_alias_hits"] == 0 for v in result["log_entry_observations"]["counts"].values()),
            "dynamic_thread_model_matches_joint": self.thread is not None and self.thread == cpvalues.get(("p15","0","c13","c0","4")),
            "dgt_write_contract": [(int(x["address"],16),int(x["value"],16)) for x in result["mmio"] if x["kind"] == "write"] == list(joint.EXPECTED_DGT_WRITES),
            "display_write_contract": [(int(x["address"],16),int(x["value"],16)) for x in result["mmio"] if x["kind"] == "display refresh write"] == list(joint.EXPECTED_DISPLAY_WRITES)*2,
        }
        if self.variant == "synthetic raw":
            checks.update(actual_vector_capture={0xFFFF001C,0xFFFF01C0,fw.ENTRY}.issubset(self.hits),
                          six_raw_readback_exact=[fields[n] for n in fw.RECORD_FIELDS[3:9]] == self.raw_input,
                          raw_completion=(fields["state"],fields["commit"],fields["error"]) == (2,fw.CAPTURED,0),
                          readiness_never_called=rd.ENTRY not in self.hits and not self.controller_writes and not self.special_reads,
                          readiness_data_stays_zero=bytes(machine.mem_read(rd.STATE,rd.RECORD_SIZE)) == bytes(rd.RECORD_SIZE),
                          exact_active_write_sequence=self.active_writes == [
                              (fw.VA+self.details["capture_disarm_offset"],fw.GATE,4,0)])
        else:
            error = ERRORS[self.variant]
            expected = expected_state(self.inputs,error,self.controller) if self.inputs else None
            writes = [(a,s,v) for _,a,s,v in self.controller_writes]
            stack_writes = [(self.entry["sp"]-56+i*4,4,v) for i,v in enumerate(self.entry["gprs"]+[self.entry["lr"]])]+[
                (self.entry["sp"]-64,4,self.entry["cpsr_api_raw"]),(self.entry["sp"]-60,4,self.entry["lr"])] if self.entry else []
            checks.update(actual_controller_entry_and_return=self.entry is not None and self.returned is not None,
                          full_gpr_cpsr_sp_lr_vfp_context_preserved=comparable(self.entry) == comparable(self.returned),
                          exact_readiness_snapshot=ready == expected,
                          exact_controller_64byte_stack_and_private_data_write_sequence=writes == stack_writes+expected_data_writes(expected,error) if expected else False,
                          first_failure_stops_later_reads=[r["pc"] for r in self.special_reads] == [hex(pc) for pc,name,_,_ in SPECIAL_READS if not error or error >= {"mpidr":2,"thread":13,"fpexc":22}[name]],
                          readiness_done_only_on_success=ready["done"] == (0 if error else rd.DONE))
            expected_active = [(fw.RESUME+i*4,self.entry["sp"]-80+i*4,4,0) for i in range(4)]+self.controller_writes+[
                (fw.VA+self.details["finish_disarm_offset"],fw.GATE,4,0)] if self.entry else []
            checks["exact_active_write_sequence"] = self.active_writes == expected_active
            if self.variant == "F1":
                checks.update(f1_failure_stripe_no_renderer=not self.draws and fw.FAILURE_STRIPE in self.hits,
                              f1_observer_error8=(fields["state"],fields["commit"],fields["error"]) == (3,0,8))
            else:
                checks.update(empty_raw_record=all(fields[n] == 0 for n in fw.RECORD_FIELDS[3:9]),
                              observation_returned=(fields["state"],fields["commit"],fields["error"]) == (4,fw.RETURNED,0),
                              pre_cpsr_matches_readiness=fields["pre_svc_cpsr"] == ready["cpsr"] == fields["controller_cpsr"],
                              entry_sp_matches_pre=fields["pre_svc_sp"] == ready["entry_sp"])
        if self.variant != "F1":
            checks.update(all_32_actual_draws=self.draws == expected_lines,
                          independent_visible_pixels=pixels == raster(self.before,self.vectors,expected_lines),
                          record_canaries=(fields["canary_a"],fields["canary_b"]) == (fw.CANARY_A,fw.CANARY_B),
                          low24_stack_canary=bytes(machine.mem_read(fw.STACK_BOTTOM,24)) == struct.pack("<6I",*([fw.CANARY_A]*6)))
        result.update(scope="Final rf1 VM, readiness controller, vector and reporting in one synthetic host instance",
                      endpoint="rf1 terminal",variant=self.variant,checks=checks,passed=all(checks.values()),
                      final_image_sha256=self.image_hash,
                      module_hashes={k:self.details[k] for k in ("code_page_sha256","template_page_sha256")},
                      controller_sha256=self.controller["controller_sha256"],
                      raw_record={k:hex(v) for k,v in fields.items()},readiness_record={k:hex(v) for k,v in ready.items()},
                      expected_readiness_error=None if self.variant == "synthetic raw" else ERRORS[self.variant],
                      screen_rows=[s.rstrip() for s in self.draws],active_boundaries=self.active,
                      gate_writes=self.gate_writes,controller_writes=self.controller_writes,active_writes=self.active_writes,
                      dynamic_thread_writes=self.thread_writes,readiness_system_reads=self.special_reads,
                      explicit_fault_inputs=self.injected_inputs,raw_model_input=self.raw_input,
                      visible_pixels_sha256=hashlib.sha256(pixels).hexdigest(),
                      extra_limitations=["F0/F1, MPIDR and fault variants are explicit synthetic inputs, not measurements.",
                          "The controller MRC/VMRS PCs use logged explicit input plus PC+4, leaving all image bytes unchanged.",
                          "TPIDRPRW follows this instance's original 80007800 MCR; pointer validity is only the fixed predicate.",
                          "Callback words matching the old hook do not make 813F8100 a callable backend in rf1.",
                          "RETURN describes an observation return; only ERROR0 and DONE31524459 satisfy all sampled guards.",
                          "No hardware FIQ delivery, first-event ownership, SMP exclusion, asynchronous safety or printf permission."])
        return result


def audit(macho,image,manifest,variant="F0"):
    return joint.audit(macho,image,manifest,extension=Observer(variant))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("macho",type=Path)
    parser.add_argument("--image",required=True,type=Path)
    parser.add_argument("-o","--output",required=True,type=Path)
    args = parser.parse_args()
    image = args.image.read_bytes()
    manifest = json.loads(args.image.with_suffix(".json").read_text())
    macho = args.macho.read_bytes()
    reports = [audit(macho,image,manifest,variant) for variant in VARIANTS]
    sweep = sweep_boundaries(image,manifest,reports[0])
    result = {"passed":all(r["passed"] for r in reports) and sweep["passed"],
              "image_sha256":hashlib.sha256(image).hexdigest(),"reports":reports,
              "boundary_capture_sweep":sweep,
              "scope":"Host-only final-image joint replay and explicit boundary fixtures; no hardware FIQ proof"}
    args.output.write_text(json.dumps(result,indent=2)+"\n")
    print(json.dumps({"passed":result["passed"],"boundary_cases":len(sweep["cases"]),
                      "reports":[{"variant":r["variant"],"failed":[k for k,v in r["checks"].items() if not v]} for r in reports]},indent=2))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
