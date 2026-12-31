"""Execute the actual reporter instructions, with synthetic exception registers.

This checks capture/format/draw code, not Krait exception delivery, MMU/cache
attributes, physical memory ownership, or real MDP/DSI hardware behavior.
"""
import struct
import unittest

from capstone import CS_ARCH_ARM, CS_MODE_ARM, CS_MODE_LITTLE_ENDIAN, Cs
from test_xnu_exception import clang_path
import build_kernel_mmu_probe as probe

try:
    from unicorn import Uc, UC_ARCH_ARM, UC_MODE_ARM, UC_HOOK_CODE, UC_HOOK_MEM_WRITE
    from unicorn import UC_PROT_READ, UC_PROT_EXEC
    from unicorn.arm_const import (UC_ARM_REG_CPSR, UC_ARM_REG_SPSR, UC_ARM_REG_SP,
                                   UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R3,
                                   UC_ARM_REG_R7, UC_ARM_REG_R8, UC_ARM_REG_R4,
                                   UC_ARM_REG_R6, UC_ARM_REG_R0, UC_ARM_REG_R1,
                                   UC_ARM_REG_R2)
except ImportError:
    Uc = None

HIGH = 0xFFFF0000
FB = 0x90000000
SCRATCH = 0x902A2000
RECORD = SCRATCH + 0x980
PITCH = 2160
ROW_OFFSETS = (0x8730, 0x10E30, 0x19530, 0x21C30, 0x2A330, 0x32A30)
REGISTER_ROW_OFFSETS = (0x3B130, 0x43830, 0x4BF30)


