#!/usr/bin/env python3
"""Exercise SL1 from the original arm_init in the bounded joint host model."""
import argparse
from collections import Counter
from functools import lru_cache
import json
from pathlib import Path
import struct

from unicorn import UC_HOOK_MEM_WRITE
from unicorn import arm_const as a

import audit_xnu_printf_log as joint
import audit_xnu_printf_readiness as rf
from audit_xnu_fiq_window_device import snapshot, word, sweep_boundaries
import build_screen_sink_probe as build
import early_log as log
import fiq_window as fw
import printf_log as plog
import printf_readiness as rd
import screen_sink as sl
import vm_bootstrap as vm

FB = 0x90000000
VISIBLE = 0x2A2000
PITCH = 2160
RAW = {"raw before INIT": log.INIT, "raw clearing": log.INIT+0x68,
       "raw PUTC": log.PUTC+0xCC, "raw first draw": log.VA+0x65C,
       "raw second draw": log.VA+0x65C, "raw commit": 0x813F9E4C}
SKIP = {"skip INIT": log.INIT, "skip PUTC": log.PUTC, "skip FLUSH": log.FLUSH}
# (step, sent, match, error, done), independently fixed for the injected stops.
NEGATIVE = {"dirty page": (1, 0, 0, 2, 0), "skip INIT": (1, 0, 0, 3, 0),
            "skip PUTC": (2, 0, 0, 5, 0), "skip FLUSH": (4, 103, 0, 7, 0),
            "missing byte": (4, 103, 0, 8, 0), "snapshot": (5, 103, 103, 9, 0)}
VARIANTS = ("F0", "F1", "CPU1", "lock", "cb1", "FPEXC0", "VM rejected",
            *NEGATIVE, "lost gate", "nested", *RAW)


@lru_cache(maxsize=1)
def modules():
    return sl.assemble_pages(), rd.manifest(rd.build("clang"))


