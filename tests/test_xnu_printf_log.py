"""Firmware-free controller gates, one-shot call, and full context restoration.

The printf/FLUSH entries are explicit mocks, so these tests prove controller
behavior rather than the native wrapper, raster output or hardware refresh.
Real INIT cases check the framebuffer boundary and logger data-page writes.
"""
from pathlib import Path
import hashlib
import struct
import sys
import unittest

from capstone import Cs, CS_ARCH_ARM, CS_MODE_ARM
from unicorn import Uc, UC_ARCH_ARM, UC_MODE_ARM, UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from unicorn.arm_const import *

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from build_kernel_entry_probe import assemble
from build_printf_readiness_probe import observer_manifest, observer_pages
from test_xnu_exception import clang_path
import early_log as elog
import printf_log as plog
import fiq_window as fw
import printf_readiness as rd

RETURN, STACK, THREAD = 0x82010000, 0x803E2000, 0x82100000
FB, FB_BYTES = 0x90000000, 0x2A3000
GPRS = tuple(globals()[f"UC_ARM_REG_R{i}"] for i in range(13))
DREGS = tuple(globals()[f"UC_ARM_REG_D{i}"] for i in range(32))


class PrintfLogControllerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        clang = clang_path()
        if not clang:
            raise unittest.SkipTest("Clang is not installed")
        cls.page = assemble(clang, {}, plog.SOURCE, section=plog.SECTION)
        cls.diagnostic_page = assemble(clang, {"XNU_PRINTF_ENTRY_DIAGNOSTICS": 1},
                                       plog.SOURCE, section=plog.SECTION)
        cls.logger = assemble(clang, {"XNU_PRINTF_LOG": 1}, elog.SOURCE, section=elog.SECTION)
        decoder = Cs(CS_ARCH_ARM, CS_MODE_ARM)
        cls.instructions = list(decoder.disasm(cls.page[:0xC00], plog.VA))
        cls.diagnostic_instructions = list(decoder.disasm(cls.diagnostic_page[:0xC00], plog.VA))
        cls.log_instructions = list(decoder.disasm(cls.logger[:0x980], elog.VA))

    def word(self, machine, address):
        return struct.unpack("<I", machine.mem_read(address, 4))[0]

    def put(self, machine, address, value):
        machine.mem_write(address, struct.pack("<I", value & 0xFFFFFFFF))

    def field(self, machine, name):
        return self.word(machine, plog.STATE + dict(plog.STATE_FIELDS)[name])

    def set_log(self, machine, **fields):
        for name, value in fields.items():
            self.put(machine, elog.DATA + dict(elog.STATE_FIELDS)[name], value)

    def machine(self, cpu=0, thread=THREAD, fail=None, real_init=False,
                entry_diagnostics=False, cp_reads=None):
        machine = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        machine.mem_map(0x80000000, 0x3000000)
        machine.mem_map(FB, 0x300000)
        machine.mem_write(plog.VA, self.diagnostic_page if entry_diagnostics else self.page)
        machine.mem_write(elog.VA, self.logger)
        machine.mem_write(FB, bytes([0x5A]) * FB_BYTES)
        machine.mem_write(STACK, struct.pack("<16I", 0x600001D3, 0xAABBCCDD,
                                           *(0x12340000 + i for i in range(14))))
        self.put(machine, plog.VM_DATA, 6)
        self.put(machine, plog.VM_DATA + 4, 0)
        self.put(machine, plog.VM_DATA + 0x60, 0)
        self.put(machine, plog.VM_DATA + 0x64, 8)
        machine.mem_write(plog.HOOK, bytes.fromhex("dff800f0") + struct.pack("<I", elog.PUTC))
        calls, writes, native = [], [], []
        instructions = self.diagnostic_instructions if entry_diagnostics else self.instructions
        for ins in instructions + self.log_instructions:
            if ins.mnemonic != "mrc":
                continue
            parts = [part.strip() for part in ins.op_str.split(",")]
            register = globals()["UC_ARM_REG_" + parts[2].upper()]
            value = thread if parts[3:] == ["c13", "c0", "#4"] else cpu

            def cp(uc, address, size, data):
                target, result = data
                if cp_reads is not None:
                    cp_reads.append(address)
                uc.reg_write(target, result)
                uc.reg_write(UC_ARM_REG_PC, address + size)
            machine.hook_add(UC_HOOK_CODE, cp, (register, value), begin=ins.address, end=ins.address)

        def ret(uc):
            uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))

        def init(uc, address, size, data):
            calls.append("init")
            if not real_init:
                uc.mem_write(elog.DATA, bytes(0x1000))
                self.put(uc, elog.DATA, 0 if fail == "init" else 0x31474F4C)
                if fail == "init dirty":
                    self.put(uc, elog.DATA + 0x24, 1)
                ret(uc)
        machine.hook_add(UC_HOOK_CODE, init, begin=elog.INIT, end=elog.INIT)

        def printf(uc, address, size, data):
            calls.append("original printf")
            self.assertEqual(uc.reg_read(UC_ARM_REG_R0), plog.VERSION)
            self.assertEqual(uc.reg_read(UC_ARM_REG_SP), STACK - (344 if entry_diagnostics else 328))
            self.assertEqual(uc.reg_read(UC_ARM_REG_SP) & 7, 0)
            self.assertEqual(self.field(uc, "printf_returned"), 0)
            self.assertEqual(self.field(uc, "printf_call_count"), 1)
            self.assertEqual(self.field(uc, "accepted"), 1)
            self.assertEqual(self.field(uc, "status"), 2)
            native.append(uc.reg_read(UC_ARM_REG_R0))
            self.set_log(uc, accepted_characters=103, newlines=1, refreshes=1, scrolls=0,
                         row=1, column=31, busy=0, redraw_all=0, row_dirty=1)
            if fail and fail.startswith("pre:"):
                self.set_log(uc, **{fail[4:]: 0xBAD})
            for index, register in enumerate(DREGS):
                uc.reg_write(register, 0xCAFE000000000000 + index)
            uc.reg_write(UC_ARM_REG_FPSCR, uc.reg_read(UC_ARM_REG_FPSCR) ^ 0xF0000000)
            # R9 is the platform register and is changed by the original path.
            for register in GPRS[:4] + (UC_ARM_REG_R9, UC_ARM_REG_R12):
                uc.reg_write(register, 0xCAFE1234)
            uc.reg_write(UC_ARM_REG_R0, 7 if fail == "return" else 0)
            uc.reg_write(UC_ARM_REG_CPSR, uc.reg_read(UC_ARM_REG_CPSR) ^ 0xF0000000)
            ret(uc)
        machine.hook_add(UC_HOOK_CODE, printf, begin=plog.PRINTF & ~1, end=plog.PRINTF & ~1)

        def flush(uc, address, size, data):
            calls.append("flush")
            self.assertEqual(self.field(uc, "printf_returned"), 1)
            self.set_log(uc, refreshes=2, row_dirty=0)
            if fail and fail.startswith("post:"):
                self.set_log(uc, **{fail[5:]: 0xBAD})
            for name, address in (("count", THREAD + 0x5A0), ("gate", plog.GATE),
                                  ("console lock", plog.CONSOLE_LOCK), ("oslog lock", plog.OSLOG_LOCK)):
                if fail == name:
                    self.put(uc, address, 1)
            ret(uc)
        machine.hook_add(UC_HOOK_CODE, flush, begin=elog.FLUSH, end=elog.FLUSH)
        machine.hook_add(UC_HOOK_CODE, lambda uc, a, s, d: uc.emu_stop(), begin=RETURN, end=RETURN)
        machine.hook_add(UC_HOOK_MEM_WRITE, lambda uc, a, p, n, v, d: writes.append((p, n, v)))
        return machine, calls, writes, native

    def invoke(self, machine, frame=STACK, stack=STACK, cpsr=0xA80F01D3, fpexc=0x40000000):
        machine.reg_write(UC_ARM_REG_CPSR, cpsr)
        machine.reg_write(UC_ARM_REG_SP, stack)
        machine.reg_write(UC_ARM_REG_C1_C0_2, 0xF << 20)
        machine.reg_write(UC_ARM_REG_FPEXC, fpexc)
        machine.reg_write(UC_ARM_REG_FPSCR, 0x58000000)
        for index, register in enumerate(GPRS):
            machine.reg_write(register, 0x11220000 + index * 0x10304)
        for index, register in enumerate(DREGS):
            machine.reg_write(register, 0x0102040810204080 ^ index)
        machine.reg_write(UC_ARM_REG_R0, frame)
        machine.reg_write(UC_ARM_REG_LR, RETURN)
        registers = GPRS + (UC_ARM_REG_SP, UC_ARM_REG_LR, UC_ARM_REG_CPSR,
                            UC_ARM_REG_FPSCR, UC_ARM_REG_FPEXC) + DREGS
        before = [machine.reg_read(reg) for reg in registers]
        machine.emu_start(plog.ENTRY, 0, count=4000000)
        self.assertEqual(machine.reg_read(UC_ARM_REG_PC), RETURN)
        self.assertEqual([machine.reg_read(reg) for reg in registers], before)

    def test_manifest_marker_metadata_and_source_are_guarded(self):
        metadata = plog.manifest(self.page)
        self.assertEqual(metadata["success"]["status"], 4)
        self.assertEqual(metadata["state_size"], 0x80)
        self.assertEqual(max(offset for _, offset in plog.STATE_FIELDS), 0x7C)
        for offset in (0xC00, 0xF00):
            changed = bytearray(self.page)
            changed[offset] ^= 1
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                plog.manifest(bytes(changed))
        with self.assertRaises(ValueError):
            plog.manifest(self.page[:-1])
        flat = bytearray(plog.VERSION - 0x80001000 + len(plog.VERSION_BYTES))
        for address, original in ((plog.PRINTF & ~1, plog.PRINTF_BYTES),
                                  (plog.VERSION, plog.VERSION_BYTES), (plog.HOOK, plog.EXPECTED)):
            offset = address - 0x80001000
            flat[offset:offset + len(original)] = original
        patched, plan = plog.patch_sink(bytes(flat))
        start = plog.HOOK - 0x80001000
        self.assertEqual(patched[start:start + 8], bytes.fromhex("dff800f0") + struct.pack("<I", elog.PUTC))
        self.assertEqual(patched[:start], bytes(flat[:start]))
        self.assertEqual(patched[start + 8:], bytes(flat[start + 8:]))
        self.assertEqual(plan[0]["vm_address"], plog.HOOK)
        self.assertEqual(len(plog.VERSION_BYTES), 104)
        self.assertNotIn(b"%", plog.VERSION_BYTES)
        for address in (plog.PRINTF & ~1, plog.HOOK, plog.VERSION):
            changed = bytearray(flat)
            changed[address - 0x80001000] ^= 1
            with self.subTest(address=hex(address)), self.assertRaises(ValueError):
                plog.patch_sink(bytes(changed))

    def test_success_calls_native_wrapper_once_and_restores_full_controller_context(self):
        machine, calls, writes, native = self.machine()
        original_frame = bytes(machine.mem_read(STACK, 64))
        vm_state = bytes(machine.mem_read(plog.VM_DATA, 0x100))
        self.invoke(machine)
        self.assertEqual(calls, ["init", "original printf", "flush"])
        self.assertEqual(native, [plog.VERSION])
        self.assertEqual(bytes(machine.mem_read(STACK, 64)), original_frame)
        self.assertEqual(bytes(machine.mem_read(plog.VM_DATA, 0x100)), vm_state)
        for name, expected in plog.manifest(self.page)["success"].items():
            self.assertEqual(self.field(machine, name), expected, name)
        self.assertEqual(self.field(machine, "source_frame"), STACK)
        self.assertEqual(self.field(machine, "entry_sp"), STACK)
        self.assertEqual(self.field(machine, "entry_cpsr"), 0xA80F01D3)
        self.assertEqual(self.field(machine, "source_cpsr"), 0x600001D3)
        self.assertEqual(self.field(machine, "thread"), THREAD)
        self.assertEqual(self.field(machine, "failure_detail"), 0)
        self.assertFalse(any(address < 0x10000000 for address, _, _ in writes))
        self.assertTrue(all(STACK - 328 <= address and address + size <= STACK
                            or plog.STATE <= address and address + size <= plog.STATE + 0x80
                            for address, size, _ in writes))
        self.assertEqual(min(address for address, _, _ in writes), STACK - 328)
        # No controller label or body bytes may touch the transcript area.
        self.assertTrue(all(address < elog.DATA + elog.TEXT or address >= elog.DATA + 0x1000
                            for address, _, _ in writes))
        calls.clear()
        writes.clear()
        state = bytes(machine.mem_read(elog.DATA, 0x1000))
        self.invoke(machine)
        self.assertEqual(calls, [])
        self.assertEqual(bytes(machine.mem_read(elog.DATA, 0x1000)), state)

    def test_wrong_mode_cpu_or_masks_are_rejected_without_state_write(self):
        for cpsr in (0xA80F0153, 0xA80F0193, 0xA80F01D2):
            with self.subTest(cpsr=hex(cpsr)):
                machine, calls, writes, _ = self.machine()
                self.invoke(machine, cpsr=cpsr)
                self.assertEqual(calls, [])
                self.assertEqual(bytes(machine.mem_read(elog.DATA, 0x1000)), bytes(0x1000))
                self.assertTrue(all(STACK - 64 <= address < STACK for address, _, _ in writes))
        machine, calls, _, _ = self.machine(cpu=1)
        self.invoke(machine)
        self.assertEqual(calls, [])
        self.assertEqual(self.field(machine, "magic"), 0)

    def test_existing_busy_or_accepted_state_is_rejected_before_init(self):
        for offset in (4, 0xC):
            with self.subTest(offset=offset):
                machine, calls, writes, _ = self.machine()
                self.put(machine, plog.STATE, plog.MAGIC)
                self.put(machine, plog.STATE + offset, 1)
                before = bytes(machine.mem_read(elog.DATA, 0x1000))
                self.invoke(machine)
                self.assertEqual(calls, [])
                self.assertEqual(bytes(machine.mem_read(elog.DATA, 0x1000)), before)
                self.assertTrue(all(STACK - 64 <= address < STACK for address, _, _ in writes))

    def test_frame_stack_and_original_mode_guards(self):
        cases = ((dict(frame=0xDEADBEEF), None), (dict(stack=STACK + 4, frame=STACK + 4), None),
                 (dict(stack=0x80004000, frame=0x80004000), None),
                 (dict(stack=0x82FFF000, frame=0x82FFF000), None),
                 ({}, (STACK, 0x600001F3)), ({}, (STACK, 0x60000153)))
        for options, change in cases:
            with self.subTest(options=options, change=change):
                machine, calls, _, _ = self.machine()
                if change:
                    self.put(machine, *change)
                self.invoke(machine, **options)
                self.assertEqual(calls, [])
                self.assertEqual(self.field(machine, "status"), 0x81)
                self.assertEqual(self.field(machine, "busy"), 0)

    def test_vm_thread_count_gate_lock_and_callback_guards(self):
        changes = ((plog.VM_DATA, 5, 0x82), (plog.VM_DATA + 4, 1, 0x82),
                   (plog.VM_DATA + 0x60, 1, 0x82), (plog.VM_DATA + 0x64, 7, 0x82),
                   (THREAD + 0x5A0, 1, 0x83), (plog.GATE, 1, 0x83),
                   (plog.CONSOLE_LOCK, 1, 0x83), (plog.OSLOG_LOCK, 1, 0x83),
                   (plog.HOOK, 0, 0x84), (plog.HOOK + 4, elog.PUTC | 1, 0x84))
        for address, value, error in changes:
            with self.subTest(address=hex(address)):
                machine, calls, _, _ = self.machine()
                self.put(machine, address, value)
                self.invoke(machine)
                self.assertEqual(calls, [])
                self.assertEqual(self.field(machine, "status"), error)
                self.assertEqual(self.field(machine, "failure_detail"), address)
                self.assertEqual(self.field(machine, "printf_returned"), 0)
        for thread in (0xDEADBEEF, 0x7FFFFFFC, 0x83000000):
            with self.subTest(thread=hex(thread)):
                machine, calls, _, _ = self.machine(thread=thread)
                self.invoke(machine)
                self.assertEqual(calls, [])
                self.assertEqual(self.field(machine, "status"), 0x83)

    def test_disabled_vfp_is_rejected_before_any_native_call(self):
        machine, calls, _, _ = self.machine()
        self.invoke(machine, fpexc=0)
        self.assertEqual(calls, [])
        self.assertEqual(self.field(machine, "status"), 0x85)

    def test_init_failure_never_attempts_printf(self):
        for fault in ("init", "init dirty"):
            with self.subTest(fault=fault):
                machine, calls, _, _ = self.machine(fail=fault)
                self.invoke(machine)
                self.assertEqual(calls, ["init"])
                self.assertEqual(self.field(machine, "status"), 0x86)
                self.assertEqual(self.field(machine, "printf_returned"), 0)
                self.assertEqual(self.field(machine, "printf_call_count"), 0)
                self.assertEqual(self.field(machine, "busy"), 0)

    def test_each_post_printf_and_post_flush_counter_is_a_guard(self):
        for prefix, status in (("pre:", 0x87), ("post:", 0x88)):
            for name in ("accepted_characters", "newlines", "refreshes", "scrolls", "row",
                         "column", "busy", "redraw_all", "row_dirty"):
                with self.subTest(prefix=prefix, name=name):
                    machine, calls, _, _ = self.machine(fail=prefix + name)
                    self.invoke(machine)
                    self.assertEqual(self.field(machine, "status"), status)
                    self.assertEqual(self.field(machine, "busy"), 0)
                    self.assertEqual(self.field(machine, "printf_returned"), 1)
                    self.assertEqual(self.field(machine, "printf_call_count"), 1)
                    self.assertEqual("flush" in calls, prefix == "post:")

    def test_post_wrapper_count_gate_locks_and_return_value_are_checked(self):
        for fault in ("count", "gate", "console lock", "oslog lock", "return"):
            with self.subTest(fault=fault):
                machine, calls, _, _ = self.machine(fail=fault)
                self.invoke(machine)
                self.assertEqual(calls, ["init", "original printf", "flush"])
                self.assertEqual(self.field(machine, "status"), 0x8A if fault == "return" else 0x89)
                self.assertEqual(self.field(machine, "printf_returned"), 1)
                self.assertEqual(self.field(machine, "busy"), 0)

    def test_real_init_preserves_original_frame_vm_state_and_entire_final_page(self):
        machine, calls, _, _ = self.machine(real_init=True)
        frame = bytes(machine.mem_read(STACK, 64))
        scratch = bytes(machine.mem_read(0x902A2000, 0x1000))
        self.invoke(machine)
        self.assertEqual(self.field(machine, "status"), 4)
        self.assertEqual(calls, ["init", "original printf", "flush"])
        self.assertEqual(bytes(machine.mem_read(FB, 0x2A2000)), bytes(0x2A2000))
        self.assertEqual(bytes(machine.mem_read(0x902A2000, 0x1000)), scratch)
        self.assertEqual(bytes(machine.mem_read(STACK, 64)), frame)

    def test_rf1_callback_target_is_inside_capture_not_a_logger_entry(self):
        code, templates = observer_pages(clang_path())
        layout = observer_manifest(code, templates)["code_ranges"]
        start, size = layout["capture"]
        self.assertEqual(elog.INIT, start)
        self.assertTrue(start < elog.PUTC < start + size)
        self.assertEqual(elog.FLUSH, layout["finish"][0])
        offset = elog.PUTC - fw.VA
        decoder = Cs(CS_ARCH_ARM, CS_MODE_ARM)
        target = next(decoder.disasm(code[offset:offset+4], elog.PUTC))
        self.assertEqual((target.mnemonic, target.op_str), ("bne", f"#{fw.FAILURE:#x}"))
        self.assertEqual(next(i.mnemonic for i in self.log_instructions if i.address == elog.PUTC), "push")

    def test_logger_init_would_overwrite_rf1_gate_and_snapshot_even_with_separate_code(self):
        # Run the logger alone, with sentinels at rf1's addresses. The actual
        # rf1 image contains an observer in place of INIT and never calls it.
        machine, calls, writes, _ = self.machine(real_init=True)
        machine.mem_write(elog.DATA, b"\xA5" * 0x1000)
        self.put(machine, fw.GATE, fw.ARMED)
        snapshot = struct.pack(f"<{rd.RECORD_WORDS}I", *range(1, rd.RECORD_WORDS + 1))
        machine.mem_write(rd.STATE, snapshot)
        scratch = bytes(machine.mem_read(fw.RECORD, fw.STACK_TOP - fw.RECORD))
        machine.reg_write(UC_ARM_REG_CPSR, 0x600001D3)
        machine.reg_write(UC_ARM_REG_SP, STACK)
        machine.reg_write(UC_ARM_REG_LR, RETURN)
        machine.emu_start(elog.INIT, RETURN, count=3_000_000)
        self.assertEqual(machine.reg_read(UC_ARM_REG_PC), RETURN)
        self.assertEqual(calls, ["init"])
        data_writes = [(addr, size, value) for addr, size, value in writes
                       if elog.DATA <= addr < elog.DATA + 0x1000]
        self.assertEqual(data_writes, [(elog.DATA + off, 4, 0) for off in range(0, 0x1000, 4)]
                         + [(elog.DATA, 4, 0x31474F4C)])
        self.assertEqual(self.word(machine, fw.GATE), 0x31474F4C)
        self.assertEqual(rd.STATE, plog.STATE)
        self.assertEqual(bytes(machine.mem_read(rd.STATE, rd.RECORD_SIZE)), bytes(rd.RECORD_SIZE))
        self.assertEqual(bytes(machine.mem_read(fw.RECORD, len(scratch))), scratch)

    def diagnostic_record(self, machine, stack=STACK):
        return struct.unpack("<4I", machine.mem_read(stack - plog.ENTRY_DIAGNOSTICS_STACK_OFFSET,
                                                    plog.ENTRY_DIAGNOSTICS_BYTES))

    def test_optional_entry_diagnostics_preserve_default_page_and_pin_abi(self):
        self.assertEqual(hashlib.sha256(self.page).hexdigest(),
                         "1857e968408619d99020956ae9a689a2322161e0389de5a529f6f8f27920726c")
        self.assertEqual(len(self.diagnostic_page), 0x1000)
        legacy = plog.manifest(self.page)
        self.assertNotIn("entry_diagnostics", legacy)
        self.assertEqual(legacy["controller_stack_bytes"], 328)
        meta = plog.manifest(self.diagnostic_page, entry_diagnostics=True)
        self.assertEqual(meta["marker"], "aries.xnu_log=prl2")
        self.assertEqual(meta["controller_stack_bytes"], 344)
        self.assertEqual(meta["entry_diagnostics"]["record_below_controller_entry_sp"], 80)
        self.assertEqual(meta["entry_diagnostics"]["cookie"], "0x32474944")
        for page, enabled in ((self.page, True), (self.diagnostic_page, False)):
            with self.subTest(enabled=enabled), self.assertRaises(ValueError):
                plog.manifest(page, entry_diagnostics=enabled)
        for offset in (0xC00, 0xF00, 0xF60):
            changed = bytearray(self.diagnostic_page)
            changed[offset] ^= 1
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                plog.manifest(bytes(changed), entry_diagnostics=True)
        self.assertEqual([i.op_str for i in self.instructions if i.mnemonic == "mrc"],
                         [i.op_str for i in self.diagnostic_instructions if i.mnemonic == "mrc"])

    def test_entry_diagnostics_rejected_masks_mode_or_cpu_only_write_private_stack(self):
        cases = ((0xA80F0193, 0x80000100, 2, 0xFFFFFFFF, 0),  # F=0; MPIDR unread.
                 (0xA80F0153, 0x80000100, 2, 0xFFFFFFFF, 0),  # I=0.
                 (0xA80F01D2, 0x80000100, 2, 0xFFFFFFFF, 0),  # IRQ mode.
                 (0xA80F01D3, 0x80000101, 3, 0x80000101, 1))
        for cpsr, cpu, reason, mpidr, reads in cases:
            with self.subTest(cpsr=hex(cpsr), cpu=hex(cpu)):
                cp_reads = []
                machine, calls, writes, native = self.machine(
                    cpu=cpu, entry_diagnostics=True, cp_reads=cp_reads)
                frame = bytes(machine.mem_read(STACK, 64))
                self.invoke(machine, cpsr=cpsr)
                self.assertEqual(self.diagnostic_record(machine),
                                 (cpsr, mpidr, reason, 0x32474944))
                self.assertEqual([value for address, size, value in writes if address == STACK - 72],
                                 [1, reason])
                self.assertEqual(len(cp_reads), reads)
                self.assertEqual((calls, native), ([], []))
                self.assertEqual(bytes(machine.mem_read(elog.DATA, 0x1000)), bytes(0x1000))
                self.assertEqual(bytes(machine.mem_read(STACK, 64)), frame)
                self.assertTrue(all(STACK - 80 <= address < STACK for address, _, _ in writes))

    def test_entry_diagnostics_f1_full_mpidr_and_real_init_preserve_record_and_context(self):
        machine, calls, _, native = self.machine(cpu=0x80000100, real_init=True,
                                                entry_diagnostics=True)
        frame = bytes(machine.mem_read(STACK, 64))
        scratch = bytes(machine.mem_read(0x902A2000, 0x1000))
        self.invoke(machine)
        self.assertEqual(self.diagnostic_record(machine),
                         (0xA80F01D3, 0x80000100, 4, 0x32474944))
        self.assertEqual(calls, ["init", "original printf", "flush"])
        self.assertEqual(native, [plog.VERSION])
        self.assertEqual(self.field(machine, "status"), 4)
        self.assertEqual(self.field(machine, "entry_sp"), STACK)
        self.assertEqual(self.field(machine, "source_frame"), STACK)
        self.assertEqual(self.field(machine, "entry_cpsr"), 0xA80F01D3)
        self.assertEqual(bytes(machine.mem_read(FB, 0x2A2000)), bytes(0x2A2000))
        self.assertEqual(bytes(machine.mem_read(0x902A2000, 0x1000)), scratch)
        self.assertEqual(bytes(machine.mem_read(STACK, 64)), frame)

    def test_entry_diagnostics_survive_later_errors_and_one_shot_returns(self):
        cases = (("init", 0x86), ("init dirty", 0x86), ("pre:refreshes", 0x87),
                 ("post:row_dirty", 0x88), ("count", 0x89), ("return", 0x8A))
        for fault, status in cases:
            with self.subTest(fault=fault):
                machine, _, _, _ = self.machine(fail=fault, entry_diagnostics=True)
                self.invoke(machine)
                self.assertEqual(self.field(machine, "status"), status)
                self.assertEqual(self.diagnostic_record(machine),
                                 (0xA80F01D3, 0, 4, 0x32474944))
        for offset in (4, 0xC):
            with self.subTest(one_shot_offset=offset):
                machine, calls, writes, _ = self.machine(entry_diagnostics=True)
                self.put(machine, plog.STATE, plog.MAGIC)
                self.put(machine, plog.STATE + offset, 1)
                state = bytes(machine.mem_read(elog.DATA, 0x1000))
                self.invoke(machine)
                self.assertEqual(calls, [])
                self.assertEqual(bytes(machine.mem_read(elog.DATA, 0x1000)), state)
                self.assertEqual(self.diagnostic_record(machine),
                                 (0xA80F01D3, 0, 4, 0x32474944))
                self.assertTrue(all(STACK - 80 <= address < STACK for address, _, _ in writes))
        for options, changed, status in ((dict(fpexc=0), None, 0x85),
                                          ({}, (plog.VM_DATA + 0x64, 7), 0x82),
                                          ({}, (plog.HOOK, 0), 0x84),
                                          (dict(frame=STACK + 8), None, 0x81)):
            with self.subTest(options=options, changed=changed):
                machine, calls, _, _ = self.machine(entry_diagnostics=True)
                if changed:
                    self.put(machine, *changed)
                self.invoke(machine, **options)
                self.assertEqual(calls, [])
                self.assertEqual(self.field(machine, "status"), status)
                self.assertEqual(self.diagnostic_record(machine),
                                 (0xA80F01D3, 0, 4, 0x32474944))


if __name__ == "__main__":
    unittest.main()