@unittest.skipUnless(Uc, "install unicorn==2.1.4 from requirements-ci.txt")
class ExceptionEmulationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        clang = clang_path()
        if not clang:
            raise unittest.SkipTest("Clang is not installed")
        cls.page = probe.assemble(clang, {}, probe.EXCEPTION_SOURCE,
                                  section=b".text.aries_xnu_exception")
        cls.register_page = probe.assemble(clang, {"XNU_EXCEPTION_REGISTERS": 1},
                                           probe.EXCEPTION_SOURCE,
                                           section=b".text.aries_xnu_exception")

    def run_report(self, kind, saved_cpsr, raw_lr, fsr=0, far=0, locked=False, pre_cpsr=0,
                   registers=False, raw_registers=(0, 0, 0)):
        page = self.register_page if registers else self.page
        instructions = list(Cs(CS_ARCH_ARM, CS_MODE_ARM | CS_MODE_LITTLE_ENDIAN).disasm(
            page[0x200:0x800], HIGH + 0x200))
        uc = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        uc.mem_map(HIGH, 0x1000)
        uc.mem_write(HIGH, page)
        uc.mem_protect(HIGH, 0x1000, UC_PROT_READ | UC_PROT_EXEC)
        uc.mem_map(0x80004000, 0x1000)
        uc.mem_write(0x80004000, page)
        uc.mem_protect(0x80004000, 0x1000, UC_PROT_READ | UC_PROT_EXEC)
        uc.mem_map(FB, 0x300000)
        uc.mem_write(FB, bytes([0x55]) * 0x300000)
        # The shim clears lock and snapshot before arm_init. Synthetic reports
        # must also initialize both words; framebuffer contents are not zero.
        uc.mem_write(RECORD, struct.pack("<I", int(locked)))
        uc.mem_write(RECORD + 44, struct.pack("<I", pre_cpsr))
        record_before = bytes(uc.mem_read(RECORD, 0x80))
        for base in (0x05100000, 0x04700000):
            uc.mem_map(base, 0x1000)
        mmio = []
        reads = []
        halted = []
        if kind <= 3:
            uc.reg_write(UC_ARM_REG_CPSR, 0x1DB if kind == 1 else 0x1D7)
            uc.reg_write(UC_ARM_REG_SPSR, saved_cpsr)
            entry = HIGH + {1: 0x04, 2: 0x0C, 3: 0x10}[kind]
        else:
            uc.reg_write(UC_ARM_REG_CPSR, saved_cpsr)
            entry = 0x80004000 + (0x180 if kind == 4 else 0x190) + 1
        uc.reg_write(UC_ARM_REG_SP, 0xDEAD0000)  # Intentionally unmapped old stack.
        uc.reg_write(UC_ARM_REG_LR, raw_lr)
        for register, value in zip((UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2),
                                   raw_registers):
            uc.reg_write(register, value)

        def cp15_read(machine, address, size, item):
            reads.append(item.op_str)
            machine.reg_write(UC_ARM_REG_R7 if ", r7," in item.op_str else UC_ARM_REG_R8,
                              fsr if ", r7," in item.op_str else far)
            machine.reg_write(UC_ARM_REG_PC, address + size)

        def shorten_wait(machine, address, size, data):
            machine.reg_write(UC_ARM_REG_R3, 1)

        def halt(machine, address, size, data):
            halted.append(address)
            machine.emu_stop()

        for index, item in enumerate(instructions):
            if item.mnemonic == "mrc":
                uc.hook_add(UC_HOOK_CODE, cp15_read, item, begin=item.address, end=item.address)
            if (item.mnemonic == "subs" and item.op_str == "r3, r3, #1"
                    and instructions[index + 1].mnemonic == "bne"
                    and instructions[index + 1].op_str == f"#0x{item.address:x}"):
                uc.hook_add(UC_HOOK_CODE, shorten_wait, begin=item.address, end=item.address)
            if item.mnemonic == "b" and item.op_str == f"#0x{item.address:x}":
                uc.hook_add(UC_HOOK_CODE, halt, begin=item.address, end=item.address)

        def store(machine, access, address, size, value, data):
            mmio.append((address, size, value))
        for base in (0x05100000, 0x04700000):
            uc.hook_add(UC_HOOK_MEM_WRITE, store, begin=base, end=base + 0xFFF)
        uc.emu_start(entry, 0, count=10_000_000)
        self.assertTrue(halted, f"reporter did not halt; PC={uc.reg_read(UC_ARM_REG_PC):#x}")
        if locked:
            self.assertEqual(bytes(uc.mem_read(RECORD, 0x80)), record_before)
            self.assertEqual(mmio, [])
            self.assertEqual(reads, [])
            return

        expected_pc = ({1: raw_lr - (2 if saved_cpsr & 0x20 else 4),
                        2: raw_lr - 4, 3: raw_lr - 8,
                        4: 0x80026D80, 5: 0x80027096}[kind])
        expected_fsr, expected_far = ((fsr, far) if kind in (2, 3) else (0, 0))
        self.assertEqual(struct.unpack("<7I", uc.mem_read(RECORD, 28)),
                         (1, kind, expected_pc, raw_lr, saved_cpsr, expected_fsr, expected_far))
        self.assertEqual(struct.unpack("<I", uc.mem_read(RECORD + 44, 4))[0], pre_cpsr)
        if registers:
            self.assertEqual(struct.unpack("<3I", uc.mem_read(RECORD + 48, 12)), raw_registers)
        else:
            self.assertEqual(bytes(uc.mem_read(RECORD + 48, 12)), bytes([0x55]) * 12)
        self.assertEqual(len(reads), 2 if kind in (2, 3) else 0)
        self.assertEqual(mmio, [(0x0510000C, 4, 1), (0x04700090, 4, 1)])
        top = {1: SCRATCH + 0xE00, 2: SCRATCH + 0xF00, 3: SCRATCH + 0xF00,
               4: SCRATCH + 0x1000, 5: SCRATCH + 0x1000}[kind]
        self.assertEqual(uc.reg_read(UC_ARM_REG_SP), top - 64)
        self.assertEqual(bytes(uc.mem_read(top - 0x100, 0x100 - 104)), bytes([0x55]) * (0x100 - 104))
        udf_header = f"UDF PRE: {pre_cpsr:08X}" if pre_cpsr else 'UDF PRE: N/A'
        lines = [('', udf_header, 'PREFETCH', 'DATA', 'PANIC', 'PANIC OPTIONS')[kind],
                 f"PC: {expected_pc:08X}",
                 f"{'EXC LR' if kind <= 3 else 'LR'}: {raw_lr:08X}",
                 f"CPSR: {saved_cpsr:08X}",
                 f"{'IFSR' if kind == 2 else 'DFSR'}: {fsr:08X}" if kind in (2, 3) else 'FSR: N/A',
                 f"{'IFAR' if kind == 2 else 'DFAR'}: {far:08X}" if kind in (2, 3) else 'FAR: N/A']
        words = struct.unpack("<11I", uc.mem_read(RECORD, 44))
        pointers = [words[7], SCRATCH + 0xAA0, words[10], SCRATCH + 0xAE0, words[8], words[9]]
        if registers:
            lines.extend(f"R{index}: {value:08X}" for index, value in enumerate(raw_registers))
            pointers.extend(SCRATCH + offset for offset in (0xC00, 0xC20, 0xC40))
        for pointer, expected in zip(pointers, lines):
            self.assertEqual(bytes(uc.mem_read(pointer, 32)), expected.ljust(31).encode() + b'\0')

        # Independent reference raster: a glyph pixel at (x,y) covers 2x2 RGB
        # pixels, followed by two black columns. Compare every output byte and
        # verify all unrelated framebuffer bytes are left alone.
        reference = bytearray([0x55]) * 0x300000
        font_map, glyphs = page[0x800:0x840], page[0x840:0x980]
        row_offsets = ROW_OFFSETS + REGISTER_ROW_OFFSETS if registers else ROW_OFFSETS
        for offset, text in zip(row_offsets, lines):
            for y in range(16):
                raster = bytearray()
                for char in text.ljust(31):
                    glyph = font_map[ord(char) - 32]
                    bits = glyphs[glyph * 8 + y // 2]
                    for x in range(8):
                        raster.extend(bytes([255 if bits & (0x80 >> x) else 0]) * 6)
                    raster.extend(bytes(6))
                start = offset + y * PITCH
                reference[start:start + len(raster)] = raster
        result = bytes(uc.mem_read(FB, 0x300000))
        self.assertEqual(result[:0x2A2000], reference[:0x2A2000])
        self.assertEqual(result[0x2A3000:], reference[0x2A3000:])

    def test_arm_init_reporter_survives_native_low_globals_after_vm(self):
        page = bytearray(probe.assemble(clang_path(), {"XNU_DGT_PROVIDER": 1, "XNU_ARM_INIT": 1},
                                       probe.EXCEPTION_SOURCE, section=b".text.aries_xnu_exception"))
        self.assertEqual(page[0x480:0x500], bytes(0x80))
        struct.pack_into("<II", page, 0x4b4, 0x85400000, 0x45000)
        self.page = bytes(page)
        self.check_capture_paths()

    def test_all_capture_paths_render_exact_values_with_readonly_vectors(self):
        self.check_capture_paths()

    def check_capture_paths(self):
        cases = [(1, 0x800001D3, 0x84000564, 0, 0),
                 (1, 0xA00001F3, 0x8123456A, 0, 0),
                 (2, 0x600001D3, 0x8123456B, 0xA1B2C3D4, 0x89ABCDEF),
                 (3, 0x200001F3, 0x89ABCDF7, 0x00000005, 0x01234567),
                 (4, 0xA00000F3, 0x89ABCDEF, 0, 0),
                 (5, 0x600000F3, 0x01234567, 0, 0)]
        for case in cases:
            with self.subTest(kind=case[0], cpsr=hex(case[1])):
                self.run_report(*case)

    def test_udf_keeps_pre_snapshot_and_spsr_independent_including_fiq_mask(self):
        # Both matched values and both directions of F-bit mismatch must stay
        # visible. The reporter must not manufacture equality or normalize F.
        for saved, pre in ((0x80000193, 0x80000193),
                           (0x800001D3, 0x800001D3),
                           (0x80000193, 0x800001D3),
                           (0x800001D3, 0x80000193)):
            with self.subTest(spsr=hex(saved), pre=hex(pre)):
                self.run_report(1, saved, 0x81234568, pre_cpsr=pre)

    def test_raw_register_rows_preserve_entry_values_on_every_capture_path(self):
        # Unmapped pointer-looking values must only be formatted, not read.
        # Include zero and all bits set to check independent values and padding.
        values = ((0xDEADBEEF, 0x01234567, 0x89ABCDEF),
                  (0x80399293, 0x00000000, 0x00000001),
                  (0x00000000, 0xFFFFFFFF, 0xA5C30017))
        cases = ((1, 0x80000193, 0x84000578),
                 (1, 0xA00001F3, 0x8123456A),
                 (2, 0x600001D3, 0x8123456B),
                 (3, 0x200001F3, 0x89ABCDF7),
                 (4, 0x800000B3, 0x800DE88B),
                 (5, 0x600000F3, 0x01234567))
        for kind, cpsr, lr in cases:
            for raw_registers in values:
                with self.subTest(kind=kind, cpsr=hex(cpsr), values=raw_registers):
                    self.run_report(kind, cpsr, lr, fsr=0xA1B2C3D4, far=0x89ABCDEF,
                                    pre_cpsr=0x800001D3, registers=True,
                                    raw_registers=raw_registers)

    def test_guarded_post_mmu_callback_actually_reaches_the_injected_udf(self):
        self.check_guarded_post_mmu_callback(registers=False)

    def test_register_self_test_callback_seeds_exact_values_before_udf(self):
        self.check_guarded_post_mmu_callback(registers=True)

    def check_guarded_post_mmu_callback(self, registers):
        from build_kernel_entry_probe import make_table_model
        definitions = probe.loader_definitions(0x700000, 0x100000, 0x1400000)
        definitions.update({
            "XNU_CONSOLE": 1, "XNU_EXCEPTION_REPORT": 1, "XNU_EXCEPTION_SELF_TEST": 1,
            **{f"FB_LINE_{i}": FB + off for i, off in enumerate(ROW_OFFSETS)},
            "CONSOLE_TABLE_DSI": probe.CONSOLE_TABLE_ENTRIES[0x047],
            "CONSOLE_TABLE_MDP": probe.CONSOLE_TABLE_ENTRIES[0x051],
            **{f"CONSOLE_TABLE_FB{i}": probe.CONSOLE_TABLE_ENTRIES[0x851 + i] for i in range(3)},
        })
        if registers:
            definitions["XNU_EXCEPTION_REGISTERS"] = 1
        prefix = probe.assemble(clang_path(), definitions, probe.SOURCE)
        base = probe.PHYS_BASE
        uc = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        for address, size in ((base, 4096), (probe.TABLE_VA, 0xA000),
                              (0x81800000, 4096), (FB, 0x300000),
                              (0x05100000, 4096), (0x04700000, 4096)):
            uc.mem_map(address, size)
        uc.mem_write(base, prefix)
        uc.mem_write(FB, bytes([0x55]) * 0x300000)
        table = make_table_model(probe.VIRT_BASE, base, probe.MEM_SIZE, base + 0x7084)
        table.update(probe.console_table_entries(True))
        for slot, value in table.items():
            uc.mem_write(probe.TABLE_VA + slot * 4, struct.pack("<I", value))
        uc.mem_write(probe.TABLE_VA + probe.HIGH_VECTOR_PTE_OFFSET,
                     struct.pack("<I", base + 0x4412))
        uc.mem_write(RECORD, struct.pack("<I", 0xAABBCCDD))
        uc.reg_write(UC_ARM_REG_CPSR, 0xD3)
        uc.reg_write(UC_ARM_REG_SP, 0x81801000)
        uc.reg_write(UC_ARM_REG_LR, 0x800D6151)
        decoder = Cs(CS_ARCH_ARM, CS_MODE_ARM | CS_MODE_LITTLE_ENDIAN)
        reached = []
        snapshot_state = []
        cleared_before_banner = []

        def cp15(machine, address, size, item):
            value, register = ((0x10002005, UC_ARM_REG_R4) if "c1, c0" in item.op_str else
                               (0x1F08022A if item.op_str.endswith("#0") else 0x01210121,
                                UC_ARM_REG_R6))
            machine.reg_write(register, value)
            machine.reg_write(UC_ARM_REG_PC, address + size)

        def delay(machine, address, size, data):
            machine.reg_write(UC_ARM_REG_R3, 1)
            # console_boot uses r5 as its delay counter, unlike reporter.
            from unicorn.arm_const import UC_ARM_REG_R5
            machine.reg_write(UC_ARM_REG_R5, 1)

        def snapshot(machine, address, size, data):
            snapshot_state.append(machine.reg_read(UC_ARM_REG_CPSR))

        def banner(machine, address, size, data):
            cleared_before_banner.append((bytes(machine.mem_read(RECORD, 4)),
                                          bytes(machine.mem_read(RECORD + 44, 4))))

        def udf(machine, address, size, data):
            reached.append(address)
            machine.emu_stop()

        instructions = list(decoder.disasm(prefix[0x400:0x600], base + 0x400))
        for item in instructions:
            if item.mnemonic == "mrc":
                uc.hook_add(UC_HOOK_CODE, cp15, item, begin=item.address, end=item.address)
            if item.mnemonic == "mrs":
                uc.hook_add(UC_HOOK_CODE, snapshot, begin=item.address, end=item.address)
            if item.mnemonic == "udf":
                uc.hook_add(UC_HOOK_CODE, udf, begin=item.address, end=item.address)
        uc.hook_add(UC_HOOK_CODE, banner, begin=base + 0xAEC, end=base + 0xAEC)
        # The two fixed console_boot waits both use a self-directed BNE loop.
        boot_instructions = list(decoder.disasm(prefix[0xAEC:0xBA8], base + 0xAEC))
        for i, item in enumerate(boot_instructions[:-1]):
            if (item.mnemonic == "subs" and boot_instructions[i + 1].mnemonic == "bne"
                    and boot_instructions[i + 1].op_str == f"#0x{item.address:x}"):
                uc.hook_add(UC_HOOK_CODE, delay, begin=item.address, end=item.address)
        uc.emu_start(base + probe.MMU_CALLBACK_OFFSET, 0, count=10_000_000)
        self.assertEqual(reached, [base + prefix.index(probe.EXCEPTION_SELF_TEST_UDF)])
        actual_cpsr = uc.reg_read(UC_ARM_REG_CPSR)
        expected_pc = 0x8400058C if registers else 0x84000574
        self.assertEqual(reached, [expected_pc])
        self.assertEqual(uc.reg_read(UC_ARM_REG_PC), expected_pc)
        self.assertEqual(actual_cpsr & ~0x40, 0x80000193)
        self.assertEqual(snapshot_state, [actual_cpsr])
        self.assertEqual(struct.unpack("<I", uc.mem_read(RECORD + 44, 4))[0], actual_cpsr)
        self.assertEqual(cleared_before_banner, [(bytes(4), bytes(4))])
        self.assertEqual(bytes(uc.mem_read(RECORD, 4)), bytes(4))
        if registers:
            raw_registers = tuple(uc.reg_read(register) for register in
                                  (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2))
            self.assertEqual(raw_registers, (0x01234567, 0x89ABCDEF, 0x13579BDF))
            exception_lr = expected_pc + 4
            self.assertEqual(exception_lr, 0x84000590)
            # Supply the actual callback outputs to synthetic UDF delivery.
            # This executes the nine-line reporter; it does not emulate the
            # Krait hardware's exception dispatch or MMU transition.
            self.run_report(1, actual_cpsr, exception_lr,
                            pre_cpsr=struct.unpack("<I", uc.mem_read(RECORD + 44, 4))[0],
                            registers=True, raw_registers=raw_registers)

    def test_nested_exception_preserves_first_record_and_does_not_redraw(self):
        self.run_report(3, 0x800001D3, 0x800D6428, 5, 0xDEADBEEF, locked=True)
        for kind in (1, 2, 3, 4, 5):
            with self.subTest(kind=kind, registers=True):
                self.run_report(kind, 0x800001D3 if kind <= 3 else 0x800000B3,
                                0x800D6428, 5, 0xDEADBEEF, locked=True, registers=True,
                                raw_registers=(0xDEADBEEF, 0x01234567, 0x89ABCDEF))