def body_pixels(logger, rows):
    """Independent scanline-major reference, zero padding at the right edge."""
    result = bytearray()
    for line in rows:
        for y in range(16):
            for char in line.ljust(72, b" "):
                bits = logger[0xC00+(char-32)*8+y//2]
                for mask in (128, 64, 32, 16, 8, 4, 2, 1):
                    result += (b"\xff" if mask & bits else b"\x00")*3
                result += b"\x00"*6
    return result


def report_pixels(before, vectors, lines, fallback=False, stripe=False):
    """Compute expected RGB888 without using the assembly's write addresses."""
    expected = bytearray(before)
    if stripe:
        for y in range(16):
            start = 48+y*PITCH
            expected[start:start+1728] = bytes([255 if not y % 2 else 0])*1728
    for index, line in enumerate(lines):
        top = 16*(index+1) if fallback else sl.row_y(index)
        for y in range(16):
            row = bytearray()
            for ch in line:
                index_in_font = vectors[0x800+ord(ch)-32]
                bits = vectors[0x840+index_in_font*8+y//2]
                for x in range(8):
                    row += bytes([255 if bits & (128 >> x) else 0])*6
                row += bytes(6)
            start = (top+y)*PITCH+48
            expected[start:start+len(row)] = row
    return expected


def expected_log_writes():
    """All writes to B000 in the success path, including NULs overwritten later."""
    base = sl.DATA
    rows = [(base+i, 4, 0) for i in range(0, 4096, 4)]+[(base, 4, sl.MAGIC)]
    def field(offset, value):
        rows.append((base+offset, 4, value))
    def drawn(count):
        field(0x20, 0)
        field(0x24, 0)
        field(0x18, count)
    for i, value in enumerate(sl.VERSION):
        field(4, 1)
        field(16, i+1)
        addr = base+0x100+i+(i >= 72)
        rows.append((addr, 1, value))
        field(12, i % 72+1)
        rows.append((addr+1, 1, 0))
        field(0x24, 1)
        if i == 71:
            drawn(1)
            field(12, 0)
            field(20, 1)
            field(8, 1)
        field(4, 0)
    field(4, 1)
    drawn(2)
    field(4, 0)
    return rows


def expected_results():
    r = sl.RESULT
    return ([(r, 4, n) for n in (1, 2)] + [(r+4, 4, i) for i in range(1, 104)] +
            [(r, 4, n) for n in (3, 4)] + [(r+8, 4, i) for i in range(1, 104)] +
            [(r, 4, n) for n in (5, 6)] + [(r+16, 4, sl.DONE)])


def expected_stack(sp):
    """Controller frame, its copy, 105 logger saves and the two drawing passes."""
    def save(top):
        return list(range(top-56, top, 4))+[top-64, top-60]
    out = list(range(sp-80, sp-64, 4))+save(sp)+list(range(sp-160, sp-64, 4))
    for i in range(105):
        out += save(sp-160)
        if i in (72, 104):
            out += list(range(sp-256, sp-224, 4))+list(range(sp-296, sp-256, 4))
        if i == 72:
            out += list(range(sp-248, sp-224, 4))
    return out


class Observer(rf.Observer):
    marker = sl.MARKER
    report_entries = (sl.FINISH, sl.OBSERVER, sl.VM_FALLBACK)

    def __init__(self, variant):
        if variant not in VARIANTS:
            raise ValueError("unknown SL1 case")
        super().__init__(variant if variant in rf.ERRORS else "F0")
        self.variant = variant
        self.count = Counter()
        self.samples = {}
        self.in_window = False
        self.arm_seen = False
        self.invalidations = []
        self.draw_addresses = []
        self.stack, self.log_writes, self.result_writes, self.pixel_writes = [], [], [], []
        self.characters, self.wrong, self.logger_entries = [], [], []
        self.post_pixels = None
        self.raw_before = None
        self.initial_raw = None
        self.negative_applied = False
        self.active_count = self.active_write_count = 0
        self.arm_sp = None
        self.guard_page = self.stack_guard = None

    def validate(self, image, manifest, payload):
        pages, self.controller = modules()
        checks = build.layout_checks(image, manifest, pages)
        if not all(checks.values()):
            raise ValueError([key for key, value in checks.items() if not value])
        self.details = sl.manifest(*pages)
        self.delays = set(self.details["delay_pcs"]+[sl.VM_DELAY])
        self.vectors = payload[0x3000:0x4000]
        self.logger = pages[1]
        self.image_hash = sl.sha(image)
        self.end = rd.ENTRY+self.controller["body_size"]
        if payload[rf.THREAD_WRITE_PC-sl.BASE:rf.THREAD_WRITE_PC-sl.BASE+4] != bytes.fromhex("900f0dee"):
            raise ValueError("14G61 TPIDRPRW source changed")

    def attach(self, m):
        self.initial_gate = bytes(m.mem_read(sl.GATE, 8192))
        m.reg_write(a.UC_ARM_REG_SP, 0x803E6FB0)
        m.hook_add(UC_HOOK_MEM_WRITE, self.write)

    def write(self, m, access, addr, size, value, _):
        if addr <= sl.GATE < addr+size:
            pc = m.reg_read(a.UC_ARM_REG_PC)
            self.gate_writes.append((pc, addr, size, value))
            if self.in_window:
                self.active_write_count += 1
            self.in_window = value == fw.ARMED
            return
        if not self.in_window:
            if sl.GATE <= addr < sl.DATA+4096:
                self.wrong.append((m.reg_read(a.UC_ARM_REG_PC), addr, size, value))
            return
        self.active_write_count += 1
        pc = m.reg_read(a.UC_ARM_REG_PC)
        if rd.ENTRY <= pc < self.end:
            self.controller_writes.append((pc, addr, size, value))
        if (self.variant == "nested" and self.injected and
                (pc, addr, size, value) == (sl.FAILURE+12, fw.RECORD+8, 4, 0)):
            # A nested rejection invalidates COMMIT before disarming. Only
            # this exact store may touch the record while still armed.
            self.invalidations.append((pc, addr, size, value))
        elif self.arm_sp-296 <= addr and addr+size <= self.arm_sp and size == 4:
            self.stack.append((addr, size, value))
        elif rd.STATE <= addr and addr+size <= rd.STATE+92 and rd.ENTRY <= pc < self.end:
            pass
        elif sl.RESULT <= addr and addr+size <= sl.RESULT+20 and sl.SINK <= pc < rd.VA+0xE80:
            self.result_writes.append((addr, size, value))
        elif sl.DATA <= addr and addr+size <= sl.DATA+4096 and log.INIT <= pc < log.VA+0x700:
            self.log_writes.append((addr, size, value))
        elif (FB <= addr < FB+VISIBLE and size == 1 and log.VA+0x65C <= pc <= log.VA+0x68C
              and (32 <= (addr-FB)//PITCH < 48 or 56 <= (addr-FB)//PITCH < 72)):
            self.pixel_writes.append(addr)
        else:
            self.wrong.append((pc, addr, size, value))

    def inject_raw(self, m, pc):
        self.injected = True
        self.initial_raw = bytes(m.mem_read(fw.RECORD, 64))
        self.raw_before = bytes(m.mem_read(sl.GATE+4, 8192-4))
        self.post_pixels = bytes(m.mem_read(FB, VISIBLE))
        saved = m.reg_read(a.UC_ARM_REG_CPSR) & ~0x0600FC00
        if self.variant == "nested":
            saved = (saved & ~0x3F) | 0x11
        self.raw_input = [((saved & ~0x3F) | 0x11), saved, pc+4]+[
            m.reg_read(getattr(a, f"UC_ARM_REG_R{i}")) for i in range(3)]
        m.reg_write(a.UC_ARM_REG_CPSR, self.raw_input[0])
        m.reg_write(a.UC_ARM_REG_SPSR, saved)
        m.reg_write(a.UC_ARM_REG_LR, pc+4)
        m.reg_write(a.UC_ARM_REG_PC, 0xFFFF001C)
        return "redirect"

    def code(self, m, pc, size):
        self.hits.add(pc)
        if pc == rf.THREAD_WRITE_PC:
            self.thread = m.reg_read(a.UC_ARM_REG_R0)
        if pc == 0x813F57C0 and self.variant == "VM rejected":
            self.before = bytes(m.mem_read(FB, VISIBLE))
            m.reg_write(a.UC_ARM_REG_R0, 0)
            self.negative_applied = True
        if pc == fw.START:
            self.before = bytes(m.mem_read(FB, VISIBLE))
            self.arm_sp = m.reg_read(a.UC_ARM_REG_SP)
            self.stack_guard = bytes(m.mem_read(self.arm_sp-360, 64))
            self.guard_page = bytes(m.mem_read(sl.GATE, 8192))
            cpsr = m.reg_read(a.UC_ARM_REG_CPSR)
            m.reg_write(a.UC_ARM_REG_CPSR, (cpsr | 64) if self.variant == "F1" else (cpsr & ~64))
            self.arm_seen = True
        if pc == rd.ENTRY:
            self._controller_inputs(m)
            if self.variant != "CPU1":
                self.inputs["mpidr"] = 0x80000000
            self.entry = rf.context(m, pc)
        if self.in_window:
            self.count[pc] += 1
            self.active_count += 1
            if self.variant == "F0" and pc not in self.samples:
                self.samples[pc] = {**snapshot(m, pc), "private_hex": bytes(m.mem_read(fw.RECORD, 160)).hex()}
            if not (sl.ARM <= pc < sl.ARM+0xB0 or fw.RESUME <= pc <= fw.END or
                    sl.FINISH <= pc <= sl.FINISH+16 or rd.ENTRY <= pc < rd.VA+0xE80 or
                    log.INIT <= pc < log.VA+0x700 or pc in (0xFFFF001C, 0xFFFF01C0) or
                    sl.OBSERVER <= pc < sl.OBSERVER+0x170 or sl.FAILURE <= pc < sl.FAILURE+0x30):
                return "execution outside SL1 window allowlist"
            if not self.injected and (pc == RAW.get(self.variant) or
                                      (self.variant == "nested" and pc == log.INIT+0x68)):
                wanted = {"raw clearing": 513, "raw PUTC": 72, "raw first draw": 4097,
                          "raw second draw": 72*16*8+100}.get(self.variant, 1)
                if self.count[pc] == wanted:
                    return self.inject_raw(m, pc)
        if pc == sl.SINK and self.variant == "dirty page":
            m.mem_write(sl.DATA+4092, sl.u32(1))
            self.negative_applied = True
        if pc in (log.INIT, log.PUTC, log.FLUSH):
            self.logger_entries.append(pc)
            if pc == log.PUTC:
                self.characters.append(m.reg_read(a.UC_ARM_REG_R0))
            if pc == SKIP.get(self.variant):
                m.reg_write(a.UC_ARM_REG_PC, m.reg_read(a.UC_ARM_REG_LR))
                self.negative_applied = True
                return "redirect"
        if pc == log.VA+0x54C and self.variant == "missing byte" and self.count[pc] == 1:
            self.negative_applied = True
            m.reg_write(a.UC_ARM_REG_PC, pc+4)
            return "redirect"
        if pc == log.FLUSH and self.variant == "snapshot":
            m.mem_write(rd.STATE+12, sl.u32(1))
            self.negative_applied = True
        if pc == fw.END:
            self.returned = rf.context(m, pc)
            self.post_pixels = bytes(m.mem_read(FB, VISIBLE))
            if self.variant == "lost gate":
                m.mem_write(sl.GATE, sl.u32(0))
                self.negative_applied = True
        if pc == fw.DRAW_LINE:
            self.draws.append(bytes(m.mem_read(m.reg_read(a.UC_ARM_REG_R0), 32)).split(b"\0", 1)[0].decode())
            self.draw_addresses.append(m.reg_read(a.UC_ARM_REG_R1))
        if pc in self.delays:
            if m.reg_read(a.UC_ARM_REG_R3) != 0x01000000:
                return "unexpected wait length"
            m.reg_write(a.UC_ARM_REG_R3, 1)
        if pc in (sl.HALT, sl.VM_HALT):
            return "SL1 terminal"
        if plog.VA <= pc < plog.VA+4096 or pc in (0x800D8714, 0x800D8786, plog.HOOK, 0x802986BC):
            return "forbidden original log or continuation"
        for address, name, _, _ in rf.SPECIAL_READS:
            if pc == address:
                self.special_reads.append(name)
                m.reg_write(a.UC_ARM_REG_R8, self.inputs[name])
                m.reg_write(a.UC_ARM_REG_PC, pc+4)
                return "redirect"

    def finish(self, m, result, payload, cpvalues):
        variant = self.variant
        fail_vm = variant == "VM rejected"
        stripe = variant in ("F1", "lost gate", "nested")
        raw = variant in RAW
        fields = fw.decode(bytes(m.mem_read(fw.RECORD, 64)))
        ready = rd.decode(bytes(m.mem_read(rd.STATE, 92)))
        output = struct.unpack("<5I", m.mem_read(sl.RESULT, 20))
        pixels = bytes(m.mem_read(FB, VISIBLE))
        coarse = (word(m, int(result["active_l1"], 16)-0x04000000+0x813*4)&0xFFFFFC00)-0x04000000
        ptes = [word(m, coarse+0x3D0+4*i) for i in range(8)]
        gates = [w[3] for w in self.gate_writes]
        fault = variant in NEGATIVE or variant in ("lost gate", "VM rejected")
        terminal = sl.VM_HALT if fail_vm else sl.HALT
        checks = {
            "original_vm_continuations": len(result["transparent_continuations"]) == 2 and
                all(all(row["checks"].values()) for row in result["transparent_continuations"]),
            "terminal_once": len(result["stops"]) == 1 and result["stops"][0]["reason"] == "SL1 terminal"
                and terminal in self.hits,
            "zero_pages_at_start": self.initial_gate == bytes(8192),
            "active_page_descriptors": ptes == [0x853F4612+4096*i for i in range(6)]+[0x853FA413, 0x853FB413],
            "high_vector_exact": bytes(m.mem_read(0xFFFF0000, 4096)) == self.vectors and
                result["high_vector_runtime_writes"] == [
                    {"pc":"0x800d7fc0","address":"0x814093c0","size":4,"value":"0x84004612"}],
            "no_code_writes": result["appended_pages_unchanged"] and not result["provider_runtime_writes"],
            "gate_disarmed": word(m, sl.GATE) == 0 and not self.in_window,
            "no_forbidden_original_or_log_entry": not result["forbidden_entries_executed"] and
                not result["log_entry_observations"]["first_64_hits"] and not
                {plog.VA, plog.HOOK, 0x802986BC, 0x800D8714, 0x800D8786}.intersection(self.hits),
            "thread_from_original_mcr": self.thread is not None and self.thread == cpvalues.get(("p15","0","c13","c0","4")),
            "timer_writes": [(int(x["address"],16),int(x["value"],16)) for x in result["mmio"]
                             if x["kind"] == "write"] == list(joint.EXPECTED_DGT_WRITES),
            "display_writes": [(int(x["address"],16),int(x["value"],16)) for x in result["mmio"]
                               if x["kind"] == "display refresh write"] == list(joint.EXPECTED_DISPLAY_WRITES)*2,
            "no_out_of_scope_active_or_private_writes": not self.wrong,
            "only_nested_invalidates_before_disarm": len(self.invalidations) == int(variant == "nested"),
            "fault_applied_only_as_requested": self.negative_applied == fault and self.injected == (raw or variant == "nested"),
        }
        if not checks["terminal_once"] or self.before is None:
            return dict(result, passed=False, variant=variant, checks=checks, bad_writes=self.wrong[:8])
        if fail_vm:
            lines = [(n+":").ljust(8)+f"{word(m, vm.DATA+off):08X}"+" "*15 for n, off in vm.STATE_FIELDS]
            checks.update(vm_error_9=word(m, vm.DATA+0x60) == 9,
                no_observer_or_logger=not self.arm_seen and not gates and not self.logger_entries
                and sl.OBSERVER not in self.hits and rd.ENTRY not in self.hits and sl.VM_FALLBACK in self.hits)
        else:
            title = sl.TITLES[1 if raw else 0]
            lines = [] if stripe else [title.ljust(31)]+[(n+":").ljust(8)+f"{word(m, addr):08X}"+" "*15
                                                         for n, addr in sl.FIELDS]
            checks.update(
                vm_endpoint=[word(m, vm.DATA+off) for off in (0x60, 0x64, 0x68)] == [0, 8, 0x800D8710],
                fresh_gate_and_sink=self.guard_page == bytes(8192),
                gate_lifecycle=gates == [0, fw.ARMED, 0]+([0] if stripe and variant != "nested" else []),
                gate_first_two_pcs=[w[0] for w in self.gate_writes[:2]] == [sl.ARM+24, sl.ARM+0x94],
                stack_guard=self.stack_guard == bytes(m.mem_read(self.arm_sp-360, 64)),
                record_canaries=(fields["canary_a"], fields["canary_b"]) == (fw.CANARY_A, fw.CANARY_B),
                low_render_stack=bytes(m.mem_read(fw.STACK_BOTTOM, 24)) == sl.u32(fw.CANARY_A)*6)
            if stripe:
                checks.update(failure_stripe=sl.STRIPE in self.hits and not self.draws and
                              (fields["state"], fields["commit"], fields["error"]) ==
                              (3, 0, 1 if variant == "nested" else 8))
            if variant == "nested":
                checks.update(nested_preserves_raw=bytes(m.mem_read(fw.RECORD+12, 24)) == self.initial_raw[12:36],
                              nested_disarm=self.gate_writes[-1] == (sl.FAILURE+24, fw.GATE, 4, 0))
            if raw or variant == "nested":
                checks.update(vector_to_relocated_capture={0xFFFF001C, 0xFFFF01C0, sl.OBSERVER}.issubset(self.hits),
                              interrupted_state_unchanged=bytes(m.mem_read(sl.GATE+4, 8192-4)) == self.raw_before)
                if raw:
                    checks.update(raw_record=[fields[k] for k in fw.RECORD_FIELDS[3:9]] == self.raw_input,
                                  capture_complete=(fields["state"], fields["commit"], fields["error"]) ==
                                  (2, fw.CAPTURED, 0), no_return=self.returned is None)
            else:
                error = rf.ERRORS.get(variant, 0)
                expected = rf.expected_state(self.inputs, error, self.controller)
                stack = [(self.entry["sp"]-56+4*i, 4, v) for i, v in
                         enumerate(self.entry["gprs"]+[self.entry["lr"]])]+[
                         (self.entry["sp"]-64, 4, self.entry["cpsr_api_raw"]),
                         (self.entry["sp"]-60, 4, self.entry["lr"])]
                checks.update(
                    controller_context=rf.comparable(self.entry) == rf.comparable(self.returned),
                    controller_write_sequence=[w[1:] for w in self.controller_writes] ==
                        stack+rf.expected_data_writes(expected, error),
                    no_raw_values=not any(fields[k] for k in fw.RECORD_FIELDS[3:9]))
                if variant == "snapshot":
                    expected["tcount"] = 1
                checks["readiness_exact"] = ready == expected
                if not stripe:
                    checks.update(return_complete=(fields["state"], fields["commit"], fields["error"]) ==
                                  (4, fw.RETURNED, 0),
                                  pre_sp_cpsr=fields["pre_svc_sp"] == ready["entry_sp"] and
                                  fields["pre_svc_cpsr"] == ready["cpsr"] == fields["controller_cpsr"])
                if error:
                    checks.update(no_sink_after_rejection=not self.logger_entries and output == (0,)*5 and
                        not self.log_writes and not self.result_writes and not self.pixel_writes and sl.SINK not in self.hits)
                if variant in NEGATIVE:
                    checks.update(sink_rejection=output == NEGATIVE[variant])
                if variant == "F0":
                    self.success_checks(m, checks, output)
        expected_addr = [FB+48+PITCH*(16*(i+1) if fail_vm else sl.row_y(i)) for i in range(len(lines))]
        checks.update(exact_rows=self.draws == lines and self.draw_addresses == expected_addr,
                      independent_report_pixels=pixels == report_pixels(self.post_pixels or self.before,
                                                                       self.vectors, lines, fail_vm, stripe))
        if not self.pixel_writes and self.post_pixels is not None:
            checks["no_body_pixel_change"] = self.before == self.post_pixels
        return dict(scope="Host model from original arm_init through SL1 terminal", variant=variant,
                    final_image_sha256=self.image_hash, passed=all(checks.values()), checks=checks,
                    steps=result["steps"], active_instructions=self.active_count, active_pcs=len(self.count),
                    active_writes=self.active_write_count, stack_writes=len(self.stack),
                    log_writes=len(self.log_writes), pixel_writes=len(self.pixel_writes),
                    logger_calls=len(self.logger_entries), gate_writes=self.gate_writes,
                    bad_writes=self.wrong[:8], screen_rows=[s.rstrip() for s in self.draws],
                    readiness=ready, log_result=output, record=fields, raw_input=self.raw_input,
                    visible_sha256=sl.sha(pixels), mmio=result["mmio"], ptes=ptes, stops=result["stops"],
                    checkpoints=result["checkpoints"], limitations=result["limitations"])

    def success_checks(self, m, checks, output):
        expected = bytearray(self.before)
        page = bytearray(4096)
        page[:40] = struct.pack("<10I", sl.MAGIC, 0, 1, 31, 103, 1, 2, 0, 0, 0)
        page[0x100:0x168] = sl.BODY[0]+b"\0"+sl.BODY[1]
        reference = body_pixels(self.logger, sl.BODY)
        for i, y in enumerate((32, 56)):
            expected[PITCH*y:PITCH*(y+16)] = reference[PITCH*16*i:PITCH*16*(i+1)]
        addresses = [FB+PITCH*(y+row)+col*30+byte for y in (32, 56) for col in range(72)
                     for row in range(16) for byte in range(30)]
        checks.update(
            all_direct_calls=self.logger_entries == [log.INIT]+[log.PUTC]*103+[log.FLUSH],
            native_bytes=bytes(self.characters) == sl.VERSION,
            exact_log_page=bytes(m.mem_read(sl.DATA, 4096)) == page,
            logger_write_sequence=self.log_writes == expected_log_writes(),
            result_write_sequence=self.result_writes == expected_results(),
            result_complete=output == (6, 103, 103, 0, sl.DONE),
            caller_stack_write_sequence=[w[0] for w in self.stack] == expected_stack(self.arm_sp),
            stack_copy_guard=word(m, self.arm_sp-68) == sl.COPY_CANARY,
            snapshot_copy=bytes(m.mem_read(self.arm_sp-160, 92)) == bytes(m.mem_read(rd.STATE, 92)),
            raster_writes_exact=self.pixel_writes == addresses,
            independent_body_pixels=self.post_pixels == expected,
            controller_reads=self.special_reads == ["mpidr", "thread", "fpexc"],
            mpidr_counts=[self.count[pc] for pc in sl.MPIDR_PCS] == [1, 103, 1],
            active_pc_sample_coverage=self.samples.keys() == self.count.keys(),
            all_active_writes_accounted=self.active_write_count ==
                len(self.stack)+len(self.result_writes)+len(self.log_writes)+len(self.pixel_writes)+47+1)


def audit(macho, image, manifest, variant="F0"):
    observer = Observer(variant)
    result = joint.audit(macho, image, manifest, extension=observer)
    return result, observer


def main():
    import gc
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("macho", type=Path)
    p.add_argument("--image", type=Path, required=True)
    p.add_argument("-o", "--output", type=Path, required=True)
    args = p.parse_args()
    meta = args.image.with_suffix(".json")
    if args.output.resolve() in {path.resolve() for path in (args.macho, args.image, meta)}:
        p.error("output must not replace an input")
    image, macho = args.image.read_bytes(), args.macho.read_bytes()
    manifest = json.loads(meta.read_text())
    reports = []
    sweep = {"passed": False}
    for case in VARIANTS:
        result, observer = audit(macho, image, manifest, case)
        reports.append(result)
        print(case, result["passed"], [k for k, v in result["checks"].items() if not v], flush=True)
        if case == "F0" and result["passed"]:
            samples = list(observer.samples.values())
            sweep = sweep_boundaries(image, manifest, {"active_boundaries": samples}, observer_va=sl.OBSERVER)
            sweep["scope"] = ("One sample per distinct executed active PC, first visit only. "
                              "Each drives exact final vector and ten capture stores in a fresh fixture. "
                              "No asynchronous or repeated-iteration coverage claim.")
            sweep["passed"] = (sweep["passed"] and len(samples) == result["active_pcs"] and
                               {item["source_pc"] for item in sweep["cases"]} == set(observer.count))
            print("distinct PC capture", sweep["passed"], len(samples), flush=True)
        del observer
        gc.collect()
    result = {"image_sha256": sl.sha(image), "passed": all(r["passed"] for r in reports) and sweep["passed"],
              "reports": reports, "pc_capture_sweep": sweep, "scope": "Host model only, no hardware FIQ or printf claim",
              "inputs": {"arm_init_SP": "0x803e6fb0", "readiness_MPIDR": "0x80000000 unless CPU1",
                         "logger_MPIDR": "synthetic CPU0 from joint CP model",
                         "FIQ": "explicit F0/F1 and synthetic high-vector dispatch, saved ITSTATE cleared"}}
    args.output.write_text(json.dumps(result, separators=(",", ":"))+"\n")
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
