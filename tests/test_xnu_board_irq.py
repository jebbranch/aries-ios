"""Instruction-model checks for bounded CPU0 IRQ17 adapter.

Synthetic GIC and timer delivery model checks exception ABI, exact ACK/EOI,
isolation and finite failures. It does not establish real group/IRQ delivery.
The independent full-firmware audit must execute real timer_resync_deadlines.
"""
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
import board_irq as board
import board_timer as timer

STACK, THREAD, CPU_DATA = 0x82000000, 0x82100000, 0x82101000
RETURN = 0x82010000
DIST, GICC, LOCAL, MATCH = 0x02000000, 0x02002000, 0x0200A028, 0x0200A024
REGS = tuple(range(UC_ARM_REG_R0, UC_ARM_REG_R12 + 1))
# Unicorn's register enum is not arithmetic in architectural order.
REGS = (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3,
        UC_ARM_REG_R4, UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_R7,
        UC_ARM_REG_R8, UC_ARM_REG_R9, UC_ARM_REG_R10, UC_ARM_REG_R11, UC_ARM_REG_R12)


class BoardIRQTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.clang = clang_path()
        if not cls.clang:
            raise unittest.SkipTest("Clang is not installed")
        cls.page = assemble(cls.clang, {}, board.SOURCE, section=board.SECTION)
        cls.timer_page = assemble(cls.clang, {"BOARD_TIMER_FAILURE_ADDRESS": board.TIMER_FAILURE},
                                  timer.SOURCE, section=timer.SECTION)

    def word(self, uc, address):
        return struct.unpack("<I", uc.mem_read(address, 4))[0]

    def put(self, uc, address, value):
        uc.mem_write(address, struct.pack("<I", value & 0xFFFFFFFF))

    def field(self, uc, name):
        return self.word(uc, board.DATA + dict(board.STATE_FIELDS)[name])

    def machine(self, cpu_ctl=1, dist_ctl=1, group=0xA55A0000, active=0,
                stuck_enable=False, priority_writable=True, mpidr=0, read_overrides=None,
                read_sequences=None):
        uc = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        for address, size in ((board.VA, 0x1000), (timer.VA, 0x1000),
                              (board.DATA, 0x1000), (board.IRQ_STACK[0], 0x1000), (0x813F8000, 0x2000),
                              (STACK, 0x4000), (RETURN, 0x1000),
                              (THREAD, 0x2000), (DIST, 0x3000), (0x0200A000, 0x1000),
                              (0x80007000, 0x3000), (0x800D5000, 0x1000), (0x800D8000, 0x1000)):
            uc.mem_map(address, size)
        uc.mem_write(board.VA, self.page)
        uc.mem_write(timer.VA, self.timer_page)
        uc.reg_write(UC_ARM_REG_CPSR, 0xA80F0193)
        uc.reg_write(UC_ARM_REG_SP, STACK + 0x2000)
        uc.reg_write(UC_ARM_REG_LR, 0x800D8787)
        self.put(uc, THREAD + 0x59C, CPU_DATA)
        for off, value in ((0x80, 0x813F4700), (0x74, timer.GET), (0x78, timer.SET)):
            self.put(uc, CPU_DATA + off, value)
        state = {"writes": [], "reads": [], "accesses": [], "tokens": [], "resyncs": 0,
                 "read_sequences": {address: list(values)
                                    for address, values in (read_sequences or {}).items()},
                 "raw": 1000, "raw_reads": 0, "match": 0xFFFFFFFF,
                 "enabled": [0xFFFFA5A5, 0x12345678], "pending": 0x20000,
                 "group": group, "active": active, "priority": {},
                 "inject": False, "auto": True, "delivered": 0,
                 "token": 17, "pmr": 0x80, "complete": False}
        for ins in list(Cs(CS_ARCH_ARM, CS_MODE_ARM).disasm(self.page[:0x980], board.VA)) + list(
                Cs(CS_ARCH_ARM, CS_MODE_ARM).disasm(self.timer_page[:0x650], timer.VA)):
            if ins.mnemonic != "mrc":
                continue
            if "c0, c0, #5" in ins.op_str:
                register, value = UC_ARM_REG_R0, mpidr
            else:
                self.assertIn(ins.op_str, ("p15, #0, r0, c13, c0, #4", "p15, #0, r5, c13, c0, #4"))
                register = UC_ARM_REG_R5 if "r5," in ins.op_str else UC_ARM_REG_R0
                value = THREAD
            def cp_read(machine, address, size, supplied):
                register, value = supplied
                machine.reg_write(register, value)
                machine.reg_write(UC_ARM_REG_PC, address + size)
            uc.hook_add(UC_HOOK_CODE, cp_read, (register, value), begin=ins.address, end=ins.address)

        def mmio_read(machine, access, address, size, value, data):
            self.assertEqual(size, 4)
            state["reads"].append(address)
            state["accesses"].append(("read", address))
            if DIST + 0x100 <= address < DIST + 0x108:
                answer = state["enabled"][(address - DIST - 0x100) // 4]
            elif DIST + 0x300 <= address < DIST + 0x308:
                answer = state["active"]
            elif DIST + 0x400 <= address < DIST + 0x414:
                answer = state["priority"].get(address, 0xA0A0A0A0)
            elif address == GICC + 0xC:
                answer = state["token"]
                state["tokens"].append(answer)
            elif address == LOCAL:
                state["raw_reads"] += 1
                # Two equal samples, then one tick advances: stable COUNT model.
                if state["raw_reads"] & 1:
                    state["raw"] = (state["raw"] + 1) & 0xFFFFFFFF
                answer = state["raw"]
            else:
                answer = {DIST: dist_ctl, DIST + 4: 1,
                          DIST + 0x80: state["group"], DIST + 0x200: state["pending"],
                          DIST + 0xC04: self.word(machine, address),
                          GICC: cpu_ctl, GICC + 4: state["pmr"], MATCH: state["match"]}[address]
            answer = (read_overrides or {}).get(address, answer)
            if address in state["read_sequences"]:
                self.assertTrue(state["read_sequences"][address], "unexpected extra MMIO read")
                answer = state["read_sequences"][address].pop(0)
            self.put(machine, address, answer)

        def mmio_write(machine, access, address, size, value, data):
            self.assertEqual(size, 4)
            self.assertTrue(machine.reg_read(UC_ARM_REG_CPSR) & 0x80)
            state["writes"].append((address, value))
            state["accesses"].append(("write", address, value))
            if DIST + 0x180 <= address < DIST + 0x188:
                index = (address - DIST - 0x180) // 4
                if not stuck_enable:
                    state["enabled"][index] &= ~value
                    if index == 0:
                        state["enabled"][index] |= 0xFFFF  # Architectural permanently enabled SGIs.
            elif address == DIST + 0x100:
                state["enabled"][0] |= value
            elif address == DIST + 0x280:
                state["pending"] &= ~value
            elif DIST + 0x400 <= address < DIST + 0x414:
                if priority_writable:
                    state["priority"][address] = value
            elif address == GICC + 4:
                state["pmr"] = value
            elif address == MATCH:
                state["match"] = value
            else:
                self.assertIn(address, (DIST + 0xC04, GICC + 0x10))
        uc.hook_add(UC_HOOK_MEM_READ, mmio_read, begin=DIST, end=DIST + 0x2FFF)
        uc.hook_add(UC_HOOK_MEM_READ, mmio_read, begin=0x0200A000, end=0x0200AFFF)
        uc.hook_add(UC_HOOK_MEM_WRITE, mmio_write, begin=DIST, end=DIST + 0x2FFF)
        uc.hook_add(UC_HOOK_MEM_WRITE, mmio_write, begin=0x0200A000, end=0x0200AFFF)

        # Same pinned original dispatcher words. These tail-call installed callbacks.
        uc.mem_write(0x8000803C, bytes.fromhex("90cf1dee9c359ce5742093e5000052e312ff2f11130f1eee1eff2fe1"))
        uc.mem_write(0x80008058, bytes.fromhex("90cf1dee9c359ce5782093e5000052e312ff2f11700083e5130f0eee1eff2fe1"))
        for address in (0x8000803C, 0x80008058):
            def dispatcher_cp(machine, at, size, unused):
                machine.reg_write(UC_ARM_REG_R12, THREAD)
                machine.reg_write(UC_ARM_REG_PC, at + 4)
            uc.hook_add(UC_HOOK_CODE, dispatcher_cp, begin=address, end=address)

        def emit(machine, address, size, data):
            self.assertEqual(machine.reg_read(UC_ARM_REG_R0), 0x813F8A00)
            machine.reg_write(UC_ARM_REG_PC, machine.reg_read(UC_ARM_REG_LR))
        uc.hook_add(UC_HOOK_CODE, emit, begin=0x813F8900, end=0x813F8900)

        def clock(machine, address, size, data):
            state["raw"] += 100
            logical = state["raw"] * 4
            machine.reg_write(UC_ARM_REG_R0, logical & 0xFFFFFFFF)
            machine.reg_write(UC_ARM_REG_R1, logical >> 32)
            self.put(machine, board.DATA + 0x5C, self.word(machine, board.DATA + 0x5C) + 1)
            machine.reg_write(UC_ARM_REG_PC, machine.reg_read(UC_ARM_REG_LR))
        uc.hook_add(UC_HOOK_CODE, clock, begin=0x80007FF8, end=0x80007FF8)

        def resync_model(machine, address, size, data):
            state["resyncs"] += 1
            self.assertEqual(self.word(machine, CPU_DATA + 0xD8), 0)
            self.assertEqual(self.word(machine, CPU_DATA + 0xDC), 0)
            self.assertFalse(self.word(machine, CPU_DATA + 0x110) & 2)
            deadline = self.word(machine, CPU_DATA + 0x108)
            self.assertGreater(deadline, state["raw"] * 4)
            machine.reg_write(UC_ARM_REG_R0, deadline - state["raw"] * 4)
            machine.reg_write(UC_ARM_REG_PC, 0x80008058)
        uc.hook_add(UC_HOOK_CODE, resync_model, begin=0x800D5F54, end=0x800D5F54)

        def automatic_irq(machine, address, size, data):
            # Model entry only at the wait loop, with a genuine banked IRQ mode.
            if not state["inject"] or not state["auto"]:
                return
            cpsr = machine.reg_read(UC_ARM_REG_CPSR)
            if cpsr & 0x80 or not (state["enabled"][0] & 0x20000):
                return
            if state["delivered"] >= 2 or state.get("fired_match") == state["match"]:
                return
            state["fired_match"] = state["match"]
            state["raw"] = state["match"] + 10
            state["delivered"] += 1
            machine.reg_write(UC_ARM_REG_CPSR, (cpsr & ~0x3F) | 0x92)
            machine.reg_write(UC_ARM_REG_SPSR, cpsr)
            machine.reg_write(UC_ARM_REG_LR, address + 4)
            machine.reg_write(UC_ARM_REG_PC, board.IRQ_ENTRY)
        uc.hook_add(UC_HOOK_CODE, automatic_irq, begin=board.COMPLETE, end=board.FAIL - 4)
        return uc, state

    def run_to(self, uc, start, stops, count=30000):
        found = []
        hooks = []
        for stop in stops:
            def finish(machine, address, size, data):
                found.append(address)
                machine.emu_stop()
            hooks.append(uc.hook_add(UC_HOOK_CODE, finish, begin=stop, end=stop))
        try:
            uc.emu_start(start, 0, count=count)
        finally:
            for hook in hooks:
                uc.hook_del(hook)
        self.assertEqual(len(found), 1, f"unbounded/model exhausted at {uc.reg_read(UC_ARM_REG_PC):#x}")
        return found[0]

    def setup(self, uc):
        return self.run_to(uc, board.SETUP, (0x800D8786, board.REPORT))

    def test_setup_isolates_sources_preserves_groups_and_all_caller_registers(self):
        uc, state = self.machine()
        for i, reg in enumerate(REGS):
            uc.reg_write(reg, 0x12345600 + i)
        before = [uc.reg_read(r) for r in REGS]
        old_sp, old_cpsr = uc.reg_read(UC_ARM_REG_SP), uc.reg_read(UC_ARM_REG_CPSR)
        self.assertEqual(self.setup(uc), 0x800D8786)
        self.assertEqual([uc.reg_read(r) for r in REGS], before)
        self.assertEqual(uc.reg_read(UC_ARM_REG_SP), old_sp)
        self.assertEqual(uc.reg_read(UC_ARM_REG_CPSR) & ~0x20, old_cpsr)
        self.assertEqual(self.field(uc, "STATE"), 1)
        self.assertEqual(state["enabled"], [0xFFFF, 0])
        self.assertEqual(state["group"], 0xA55A0000)
        self.assertEqual([v for a, v in state["writes"] if a == GICC + 0x10], [])
        self.assertEqual([v for a, v in state["writes"] if a in (DIST, GICC, DIST + 0x80)], [])
        self.assertEqual(state["priority"][DIST + 0x410], 0xA0A0A0A0)
        self.assertTrue(self.field(uc, "CONFIG") & 8)
        self.assertEqual(state["pmr"], 0xF0)

    def test_setup_rejects_unsupported_control_active_source_and_failed_readbacks(self):
        for options, error in ((dict(cpu_ctl=0), 2), (dict(cpu_ctl=9), 2),
                               (dict(dist_ctl=0), 2), (dict(active=0x20000), 3),
                               (dict(stuck_enable=True), 4),
                               (dict(priority_writable=False), 4), (dict(mpidr=1), 1)):
            with self.subTest(options=options):
                uc, _ = self.machine(**options)
                self.assertEqual(self.setup(uc), board.REPORT)
                self.assertEqual(self.field(uc, "IRQ1"), error)

    def test_pre_sgi_sample_is_one_read_before_existing_writes_and_never_relaxes_guard(self):
        for before in (0, 0x0000A0A0, 0xA0A0A0A0, 0xF0F0F0F0):
            with self.subTest(before=hex(before)):
                uc, state = self.machine(read_sequences={DIST + 0x40C: (before, 0x0000F0F0)})
                self.assertEqual(self.setup(uc), board.REPORT)
                self.assertEqual((self.field(uc, "IRQ1"), self.field(uc, "STATE")), (4, 0))
                self.assertEqual(self.word(uc, board.DATA + 0x494), before)
                self.assertEqual(self.word(uc, board.DATA + 0x488), 0x0000F0F0)
                self.assertEqual(state["reads"].count(DIST + 0x40C), 2)
                self.assertEqual(state["read_sequences"][DIST + 0x40C], [])
                first = state["accesses"].index(("read", DIST + 0x40C))
                self.assertEqual(state["accesses"][first:first + 9], [
                    ("read", DIST + 0x40C),
                    *(("write", DIST + offset, 0xF0F0F0F0)
                      for offset in (0x400, 0x404, 0x408, 0x40C)),
                    *(("read", DIST + offset) for offset in (0x400, 0x404, 0x408, 0x40C)),
                ])
                self.assertEqual(self.word(uc, board.DATA + 0x434), 0xFFFFA5A5)
                self.assertEqual(self.word(uc, board.DATA + 0x438), 0x20000)
                self.assertEqual(self.word(uc, board.DATA + 0x42C), 0)
                self.assertFalse(any(address in state["reads"]
                                     for address in (GICC + 0xC, DIST + 0x410, DIST + 0xC04)))

        uc, state = self.machine(stuck_enable=True)
        self.put(uc, board.DATA + 0x494, 0xDEADBEEF)
        self.assertEqual(self.setup(uc), board.REPORT)
        self.assertEqual(self.word(uc, board.DATA + 0x494), 0)
        self.assertNotIn(DIST + 0x40C, state["reads"])

    def test_setup_readback_failures_report_exact_guard_register_and_predicate(self):
        cases = [
            (dict(stuck_enable=True), DIST + 0x100, 0xFFFFA5A5, 0, 0xFFFF0000),
            (dict(read_overrides={DIST + 0x104: 0x80000001}),
             DIST + 0x104, 0x80000001, 0, 0xFFFFFFFF),
            *( (dict(read_overrides={DIST + off: 0xE0F00000}),
                 DIST + off, 0xE0F00000, 0xF0F0F0F0, 0xFFFFFFFF)
               for off in (0x400, 0x404, 0x408, 0x40C) ),
            (dict(read_overrides={DIST + 0x410: 0}),
             DIST + 0x410, 0, 0xA000, 0xFF00),
            (dict(read_overrides={DIST + 0xC04: 0}),
             DIST + 0xC04, 0, 8, 8),
            (dict(read_overrides={GICC + 4: 0x80}),
             GICC + 4, 0x80, 0xF0, 0xFF),
        ]
        for options, address, got, expected, mask in cases:
            with self.subTest(address=hex(address), options=options):
                uc, state = self.machine(**options)
                self.assertEqual(self.setup(uc), board.REPORT)
                self.assertEqual((self.field(uc, "IRQ1"), self.field(uc, "STATE")), (4, 0))
                pc, actual_address, actual_got, actual_expected, actual_mask = struct.unpack(
                    "<5I", uc.mem_read(board.DATA + 0x480, 20))
                self.assertEqual((actual_address, actual_got, actual_expected, actual_mask),
                                 (address, got, expected, mask))
                self.assertNotEqual(got & mask, expected)
                self.assertTrue(board.SETUP <= pc < board.SETUP + 0x300)
                guard = next(Cs(CS_ARCH_ARM, CS_MODE_ARM).disasm(
                    self.page[pc-board.VA:pc-board.VA+4], pc))
                self.assertEqual(guard.mnemonic, "tst" if mask == 8 else "cmp")
                self.assertEqual(state["writes"][-1], (DIST + 0x180, 0x20000))
                self.assertFalse(any(a in (DIST, GICC, DIST + 0x80, GICC + 0x10)
                                     for a, _ in state["writes"]))

    def test_irq_preserves_full_exception_state_for_a32_and_thumb_interruption(self):
        for thumb in (0, 0x20):
            uc, state = self.machine()
            for i, reg in enumerate(REGS):
                uc.reg_write(reg, 0xABCDE000 + i)
            before = [uc.reg_read(r) for r in REGS]
            state["match"], state["raw"] = 900, 1000
            saved = 0xA80F0113 | thumb  # I clear, all flags/GE/Q/A/F carried through SPSR.
            uc.reg_write(UC_ARM_REG_CPSR, 0x193)
            uc.reg_write(UC_ARM_REG_SP, STACK + 0x2000)
            uc.reg_write(UC_ARM_REG_LR, 0xDEADBEEF)
            uc.reg_write(UC_ARM_REG_CPSR, 0x192)
            uc.reg_write(UC_ARM_REG_SPSR, saved)
            uc.reg_write(UC_ARM_REG_LR, RETURN + 4)
            self.assertEqual(self.run_to(uc, board.IRQ_ENTRY, (RETURN, board.REPORT)), RETURN)
            self.assertEqual([uc.reg_read(r) for r in REGS], before)
            self.assertEqual(uc.reg_read(UC_ARM_REG_CPSR), saved)
            self.assertEqual(uc.reg_read(UC_ARM_REG_SP), STACK + 0x2000)
            self.assertEqual(uc.reg_read(UC_ARM_REG_LR), 0xDEADBEEF)
            self.assertEqual(self.field(uc, "IRQS"), 1)
            self.assertEqual(self.field(uc, "EOIS"), 1)
            self.assertEqual(state["writes"], [(GICC + 0x10, 17)])

    def test_unexpected_actual_token_is_eoied_exactly_but_spurious_is_not(self):
        for token, eoi in ((0x401, [0x401]), (0x415, [0x415]), (0x11A, [0x11A]), (1023, []), (1020, [])):
            with self.subTest(token=token):
                uc, state = self.machine()
                state["token"] = token
                uc.reg_write(UC_ARM_REG_CPSR, 0x192)
                uc.reg_write(UC_ARM_REG_SPSR, 0x193)
                uc.reg_write(UC_ARM_REG_LR, RETURN + 4)
                self.assertEqual(self.run_to(uc, board.IRQ_ENTRY, (RETURN, board.REPORT)), board.REPORT)
                self.assertEqual(self.field(uc, "IRQ1"), 7)
                self.assertEqual([v for a, v in state["writes"] if a == GICC + 0x10], eoi)

    def test_two_deadlines_two_irqs_and_expired_masked_window(self):
        uc, state = self.machine()
        self.assertEqual(self.setup(uc), 0x800D8786)
        state["inject"] = True
        # Shorten only the fixed masked-window loop; getdec still proves expiry.
        def accelerate(machine, address, size, data):
            if machine.reg_read(UC_ARM_REG_R7) == 0x100000:
                state["raw"] = state["match"] + 10
                machine.reg_write(UC_ARM_REG_R7, 1)
        uc.hook_add(UC_HOOK_CODE, accelerate, begin=board.COMPLETE, end=board.FAIL - 4)
        self.assertEqual(self.run_to(uc, board.COMPLETE, (board.REPORT,), count=100000), board.REPORT)
        self.assertEqual(self.field(uc, "IRQ1"), 0)
        self.assertEqual(self.field(uc, "STATE"), 3)
        self.assertEqual(self.field(uc, "IRQS"), 2)
        self.assertEqual(self.field(uc, "EOIS"), 2)
        self.assertEqual(self.field(uc, "MASKED"), 2)
        self.assertEqual(state["resyncs"], 2)
        self.assertEqual(state["tokens"], [17, 17])
        self.assertEqual([v for a, v in state["writes"] if a == GICC + 0x10], [17, 17])
        self.assertEqual(self.word(uc, board.DATA + 0xC0), 0)

    def test_wait_timeout_is_finite_and_source_is_masked_before_failure_report(self):
        uc, state = self.machine()
        self.setup(uc)
        def accelerate(machine, address, size, data):
            if machine.reg_read(UC_ARM_REG_R7) == 0x1000000:
                machine.reg_write(UC_ARM_REG_R7, 1)
        uc.hook_add(UC_HOOK_CODE, accelerate, begin=board.COMPLETE, end=board.FAIL - 4)
        self.assertEqual(self.run_to(uc, board.COMPLETE, (board.REPORT,)), board.REPORT)
        self.assertEqual(self.field(uc, "IRQ1"), 9)
        self.assertFalse(state["enabled"][0] & 0x20000)
        self.assertEqual(state["tokens"], [])

    def test_guarded_hooks_and_metadata_reject_unexpected_original_bytes(self):
        size = board.PATCHES[-1][0] - 0x80001000 + 4
        original = bytearray(size)
        for address, expected, _, _ in board.PATCHES:
            original[address - 0x80001000:address - 0x80001000 + 4] = expected
        address, expected, replacement, _ = board.IDLE_SETUP_SKIP
        original[address - 0x80001000:address - 0x80001000 + 4] = expected
        patched, plan = board.patch_hooks(bytes(original), lambda a, b: b"abcd", (0x80000E70, 0x80000E80))
        self.assertEqual(len(patched), len(original))
        self.assertEqual(len(plan), 3)
        self.assertEqual(patched[address - 0x80001000:address - 0x80001000 + 4], replacement)
        for address, _, _, _ in (board.IDLE_SETUP_SKIP, *board.PATCHES):
            damaged = bytearray(original)
            damaged[address - 0x80001000] ^= 1
            with self.assertRaises(ValueError):
                board.patch_hooks(bytes(damaged), lambda a, b: b"abcd", (0x80000E70, 0x80000E80))
        manifest = board.manifest(self.page)
        self.assertEqual(manifest["irq_entry_va"], hex(board.IRQ_ENTRY))
        for offset in (0xF00, 0xF80, 0xFA4):
            damaged = bytearray(self.page)
            damaged[offset] ^= 1
            with self.assertRaises(ValueError):
                board.manifest(bytes(damaged))


if __name__ == "__main__":
    unittest.main()
