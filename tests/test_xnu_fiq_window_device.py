"""fw1 actual local pages/vector/rendering; no hardware delivery or MMU model."""
from pathlib import Path
import struct
import sys
import unittest

from capstone import Cs, CS_ARCH_ARM, CS_MODE_ARM
from unicorn import (Uc, UC_ARCH_ARM, UC_MODE_ARM, UC_HOOK_CODE, UC_HOOK_MEM_WRITE,
                     UC_PROT_READ, UC_PROT_WRITE, UC_PROT_EXEC)
from unicorn import arm_const as arm

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from build_kernel_entry_probe import assemble
from patch_aries_kernelcache import a32_branch
from test_xnu_exception import clang_path
import fiq_window as fw
import vm_bootstrap as vm
import printf_log as plog


class Fixture:
    """Explicit synthetic starting state; the actual five pages execute.

    Only the two final refresh loops are shortened. All capture, stack, gate,
    vector, formatter, renderer and failure-stripe instructions execute.
    """
    SP = 0x803E1F00

    def __init__(self, pages, code=None):
        vm_page, controller, default_code, templates, vectors = pages
        self.code = default_code if code is None else code
        self.details = fw.manifest(default_code, templates)
        self.uc = uc = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        uc.mem_map(0x813F5000, 0x7000)
        for address, data in ((vm.VA, vm_page), (plog.VA, controller),
                              (fw.VA, self.code), (fw.TEMPLATES, templates)):
            uc.mem_write(address, data)
            uc.mem_protect(address, 0x1000, UC_PROT_READ | UC_PROT_EXEC)
        uc.mem_map(0xFFFF0000, 0x1000)
        uc.mem_write(0xFFFF0000, vectors)
        uc.mem_protect(0xFFFF0000, 0x1000, UC_PROT_READ | UC_PROT_EXEC)
        uc.mem_map(0x803E0000, 0x4000, UC_PROT_READ | UC_PROT_WRITE)
        uc.mem_write(0x803E0000, b"\xCC" * 0x4000)
        uc.mem_map(0x90000000, 0x300000, UC_PROT_READ | UC_PROT_WRITE)
        uc.mem_write(0x90000000, b"\xA7" * 0x300000)
        uc.mem_write(vm.DATA+0x60, struct.pack("<3I", 0, 8, 0x800D8710))
        for address in (0x05100000, 0x04700000):
            uc.mem_map(address, 0x1000, UC_PROT_READ | UC_PROT_WRITE)
        uc.reg_write(arm.UC_ARM_REG_CPSR, 0x60000193)
        for i in range(13):
            uc.reg_write(getattr(arm, f"UC_ARM_REG_R{i}"), 0x12340000+i)
        uc.reg_write(arm.UC_ARM_REG_SP, self.SP)
        uc.reg_write(arm.UC_ARM_REG_LR, 0xDEADBEE0)
        self.trace, self.private_writes, self.gate_writes = [], [], []
        self.draws, self.mmio = [], []
        self.stop_before = self.on_code = self.stopped_at = None
        self._delays = {fw.VA+offset for offset in self.details["delay_offsets"]}
        uc.hook_add(UC_HOOK_CODE, self._code)
        uc.hook_add(UC_HOOK_MEM_WRITE, self._write)

    def _code(self, machine, pc, size, _):
        if fw.VA <= pc < fw.VA+0x1000 or vm.VA <= pc < plog.VA+0x1000 or pc in (
                0xFFFF001C, 0xFFFF01C0, fw.DRAW_LINE, fw.FORMAT_HEX8):
            self.trace.append(pc)
        if pc in self._delays:
            machine.reg_write(arm.UC_ARM_REG_R3, 1)
        if self.on_code:
            self.on_code(self, pc, size)
        if pc == fw.DRAW_LINE:
            text = bytes(machine.mem_read(machine.reg_read(arm.UC_ARM_REG_R0), 32))
            self.draws.append((machine.reg_read(arm.UC_ARM_REG_R1), text))
        if pc in (fw.HALT, self.stop_before):
            self.stopped_at = pc
            machine.emu_stop()

    def _write(self, machine, access, address, size, value, _):
        if fw.RECORD <= address < fw.STACK_TOP:
            self.private_writes.append((address, size, value))
        if fw.GATE <= address < fw.GATE+4:
            self.gate_writes.append((address, size, value))
        if address in (0x0510000C, 0x04700090):
            self.mmio.append((address, size, value))

    def run(self, pc=fw.START, stop_before=None, on_code=None, count=10_000_000):
        self.stop_before, self.on_code = stop_before, on_code
        self.uc.emu_start(pc, 0, count=count)
        return self.record()

    def record(self):
        return bytes(self.uc.mem_read(fw.RECORD, 64))

    def word(self, address):
        return struct.unpack("<I", self.uc.mem_read(address, 4))[0]

    def clear_observations(self):
        self.trace.clear()
        self.private_writes.clear()
        self.gate_writes.clear()
        self.draws.clear()
        self.mmio.clear()

    def enter_fiq(self, saved_cpsr=None, raw_lr=0x813F57E8, raw=(0x01234567, 0x89ABCDEF, 0x13579BDF)):
        saved_cpsr = self.uc.reg_read(arm.UC_ARM_REG_CPSR) if saved_cpsr is None else saved_cpsr
        self.uc.reg_write(arm.UC_ARM_REG_CPSR, (saved_cpsr & ~0x3F) | 0x11)
        self.uc.reg_write(arm.UC_ARM_REG_SPSR, saved_cpsr)
        self.uc.reg_write(arm.UC_ARM_REG_LR, raw_lr)
        # Deliberately unmapped stack: the entry cannot depend on its old SP.
        self.uc.reg_write(arm.UC_ARM_REG_SP, 0x76543000)
        for i, value in enumerate(raw):
            self.uc.reg_write(getattr(arm, f"UC_ARM_REG_R{i}"), value)
        self.clear_observations()
        return saved_cpsr


class FiqWindowDeviceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        compiler = clang_path()
        if not compiler:
            raise unittest.SkipTest("Clang is not installed")
        definitions = {"XNU_PRINTF_LOG": 1, "XNU_PRINTF_ENTRY_DIAGNOSTICS": 1,
                       "XNU_PRINTF_SCTLR_DIAGNOSTICS": 1,
                       "XNU_SHIM_CODE_END": 0x813FA000, "XNU_SHIM_RESERVED_BYTES": 0x8000}
        vm_page = bytearray(assemble(compiler, definitions, vm.SOURCE, section=vm.SECTION))
        controller = bytearray(assemble(compiler, definitions, plog.SOURCE, section=plog.SECTION))
        cls.original_guard = bytes(controller[0x30:0x3C])
        struct.pack_into("<I", vm_page, fw.START-vm.VA, a32_branch(fw.START, fw.ARM_WINDOW))
        struct.pack_into("<I", vm_page, fw.END-vm.VA, a32_branch(fw.END, fw.FINISH_WINDOW))
        struct.pack_into("<I", controller, 0x3C, a32_branch(plog.VA+0x3C, fw.F1_SKIP))
        code, templates = fw.build(compiler)
        vectors = bytearray(assemble(compiler, {"XNU_DGT_PROVIDER": 1, "XNU_EXCEPTION_REGISTERS": 1},
                                    ROOT/"shim/aries_xnu_exception_report.S",
                                    section=b".text.aries_xnu_exception"))
        struct.pack_into("<I", vectors, 0x1C, a32_branch(0xFFFF001C, 0xFFFF01C0))
        vectors[0x1C0:0x1C8] = bytes.fromhex("04f01fe5")+struct.pack("<I", fw.ENTRY)
        cls.pages = (bytes(vm_page), bytes(controller), code, templates, bytes(vectors))
        cls.details = fw.manifest(code, templates)

    def fixture(self, **kwargs):
        return Fixture(self.pages, **kwargs)

    def armed(self, **kwargs):
        fixture = self.fixture(**kwargs)
        fixture.run(stop_before=fw.RESUME)
        self.assertEqual(fixture.word(fw.GATE), fw.ARMED)
        fixture.clear_observations()
        return fixture

    def test_f0_actual_window_returns_with_full_report_and_original_guard(self):
        for cpsr in (0x60000193, 0xA0000093, 0x20000193):
            with self.subTest(cpsr=hex(cpsr)):
                f = self.fixture()
                f.uc.reg_write(arm.UC_ARM_REG_CPSR, cpsr)
                result = fw.decode(f.run())
                self.assertEqual((result["state"], result["commit"], result["error"], result["controller_stage"]),
                                 (4, fw.RETURNED, 0, 2))
                self.assertEqual((result["pre_svc_cpsr"], result["controller_cpsr"]), (cpsr, cpsr))
                self.assertEqual(result["pre_svc_sp"], f.SP)
                self.assertEqual(tuple(result[name] for name in fw.RECORD_FIELDS[3:9]), (0,)*6)
                self.assertEqual(f.word(fw.GATE), 0)
                self.assertEqual(f.draws[0][1], b"FW1 RETURN".ljust(31)+b"\0")
                self.assertEqual(len(f.draws), 23)
                self.assertEqual(f.stopped_at, fw.HALT)
                self.assertEqual(f.mmio, [(0x0510000C, 4, 1), (0x04700090, 4, 1)])
                self.assertEqual(self.pages[1][0x30:0x3C], fw.GUARD_BYTES)
                self.assertEqual(self.original_guard, fw.GUARD_BYTES)
                self.assertNotIn(0x800310B2, f.trace)
                self.assertNotIn(fw.F1_SKIP, f.trace)

    def test_arm_restores_all_gprs_flags_sp_lr_before_original_window(self):
        f = self.fixture()
        before = [f.uc.reg_read(getattr(arm, f"UC_ARM_REG_R{i}")) for i in range(13)]
        f.run(stop_before=fw.RESUME)
        after = [f.uc.reg_read(getattr(arm, f"UC_ARM_REG_R{i}")) for i in range(13)]
        before[1] = 0                 # Displaced original MOV r1,#0.
        self.assertEqual(after, before)
        self.assertEqual(f.uc.reg_read(arm.UC_ARM_REG_CPSR), 0x60000193)
        self.assertEqual(f.uc.reg_read(arm.UC_ARM_REG_SP), f.SP)
        self.assertEqual(f.uc.reg_read(arm.UC_ARM_REG_LR), 0xDEADBEE0)
        self.assertEqual(bytes(f.uc.mem_read(fw.BUFFER, 32)), bytes(32))
        self.assertEqual(struct.unpack("<16I", f.uc.mem_read(fw.STACK_BOTTOM, 64)), (fw.CANARY_A,)*16)

    def test_f1_skip_is_stage5_and_terminal_failure_without_logger_or_renderer(self):
        f = self.fixture()
        f.uc.reg_write(arm.UC_ARM_REG_CPSR, 0x600001D3)
        result = fw.decode(f.run())
        self.assertEqual((result["controller_stage"], result["state"], result["commit"], result["error"]),
                         (5, 3, 0, 7))
        self.assertIn(fw.F1_SKIP, f.trace)
        self.assertFalse(f.draws)
        self.assertNotIn(fw.FORMAT_HEX8, f.trace)
        self.assertEqual(f.uc.reg_read(arm.UC_ARM_REG_SP), f.SP)

    def test_unarmed_old_record_and_each_initialization_store_prefix_are_no_write_halts(self):
        source = self.fixture()
        snapshots = []
        seen = set()
        def take(f, pc, size):
            if pc == fw.VA+self.details["arm_store_offset"]:
                return
            if not (fw.ARM_WINDOW <= pc < fw.ARM_WINDOW+0x200):
                return
            instruction = next(Cs(CS_ARCH_ARM, CS_MODE_ARM).disasm(bytes(f.uc.mem_read(pc, size)), pc))
            if instruction.mnemonic.startswith("str"):
                key = (pc, bytes(f.uc.mem_read(fw.RECORD, 160)))
                if key not in seen:
                    seen.add(key)
                    snapshots.append((bytes(f.uc.mem_read(fw.RECORD, 160)), f.uc.reg_read(arm.UC_ARM_REG_CPSR)))
        source.run(stop_before=fw.RESUME, on_code=take)
        self.assertGreater(len(snapshots), 40)
        # Include an explicitly stale completed record with the fresh gate zero.
        stale = bytearray(b"\xFF"*160)
        struct.pack_into("<3I", stale, 0, fw.ARMED, 2, fw.CAPTURED)
        snapshots.append((bytes(stale), 0x60000193))
        for index, (private, saved) in enumerate(snapshots):
            with self.subTest(prefix=index):
                f = self.fixture()
                f.uc.mem_write(fw.RECORD, private)
                f.enter_fiq(saved_cpsr=saved)
                before = bytes(f.uc.mem_read(fw.RECORD, 160))
                f.run(0xFFFF001C)
                self.assertEqual(bytes(f.uc.mem_read(fw.RECORD, 160)), before)
                self.assertFalse(f.private_writes)
                self.assertFalse(f.gate_writes)
                self.assertFalse(f.draws)
                self.assertFalse(f.mmio)

    def test_raw_actual_vector_capture_reads_back_all_six_values_and_does_not_resume(self):
        for raw_lr, raw in ((0x813F57E8, (0x01234567, 0x89ABCDEF, 0x13579BDF)), (0, (0, 0xFFFFFFFF, 1))):
            with self.subTest(raw=raw):
                f = self.armed()
                saved = f.enter_fiq(raw_lr=raw_lr, raw=raw)
                entry = f.uc.reg_read(arm.UC_ARM_REG_CPSR)
                result = fw.decode(f.run(0xFFFF001C))
                self.assertEqual(tuple(result[name] for name in fw.RECORD_FIELDS[3:9]), (entry, saved, raw_lr)+raw)
                self.assertEqual((result["state"], result["commit"], result["error"]), (2, fw.CAPTURED, 0))
                self.assertEqual(f.word(fw.GATE), 0)
                self.assertEqual(f.draws[0][1], b"FW1 RAW".ljust(31)+b"\0")
                for pc in (0xFFFF001C, 0xFFFF01C0, fw.ENTRY, fw.FORMAT_HEX8, fw.DRAW_LINE):
                    self.assertIn(pc, f.trace)
                self.assertNotIn(fw.FINISH_WINDOW, f.trace)
                self.assertEqual(f.uc.reg_read(arm.UC_ARM_REG_SP), fw.STACK_TOP)
                self.assertEqual([(address, size, value) for address, size, value in f.private_writes
                                  if fw.RECORD+0xC <= address < fw.RECORD+0x24],
                                 [(fw.RECORD+0xC+i*4, 4, value)
                                  for i, value in enumerate((entry, saved, raw_lr)+raw)])

    def test_each_raw_str_omitted_fails_live_readback_before_rendering(self):
        capture_size = self.details["code_ranges"]["capture"][1]
        instructions = list(Cs(CS_ARCH_ARM, CS_MODE_ARM).disasm(self.pages[2][:capture_size], fw.VA))
        stores = [i for i in instructions if i.mnemonic == "str" and i.op_str.startswith(
            ("r8, [fp, #0xc]", "sb, [fp, #0x10]", "sl, [fp, #0x14]", "r0, [fp, #0x18]", "r1, [fp, #0x1c]", "r2, [fp, #0x20]"))]
        self.assertEqual(len(stores), 6)
        for store in stores:
            with self.subTest(pc=hex(store.address)):
                code = bytearray(self.pages[2])
                code[store.address-fw.VA:store.address-fw.VA+4] = bytes.fromhex("0000a0e1")
                f = self.armed(code=bytes(code))
                saved = f.enter_fiq()
                expected = (f.uc.reg_read(arm.UC_ARM_REG_CPSR), saved, 0x813F57E8,
                            0x01234567, 0x89ABCDEF, 0x13579BDF)
                f.uc.mem_write(fw.RECORD+0xC, struct.pack("<6I", *(value ^ 0xFFFFFFFF for value in expected)))
                result = fw.decode(f.run(0xFFFF001C))
                self.assertEqual((result["state"], result["commit"], result["error"]), (3, 0, 6))
                self.assertFalse(f.draws)

    def test_zero_omitted_store_can_pass_readback_while_precise_write_set_rejects(self):
        instructions = Cs(CS_ARCH_ARM, CS_MODE_ARM).disasm(
            self.pages[2][:self.details["code_ranges"]["capture"][1]], fw.VA)
        store = next(i for i in instructions if i.mnemonic == "str" and i.op_str == "r0, [fp, #0x18]")
        code = bytearray(self.pages[2])
        code[store.address-fw.VA:store.address-fw.VA+4] = bytes.fromhex("0000a0e1")
        f = self.armed(code=bytes(code))
        self.assertEqual(f.word(fw.RECORD+0x18), 0)
        f.enter_fiq(raw=(0, 0x89ABCDEF, 0x13579BDF))
        result = fw.decode(f.run(0xFFFF001C))
        # Required counterexample: equal old/new values are indistinguishable
        # to per-value readback and a completion cookie. The actual STR bytes
        # and the independent precise write-set requirement detect the loss.
        self.assertEqual((result["state"], result["commit"], result["shared_r0"]), (2, fw.CAPTURED, 0))
        self.assertFalse(any(address == fw.RECORD+0x18 for address, _, _ in f.private_writes))
        self.assertNotEqual(bytes(code[store.address-fw.VA:store.address-fw.VA+4]), store.bytes)

    def test_preclaim_second_saved_svc_writer_remains_a_first_event_counterexample(self):
        f = self.armed()
        f.enter_fiq(raw_lr=0x11111110, raw=(0x111, 0x222, 0x333))
        f.run(0xFFFF001C, stop_before=fw.VA+self.details["capture_disarm_offset"])
        self.assertEqual(f.word(fw.GATE), fw.ARMED)
        self.assertEqual((f.word(fw.RECORD+4), f.word(fw.RECORD+8)), (0, 0))
        # A second saved-SVC writer supplied before the ordinary gate STR can
        # still complete. This is a counterexample, not hardware/SMP emulation.
        f.enter_fiq(saved_cpsr=0xA0000193, raw_lr=0x22222220, raw=(0x444, 0x555, 0x666))
        result = fw.decode(f.run(0xFFFF001C))
        self.assertEqual((result["state"], result["commit"], result["lr_fiq"]), (2, fw.CAPTURED, 0x22222220))
        self.assertEqual(tuple(result[f"shared_r{i}"] for i in range(3)), (0x444, 0x555, 0x666))

    def test_non_nested_fiq_after_disarm_preserves_record_and_halts_without_writes(self):
        f = self.fixture()
        f.run()
        original = bytes(f.uc.mem_read(fw.RECORD, 160))
        f.enter_fiq(saved_cpsr=0x60000193)
        f.run(0xFFFF001C)
        self.assertEqual(bytes(f.uc.mem_read(fw.RECORD, 160)), original)
        self.assertFalse(f.private_writes)
        self.assertFalse(f.gate_writes)
        self.assertFalse(f.draws)
        self.assertFalse(f.mmio)

    def test_nested_reject_at_every_distinct_capture_and_helper_instruction_without_stack_reuse(self):
        source = self.armed()
        source.enter_fiq()
        snapshots = {}
        # Decode the actual ABI branch target; formatter/draw offsets are not
        # inferred from source line numbers or a previous reporter layout.
        instruction, = struct.unpack_from("<I", self.pages[4], 0x1A0)
        displacement = instruction & 0xFFFFFF
        if displacement & 0x800000:
            displacement -= 0x1000000
        helper_start = 0xFFFF01A8+displacement*4
        ranges = [(fw.ENTRY, fw.ENTRY+self.details["code_ranges"]["capture"][1]),
                  (fw.REPORT, fw.REPORT+self.details["code_ranges"]["report"][1]),
                  (helper_start, 0xFFFF0800)]
        def take(f, pc, size):
            if any(a <= pc < z for a, z in ranges) and pc not in snapshots:
                snapshots[pc] = bytes(f.uc.mem_read(fw.RECORD, 160))
        source.run(0xFFFF001C, on_code=take)
        self.assertGreater(len(snapshots), 100)
        self.assertIn(helper_start, snapshots)
        self.assertTrue(any(pc > helper_start for pc in snapshots if pc >= 0xFFFF0000))
        for pc, private in snapshots.items():
            with self.subTest(prefix=hex(pc)):
                f = self.fixture()
                f.uc.mem_write(fw.RECORD, private)
                f.uc.mem_write(fw.GATE, struct.pack("<I", fw.ARMED))
                f.enter_fiq(saved_cpsr=0x60000191)
                result = fw.decode(f.run(0xFFFF001C))
                self.assertEqual((result["state"], result["commit"], result["error"]), (3, 0, 1))
                self.assertEqual(f.uc.reg_read(arm.UC_ARM_REG_SP), 0x76543000)
                self.assertFalse(f.draws)
                self.assertNotIn(fw.FORMAT_HEX8, f.trace)
                self.assertEqual(bytes(f.uc.mem_read(fw.BUFFER, 96)), private[64:])
                self.assertEqual({a for a, _, _ in f.private_writes}, {fw.RECORD+8, fw.RECORD+4, fw.RECORD+0x30})
                self.assertEqual(bytes(f.uc.mem_read(fw.RECORD+0xC, 0x24)), private[0xC:0x30])

    def test_all_report_characters_have_glyphs_and_independent_full_framebuffer_raster_matches(self):
        f = self.fixture()
        f.run()
        expected = bytearray(b"\xA7"*0x300000)
        vectors = self.pages[4]
        font_map, glyphs = vectors[0x800:0x840], vectors[0x840:0x980]
        for index, (address, text) in enumerate(f.draws):
            self.assertEqual(address, 0x90008730+index*0x8700)
            for char in text.split(b"\0", 1)[0]:
                if char != 32:
                    self.assertNotEqual(font_map[char-32], 0, chr(char))
            for y in range(16):
                raster = bytearray()
                for char in text.split(b"\0", 1)[0]:
                    bits = glyphs[font_map[char-32]*8+y//2]
                    for x in range(8):
                        raster.extend(bytes([255 if bits & (0x80 >> x) else 0])*6)
                    raster.extend(bytes(6))
                begin = address-0x90000000+y*2160
                expected[begin:begin+len(raster)] = raster
        actual = bytes(f.uc.mem_read(0x90000000, 0x300000))
        # Private initialization/report buffers are separate from visible pixels.
        self.assertEqual(actual[:0x2A2000], expected[:0x2A2000])
        self.assertEqual(actual[0x2A3000:], expected[0x2A3000:])


if __name__ == "__main__":
    unittest.main()
