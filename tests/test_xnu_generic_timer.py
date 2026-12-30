"""Offline tests of the actual CNTFRQ/CNTPCT diagnostic instructions.

CP15 results and exception delivery are synthetic inputs. These tests do not
validate Krait counter access, frequency, exception routing, MMU/cache state,
or display hardware. No device or Apple firmware is required.
"""

import hashlib
import io
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from capstone import CS_ARCH_ARM, CS_MODE_ARM, CS_MODE_LITTLE_ENDIAN, Cs
from test_xnu_exception import clang_path
import test_xnu_exception_emulation as reporter_emulation
import build_kernel_mmu_probe as probe

try:
    from unicorn import Uc, UC_ARCH_ARM, UC_MODE_ARM, UC_HOOK_CODE, UC_HOOK_MEM_WRITE
    from unicorn.arm_const import (UC_ARM_REG_CPSR, UC_ARM_REG_SP, UC_ARM_REG_LR,
                                   UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1,
                                   UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_R4,
                                   UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_R7)
except ImportError:
    Uc = None

BASE = probe.PHYS_BASE
START = 0x340
RECORD = probe.EXCEPTION_DATA_PAGE_VA + 0x980
FB = probe.EXCEPTION_FRAMEBUFFER_VA
MASK64 = (1 << 64) - 1


def definitions():
    result = probe.loader_definitions(0x700000, 0x100000, 0x1400000)
    result.update({
        "XNU_CONSOLE": 1, "XNU_EXCEPTION_REPORT": 1,
        "XNU_EXCEPTION_REGISTERS": 1, "XNU_GENERIC_TIMER_PROBE": 1,
        **{f"FB_LINE_{i}": FB + offset for i, offset in enumerate(
            reporter_emulation.ROW_OFFSETS)},
        "CONSOLE_TABLE_DSI": probe.CONSOLE_TABLE_ENTRIES[0x047],
        "CONSOLE_TABLE_MDP": probe.CONSOLE_TABLE_ENTRIES[0x051],
        **{f"CONSOLE_TABLE_FB{i}": probe.CONSOLE_TABLE_ENTRIES[0x851 + i]
           for i in range(3)},
    })
    return result


class GenericTimerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.clang = clang_path()
        if not cls.clang:
            raise unittest.SkipTest("Clang is not installed")
        cls.prefix = probe.assemble(cls.clang, definitions(), probe.SOURCE)
        decoder = Cs(CS_ARCH_ARM, CS_MODE_ARM | CS_MODE_LITTLE_ENDIAN)
        all_instructions = list(decoder.disasm(cls.prefix[START:0x400], BASE + START))
        halt_index = next(i for i, item in enumerate(all_instructions)
                          if item.mnemonic == "b" and item.op_str == f"#0x{item.address:x}")
        cls.instructions = all_instructions[:halt_index + 1]
        cls.reads = [item for item in cls.instructions if item.mnemonic in ("mrc", "mrrc")]
        cls.completion = next(item.address for item in cls.instructions if item.mnemonic == "udf")

    def test_probe_has_only_the_three_pinned_cp15_reads_and_no_timer_write(self):
        self.assertEqual([(item.mnemonic, item.op_str) for item in self.reads], [
            ("mrc", "p15, #0, r0, c14, c0, #0"),
            ("mrrc", "p15, #0, r4, r5, c14"),
            ("mrrc", "p15, #0, r6, r7, c14"),
        ])
        self.assertEqual([item.address for item in self.reads],
                         [0x84000364, 0x8400037C, 0x840003A4])
        self.assertEqual(self.completion, 0x840003C0)
        self.assertEqual(self.prefix.count(probe.EXCEPTION_SELF_TEST_UDF), 1)
        self.assertEqual(len([item for item in self.instructions if item.mnemonic == "isb"]), 2)
        for read in self.reads[1:]:
            index = self.instructions.index(read)
            self.assertEqual(self.instructions[index - 5].mnemonic, "isb")
            # The four PRE instructions after ISB preserve flags/masks.
            self.assertEqual([item.mnemonic for item in self.instructions[index - 4:index]],
                             ["mrs", "movw", "movt", "str"])
        self.assertFalse(any(item.mnemonic.startswith(("mcr", "ldr", "push", "pop", "bl"))
                             for item in self.instructions))
        self.assertEqual([item.op_str for item in self.instructions if item.mnemonic == "str"],
                         ["r3, [r8, #0x2c]"] * 4)
        self.assertEqual(self.instructions[-1].address, self.completion + 4)

    def test_manifest_addresses_and_invalid_instruction_guards(self):
        expected = probe.generic_timer_expected(self.prefix)
        self.assertEqual(expected["entry_pc"], "0x84000340")
        self.assertEqual(expected["completion_pc"], "0x840003c0")
        self.assertEqual(expected["completion_exception_lr"], "0x840003c4")
        self.assertEqual([(item["register"], item["pc"], item["udf_exception_lr"])
                          for item in expected["reads"]], [
            ("CNTFRQ", "0x84000364", "0x84000368"),
            ("CNTPCT first", "0x8400037c", "0x84000380"),
            ("CNTPCT second", "0x840003a4", "0x840003a8"),
        ])
        self.assertFalse(expected["arm_init_continues"])
        self.assertEqual(expected["fixed_delay_iterations"], 65536)
        # Guard the precise instructions rather than relying on source text.
        for item in [self.reads[0], next(item for item in self.instructions
                                       if item.mnemonic == "isb"),
                     next(item for item in self.instructions if item.mnemonic == "udf")]:
            with self.subTest(instruction=item.mnemonic):
                damaged = bytearray(self.prefix)
                damaged[item.address - BASE:item.address - BASE + 4] = bytes.fromhex("0000a0e1")
                with self.assertRaises(ValueError):
                    probe.generic_timer_expected(bytes(damaged))

    def test_disabled_option_retains_the_historical_und3_prefix_exactly(self):
        old_definitions = definitions()
        old_definitions.pop("XNU_GENERIC_TIMER_PROBE")
        old_definitions["XNU_EXCEPTION_SELF_TEST"] = 1
        old = probe.assemble(self.clang, old_definitions, probe.SOURCE)
        # Independently reproduced from the pre-CNT1 committed assembly with
        # the same synthetic loader definitions, not a hash of this run.
        self.assertEqual(hashlib.sha256(old).hexdigest(),
                         "09e0689f65f9108943ac0227a77dfa67831da5a9d9c43da6c99a1430362dac9c")
        self.assertEqual(old[START:0x400], bytes(0x400 - START))
        self.assertEqual(BASE + old.index(probe.EXCEPTION_SELF_TEST_UDF), 0x8400058C)
        self.assertEqual(probe.console_input_marker(False, False, True, True, True),
                         "aries.xnu_exception=und3")

    def test_independent_marker_and_invalid_option_combinations(self):
        self.assertEqual(probe.console_input_marker(
            False, False, True, False, True, generic_timer_probe=True), "aries.xnu_timer=cnt1")
        valid = dict(console=True, exception_report=True, exception_registers=True,
                     generic_timer_probe=True)
        invalid = [dict(valid, **{key: False})
                   for key in ("console", "exception_report", "exception_registers")]
        invalid.extend(dict(valid, **{key: True}) for key in
                       ("exception_self_test", "arm_init_progress", "arm_init_cpu_state"))
        for options in invalid:
            with self.subTest(options=options), self.assertRaises(ValueError):
                probe.build(b"", b"", self.clang, **options)
        # Valid mode reaches the ordinary stock-image hash guard.
        with self.assertRaisesRegex(ValueError, "known stock"):
            probe.build(b"", b"", self.clang, **valid)

    def test_cli_passes_the_independent_mode_to_the_builder(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            stock, macho, output = root / "stock.img", root / "kernel.macho", root / "new.img"
            stock.write_bytes(b"stock fixture")
            macho.write_bytes(b"macho fixture")
            argv = ["build_kernel_mmu_probe.py", str(stock), str(macho), "-o", str(output),
                    "--xnu-console", "--xnu-exception-report", "--exception-registers",
                    "--generic-timer-probe"]
            with patch.object(sys, "argv", argv), patch.object(
                    probe, "build", return_value=(b"timer fixture", {})) as build:
                with redirect_stdout(io.StringIO()):
                    probe.main()
            self.assertTrue(build.call_args.kwargs["generic_timer_probe"])
            self.assertTrue(build.call_args.kwargs["exception_report"])
            self.assertTrue(build.call_args.kwargs["exception_registers"])
            self.assertFalse(build.call_args.kwargs["exception_self_test"])
            self.assertEqual(output.read_bytes(), b"timer fixture")

    def run_probe(self, frequency=24000000, samples=(0x100000000, 0x100000123),
                  fail_stage=None, callback=False):
        """Execute actual A32 code; replace only the three CP15 read results."""
        uc = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        uc.mem_map(BASE, 0x1000)
        uc.mem_write(BASE, self.prefix)
        if callback:
            from build_kernel_entry_probe import make_table_model
            for address, size in ((probe.TABLE_VA, 0xA000), (0x81800000, 4096),
                                  (FB, 0x300000), (0x05100000, 4096), (0x04700000, 4096)):
                uc.mem_map(address, size)
            table = make_table_model(probe.VIRT_BASE, BASE, probe.MEM_SIZE, BASE + 0x7084)
            table.update(probe.console_table_entries(True))
            for slot, value in table.items():
                uc.mem_write(probe.TABLE_VA + slot * 4, struct.pack("<I", value))
            uc.mem_write(probe.TABLE_VA + probe.HIGH_VECTOR_PTE_OFFSET,
                         struct.pack("<I", BASE + 0x4412))
            uc.reg_write(UC_ARM_REG_SP, 0x81801000)
            uc.reg_write(UC_ARM_REG_LR, 0x800D6151)
        else:
            uc.mem_map(probe.EXCEPTION_DATA_PAGE_VA, 0x1000)
            # The independent routine must never touch this unmapped stack.
            uc.reg_write(UC_ARM_REG_SP, 0xDEAD0000)
        uc.reg_write(UC_ARM_REG_CPSR, 0x600000D3)
        writes, read_stages, snapshots, stopped = [], [], [], []
        loop_count = [0]

        def stop(machine, address, size, reason):
            stopped.append((reason, address))
            machine.emu_stop()

        def cp15(machine, address, size, stage):
            read_stages.append(stage)
            snapshots.append((struct.unpack("<I", machine.mem_read(RECORD + 44, 4))[0],
                              machine.reg_read(UC_ARM_REG_CPSR)))
            if stage == fail_stage:
                stop(machine, address, size, stage)
                return
            registers, value = (((UC_ARM_REG_R0,), frequency) if stage == 0 else
                                ((UC_ARM_REG_R4, UC_ARM_REG_R5) if stage == 1 else
                                 (UC_ARM_REG_R6, UC_ARM_REG_R7), samples[stage - 1]))
            for index, register in enumerate(registers):
                machine.reg_write(register, (value >> (index * 32)) & 0xFFFFFFFF)
            machine.reg_write(UC_ARM_REG_PC, address + size)

        def complete(machine, address, size, data):
            snapshots.append((struct.unpack("<I", machine.mem_read(RECORD + 44, 4))[0],
                              machine.reg_read(UC_ARM_REG_CPSR)))
            stop(machine, address, size, "completion")

        def count_loop(machine, address, size, data):
            loop_count[0] += 1

        def write(machine, access, address, size, value, data):
            writes.append((address, size, value))

        for stage, item in enumerate(self.reads):
            uc.hook_add(UC_HOOK_CODE, cp15, stage, begin=item.address, end=item.address)
        uc.hook_add(UC_HOOK_CODE, complete, begin=self.completion, end=self.completion)
        loop = next(item.address for item in self.instructions
                    if item.mnemonic == "subs" and item.op_str == "r3, r3, #1")
        uc.hook_add(UC_HOOK_CODE, count_loop, begin=loop, end=loop)
        if callback:
            callback_instructions = list(Cs(CS_ARCH_ARM, CS_MODE_ARM | CS_MODE_LITTLE_ENDIAN).disasm(
                self.prefix[0x400:0x600], BASE + 0x400))

            def guard_read(machine, address, size, item):
                value, register = ((0x10002005, UC_ARM_REG_R4) if "c1, c0" in item.op_str else
                                   (0x1F08022A if item.op_str.endswith("#0") else 0x01210121,
                                    UC_ARM_REG_R6))
                machine.reg_write(register, value)
                machine.reg_write(UC_ARM_REG_PC, address + size)

            for item in callback_instructions:
                if item.mnemonic == "mrc":
                    uc.hook_add(UC_HOOK_CODE, guard_read, item, begin=item.address, end=item.address)
            boot = list(Cs(CS_ARCH_ARM, CS_MODE_ARM | CS_MODE_LITTLE_ENDIAN).disasm(
                self.prefix[0xAEC:0xBA8], BASE + 0xAEC))

            def display_wait(machine, address, size, data):
                machine.reg_write(UC_ARM_REG_R5, 1)

            for index, item in enumerate(boot[:-1]):
                if (item.mnemonic == "subs" and boot[index + 1].mnemonic == "bne"
                        and boot[index + 1].op_str == f"#0x{item.address:x}"):
                    uc.hook_add(UC_HOOK_CODE, display_wait, begin=item.address, end=item.address)
        else:
            uc.hook_add(UC_HOOK_MEM_WRITE, write)
        uc.emu_start(BASE + (probe.MMU_CALLBACK_OFFSET if callback else START), 0,
                     count=10_000_000 if callback else 200_000)
        self.assertEqual(stopped, [(fail_stage if fail_stage is not None else "completion",
                                    self.reads[fail_stage].address if fail_stage is not None
                                    else self.completion)])
        self.assertEqual(read_stages, list(range(3 if fail_stage is None else fail_stage + 1)))
        self.assertTrue(snapshots)
        self.assertTrue(all(pre == actual for pre, actual in snapshots))
        self.assertEqual(loop_count[0], 65536 if fail_stage is None or fail_stage == 2 else 0)
        if not callback:
            self.assertEqual([entry[:2] for entry in writes],
                             [(RECORD + 44, 4)] * len(snapshots))
            self.assertEqual(uc.reg_read(UC_ARM_REG_SP), 0xDEAD0000)
        raw = tuple(uc.reg_read(register) for register in
                    (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2))
        return dict(raw=raw, cpsr=uc.reg_read(UC_ARM_REG_CPSR),
                    pc=uc.reg_read(UC_ARM_REG_PC), pre=snapshots[-1][0])

    @unittest.skipUnless(Uc, "install unicorn==2.1.4 from requirements-ci.txt")
    def test_actual_bounded_loop_and_u64_subtraction_with_borrow_and_wrap(self):
        # Zero, low-word borrow, a high-word delta, full u64 wrap, and an
        # artificial backwards read. The last is arithmetic, not valid timing.
        cases = ((0, 0), (0x00000001FFFFFFF0, 0x0000000200000010),
                 (0x123456789ABCDEF0, 0x1234567BABCDEF12),
                 (0xFFFFFFFFFFFFFFF0, 0x10), (0x1000, 0xFFF))
        for frequency in (0, 24000000):
            for first, second in cases:
                with self.subTest(frequency=frequency, first=hex(first), second=hex(second)):
                    actual = self.run_probe(frequency, (first, second))
                    delta = (second - first) & MASK64
                    self.assertEqual(actual["raw"],
                                     (frequency, delta & 0xFFFFFFFF, delta >> 32))

    @unittest.skipUnless(Uc, "install unicorn==2.1.4 from requirements-ci.txt")
    def test_each_synthetic_read_fault_preserves_pre_and_raw_registers_in_reporter(self):
        self.register_page = probe.assemble(self.clang, {"XNU_EXCEPTION_REGISTERS": 1},
                                             probe.EXCEPTION_SOURCE,
                                             section=b".text.aries_xnu_exception")
        for stage in range(3):
            with self.subTest(stage=stage):
                actual = self.run_probe(fail_stage=stage)
                self.assertEqual(actual["raw"], (0x434E5431 if stage == 0 else 24000000, 0, 0))
                # Delivery is explicitly synthetic: execute the real reporter
                # using the stopped routine's actual PRE/CPSR/register values.
                reporter_emulation.ExceptionEmulationTests.run_report(
                    self, 1, actual["cpsr"], actual["pc"] + 4,
                    pre_cpsr=actual["pre"], registers=True, raw_registers=actual["raw"])

    @unittest.skipUnless(Uc, "install unicorn==2.1.4 from requirements-ci.txt")
    def test_guarded_callback_reaches_completion_and_nine_line_report(self):
        actual = self.run_probe(frequency=27000000, samples=(0x1FFFFFFF0, 0x200000020), callback=True)
        self.assertEqual(actual["raw"], (27000000, 48, 0))
        self.register_page = probe.assemble(self.clang, {"XNU_EXCEPTION_REGISTERS": 1},
                                             probe.EXCEPTION_SOURCE,
                                             section=b".text.aries_xnu_exception")
        reporter_emulation.ExceptionEmulationTests.run_report(
            self, 1, actual["cpsr"], actual["pc"] + 4,
            pre_cpsr=actual["pre"], registers=True, raw_registers=actual["raw"])


if __name__ == "__main__":
    unittest.main()
