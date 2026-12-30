"""Execute the bounded DGT provider with synthetic timer MMIO responses.

These firmware-free instruction tests check arithmetic, ABI, retry bounds and
failure reporting. They do not establish real DGT access, its oscillator rate,
physical page ownership, interrupt handling, SMP or sleep/resume behavior.
"""

from collections import deque
import hashlib
from pathlib import Path
import struct
import sys
import unittest

from capstone import CS_ARCH_ARM, CS_MODE_ARM, CS_MODE_LITTLE_ENDIAN, Cs

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from build_kernel_entry_probe import assemble
from test_xnu_exception import clang_path
import build_kernel_mmu_probe as probe
import dgt_clock_provider as provider

try:
    from unicorn import (Uc, UC_ARCH_ARM, UC_MODE_ARM, UC_HOOK_CODE,
                         UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_PROT_READ, UC_PROT_EXEC)
    from unicorn.arm_const import (UC_ARM_REG_CPSR, UC_ARM_REG_SP, UC_ARM_REG_LR,
                                   UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1,
                                   UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_R4,
                                   UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_R7,
                                   UC_ARM_REG_R8, UC_ARM_REG_R9, UC_ARM_REG_R10,
                                   UC_ARM_REG_R11, UC_ARM_REG_R12)
except ImportError:
    Uc = None

SOURCE = ROOT / "shim" / "aries_xnu_dgt_provider.S"
CODE = 0x813F4000
SCRATCH = 0x902A2000
STACK = 0x82000000
RETURN = 0x82010000
THREAD = 0x82100000
CPU = 0x82101000
TIMER = 0x02000000
LOCAL_COUNT = 0x0200A028
GLOBAL_COUNT = 0x0208A028
STATUS = 0x0200A088
ENABLE = 0x0200A02C
DIVIDER = 0x0200A034
WAIT_STATUS = CODE + 0x600
CLOCKREAD = CODE + 0x700
STABLE_READ = CODE + 0x800
REPORT = CODE + 0xA00
FIELDS = {
    "stage": 0, "error": 4, "status": 8, "enable": 0xC, "divider": 0x10,
    "last_raw": 0x14, "accum_lo": 0x18, "accum_hi": 0x1C,
    "raw_a": 0x20, "raw_b": 0x24, "tick_a_lo": 0x28, "tick_a_hi": 0x2C,
    "tick_b_lo": 0x30, "tick_b_hi": 0x34, "local_a": 0x38, "local_b": 0x3C,
    "sec_divisor": 0x40, "usec_divisor": 0x44, "ns_numerator": 0x48,
    "ns_denominator": 0x4C, "micro_seconds": 0x50, "micro_usecs": 0x54,
    "helper_return": 0x58, "callback_count": 0x5C,
}
MASK64 = (1 << 64) - 1


