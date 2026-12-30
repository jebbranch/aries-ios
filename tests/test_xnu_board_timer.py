"""Run the CPU0 decrementer callbacks with independent synthetic local MMIO.

These instruction tests establish interval units, bounded failures and ABI
preservation. They cannot establish hardware IRQ delivery or counter frequency.
"""
from collections import deque
from pathlib import Path
import struct
import sys
import unittest

from capstone import Cs, CS_ARCH_ARM, CS_MODE_ARM
from unicorn import Uc, UC_ARCH_ARM, UC_MODE_ARM, UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE
from unicorn.arm_const import *

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from build_kernel_entry_probe import assemble
from test_xnu_exception import clang_path
import board_timer as timer

STACK, RETURN, FAILURE = 0x82000000, 0x82010000, 0x82011000
THREAD, CPU = 0x82100000, 0x82101000
LOCAL, MATCH = 0x0200A028, 0x0200A024
GPRS_SAVED = (UC_ARM_REG_R4, UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_R7,
              UC_ARM_REG_R8, UC_ARM_REG_R9, UC_ARM_REG_R10, UC_ARM_REG_R11)
UNSTABLE = [0, 100] + [300, 200, 100] * 5


class BoardTimerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.clang = clang_path()
        if not cls.clang:
            raise unittest.SkipTest("Clang is not installed")
        cls.page = assemble(cls.clang, {"BOARD_TIMER_FAILURE_ADDRESS": FAILURE},
                            timer.SOURCE, section=timer.SECTION)
        cls.instructions = list(Cs(CS_ARCH_ARM, CS_MODE_ARM).disasm(cls.page[:0x400], timer.VA))

    def word(self, uc, address):
        return struct.unpack("<I", uc.mem_read(address, 4))[0]

    def put(self, uc, address, value):
        uc.mem_write(address, struct.pack("<I", value & 0xFFFFFFFF))

    def field(self, uc, name):
        return self.word(uc, timer.DATA + dict(timer.STATE_FIELDS)[name])

    def machine(self, irq_mask=0, fiq_mask=0, mpidr=0, thread=THREAD, cpu=CPU):
        uc = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        for address, size in ((timer.VA, 0x1000), (timer.DATA, 0x1000),
                              (STACK, 0x4000), (RETURN, 0x2000),
                              (THREAD, 0x2000), (0x0200A000, 0x1000)):
            uc.mem_map(address, size)
        uc.mem_write(timer.VA, self.page)
        uc.reg_write(UC_ARM_REG_CPSR, 0xA80F0113 | irq_mask | fiq_mask)
        uc.reg_write(UC_ARM_REG_SP, STACK + 0x2000)
        uc.reg_write(UC_ARM_REG_LR, RETURN)
        self.put(uc, THREAD + 0x59C, cpu)
        for i, register in enumerate(GPRS_SAVED):
            uc.reg_write(register, 0x12340000 + i * 0x10204)
        for ins in self.instructions:
            if ins.mnemonic != "mrc":
                continue
            value = mpidr if "c0, c0, #5" in ins.op_str else thread
            self.assertIn(ins.op_str, ("p15, #0, r0, c0, c0, #5",
                                       "p15, #0, r0, c13, c0, #4"))
            def cp_read(machine, address, size, supplied):
                machine.reg_write(UC_ARM_REG_R0, supplied)
                machine.reg_write(UC_ARM_REG_PC, address + size)
            uc.hook_add(UC_HOOK_CODE, cp_read, value, begin=ins.address, end=ins.address)
        return uc

    def mmio(self, uc, local=(), match=0, constant_local=None):
        values, reads, writes = deque(local), [], []
        defaults = {MATCH: match}
        if constant_local is not None:
            defaults[LOCAL] = constant_local
        def read(machine, access, address, size, value, data):
            self.assertEqual(size, 4)
            self.assertTrue(machine.reg_read(UC_ARM_REG_CPSR) & 0x80,
                            "timer callback sampled MMIO with IRQs unmasked")
            if address == LOCAL and values:
                supplied = values.popleft()
            else:
                self.assertIn(address, defaults, f"unexpected MMIO read {address:#x}")
                supplied = defaults[address]
            self.put(machine, address, supplied)
            reads.append(address)
        def write(machine, access, address, size, value, data):
            self.assertEqual(size, 4)
            self.assertEqual(address, MATCH, "callback wrote outside local MATCH")
            self.assertTrue(machine.reg_read(UC_ARM_REG_CPSR) & 0x80)
            defaults[address] = value
            writes.append((address, value))
        uc.hook_add(UC_HOOK_MEM_READ, read, begin=0x0200A000, end=0x0200AFFF)
        uc.hook_add(UC_HOOK_MEM_WRITE, write, begin=0x0200A000, end=0x0200AFFF)
        return values, reads, writes

    def invoke(self, uc, entry, value=0):
        uc.reg_write(UC_ARM_REG_R0, value)
        uc.reg_write(UC_ARM_REG_LR, RETURN)
        before = [uc.reg_read(r) for r in GPRS_SAVED]
        old_sp, old_control = uc.reg_read(UC_ARM_REG_SP), uc.reg_read(UC_ARM_REG_CPSR) & 0x1FF
        reached = []
        def stop(machine, address, size, data):
            reached.append(address)
            machine.emu_stop()
        hooks = [uc.hook_add(UC_HOOK_CODE, stop, begin=a, end=a) for a in (RETURN, FAILURE)]
        try:
            uc.emu_start(entry, 0, count=10000)
        finally:
            for hook in hooks:
                uc.hook_del(hook)
        self.assertEqual(len(reached), 1, f"unbounded timer callback at {uc.reg_read(UC_ARM_REG_PC):#x}")
        self.assertEqual([uc.reg_read(r) for r in GPRS_SAVED], before)
        self.assertEqual(uc.reg_read(UC_ARM_REG_SP), old_sp)
        self.assertEqual(uc.reg_read(UC_ARM_REG_CPSR) & 0x1FF, old_control)
        return reached[0]

    def test_set_uses_only_relative_local_match_and_preserves_requested_cpu_word(self):
        for irq in (0, 0x80):
            for fiq in (0, 0x40):
                for logical, raw in ((0, 13), (1, 13), (10, 13), (52, 13),
                                     (53, 14), (399, 100), (400, 100),
                                     (401, 101), (0x7FFFFFFF, 0x20000000),
                                     (0x80000000, 13), (0xFFFFFFFF, 13)):
                    with self.subTest(irq=irq, fiq=fiq, logical=logical):
                        uc = self.machine(irq, fiq)
                        _, reads, writes = self.mmio(uc, [100, 100, 102, 102])
                        self.assertEqual(self.invoke(uc, timer.SET, logical), RETURN)
                        self.assertEqual(writes, [(MATCH, 100 + raw)])
                        self.assertEqual(reads, [LOCAL] * 4)
                        self.assertEqual(self.word(uc, CPU + 0x70), logical)
                        self.assertEqual(self.field(uc, "requested_logical"), logical)
                        self.assertEqual(self.field(uc, "applied_raw_delta"), raw)
                        self.assertEqual(self.field(uc, "armed"), 1)
                        self.assertEqual(self.field(uc, "set_calls"), 1)
                        self.assertEqual(self.field(uc, "error"), 0)

    def test_set_then_get_observes_real_match_in_logical_units_across_raw_wrap(self):
        for irq in (0, 0x80):
            uc = self.machine(irq)
            _, _, writes = self.mmio(uc, [0xFFFFFFF8, 0xFFFFFFF8, 0xFFFFFFFA,
                                          0xFFFFFFFA, 0xFFFFFFFC, 0xFFFFFFFC])
            self.assertEqual(self.invoke(uc, timer.SET, 10), RETURN)
            self.assertEqual(writes, [(MATCH, 5)])
            self.assertEqual(self.invoke(uc, timer.GET), RETURN)
            self.assertEqual(uc.reg_read(UC_ARM_REG_R0), 36)
            self.assertEqual(self.field(uc, "get_local"), 0xFFFFFFFC)
            self.assertEqual(self.field(uc, "get_logical_signed"), 36)

    def test_get_preserves_signed_expiry_and_saturates_logical_overflow(self):
        for raw_difference, expected in ((-3, 0xFFFFFFF4), (0, 0), (1, 4),
                                         (0x1FFFFFFF, 0x7FFFFFFC),
                                         (0x20000000, 0x7FFFFFFF),
                                         (0x20000001, 0x7FFFFFFF),
                                         (-0x20000000, 0x80000000),
                                         (-0x20000001, 0x80000000)):
            with self.subTest(raw_difference=raw_difference):
                uc = self.machine()
                _, _, writes = self.mmio(uc, [100, 100], match=(100 + raw_difference) & 0xFFFFFFFF)
                self.assertEqual(self.invoke(uc, timer.GET), RETURN)
                self.assertEqual(uc.reg_read(UC_ARM_REG_R0), expected)
                self.assertEqual(writes, [])

    def test_late_match_is_retried_with_fresh_local_sample_then_accepted(self):
        uc = self.machine()
        _, _, writes = self.mmio(uc, [100, 100, 200, 200, 201, 201, 202, 202])
        self.assertEqual(self.invoke(uc, timer.SET, 10), RETURN)
        self.assertEqual(writes, [(MATCH, 113), (MATCH, 214)])
        self.assertEqual(self.field(uc, "late_retries"), 1)
        self.assertEqual(self.field(uc, "local_before"), 201)
        self.assertEqual(self.field(uc, "local_after"), 202)
        self.assertEqual(self.field(uc, "armed"), 1)

    def test_repeated_late_matches_fail_after_four_writes_with_masks_restored(self):
        for irq in (0, 0x80):
            uc = self.machine(irq)
            samples = [v for i in range(4) for v in (i * 100, i * 100, i * 100 + 100, i * 100 + 100)]
            _, reads, writes = self.mmio(uc, samples)
            self.assertEqual(self.invoke(uc, timer.SET, 10), FAILURE)
            self.assertEqual(len(writes), 4)
            self.assertEqual(len(reads), 16)
            self.assertEqual(self.field(uc, "late_retries"), 4)
            self.assertEqual(self.field(uc, "error"), 4)
            self.assertEqual(self.field(uc, "armed"), 0)

    def test_unstable_local_count_fails_finitely_in_get_and_both_set_reads(self):
        for irq in (0, 0x80):
            for entry, samples, writes_expected in ((timer.GET, UNSTABLE, 0),
                                                    (timer.SET, UNSTABLE, 0),
                                                    (timer.SET, [100, 100] + UNSTABLE, 1)):
                with self.subTest(irq=irq, entry=entry, after_write=writes_expected):
                    uc = self.machine(irq)
                    _, reads, writes = self.mmio(uc, samples)
                    self.assertEqual(self.invoke(uc, entry, 100), FAILURE)
                    self.assertEqual(self.field(uc, "error"), 2)
                    self.assertEqual(reads.count(LOCAL), 17 + writes_expected * 2)
                    self.assertEqual(len(writes), writes_expected)

    def test_non_cpu0_and_invalid_cpu_data_fail_before_mmio(self):
        cases = ((dict(mpidr=1), timer.GET, 1), (dict(mpidr=1), timer.SET, 1),
                 (dict(thread=0), timer.SET, 3), (dict(thread=THREAD + 1), timer.SET, 3),
                 (dict(thread=0x83000000), timer.SET, 3),
                 (dict(cpu=0), timer.SET, 3), (dict(cpu=CPU + 1), timer.SET, 3),
                 (dict(cpu=0x83000000), timer.SET, 3))
        for options, entry, expected in cases:
            with self.subTest(options=options, entry=entry):
                uc = self.machine(**options)
                _, reads, writes = self.mmio(uc)
                self.assertEqual(self.invoke(uc, entry), FAILURE)
                self.assertEqual(self.field(uc, "error"), expected)
                self.assertEqual(reads, [])
                self.assertEqual(writes, [])
                self.assertEqual(self.word(uc, CPU + 0x70), 0)

    def test_patch_guards_all_six_source_fields_and_uses_original_installer(self):
        size = timer.RTCLOCK_DATA + 0x38 - 0x80001000
        payload = bytearray(size)
        struct.pack_into("<I", payload, timer.RTCLOCK_POINTER - 0x80001000, timer.RTCLOCK_DATA)
        patched, plan = timer.patch_source_table(bytes(payload))
        self.assertEqual(len(plan), 6)
        self.assertEqual(len(patched), len(payload))
        self.assertEqual(struct.unpack_from("<6I", patched, timer.RTCLOCK_DATA + 0x20 - 0x80001000),
                         (0, 0x813F4700, timer.GET, timer.SET, 0, 0))
        for index in range(6):
            corrupt = bytearray(payload)
            struct.pack_into("<I", corrupt, timer.RTCLOCK_DATA + 0x20 + 4 * index - 0x80001000, 1)
            with self.subTest(index=index), self.assertRaises(ValueError):
                timer.patch_source_table(bytes(corrupt))
        with self.assertRaises(ValueError):
            timer.patch_source_table(b"")
        payload[timer.RTCLOCK_POINTER - 0x80001000] ^= 1
        with self.assertRaises(ValueError):
            timer.patch_source_table(bytes(payload))

    def test_page_metadata_pins_abi_failure_sink_and_reserved_scratch(self):
        manifest = timer.manifest(self.page)
        self.assertEqual(manifest["failure_sink_va"], hex(FAILURE))
        self.assertEqual(manifest["set_attempt_limit"], 4)
        self.assertEqual(dict(timer.STATE_FIELDS)["armed"], 0xEC)
        for offset in (0xF00, 0xF20, 0xF2C):
            corrupt = bytearray(self.page)
            corrupt[offset] ^= 1
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                timer.manifest(bytes(corrupt))


if __name__ == "__main__":
    unittest.main()
