"""Firmware-free control-page gates and native-argument ABI checks.

The original formatter and screen entry points are mocked here. The separate
fixed-firmware audit executes the natural panic, formatter and raster path.
Only INIT is also executed directly to check the live scratch-page boundary.
"""
from pathlib import Path
import struct
import sys
import unittest

try:
    from capstone import Cs, CS_ARCH_ARM, CS_MODE_ARM
    from unicorn import Uc, UC_ARCH_ARM, UC_MODE_ARM, UC_HOOK_CODE, UC_HOOK_MEM_WRITE
    from unicorn.arm_const import *
    EMULATION = True
except ImportError:
    EMULATION = False

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import early_log as elog
import panic_log as plog
from build_kernel_entry_probe import assemble
from test_xnu_exception import clang_path

RETURN = 0x82010000
STACK = plog.FRAME
FB, FB_BYTES = 0x90000000, 0x2A3000
LOG_MAGIC = 0x31474F4C


@unittest.skipUnless(EMULATION, "capstone/unicorn are not installed")
class PanicLogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.clang = clang_path()
        if not cls.clang:
            raise unittest.SkipTest("Clang is not installed")
        # assemble rejects relocations and requires an exact 4 KiB section.
        cls.page = assemble(cls.clang, {}, plog.SOURCE, section=plog.SECTION)
        cls.elog_page = assemble(cls.clang, {"XNU_PANIC_LOG": 1},
                                 elog.SOURCE, section=elog.SECTION)
        cls.instructions = list(Cs(CS_ARCH_ARM, CS_MODE_ARM).disasm(cls.page[:0x800], plog.VA))
        cls.log_instructions = list(Cs(CS_ARCH_ARM, CS_MODE_ARM).disasm(cls.elog_page[:0x980], elog.VA))
        cls.gprs = [globals()[f"UC_ARM_REG_R{i}"] for i in range(13)]

    def word(self, uc, address):
        return struct.unpack("<I", uc.mem_read(address, 4))[0]

    def put(self, uc, address, value):
        uc.mem_write(address, struct.pack("<I", value))

    def field(self, uc, name):
        return self.word(uc, plog.STATE + dict(plog.STATE_FIELDS)[name])

    def log_field(self, uc, name):
        return self.word(uc, elog.DATA + dict(elog.STATE_FIELDS)[name])

    def cstring(self, uc, address):
        return bytes(uc.mem_read(address, 128)).split(b"\0", 1)[0].decode("ascii")

    def machine(self, mpidr=0, real_init=False, fail=None):
        uc = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        for address, length in ((plog.VA, 0x1000), (elog.VA, 0x1000),
                                (elog.DATA, 0x1000), (FB, 0x300000),
                                (RETURN, 0x1000), (0x80030000, 0x2000)):
            uc.mem_map(address, length)
        uc.mem_write(plog.VA, self.page)
        uc.mem_write(elog.VA, self.elog_page)
        uc.mem_write(FB, bytes([0x5A]) * FB_BYTES)
        # r12/lr temporary pair, then r0-r12 and LR, matching save_panic.
        frame = [0x800000B3, 0x13572468, plog.FORMAT, 0, 1]
        frame += [0x11220000 + n for n in range(8)]
        frame += [0x33445566, 0x778899AA, plog.CALLER_LR]
        uc.mem_write(plog.FRAME, struct.pack("<16I", *frame))
        record = [1, 4, plog.PANIC_PC, plog.CALLER_LR, frame[0]] + [0] * 7
        record += [plog.FORMAT, 0, 1]
        uc.mem_write(plog.RECORD, struct.pack("<15I", *record))
        calls, writes, native = [], [], []
        for ins in self.instructions + self.log_instructions:
            if ins.mnemonic == "mrc":
                target = globals()["UC_ARM_REG_" + ins.op_str.split(",")[2].strip().upper()]
                def cp(machine, address, size, register):
                    machine.reg_write(register, mpidr)
                    machine.reg_write(UC_ARM_REG_PC, address + size)
                uc.hook_add(UC_HOOK_CODE, cp, target, begin=ins.address, end=ins.address)

        def ret(machine):
            machine.reg_write(UC_ARM_REG_PC, machine.reg_read(UC_ARM_REG_LR))

        def account(machine, text):
            for character in text:
                self.put(machine, elog.DATA + 0x10, self.log_field(machine, "accepted_characters") + 1)
                if character == "\n":
                    self.put(machine, elog.DATA + 0x14, self.log_field(machine, "newlines") + 1)
                    self.put(machine, elog.DATA + 0x18, self.log_field(machine, "refreshes") + 1)
                    self.put(machine, elog.DATA + 8, self.log_field(machine, "row") + 1)
                    self.put(machine, elog.DATA + 0xC, 0)
                else:
                    self.put(machine, elog.DATA + 0xC, self.log_field(machine, "column") + 1)

        def init(machine, address, size, data):
            calls.append("init")
            if not real_init:
                machine.mem_write(elog.DATA, bytes(0x1000))
                self.put(machine, elog.DATA, 0 if fail == "init" else LOG_MAGIC)
                ret(machine)
        uc.hook_add(UC_HOOK_CODE, init, begin=elog.INIT, end=elog.INIT)

        def emit(machine, address, size, data):
            text = self.cstring(machine, machine.reg_read(UC_ARM_REG_R0))
            calls.append(text)
            self.assertIn(text, (plog.LABEL, plog.DONE_LABEL))
            if text == plog.DONE_LABEL:
                self.assertEqual(self.field(machine, "formatter_returned"), 1)
                self.assertEqual(self.field(machine, "status"), 2)
                self.assertEqual(self.log_field(machine, "row"), plog.FIRST_ROW + 2)
            account(machine, text)
            if fail == "label" and text == plog.LABEL:
                self.put(machine, elog.DATA + 0x10, 38)
            ret(machine)
        uc.hook_add(UC_HOOK_CODE, emit, begin=elog.EMIT, end=elog.EMIT)

        def formatter(machine, address, size, data):
            calls.append("native formatter")
            regs = [machine.reg_read(r) for r in self.gprs[:4]]
            self.assertEqual(regs[0], self.word(machine, plog.FRAME + 8))
            self.assertEqual(regs[2:], [elog.HOOK | 1, 16])
            self.assertEqual(machine.reg_read(UC_ARM_REG_SP) & 7, 0)
            self.assertEqual(regs[1], machine.reg_read(UC_ARM_REG_SP))
            self.assertEqual(self.word(machine, regs[1]), regs[1] + 8)
            args = struct.unpack("<II", machine.mem_read(self.word(machine, regs[1]), 8))
            self.assertEqual(args, tuple(self.word(machine, plog.FRAME + offset) for offset in (12, 16)))
            self.assertEqual(args, plog.EXPECTED_ARGS)
            self.assertEqual(self.field(machine, "busy"), 1)
            self.assertEqual(self.field(machine, "accepted"), 1)
            native.append((regs[0], args, machine.reg_read(UC_ARM_REG_SP)))
            account(machine, plog.EXPECTED_TEXT)
            if fail == "panic":
                self.put(machine, elog.DATA + 0x10, 89)
            # Exercise the control page's own context preservation across an
            # AAPCS callee which changes caller-saved GPRs and NZCV flags.
            for register in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2,
                             UC_ARM_REG_R3, UC_ARM_REG_R12):
                machine.reg_write(register, 0xCAFE1234)
            machine.reg_write(UC_ARM_REG_CPSR, machine.reg_read(UC_ARM_REG_CPSR) ^ 0xF0000000)
            ret(machine)
        uc.hook_add(UC_HOOK_CODE, formatter, begin=plog.FORMATTER & ~1, end=plog.FORMATTER & ~1)

        def putc(machine, address, size, data):
            self.assertEqual(machine.reg_read(UC_ARM_REG_R0), 10)
            calls.append("panic newline")
            account(machine, "\n")
            ret(machine)
        uc.hook_add(UC_HOOK_CODE, putc, begin=elog.PUTC, end=elog.PUTC)

        def flush(machine, address, size, data):
            calls.append("flush")
            self.put(machine, elog.DATA + 0x18, self.log_field(machine, "refreshes") + 1)
            if fail in ("newlines", "refreshes", "characters", "row", "column", "busy"):
                offset = {"newlines": 0x14, "refreshes": 0x18, "characters": 0x10,
                          "row": 8, "column": 0xC, "busy": 4}[fail]
                self.put(machine, elog.DATA + offset, 0xBAD)
            ret(machine)
        uc.hook_add(UC_HOOK_CODE, flush, begin=elog.FLUSH, end=elog.FLUSH)
        uc.hook_add(UC_HOOK_CODE, lambda m, a, s, d: m.emu_stop(), begin=RETURN, end=RETURN)
        uc.hook_add(UC_HOOK_MEM_WRITE, lambda m, a, p, n, v, d: writes.append((p, n, v)))
        return uc, calls, writes, native

    def invoke(self, uc, frame=plog.FRAME, kind=4, cpsr=0xA80F0193):
        uc.reg_write(UC_ARM_REG_CPSR, cpsr)
        uc.reg_write(UC_ARM_REG_SP, STACK)
        for index, register in enumerate(self.gprs):
            uc.reg_write(register, 0x12A30000 + index * 0x10304)
        uc.reg_write(UC_ARM_REG_R0, frame)
        uc.reg_write(UC_ARM_REG_R1, kind)
        uc.reg_write(UC_ARM_REG_LR, RETURN)
        before = [uc.reg_read(r) for r in self.gprs]
        before_cpsr = uc.reg_read(UC_ARM_REG_CPSR)
        uc.emu_start(plog.ENTRY, RETURN, count=4000000)
        self.assertEqual(uc.reg_read(UC_ARM_REG_PC), RETURN)
        self.assertEqual([uc.reg_read(r) for r in self.gprs], before)
        self.assertEqual(uc.reg_read(UC_ARM_REG_CPSR), before_cpsr)
        self.assertEqual(uc.reg_read(UC_ARM_REG_SP), STACK)
        self.assertEqual(uc.reg_read(UC_ARM_REG_LR), RETURN)

    def assert_rejected(self, uc, calls, writes):
        self.invoke(uc)
        self.assertEqual(calls, [])
        self.assertTrue(all(STACK - 64 <= address < STACK for address, _, _ in writes))

    def test_manifest_checks_page_labels_and_pinned_source(self):
        manifest = plog.manifest(self.page)
        self.assertEqual(manifest["expected_total_characters"],
                         len(plog.LABEL + plog.EXPECTED_TEXT + "\n" + plog.DONE_LABEL))
        for offset in (0x800, 0x840, 0xC00, 0xF00):
            changed = bytearray(self.page)
            changed[offset] ^= 1
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                plog.manifest(bytes(changed))
        with self.assertRaises(ValueError):
            plog.manifest(self.page[:-1])
        base = 0x80001000
        flat = bytearray(plog.FORMAT - base + len(plog.FORMAT_BYTES))
        flat[plog.FORMAT - base:] = plog.FORMAT_BYTES
        start = plog.CALL_SITE - base
        flat[start:start + len(plog.CALL_SITE_BYTES)] = plog.CALL_SITE_BYTES
        plog.validate_source(bytes(flat))
        for offset in (plog.FORMAT - base, start):
            changed = bytearray(flat)
            changed[offset] ^= 1
            with self.subTest(source_offset=offset), self.assertRaises(ValueError):
                plog.validate_source(bytes(changed))

    def test_success_packages_captured_arguments_and_proves_formatter_return(self):
        uc, calls, writes, native = self.machine()
        frame = bytes(uc.mem_read(plog.FRAME, 64))
        record = bytes(uc.mem_read(plog.RECORD, 60))
        self.invoke(uc)
        self.assertEqual(calls, ["init", plog.LABEL, "native formatter", "panic newline", plog.DONE_LABEL, "flush"])
        self.assertEqual(len(native), 1)
        self.assertEqual(bytes(uc.mem_read(plog.FRAME, 64)), frame)
        self.assertEqual(bytes(uc.mem_read(plog.RECORD, 60)), record)
        self.assertEqual({name: self.field(uc, name) for name in
                          ("magic", "busy", "status", "format", "arg1", "arg2", "formatter_returned",
                           "accepted", "source_frame", "source_kind", "characters_before", "characters_after",
                           "newlines", "refreshes")},
                         dict(magic=plog.MAGIC, busy=0, status=3, format=plog.FORMAT, arg1=0, arg2=1,
                              formatter_returned=1, accepted=1, source_frame=plog.FRAME, source_kind=4,
                              characters_before=39, characters_after=90, newlines=3, refreshes=4))
        self.assertFalse(any(address < 0x10000000 for address, _, _ in writes))

    def test_kind_mode_cpu_and_arbitrary_frame_are_rejected_before_reads(self):
        for options in (dict(kind=3), dict(frame=0xDEADBEEF), dict(cpsr=0xA80F0113),
                        dict(cpsr=0xA80F0192)):
            with self.subTest(options=options):
                uc, calls, writes, _ = self.machine()
                self.invoke(uc, **options)
                self.assertEqual(calls, [])
                self.assertTrue(all(STACK - 64 <= address < STACK for address, _, _ in writes))
        uc, calls, writes, _ = self.machine(mpidr=1)
        self.assert_rejected(uc, calls, writes)

    def test_each_capture_field_mismatch_is_rejected(self):
        for address in (plog.RECORD, plog.RECORD + 4, plog.RECORD + 8, plog.RECORD + 12,
                        plog.RECORD + 16, plog.RECORD + 48, plog.RECORD + 52, plog.RECORD + 56,
                        plog.FRAME, plog.FRAME + 8, plog.FRAME + 12, plog.FRAME + 16, plog.FRAME + 60):
            with self.subTest(address=hex(address)):
                uc, calls, writes, _ = self.machine()
                self.put(uc, address, self.word(uc, address) ^ 1)
                self.assert_rejected(uc, calls, writes)
        # Matching frame/record must still satisfy the fixed-mode and argument
        # gates; equality alone must never authorize a new panic shape.
        for frame_offset, record_offset, value in ((0, 16, 0x80000093),
                                                   (12, 52, 2), (16, 56, 3)):
            with self.subTest(frame_offset=frame_offset):
                uc, calls, writes, _ = self.machine()
                self.put(uc, plog.FRAME + frame_offset, value)
                self.put(uc, plog.RECORD + record_offset, value)
                self.assert_rejected(uc, calls, writes)

    def test_existing_busy_or_accepted_state_is_rejected_and_success_is_one_shot(self):
        for offset in (4, 0x1C):
            uc, calls, writes, _ = self.machine()
            self.put(uc, plog.STATE, plog.MAGIC)
            self.put(uc, plog.STATE + offset, 1)
            self.assert_rejected(uc, calls, writes)
        uc, calls, writes, _ = self.machine()
        self.invoke(uc)
        calls.clear()
        writes.clear()
        self.assert_rejected(uc, calls, writes)

    def test_counter_failures_unlock_and_never_print_premature_completion(self):
        for fail, status, returned in (("label", 0x82, 0), ("panic", 0x83, 1),
                                      ("newlines", 0x84, 1), ("refreshes", 0x84, 1),
                                      ("characters", 0x84, 1), ("row", 0x84, 1),
                                      ("column", 0x84, 1), ("busy", 0x84, 1)):
            with self.subTest(fail=fail):
                uc, calls, _, _ = self.machine(fail=fail)
                self.invoke(uc)
                self.assertEqual(self.field(uc, "status"), status)
                self.assertEqual(self.field(uc, "busy"), 0)
                self.assertEqual(self.field(uc, "accepted"), 1)
                self.assertEqual(self.field(uc, "formatter_returned"), returned)
                self.assertEqual(plog.DONE_LABEL in calls, status == 0x84)

    def test_failed_initialization_returns_before_native_formatter(self):
        uc, calls, _, native = self.machine(fail="init")
        self.invoke(uc)
        self.assertEqual(calls, ["init"])
        self.assertEqual(native, [])

    def test_real_init_preserves_capture_record_frame_and_live_scratch_page(self):
        uc, calls, _, _ = self.machine(real_init=True)
        frame = bytes(uc.mem_read(plog.FRAME, 64))
        record = bytes(uc.mem_read(plog.RECORD, 60))
        sentinel = bytes(uc.mem_read(0x902A2400, 0x200))
        self.invoke(uc)
        self.assertEqual(self.field(uc, "status"), 3)
        self.assertEqual(bytes(uc.mem_read(FB, 0x2A2000)), bytes(0x2A2000))
        self.assertEqual(bytes(uc.mem_read(plog.FRAME, 64)), frame)
        self.assertEqual(bytes(uc.mem_read(plog.RECORD, 60)), record)
        self.assertEqual(bytes(uc.mem_read(0x902A2400, 0x200)), sentinel)
        self.assertIn(plog.DONE_LABEL, calls)


if __name__ == "__main__":
    unittest.main()