@unittest.skipUnless(Uc, "install unicorn==2.1.4 from requirements-ci.txt")
class DgtProviderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.clang = clang_path()
        if not cls.clang:
            raise unittest.SkipTest("Clang is not installed")
        cls.page = assemble(cls.clang, {}, SOURCE, section=b".text.aries_xnu_dgt")
        cls.decoder = Cs(CS_ARCH_ARM, CS_MODE_ARM | CS_MODE_LITTLE_ENDIAN)

    def word(self, uc, field):
        return struct.unpack("<I", uc.mem_read(SCRATCH + FIELDS[field], 4))[0]

    def set_word(self, uc, field, value):
        uc.mem_write(SCRATCH + FIELDS[field], struct.pack("<I", value & 0xFFFFFFFF))

    def machine(self):
        uc = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        for address, size in ((CODE, 0x1000), (SCRATCH, 0x1000), (STACK, 0x2000),
                              (RETURN, 0x1000), (THREAD, 0x2000), (TIMER, 0x100000)):
            uc.mem_map(address, size)
        uc.mem_write(CODE, self.page)
        uc.reg_write(UC_ARM_REG_CPSR, 0x600001D3)
        uc.reg_write(UC_ARM_REG_SP, STACK + 0x1000)
        uc.reg_write(UC_ARM_REG_LR, RETURN)
        uc.mem_write(THREAD + 0x59C, struct.pack("<I", CPU))
        return uc

    def scripted_mmio(self, uc, values=None, defaults=None):
        """Supply each volatile LDR independently, without replacing ARM code."""
        queues = {address: deque(items) for address, items in (values or {}).items()}
        defaults = dict(defaults or {})
        reads, writes = [], []

        def read(machine, access, address, size, value, data):
            self.assertEqual(size, 4)
            if address in queues:
                self.assertTrue(queues[address], f"unexpected extra MMIO read at {address:#x}")
                supplied = queues[address].popleft()
            else:
                self.assertIn(address, defaults, f"unscripted MMIO read at {address:#x}")
                supplied = defaults[address]
            machine.mem_write(address, struct.pack("<I", supplied & 0xFFFFFFFF))
            reads.append((address, supplied & 0xFFFFFFFF))

        def write(machine, access, address, size, value, data):
            self.assertEqual(size, 4)
            writes.append((address, value & 0xFFFFFFFF))
            defaults[address] = value & 0xFFFFFFFF

        uc.hook_add(UC_HOOK_MEM_READ, read, begin=TIMER, end=TIMER + 0xFFFFF)
        uc.hook_add(UC_HOOK_MEM_WRITE, write, begin=TIMER, end=TIMER + 0xFFFFF)
        return dict(queues=queues, reads=reads, writes=writes)

    def invoke(self, uc, entry, limit=500_000, extra_stops=()):
        """Stop at a real return or the provider's diagnostic report entry."""
        stopped = []

        def stop(machine, address, size, data):
            stopped.append(address)
            machine.emu_stop()

        hooks = [uc.hook_add(UC_HOOK_CODE, stop, begin=address, end=address)
                 for address in (RETURN, REPORT, *extra_stops)]
        try:
            uc.emu_start(entry, 0, count=limit)
        finally:
            for hook in hooks:
                uc.hook_del(hook)
        self.assertEqual(len(stopped), 1,
                         f"provider failed to reach its finite boundary: PC={uc.reg_read(UC_ARM_REG_PC):#x}")
        return stopped[0]

    def setup_context(self, uc, mpidr=0, thread=THREAD):
        """Model only the pinned call-site state and CPU identification reads."""
        uc.mem_map(0x80000000, 0x600000)
        uc.reg_write(UC_ARM_REG_R2, 0x80456A80)
        instructions = list(self.decoder.disasm(self.page[:0x400], CODE))
        cp15 = [item for item in instructions if item.mnemonic == "mrc"]
        self.assertEqual([item.op_str for item in cp15],
                         ["p15, #0, r0, c0, c0, #5", "p15, #0, r0, c13, c0, #4"])

        def read(machine, address, size, value):
            machine.reg_write(UC_ARM_REG_R0, value)
            machine.reg_write(UC_ARM_REG_PC, address + size)

        hooks = [uc.hook_add(UC_HOOK_CODE, read, value, begin=item.address, end=item.address)
                 for item, value in zip(cp15, (mpidr, thread))]
        return hooks

    def fake_absolute_dispatch(self, uc):
        """Synthetic call boundary; real kernel dispatch is audited separately."""
        calls = []

        def dispatch(machine, address, size, data):
            pointer = struct.unpack("<I", machine.mem_read(THREAD + 0x59C, 4))[0]
            callback = struct.unpack("<I", machine.mem_read(pointer + 0x80, 4))[0]
            self.assertEqual(pointer, CPU)
            self.assertEqual(callback, CLOCKREAD)
            calls.append(callback)
            machine.reg_write(UC_ARM_REG_CPSR, machine.reg_read(UC_ARM_REG_CPSR) & ~0x20)
            machine.reg_write(UC_ARM_REG_PC, callback)

        uc.hook_add(UC_HOOK_CODE, dispatch, begin=0x800DEA20, end=0x800DEA20)
        return calls

    def test_status_wait_has_finite_busy_failure_and_preserves_last_status(self):
        for supplied, expected, reads in (([0], 0, 1), ([4, 0], 0, 2)):
            with self.subTest(supplied=supplied):
                uc = self.machine()
                uc.reg_write(UC_ARM_REG_R4, SCRATCH)
                uc.reg_write(UC_ARM_REG_R5, 0x0200A000)
                trace = self.scripted_mmio(uc, {STATUS: supplied})
                self.assertEqual(self.invoke(uc, WAIT_STATUS), RETURN)
                self.assertEqual(uc.reg_read(UC_ARM_REG_R0), expected)
                self.assertEqual(len(trace["reads"]), reads)
                self.assertEqual(self.word(uc, "status"), supplied[-1])
        uc = self.machine()
        uc.reg_write(UC_ARM_REG_R4, SCRATCH)
        uc.reg_write(UC_ARM_REG_R5, 0x0200A000)
        trace = self.scripted_mmio(uc, defaults={STATUS: 4})
        self.assertEqual(self.invoke(uc, WAIT_STATUS), RETURN)
        self.assertEqual(uc.reg_read(UC_ARM_REG_R0), 1)
        self.assertEqual(len(trace["reads"]), 65536)
        self.assertEqual(self.word(uc, "status"), 4)
        self.assertEqual(trace["writes"], [])

    def test_setup_configures_only_local_dgt_and_installs_matching_logical_unit(self):
        uc = self.machine()
        self.setup_context(uc)
        preserved = (UC_ARM_REG_R1, UC_ARM_REG_R3, UC_ARM_REG_R4, UC_ARM_REG_R5,
                     UC_ARM_REG_R6, UC_ARM_REG_R7, UC_ARM_REG_R8, UC_ARM_REG_R9,
                     UC_ARM_REG_R10, UC_ARM_REG_R11, UC_ARM_REG_R12, UC_ARM_REG_LR)
        original = tuple(0x12340000 + index * 0x10204 for index in range(len(preserved)))
        for register, value in zip(preserved, original):
            uc.reg_write(register, value)
        calls = self.fake_absolute_dispatch(uc)
        trace = self.scripted_mmio(
            uc, {GLOBAL_COUNT: [100, 100, 110, 110, 150, 150], LOCAL_COUNT: [111, 151]},
            {STATUS: 0})
        old_sp = uc.reg_read(UC_ARM_REG_SP)
        old_flags = uc.reg_read(UC_ARM_REG_CPSR) & 0xF8000000
        self.assertEqual(self.invoke(uc, CODE, limit=1_000_000,
                                     extra_stops=(0x800D641A,)), 0x800D641A)
        self.assertEqual(self.word(uc, "stage"), 4)
        self.assertEqual(self.word(uc, "error"), 0)
        self.assertEqual(trace["writes"], [(ENABLE, 0), (DIVIDER, 3),
                                           (0x0200A030, 0), (0x0200A024, 0xFFFFFFFF),
                                           (ENABLE, 1)])
        self.assertEqual(calls, [CLOCKREAD, CLOCKREAD])
        self.assertEqual(self.word(uc, "callback_count"), 2)
        self.assertEqual(self.word(uc, "raw_a"), 110)
        self.assertEqual(self.word(uc, "raw_b"), 150)
        self.assertEqual((self.word(uc, "tick_a_hi") << 32) | self.word(uc, "tick_a_lo"), 40)
        self.assertEqual((self.word(uc, "tick_b_hi") << 32) | self.word(uc, "tick_b_lo"), 200)
        self.assertEqual(struct.unpack("<I", uc.mem_read(CPU + 0x80, 4))[0], CLOCKREAD)
        self.assertEqual(struct.unpack("<I", uc.mem_read(0x80456AA4, 4))[0], 27000000)
        self.assertEqual(uc.reg_read(UC_ARM_REG_R0), 27000000)
        self.assertEqual(uc.reg_read(UC_ARM_REG_R2), 0x80456A80)
        self.assertEqual(uc.reg_read(UC_ARM_REG_SP), old_sp)
        self.assertEqual(struct.unpack("<I", uc.mem_read(old_sp + 0x34, 4))[0], 27000000)
        self.assertEqual(uc.reg_read(UC_ARM_REG_CPSR) & 0xF8000000, old_flags)
        self.assertEqual(tuple(uc.reg_read(register) for register in preserved), original)

    def test_setup_requires_actual_a_i_masks_but_does_not_require_f_mask(self):
        instructions = list(self.decoder.disasm(self.page[:0x400], CODE))
        cpsid = next(item.address for item in instructions if item.mnemonic == "cpsid")
        mpidr_read = next(item.address for item in instructions if item.mnemonic == "mrc")
        # Model the observed post-CPSID state independently of Unicorn's
        # privilege model. Hardware control of F is deliberately not asserted.
        for masks in (0, 0x80, 0x100, 0x180, 0x1C0):
            with self.subTest(actual_masks=hex(masks)):
                uc = self.machine()
                self.setup_context(uc)

                def post_cpsid(machine, address, size, data):
                    machine.reg_write(UC_ARM_REG_CPSR, 0x60000013 | masks)
                    machine.reg_write(UC_ARM_REG_PC, address + size)

                uc.hook_add(UC_HOOK_CODE, post_cpsid, begin=cpsid, end=cpsid)
                trace = self.scripted_mmio(uc)
                accepted = masks & 0x180 == 0x180
                expected_stop = mpidr_read if accepted else REPORT
                self.assertEqual(self.invoke(uc, CODE, extra_stops=(mpidr_read,)), expected_stop)
                self.assertEqual(self.word(uc, "error"), 0 if accepted else 13)
                self.assertEqual(self.word(uc, "stage"), 1)
                self.assertEqual(trace["reads"], [])
                self.assertEqual(trace["writes"], [])

    def finish_context(self, seconds, usecs, ticks, reads=3, conversion=(27000000, 27, 1000, 27)):
        """Synthetic consumer result; real microtime executes in image replay."""
        self.assertEqual(ticks & 3, 0)
        uc = self.machine()
        uc.mem_map(0x80000000, 0x600000)
        uc.mem_write(0x803D20B4, struct.pack("<I", 0x803EA2B8))
        uc.mem_write(0x803EA2B8, struct.pack("<4I", *conversion))
        self.set_word(uc, "accum_lo", ticks // 4)
        self.set_word(uc, "accum_hi", (ticks // 4) >> 32)
        self.set_word(uc, "callback_count", reads)
        calls = []

        def consumer(machine, address, size, data):
            calls.append(address)
            self.assertEqual(machine.reg_read(UC_ARM_REG_R0), SCRATCH + 0x50)
            self.assertEqual(machine.reg_read(UC_ARM_REG_R1), SCRATCH + 0x54)
            machine.mem_write(SCRATCH + 0x50, struct.pack("<2I", seconds, usecs))
            machine.reg_write(UC_ARM_REG_CPSR, machine.reg_read(UC_ARM_REG_CPSR) & ~0x20)
            machine.reg_write(UC_ARM_REG_PC, machine.reg_read(UC_ARM_REG_LR))

        uc.hook_add(UC_HOOK_CODE, consumer, begin=0x800DEA24, end=0x800DEA24)
        return uc, calls

    def test_finish_accepts_u64_microtime_reconstruction_with_sub_usec_remainder(self):
        for seconds, usecs, remainder in ((1, 0, 0), (1, 2, 26), (1000, 999999, 3)):
            with self.subTest(seconds=seconds, usecs=usecs, remainder=remainder):
                ticks = seconds * 27000000 + usecs * 27 + remainder
                uc, calls = self.finish_context(seconds, usecs, ticks)
                self.assertEqual(self.invoke(uc, CODE + 0x400), REPORT)
                self.assertEqual(self.word(uc, "error"), 0)
                self.assertEqual(self.word(uc, "stage"), 6)
                self.assertEqual(self.word(uc, "helper_return"), 0x800D6424)
                self.assertEqual(calls, [0x800DEA24])

    def test_vm_continuation_restores_call_site_before_replaying_mov_pair(self):
        page = assemble(self.clang, {"XNU_VM_BOOTSTRAP": 1}, SOURCE,
                        section=b".text.aries_xnu_dgt")
        uc, calls = self.finish_context(1, 2, 27000080)
        uc.mem_write(CODE, page)
        preserved = (UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3,
                     UC_ARM_REG_R4, UC_ARM_REG_R5, UC_ARM_REG_R6,
                     UC_ARM_REG_R7, UC_ARM_REG_R8, UC_ARM_REG_R9,
                     UC_ARM_REG_R10, UC_ARM_REG_R11, UC_ARM_REG_R12,
                     UC_ARM_REG_LR, UC_ARM_REG_SP)
        for index, register in enumerate(preserved[:-1]):
            uc.reg_write(register, 0x12340000 + index * 0x10204)
        original = tuple(uc.reg_read(register) for register in preserved)
        uc.reg_write(UC_ARM_REG_CPSR, 0x68000193)
        self.assertEqual(self.invoke(uc, CODE + 0x400,
                                     extra_stops=(0x800D642C,)), 0x800D642C)
        self.assertEqual(self.word(uc, "stage"), 6)
        self.assertEqual(self.word(uc, "error"), 0)
        self.assertEqual(calls, [0x800DEA24])
        self.assertEqual(tuple(uc.reg_read(register) for register in preserved), original)
        self.assertEqual(uc.reg_read(UC_ARM_REG_R0), 0x002BCB0A)
        self.assertEqual(uc.reg_read(UC_ARM_REG_CPSR), 0x680001B3)

    def test_vm_continuation_never_resumes_after_failed_consumer(self):
        page = assemble(self.clang, {"XNU_VM_BOOTSTRAP": 1}, SOURCE,
                        section=b".text.aries_xnu_dgt")
        uc, _ = self.finish_context(1, 0, 27000028)
        uc.mem_write(CODE, page)
        self.assertEqual(self.invoke(uc, CODE + 0x400,
                                     extra_stops=(0x800D642C,)), REPORT)
        self.assertEqual(self.word(uc, "stage"), 5)
        self.assertEqual(self.word(uc, "error"), 12)

    def test_finish_rejects_bad_helper_or_inconsistent_consumer_without_success(self):
        cases = (
            # Wrong original helper units, invalid usec/count, too much
            # truncation, negative difference and nonzero high difference.
            dict(conversion=(6750000, 6, 1000, 27), expected=11, calls=0),
            dict(usecs=1000000, expected=12),
            dict(reads=2, expected=12),
            dict(ticks=27000028, expected=12),
            dict(ticks=26999996, expected=12),
            dict(ticks=(1 << 34) + 27000000, expected=12),
        )
        for case in cases:
            with self.subTest(case=case):
                options = dict(seconds=1, usecs=0, ticks=27000000)
                options.update({key: value for key, value in case.items()
                                if key not in ("expected", "calls")})
                uc, calls = self.finish_context(**options)
                self.assertEqual(self.invoke(uc, CODE + 0x400), REPORT)
                self.assertEqual(self.word(uc, "error"), case["expected"])
                self.assertEqual(self.word(uc, "stage"), 5)
                self.assertEqual(len(calls), case.get("calls", 1))

    def test_setup_rejects_nonboot_cpu_before_timer_writes(self):
        uc = self.machine()
        self.setup_context(uc, mpidr=1)
        trace = self.scripted_mmio(uc)
        self.assertEqual(self.invoke(uc, CODE), REPORT)
        self.assertEqual(self.word(uc, "error"), 1)
        self.assertEqual(trace["reads"], [])
        self.assertEqual(trace["writes"], [])

    def test_setup_status_timeout_reports_without_installing_callback(self):
        uc = self.machine()
        self.setup_context(uc)
        trace = self.scripted_mmio(uc, defaults={STATUS: 4})
        self.assertEqual(self.invoke(uc, CODE, limit=600_000), REPORT)
        self.assertEqual(self.word(uc, "error"), 2)
        self.assertEqual(self.word(uc, "stage"), 1)
        self.assertEqual(self.word(uc, "status"), 4)
        self.assertEqual(len(trace["reads"]), 65536)
        self.assertNotIn((ENABLE, 1), trace["writes"])
        self.assertEqual(trace["writes"], [(ENABLE, 0), (DIVIDER, 3),
                                           (0x0200A030, 0), (0x0200A024, 0xFFFFFFFF)])
        self.assertEqual(struct.unpack("<I", uc.mem_read(CPU + 0x80, 4))[0], 0)

    def test_setup_rejects_failed_enable_and_divider_readbacks(self):
        cases = (({ENABLE: [1]}, 3), ({ENABLE: [0, 0]}, 5),
                 ({ENABLE: [0, 1], DIVIDER: [0]}, 6))
        for overrides, error in cases:
            with self.subTest(error=error):
                uc = self.machine()
                self.setup_context(uc)
                trace = self.scripted_mmio(uc, overrides, {STATUS: 0})
                self.assertEqual(self.invoke(uc, CODE), REPORT)
                self.assertEqual(self.word(uc, "error"), error)
                self.assertEqual(struct.unpack("<I", uc.mem_read(CPU + 0x80, 4))[0], 0)
                self.assertTrue(all(address != GLOBAL_COUNT for address, _ in trace["reads"]))

    def test_setup_reports_enabled_status_timeout_before_reading_counter(self):
        uc = self.machine()
        self.setup_context(uc)
        trace = self.scripted_mmio(uc, {STATUS: [0, *([4] * 65536)]})
        self.assertEqual(self.invoke(uc, CODE, limit=600_000), REPORT)
        self.assertEqual(self.word(uc, "error"), 4)
        self.assertEqual(len([1 for address, _ in trace["reads"] if address == STATUS]), 65537)
        self.assertTrue(all(address != GLOBAL_COUNT for address, _ in trace["reads"]))

    def test_setup_rejects_ambiguous_thread_cpu_data_and_existing_callback(self):
        cases = ((0x1000, CPU, 0), (THREAD + 1, CPU, 0), (0x83000000, CPU, 0),
                 (THREAD, 0, 0), (THREAD, CPU + 1, 0), (THREAD, 0x83000000, 0),
                 (THREAD, CPU, 0x80001001))
        for thread, cpu, old_callback in cases:
            with self.subTest(thread=hex(thread), cpu=hex(cpu), callback=hex(old_callback)):
                uc = self.machine()
                self.setup_context(uc, thread=thread)
                if thread == THREAD:
                    uc.mem_write(THREAD + 0x59C, struct.pack("<I", cpu))
                if cpu == CPU:
                    uc.mem_write(CPU + 0x80, struct.pack("<I", old_callback))
                self.scripted_mmio(uc, {GLOBAL_COUNT: [100, 100]}, {STATUS: 0})
                self.assertEqual(self.invoke(uc, CODE), REPORT)
                self.assertEqual(self.word(uc, "error"), 8)
                self.assertEqual(self.word(uc, "stage"), 2)
                self.assertEqual(struct.unpack("<I", uc.mem_read(CPU + 0x80, 4))[0], old_callback)
                self.assertEqual(self.word(uc, "callback_count"), 0)

    def test_setup_rejects_no_change_and_large_raw_reset_ambiguity(self):
        for first, second in ((110, 110), (110, 109), (0x20, 0x80000021)):
            with self.subTest(first=hex(first), second=hex(second)):
                uc = self.machine()
                self.setup_context(uc)
                calls = self.fake_absolute_dispatch(uc)
                self.scripted_mmio(
                    uc, {GLOBAL_COUNT: [100, 100, first, first, second, second],
                         LOCAL_COUNT: [first, second]}, {STATUS: 0})
                self.assertEqual(self.invoke(uc, CODE, limit=1_000_000), REPORT)
                self.assertEqual(self.word(uc, "error"), 9)
                self.assertEqual(self.word(uc, "stage"), 3)
                self.assertEqual(calls, [CLOCKREAD, CLOCKREAD])
                self.assertEqual(struct.unpack("<I", uc.mem_read(0x80456AA4, 4))[0], 0)

    def test_setup_accepts_short_raw_u32_wrap_in_its_unit_check(self):
        uc = self.machine()
        self.setup_context(uc)
        self.fake_absolute_dispatch(uc)
        self.scripted_mmio(
            uc, {GLOBAL_COUNT: [0xFFFFFFD0, 0xFFFFFFD0, 0xFFFFFFF0, 0xFFFFFFF0, 0x10, 0x10],
                 LOCAL_COUNT: [0xFFFFFFF1, 0x11]}, {STATUS: 0})
        self.assertEqual(self.invoke(uc, CODE, limit=1_000_000,
                                     extra_stops=(0x800D641A,)), 0x800D641A)
        self.assertEqual(self.word(uc, "stage"), 4)
        self.assertEqual(self.word(uc, "error"), 0)
        self.assertEqual(self.word(uc, "tick_b_lo") - self.word(uc, "tick_a_lo"), 128)

    def test_manifest_patch_guards_and_independent_builder_options(self):
        manifest = provider.manifest(self.page)
        self.assertEqual(manifest["marker"], "aries.xnu_timer=dgt1")
        self.assertEqual(manifest["clockread_va"], hex(CLOCKREAD))
        self.assertEqual(manifest["status_read_limit_per_wait"], 65536)
        self.assertEqual(manifest["count_read_limit_per_call"], 17)
        invalid = bytearray(self.page)
        invalid[0xF00] ^= 4
        with self.assertRaises(ValueError):
            provider.manifest(bytes(invalid))
        payload = bytearray(CODE - 0x80001000)
        for address, expected, _, _ in provider.PATCHES:
            payload[address - 0x80001000:address - 0x80001000 + len(expected)] = expected
        patched, plan = provider.patch_payload(bytes(payload), self.page, probe.thumb_branch_w)
        self.assertEqual(patched[-0x1000:], self.page)
        self.assertEqual(len(plan), 3)
        for address, _, _, _ in provider.PATCHES:
            broken = bytearray(payload)
            broken[address - 0x80001000] ^= 1
            with self.assertRaises(ValueError):
                provider.patch_payload(bytes(broken), self.page, probe.thumb_branch_w)
        valid = dict(console=True, exception_report=True, exception_registers=True,
                     dgt_clock_provider=True)
        invalid_options = [dict(valid, **{key: False}) for key in
                           ("console", "exception_report", "exception_registers")]
        invalid_options.extend(dict(valid, **{key: True}) for key in
                               ("generic_timer_probe", "exception_self_test",
                                "arm_init_progress", "arm_init_cpu_state"))
        for options in invalid_options:
            with self.subTest(options=options), self.assertRaises(ValueError):
                probe.build(b"", b"", self.clang, **options)
        with self.assertRaisesRegex(ValueError, "known stock"):
            probe.build(b"", b"", self.clang, **valid)

    def test_concentrated_report_formats_and_renders_all_rows_without_clobbering_loops(self):
        exception = assemble(self.clang, {"XNU_DGT_PROVIDER": 1, "XNU_EXCEPTION_REGISTERS": 1},
                             probe.EXCEPTION_SOURCE, section=b".text.aries_xnu_exception")
        high, framebuffer = 0xFFFF0000, 0x90000000
        uc = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        for address, size in ((CODE, 0x1000), (framebuffer, 0x300000), (high, 0x1000),
                              (0x05100000, 0x1000), (0x04700000, 0x1000)):
            uc.mem_map(address, size)
        uc.mem_write(CODE, self.page)
        uc.mem_write(high, exception)
        uc.mem_protect(high, 0x1000, UC_PROT_READ | UC_PROT_EXEC)
        uc.mem_write(framebuffer, bytes([0x55]) * 0x300000)
        expected = []
        # One independent set exercises all 21 fields and every formatting
        # call; the actual renderer is shared with the hardware-tested channel.
        for index, (label, offset) in enumerate(provider.STATE_FIELDS):
            value = ((index + 1) * 0x1020304) & 0xFFFFFFFF
            uc.mem_write(SCRATCH + offset, struct.pack("<I", value))
            expected.append(f"{label}:".ljust(8) + f"{value:08X}" + " " * 15)
        uc.reg_write(UC_ARM_REG_CPSR, 0xD3)
        uc.reg_write(UC_ARM_REG_SP, 0xDEAD0000)  # Report must supply its own stack.
        instructions = list(self.decoder.disasm(self.page[0xA00:0xC00], REPORT))
        halt = next(item.address for item in instructions
                    if item.mnemonic == "b" and item.op_str == f"#0x{item.address:x}")
        formatter_calls, renderer_calls, writes, halted = [], [], [], []

        def record_call(machine, address, size, target):
            target.append((machine.reg_read(UC_ARM_REG_R0), machine.reg_read(UC_ARM_REG_R1)))

        def shorten_wait(machine, address, size, data):
            machine.reg_write(UC_ARM_REG_R3, 1)

        def stop(machine, address, size, data):
            halted.append(address)
            machine.emu_stop()

        def display_write(machine, access, address, size, value, data):
            writes.append((address, size, value))

        for address, target in ((high + 0x1A0, formatter_calls), (high + 0x1B0, renderer_calls)):
            uc.hook_add(UC_HOOK_CODE, record_call, target, begin=address, end=address)
        for index, item in enumerate(instructions[:-1]):
            if (item.mnemonic == "subs" and item.op_str == "r3, r3, #1"
                    and instructions[index + 1].mnemonic == "bne"
                    and instructions[index + 1].op_str == f"#0x{item.address:x}"):
                uc.hook_add(UC_HOOK_CODE, shorten_wait, begin=item.address, end=item.address)
        for address in (0x05100000, 0x04700000):
            uc.hook_add(UC_HOOK_MEM_WRITE, display_write, begin=address, end=address + 0xFFF)
        uc.hook_add(UC_HOOK_CODE, stop, begin=halt, end=halt)
        uc.emu_start(REPORT, 0, count=10_000_000)
        self.assertEqual(halted, [halt])
        self.assertEqual(len(formatter_calls), 21)
        self.assertEqual(len(renderer_calls), 21)
        for index, text in enumerate(expected):
            self.assertEqual(bytes(uc.mem_read(SCRATCH + 0x100 + index * 32, 32)),
                             text.encode() + b"\0")
        self.assertEqual([item[0] for item in formatter_calls],
                         [SCRATCH + 0x108 + index * 32 for index in range(21)])
        self.assertEqual(renderer_calls,
                         [(SCRATCH + 0x100 + index * 32, framebuffer + 0x8730 + index * 0x8700)
                          for index in range(21)])
        self.assertEqual(writes, [(0x0510000C, 4, 1), (0x04700090, 4, 1)])
        glyph_map, glyph_data = exception[0x800:0x840], exception[0x840:0x980]
        for character in set("".join(expected)) - {" "}:
            with self.subTest(label_character=character):
                start = glyph_map[ord(character) - 32] * 8
                self.assertTrue(any(glyph_data[start:start + 8]),
                                f"report label has no visible glyph: {character}")
        # Check every row's actual raster, so a correctly formatted scratch
        # string cannot mask a renderer that stopped early or reused a row.
        for index, text in enumerate(expected):
            for y in range(16):
                raster = bytearray()
                for character in text:
                    glyph = glyph_map[ord(character) - 32]
                    bits = glyph_data[glyph * 8 + y // 2]
                    for x in range(8):
                        raster.extend(bytes([255 if bits & (0x80 >> x) else 0]) * 6)
                    raster.extend(bytes(6))
                start = framebuffer + 0x8730 + index * 0x8700 + y * 2160
                self.assertEqual(bytes(uc.mem_read(start, len(raster))), bytes(raster))

    def test_clockread_extends_u32_rollover_and_preserves_u64_return_abi(self):
        cases = (
            # No change, ordinary delta, raw u32 wrap, low accumulator carry,
            # high accumulator bits that move into return high on x4.
            (0x1234, 0x1234, 0),
            (0x1000, 0x1011, 0x20),
            (0xFFFFFFF0, 0x10, 0x100000007),
            (0x10, 0x30, 0x00000000FFFFFFF0),
            (0x20, 0x21, 0x12345678FFFFFFFE),
            (0xFFFFFFFE, 0x00000002, 0xFFFFFFFFFFFFFFFE),
        )
        preserved_registers = (UC_ARM_REG_R4, UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_R7,
                               UC_ARM_REG_R8, UC_ARM_REG_R9, UC_ARM_REG_R10, UC_ARM_REG_R11)
        for last, raw, accumulated in cases:
            with self.subTest(last=hex(last), raw=hex(raw), accumulated=hex(accumulated)):
                uc = self.machine()
                self.set_word(uc, "last_raw", last)
                self.set_word(uc, "accum_lo", accumulated)
                self.set_word(uc, "accum_hi", accumulated >> 32)
                self.set_word(uc, "callback_count", 7)
                expected_preserved = tuple(0x13570000 + index * 0x10203
                                           for index in range(8))
                for register, value in zip(preserved_registers, expected_preserved):
                    uc.reg_write(register, value)
                trace = self.scripted_mmio(uc, {GLOBAL_COUNT: [raw, raw]})
                old_sp = uc.reg_read(UC_ARM_REG_SP)
                self.assertEqual(self.invoke(uc, CLOCKREAD), RETURN)
                extended = (accumulated + ((raw - last) & 0xFFFFFFFF)) & MASK64
                result = (extended * 4) & MASK64
                self.assertEqual((uc.reg_read(UC_ARM_REG_R1) << 32) | uc.reg_read(UC_ARM_REG_R0),
                                 result)
                self.assertEqual(self.word(uc, "last_raw"), raw)
                self.assertEqual((self.word(uc, "accum_hi") << 32) | self.word(uc, "accum_lo"),
                                 extended)
                self.assertEqual(self.word(uc, "callback_count"), 8)
                self.assertEqual(tuple(uc.reg_read(register) for register in preserved_registers),
                                 expected_preserved)
                self.assertEqual(uc.reg_read(UC_ARM_REG_SP), old_sp)
                self.assertEqual(trace["writes"], [])
                self.assertEqual(list(trace["queues"][GLOBAL_COUNT]), [])

    def test_stable_read_accepts_adjacent_pair_including_raw_rollover(self):
        for first, second in ((0, 0), (1, 2), (0xFFFFFFFF, 0)):
            with self.subTest(first=hex(first), second=hex(second)):
                uc = self.machine()
                uc.reg_write(UC_ARM_REG_R0, GLOBAL_COUNT)
                trace = self.scripted_mmio(uc, {GLOBAL_COUNT: [first, second]})
                self.assertEqual(self.invoke(uc, STABLE_READ), RETURN)
                self.assertEqual(uc.reg_read(UC_ARM_REG_R0), second)
                self.assertEqual(uc.reg_read(UC_ARM_REG_R1), 0)
                self.assertEqual(trace["reads"], [(GLOBAL_COUNT, first), (GLOBAL_COUNT, second)])
                self.assertEqual(trace["writes"], [])

    def test_stable_read_retry_branches_match_the_bounded_linux_selection(self):
        # Initial pair is unstable; exercise last adjacent pair, first adjacent
        # pair, and ordered triple independently. Return the Linux-selected word.
        for triple, expected in (((100, 200, 201), 201),
                                 ((100, 101, 200), 101),
                                 ((100, 200, 300), 200)):
            with self.subTest(triple=triple):
                uc = self.machine()
                uc.reg_write(UC_ARM_REG_R0, GLOBAL_COUNT)
                scripted = [1000, 2000, *triple]
                trace = self.scripted_mmio(uc, {GLOBAL_COUNT: scripted})
                self.assertEqual(self.invoke(uc, STABLE_READ), RETURN)
                self.assertEqual(uc.reg_read(UC_ARM_REG_R0), expected)
                self.assertEqual(uc.reg_read(UC_ARM_REG_R1), 0)
                self.assertEqual(len(trace["reads"]), 5)

    def test_unstable_reads_fail_after_exactly_seventeen_loads(self):
        uc = self.machine()
        uc.reg_write(UC_ARM_REG_R0, GLOBAL_COUNT)
        # No adjacent pair and no monotonically ordered triple can be selected.
        scripted = [10, 100, *([200, 100, 0] * 5)]
        trace = self.scripted_mmio(uc, {GLOBAL_COUNT: scripted})
        self.assertEqual(self.invoke(uc, STABLE_READ), RETURN)
        self.assertEqual(uc.reg_read(UC_ARM_REG_R1), 1)
        self.assertEqual(uc.reg_read(UC_ARM_REG_R0), 0)
        self.assertEqual(len(trace["reads"]), 17)
        self.assertEqual(trace["writes"], [])

    def test_clockread_propagates_stability_failure_without_updating_clock_state(self):
        uc = self.machine()
        self.set_word(uc, "last_raw", 0x12345678)
        self.set_word(uc, "accum_lo", 0x89ABCDEF)
        self.set_word(uc, "accum_hi", 0x01234567)
        before = bytes(uc.mem_read(SCRATCH + 0x14, 12))
        trace = self.scripted_mmio(uc, {GLOBAL_COUNT: [10, 100, *([200, 100, 0] * 5)]})
        self.assertEqual(self.invoke(uc, CLOCKREAD), REPORT)
        self.assertNotEqual(self.word(uc, "error"), 0)
        self.assertEqual(bytes(uc.mem_read(SCRATCH + 0x14, 12)), before)
        self.assertEqual(len(trace["reads"]), 17)


@unittest.skipUnless(Uc, "install unicorn==2.1.4 from requirements-ci.txt")
class DgtBoardClockIrqTests(unittest.TestCase):
    """Model pending IRQ delivery at each unmasked instruction boundary.

    A nested call executes the actual same callback against shared epoch data.
    The legacy page is a negative control for an interrupt after loading the
    accumulator. This does not model GIC hardware or an exception-return path.
    """
    word = DgtProviderTests.word
    set_word = DgtProviderTests.set_word
    machine = DgtProviderTests.machine
    scripted_mmio = DgtProviderTests.scripted_mmio
    invoke = DgtProviderTests.invoke

    @classmethod
    def setUpClass(cls):
        cls.clang = clang_path()
        if not cls.clang:
            raise unittest.SkipTest("Clang is not installed")
        cls.legacy = assemble(cls.clang, {}, SOURCE, section=b".text.aries_xnu_dgt")
        cls.page = assemble(cls.clang, {"XNU_BOARD_CLOCK": 1}, SOURCE,
                            section=b".text.aries_xnu_dgt")
        cls.decoder = Cs(CS_ARCH_ARM, CS_MODE_ARM | CS_MODE_LITTLE_ENDIAN)

    def test_board_changes_setup_and_clockread_while_legacy_pages_remain_pinned(self):
        self.assertEqual(hashlib.sha256(self.legacy).hexdigest(),
                         "c9123480e3bc91779c3e0c194f1aa42fedabef1ec77ebf52a3c9ada55269dc4b")
        vm = assemble(self.clang, {"XNU_VM_BOOTSTRAP": 1}, SOURCE,
                      section=b".text.aries_xnu_dgt")
        self.assertEqual(hashlib.sha256(vm).hexdigest(),
                         "0a882b76798f5c047b5829e6b11092c73c930e054b9a62f03dc998dd95992750")
        for legacy, board in ((self.legacy, self.page),
                              (vm, assemble(self.clang, {"XNU_VM_BOOTSTRAP": 1,
                                                        "XNU_BOARD_CLOCK": 1}, SOURCE,
                                            section=b".text.aries_xnu_dgt"))):
            self.assertNotEqual(board[:0x400], legacy[:0x400])
            self.assertEqual(board[0x400:0x700], legacy[0x400:0x700])
            self.assertEqual(board[0x800:], legacy[0x800:])

    def test_success_restores_i_and_preserves_callee_saved_registers_across_epoch_update(self):
        saved = (UC_ARM_REG_R4, UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_R7,
                 UC_ARM_REG_R8, UC_ARM_REG_R9, UC_ARM_REG_R10, UC_ARM_REG_R11)
        for irq in (0, 0x80):
            for fiq in (0, 0x40):
                with self.subTest(irq=irq, fiq=fiq):
                    uc = self.machine()
                    uc.reg_write(UC_ARM_REG_CPSR, 0xA80F0113 | irq | fiq)
                    self.set_word(uc, "last_raw", 100)
                    self.set_word(uc, "accum_lo", 0xFFFFFFFE)
                    self.set_word(uc, "accum_hi", 1)
                    for i, register in enumerate(saved):
                        uc.reg_write(register, 0x12340000 + i * 0x10204)
                    old = [uc.reg_read(r) for r in saved]
                    old_sp, old_control = uc.reg_read(UC_ARM_REG_SP), uc.reg_read(UC_ARM_REG_CPSR) & 0x1FF
                    self.scripted_mmio(uc, {GLOBAL_COUNT: [110, 110]})
                    observations = []
                    def guarded(machine, access, address, size, value, data):
                        observations.append(address)
                        self.assertTrue(machine.reg_read(UC_ARM_REG_CPSR) & 0x80)
                    uc.hook_add(UC_HOOK_MEM_READ, guarded, begin=GLOBAL_COUNT, end=GLOBAL_COUNT)
                    uc.hook_add(UC_HOOK_MEM_WRITE, guarded, begin=SCRATCH + 0x14, end=SCRATCH + 0x1F)
                    self.assertEqual(self.invoke(uc, CLOCKREAD), RETURN)
                    self.assertEqual([uc.reg_read(r) for r in saved], old)
                    self.assertEqual(uc.reg_read(UC_ARM_REG_SP), old_sp)
                    self.assertEqual(uc.reg_read(UC_ARM_REG_CPSR) & 0x1FF, old_control)
                    self.assertEqual((self.word(uc, "accum_hi"), self.word(uc, "accum_lo")), (2, 8))
                    self.assertEqual((uc.reg_read(UC_ARM_REG_R1), uc.reg_read(UC_ARM_REG_R0)), (8, 32))
                    self.assertEqual(len(observations), 5)

    def test_pending_nested_clockread_is_deferred_until_commit_with_legacy_negative_control(self):
        for page, expected_raw in ((self.legacy, 10), (self.page, 20)):
            with self.subTest(board=page == self.page):
                uc = self.machine()
                uc.mem_write(CODE, page)
                uc.reg_write(UC_ARM_REG_CPSR, 0x60000113)  # IRQs initially enabled.
                self.set_word(uc, "last_raw", 100)
                self.scripted_mmio(uc, {GLOBAL_COUNT: [110, 110, 120, 120]})
                vulnerable = next(i.address for i in self.decoder.disasm(page[0x700:0x800], CLOCKREAD)
                                  if i.mnemonic == "adds" and i.op_str == "r0, r0, r2")
                pending, delivered = [], []
                def irq_boundary(machine, address, size, data):
                    if address == vulnerable:
                        pending.append(address)
                    if pending and not machine.reg_read(UC_ARM_REG_CPSR) & 0x80:
                        delivered.append(address)
                        machine.emu_stop()
                h = uc.hook_add(UC_HOOK_CODE, irq_boundary, begin=CLOCKREAD, end=STABLE_READ - 1)
                uc.emu_start(CLOCKREAD, 0, count=10000)
                uc.hook_del(h)
                self.assertEqual(len(delivered), 1)
                if page == self.page:
                    self.assertNotEqual(delivered[0], vulnerable)
                    self.assertEqual(self.word(uc, "accum_lo"), 10)
                else:
                    self.assertEqual(delivered[0], vulnerable)
                    self.assertEqual(self.word(uc, "accum_lo"), 0)
                interrupted = uc.context_save()
                resume = uc.reg_read(UC_ARM_REG_PC)
                uc.reg_write(UC_ARM_REG_SP, STACK + 0x1800)
                uc.reg_write(UC_ARM_REG_LR, RETURN)
                self.assertEqual(self.invoke(uc, CLOCKREAD), RETURN)
                uc.context_restore(interrupted)
                self.assertEqual(self.invoke(uc, resume), RETURN)
                self.assertEqual(self.word(uc, "last_raw"), 120)
                self.assertEqual(self.word(uc, "accum_lo"), expected_raw)
                self.assertEqual(self.word(uc, "callback_count"), 2)
                self.assertEqual(uc.reg_read(UC_ARM_REG_R0), 40)

    def test_stability_failure_restores_masks_stack_and_registers_before_error_report(self):
        for irq in (0, 0x80):
            with self.subTest(irq=irq):
                uc = self.machine()
                uc.reg_write(UC_ARM_REG_CPSR, 0x60000113 | irq)
                self.set_word(uc, "last_raw", 100)
                self.set_word(uc, "accum_lo", 123)
                saved = (UC_ARM_REG_R4, UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_SP)
                for i, register in enumerate(saved[:-1]):
                    uc.reg_write(register, 0x12340000 + i)
                old = [uc.reg_read(r) for r in saved]
                trace = self.scripted_mmio(uc, {GLOBAL_COUNT: [0, 100] + [300, 200, 100] * 5})
                self.assertEqual(self.invoke(uc, CLOCKREAD), REPORT)
                self.assertEqual(self.word(uc, "error"), 7)
                self.assertEqual(self.word(uc, "last_raw"), 100)
                self.assertEqual(self.word(uc, "accum_lo"), 123)
                self.assertEqual(self.word(uc, "callback_count"), 0)
                self.assertEqual(len(trace["reads"]), 17)
                self.assertEqual([uc.reg_read(r) for r in saved], old)
                self.assertEqual(uc.reg_read(UC_ARM_REG_CPSR) & 0x1FF, 0x113 | irq)

    def test_board_failure_macro_routes_global_read_error_to_integrating_report(self):
        report = RETURN + 0x2000
        page = assemble(self.clang, {"XNU_BOARD_CLOCK": 1,
                                    "BOARD_CLOCK_FAILURE_ADDRESS": report}, SOURCE,
                        section=b".text.aries_xnu_dgt")
        uc = self.machine()
        uc.mem_map(report, 0x1000)
        uc.mem_write(CODE, page)
        uc.reg_write(UC_ARM_REG_CPSR, 0x60000113)
        self.scripted_mmio(uc, {GLOBAL_COUNT: [0, 100] + [300, 200, 100] * 5})
        self.assertEqual(self.invoke(uc, CLOCKREAD, extra_stops=(report,)), report)
        self.assertEqual(self.word(uc, "error"), 7)
        self.assertEqual(uc.reg_read(UC_ARM_REG_CPSR) & 0x1FF, 0x113)


if __name__ == "__main__":
    unittest.main()
