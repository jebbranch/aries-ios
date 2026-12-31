#!/usr/bin/env python3
"""Host-only runtime-color queue study; never creates or dispatches a boot image.

The frozen MB2 image is an input. After independently accepting snapshot A,
the host skips MB2's old two-color observer, replays its overwritten MOVW, and
lets the original 14G61 allocator run to snapshot B. B is a terminal host stop.
This experiment does not validate an on-device replacement controller.
"""
import argparse
import hashlib
import json
from pathlib import Path
import struct

from unicorn import arm_const as arm

import arm_init as ai
import audit_xnu_arm_init as audit
import audit_xnu_vm_mem as old
import vm_mem_bootstrap as mb
import vm_mem_diagnostic as md
from vm_page_queue import check_snapshot


COLORS = (1, 2, 4, 8, 16, 32, 64, 128)
# Geometry zero takes the original default. Geometry 256 takes its upper cap.
GEOMETRIES = COLORS + (0, 256)
SCOPE = ("Offline Python snapshot validation with an explicit host bypass of the "
         "frozen two-color MB2 observer, then a stop at 8003EDF2. Synthetic cache "
         "inputs only; no new boot image, device execution or replacement A32 controller.")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def corruption_checks(descriptors, heads, geometry, mask, refill, expected, validation):
    """Reject damaged copies of original snapshots without touching live RAM."""
    cases = []

    def rejected(name, records=descriptors, sentinels=heads, values=None, counts=expected):
        report = check_snapshot(records, sentinels, *(values or (geometry, mask, refill)),
                                expected_counts=counts)
        cases.append((name, not report["passed"]))

    free = [i for i, words in enumerate(struct.iter_unpack("<10I", descriptors))
            if words[7] == 0x30000]
    for index in sorted({free[0], free[len(free)//2], free[-1]} if free else set()):
        for word in range(10):
            damaged = bytearray(descriptors)
            location = index*mb.STRIDE+4*word
            value = struct.unpack_from("<I", damaged, location)[0]
            struct.pack_into("<I", damaged, location, value ^ 1)
            rejected(f"descriptor {index} word {word}", records=bytes(damaged))
    colors = validation["colors"]
    for color in sorted({0, colors//2, colors-1}):
        for word in range(2):
            damaged = bytearray(heads)
            struct.pack_into("<I", damaged, 8*color+4*word, 0)
            rejected(f"sentinel {color} word {word}", sentinels=bytes(damaged))
    for name, values in (("geometry", (3, mask, refill)),
                         ("mask", (geometry, mask ^ 1, refill)),
                         ("refill", (geometry, mask, refill ^ 1))):
        rejected(name, values=values)
    rejected("count contract", counts=(expected[0]-1, expected[1]+1, expected[2]))
    return dict(passed=bool(cases) and all(ok for _, ok in cases), cases=len(cases),
                failures=[name for name, ok in cases if not ok],
                scope="damaged snapshot copies only; no live model mutation")


class Experiment:
    def __init__(self, geometry):
        if type(geometry) is not int or geometry not in GEOMETRIES:
            raise ValueError("unsupported synthetic queue geometry")
        self.geometry = geometry
        self.colors = min(geometry or 32, 128)
        self.batch = max(8, 4*self.colors)
        # 64-byte lines; change only selector2. Keep L1 and all ways unchanged.
        sets = geometry * 64 if geometry else 1
        self.ccsidr = 0xF000001A | ((sets-1) << 13)
        self.snapshots, self.bypasses = [], []

    def on_pc(self, machine, pc, translate):
        phase = "A" if pc == mb.PAGES else "B"
        expected = ((mb.COUNT, 0, 0) if phase == "A" else
                    (mb.COUNT-self.batch, self.batch-6, 6))
        # Every descriptor page must first retain the expected privileged RW/XN
        # mapping. This is a software walk, not evidence of hardware MMU behavior.
        mappings = all(translate(mb.VM_START+i*ai.PAGE) == mb.PA_START+i*ai.PAGE
                       and audit.word(machine, mb.PTE+4*i) == mb.PA_START+i*ai.PAGE+0x413
                       for i in range(mb.MAP_COUNT))
        if not mappings:
            self.snapshots.append(dict(phase=phase, passed=False, mappings=False))
            return "stop"
        descriptors = bytes(machine.mem_read(mb.ARRAY, mb.COUNT*mb.STRIDE))
        heads = bytes(machine.mem_read(mb.QUEUE, 128*8))
        geometry, mask, refill = [audit.word(machine, address)
                                  for address in (md.GEOMETRY, md.COLOR_MASK, md.REFILL)]
        validation = check_snapshot(descriptors, heads, geometry, mask, refill,
                                    expected_counts=expected)
        negative = (corruption_checks(descriptors, heads, geometry, mask, refill, expected, validation)
                    if validation["passed"] else None)
        self.snapshots.append(dict(phase=phase, passed=validation["passed"], mappings=mappings,
            geometry=geometry, mask=mask, refill=refill,
            descriptors_sha256=digest(descriptors), heads_sha256=digest(heads),
            first_links=list(struct.unpack_from("<II", descriptors)), validation=validation,
            corruption_checks=negative))
        if phase == "B" or not validation["passed"]:
            return "stop"
        # Explicit host intervention, not an executed replacement observer.
        # PAGES overwrote only MOVW R0,#0x76F2. Recreate that one instruction,
        # preserve the caller context and resume immediately after the hook.
        before = audit.context(machine)
        machine.reg_write(arm.UC_ARM_REG_R0, 0x76F2)
        machine.reg_write(arm.UC_ARM_REG_PC, mb.PAGES+5)
        expected_context = (before[0].copy(), *before[1:])
        expected_context[0][0] = 0x76F2
        self.bypasses.append(dict(site=hex(pc), resume=hex(mb.PAGES+4),
            skipped="frozen MB2 two-color observer only",
            context=audit.context(machine) == expected_context,
            data_intact=(machine.mem_read(mb.ARRAY, len(descriptors)) == descriptors
                         and machine.mem_read(mb.QUEUE, len(heads)) == heads)))
        return "continue"

    def checks(self, machine, memory, counts, reg, translate):
        both = len(self.snapshots) == 2 and [x["phase"] for x in self.snapshots] == ["A", "B"]
        arm_sp = audit.word(machine, ai.STATE+0x14)
        saved_sp = audit.word(machine, ai.STATE+0x54)
        mapping_calls = [(0, mb.VM_START+i*ai.PAGE, mb.PA_START+i*ai.PAGE,
                          mb.PA_START+(i+1)*ai.PAGE) for i in range(mb.MAP_COUNT)]
        return dict(
            two_original_snapshots=both,
            independent_snapshots=both and all(s["passed"] for s in self.snapshots),
            corrupted_copies_rejected=both and all(
                (s.get("corruption_checks") or {}).get("passed", False) for s in self.snapshots),
            geometry_from_original_code=both and all(
                (s.get("geometry"), s.get("mask"), s.get("refill")) ==
                (self.geometry, self.colors-1, 4*self.colors) for s in self.snapshots),
            only_selector2_input_changed=memory.cache_reads == [
                (0x800D56EA, 0, old.DEFAULT_CCSIDR), (0x800D574C, 2, self.ccsidr)],
            exactly_one_host_bypass=len(self.bypasses) == 1,
            host_bypass_preserves_context=bool(self.bypasses) and all(
                b["context"] and b["data_intact"] for b in self.bypasses),
            frozen_observer_not_executed=not counts[mb.QUEUED] and not counts[mb.TERMINAL],
            original_91_mapping_returns=memory.mappings == mapping_calls,
            restored_original_callers=len(memory.restored) == 93 and all(memory.restored)
                                      and memory.pending is None,
            all_original_labels=memory.labels == [(pc, va) for pc, va, _ in mb.LABELS]
                                and memory.returns == [pc+4 for pc, _, _ in mb.LABELS],
            original_six_allocations=memory.allocations == [(pc, size) for pc, size, _ in old.ALLOC]
                                    and memory.results == [(pc+4, va) for pc, _, va in old.ALLOC],
            endpoint_context=(reg("r0"), reg("lr")) == (0x80392F8B, 0x800DC7CD)
                             and reg("sp") == saved_sp == arm_sp-0xC0
                             and audit.word(machine, arm_sp-4) == 0x800D87A1
                             and audit.word(machine, arm_sp-24) == 0x800DBA11,
            paging_store=memory.observed.get("paging_store", False),
            both_original_pte_snapshots=memory.observed.get("initial_PTEs", False)
                                        and memory.observed.get("final_PTEs", False),
            no_vm_completion_cookie=audit.word(machine, md.STATE+0x78) == 0,
            no_report_or_next_stage=not counts[ai.REPORT] and not counts[mb.ENDPOINT+4],
        )

    def result(self):
        return dict(experiment="host-only queue snapshots", synthetic_geometry=self.geometry,
                    synthetic_ccsidr=hex(self.ccsidr), scope=SCOPE,
                    bypasses=self.bypasses, snapshots=self.snapshots)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path, help="existing frozen MB2 image, read-only")
    parser.add_argument("--geometry", type=int, choices=GEOMETRIES, action="append")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    image = args.image.read_bytes()
    manifest = json.loads(args.image.with_suffix(".json").read_text())
    results = []
    for geometry in args.geometry if args.geometry is not None else GEOMETRIES:
        experiment = Experiment(geometry)
        result = audit.replay(image, manifest, vm_mem_diag=True, queue_experiment=experiment)
        results.append(result)
        print("geometry", geometry, "OK" if result["passed"] else
              [k for k, ok in result["checks"].items() if not ok], flush=True)
    report = dict(scope=SCOPE, image_sha256=ai.sha(image), cases=results,
                  checks=sum(len(r["checks"])+sum(len(s["validation"]["checks"])
                             for s in r.get("snapshots", []) if "validation" in s) for r in results),
                  passed=all(r["passed"] for r in results))
    # A distinct report is required; never overwrite a sent image or its metadata.
    if args.output.suffix != ".json" or args.output.resolve() in (
            args.image.resolve(), args.image.with_suffix(".json").resolve()):
        parser.error("choose a separate JSON report")
    with args.output.open("x") as output:
        output.write(json.dumps(report, indent=2)+"\n")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
