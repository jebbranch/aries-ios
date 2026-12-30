"""Execute the early screen sink, transcript and actual RGB888 pixel path.

Synthetic CPU mode/MPIDR and accelerated fixed hold loops do not establish
panel refresh, real printf reachability, hardware IRQ behavior or timing.
"""
from pathlib import Path
import struct
import sys
import unittest

try:
    from capstone import Cs, CS_ARCH_ARM, CS_MODE_ARM, CS_MODE_THUMB
    from unicorn import Uc, UC_ARCH_ARM, UC_MODE_ARM, UC_HOOK_CODE, UC_HOOK_MEM_WRITE
    from unicorn.arm_const import *
    EMULATION = True
except ImportError:
    EMULATION = False

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import early_log as log
from build_kernel_entry_probe import assemble
from test_xnu_exception import clang_path

STACK, RETURN = 0x82000000, 0x82010000
FB, FB_BYTES = 0x90000000, 2764800


@unittest.skipUnless(EMULATION, "capstone/unicorn are not installed")
class EarlyLogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.clang = clang_path()
        if not cls.clang:
            raise unittest.SkipTest("Clang is not installed")
        cls.page = assemble(cls.clang, {}, log.SOURCE, section=log.SECTION)
        cls.instructions = list(Cs(CS_ARCH_ARM, CS_MODE_ARM).disasm(cls.page[:0x980], log.VA))
        cls.gprs = [UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3,
                    UC_ARM_REG_R4, UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_R7,
                    UC_ARM_REG_R8, UC_ARM_REG_R9, UC_ARM_REG_R10, UC_ARM_REG_R11,
                    UC_ARM_REG_R12]

    def word(self, uc, address):
        return struct.unpack("<I", uc.mem_read(address, 4))[0]

    def put(self, uc, address, value):
        uc.mem_write(address, struct.pack("<I", value))

    def field(self, uc, name):
        return self.word(uc, log.DATA + dict(log.STATE_FIELDS)[name])

    def machine(self, mpidr=0):
        uc = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        for a, n in ((log.VA, 0x1000), (log.DATA, 0x1000),
                     (FB, 0x300000), (STACK, 0x3000), (RETURN, 0x1000),
                     (0x05100000, 0x1000), (0x04700000, 0x1000)):
            uc.mem_map(a, n)
        uc.mem_write(log.VA, self.page)
        uc.mem_write(FB, bytes([0x5A]) * FB_BYTES)
        uc.reg_write(UC_ARM_REG_CPSR, 0xA80F0193)
        uc.reg_write(UC_ARM_REG_SP, STACK + 0x2000)
        for ins in self.instructions:
            if ins.mnemonic == "mrc":
                reg = UC_ARM_REG_R0 if ins.op_str.startswith("p15, #0, r0,") else UC_ARM_REG_R1
                def cp(machine, address, size, target):
                    machine.reg_write(target, mpidr)
                    machine.reg_write(UC_ARM_REG_PC, address + size)
                uc.hook_add(UC_HOOK_CODE, cp, reg, begin=ins.address, end=ins.address)
            if ins.mnemonic == "mov" and ins.op_str == "r2, #0x1000000":
                def shorten_hold(machine, address, size, data):
                    machine.reg_write(UC_ARM_REG_R2, 1)
                    machine.reg_write(UC_ARM_REG_PC, address + size)
                uc.hook_add(UC_HOOK_CODE, shorten_hold, begin=ins.address, end=ins.address)
        uc.hook_add(UC_HOOK_CODE, lambda m, a, s, d: m.emu_stop(), begin=RETURN, end=RETURN)
        writes = []
        def mmio(machine, access, address, size, value, data):
            self.assertEqual(machine.reg_read(UC_ARM_REG_CPSR) & 0x9F, 0x93)
            self.assertEqual(size, 4)
            self.assertIn(address, (0x0510000C, 0x04700090))
            self.assertEqual(value, 1)
            writes.append((address, value))
        uc.hook_add(UC_HOOK_MEM_WRITE, mmio, begin=0x04700000, end=0x05100FFF)
        return uc, writes

    def invoke(self, uc, entry, ch=0, cpsr=0xA80F0193, stack=STACK + 0x2000):
        uc.reg_write(UC_ARM_REG_CPSR, cpsr)
        uc.reg_write(UC_ARM_REG_SP, stack)
        for i, r in enumerate(self.gprs):
            uc.reg_write(r, 0x12A30000 + i * 0x10304)
        uc.reg_write(UC_ARM_REG_R0, ch)
        uc.reg_write(UC_ARM_REG_LR, RETURN)
        expected = [uc.reg_read(r) for r in self.gprs]
        expected_cpsr = uc.reg_read(UC_ARM_REG_CPSR)
        uc.emu_start(entry, RETURN, count=40000000)
        self.assertEqual(uc.reg_read(UC_ARM_REG_PC), RETURN)
        self.assertEqual([uc.reg_read(r) for r in self.gprs], expected)
        self.assertEqual(uc.reg_read(UC_ARM_REG_CPSR), expected_cpsr)
        self.assertEqual(uc.reg_read(UC_ARM_REG_SP), stack)
        self.assertEqual(uc.reg_read(UC_ARM_REG_LR), RETURN)

    def transcript(self, uc, row):
        return bytes(uc.mem_read(log.DATA + log.TEXT + row * log.STRIDE, log.STRIDE))

    def put_text(self, uc, text, cpsr=0xA80F0193):
        for ch in text:
            self.invoke(uc, log.PUTC, ord(ch), cpsr)

    def raster(self, text):
        output = []
        text = text.ljust(log.COLUMNS)
        for y in range(16):
            row = bytearray()
            for ch in text:
                bits = self.page[0xC00 + (ord(ch) - 32) * 8 + y // 2]
                for x in range(8):
                    row.extend(bytes([255 if bits & (0x80 >> x) else 0]) * 3)
                row.extend(bytes(6))
            output.append(bytes(row))
        return output

    def assert_line(self, uc, row, text):
        start = FB + (32 + row * 24) * 2160
        for y, expected in enumerate(self.raster(text)):
            self.assertEqual(bytes(uc.mem_read(start + y * 2160, 2160)), expected)

    def test_manifest_and_guarded_thumb_to_arm_entry(self):
        self.assertEqual(log.manifest(self.page)["data_va"], "0x813fa000")
        flat = bytearray(log.HOOK - 0x80001000 + len(log.EXPECTED))
        flat[-len(log.EXPECTED):] = log.EXPECTED
        patched, plan = log.patch_sink(bytes(flat))
        self.assertEqual(patched[-8:], bytes.fromhex("dff800f0") + struct.pack("<I", log.PUTC))
        self.assertEqual(plan[0]["target_vm_address"], log.PUTC)
        with self.assertRaises(ValueError):
            log.patch_sink(bytes(len(flat)))
        uc, writes = self.machine()
        self.invoke(uc, log.INIT)
        uc.mem_map(log.HOOK & ~0xFFF, 0x1000)
        uc.mem_write(log.HOOK, patched[-8:])
        self.invoke(uc, log.HOOK | 1, ord("x"))
        self.assertEqual(self.transcript(uc, 0)[:2], b"x\0")
        self.assertEqual(writes, [])

    def test_newline_renders_original_bytes_and_refreshes_once(self):
        uc, writes = self.machine()
        self.invoke(uc, log.INIT)
        self.assertEqual(bytes(uc.mem_read(FB, FB_BYTES)), bytes(FB_BYTES))
        self.put_text(uc, "Hello, XNU 10!")
        self.assertEqual(writes, [])
        self.assertEqual(bytes(uc.mem_read(FB, 100000)), bytes(100000))
        self.invoke(uc, log.PUTC, 10)
        self.assertEqual(writes, [(0x0510000C, 1), (0x04700090, 1)])
        self.assert_line(uc, 0, "Hello, XNU 10!")
        self.assertEqual(self.field(uc, "row"), 1)
        self.assertEqual(self.field(uc, "column"), 0)
        self.assertEqual(self.field(uc, "refreshes"), 1)

    def test_wrap_tab_carriage_return_backspace_and_fallback(self):
        uc, writes = self.machine()
        self.invoke(uc, log.INIT)
        self.put_text(uc, "A" * 72)
        self.assertEqual(self.field(uc, "row"), 1)
        self.assert_line(uc, 0, "A" * 72)
        self.put_text(uc, "a\tb\b\bc\rZ")
        self.invoke(uc, log.PUTC, 255)
        self.invoke(uc, log.FLUSH)
        self.assertEqual(self.transcript(uc, 1)[:8], b"Z?\0    c")
        self.assert_line(uc, 1, "Z?     c")

    def test_fixed_firmware_original_formatter_calls_guarded_sink(self):
        firmware = ROOT / "firmware/extracted/kernelcache.iphone5.macho"
        if not firmware.is_file():
            self.skipTest("local fixed kernelcache is not available")
        from flatten_iphone_kernelcache import flatten
        from patch_aries_kernelcache import EXPECTED_SOURCE_SHA256
        flat, _ = flatten(firmware.read_bytes(), EXPECTED_SOURCE_SHA256)
        flat, _ = log.patch_sink(flat)
        uc, writes = self.machine()
        self.invoke(uc, log.INIT)
        uc.mem_map(0x80000000, 0x13F4000)
        uc.mem_write(0x80001000, flat)
        cursor, args, fmt, string = (STACK + n for n in (0x100, 0x200, 0x300, 0x400))
        self.put(uc, cursor, args)
        uc.mem_write(args, struct.pack("<III", string, 27, 42))
        uc.mem_write(fmt, b"raw %s %u %08x\n\0")
        uc.mem_write(string, b"core\0")
        uc.reg_write(UC_ARM_REG_R0, fmt)
        uc.reg_write(UC_ARM_REG_R1, cursor)
        uc.reg_write(UC_ARM_REG_R2, log.HOOK | 1)
        uc.reg_write(UC_ARM_REG_R3, 16)
        uc.reg_write(UC_ARM_REG_LR, RETURN)
        uc.emu_start(0x80030789, 0, count=40000000)
        self.assertEqual(uc.reg_read(UC_ARM_REG_PC), RETURN)
        self.assertEqual(self.transcript(uc, 0).split(b"\0", 1)[0], b"raw core 27 0000002a")
        self.assert_line(uc, 0, "raw core 27 0000002a")
        self.assertEqual(writes, [(0x0510000C, 1), (0x04700090, 1)])

    def test_labeled_emit_uses_native_literal_path_and_preserves_simd(self):
        firmware = ROOT / "firmware/extracted/kernelcache.iphone5.macho"
        if not firmware.is_file():
            self.skipTest("local fixed kernelcache is not available")
        from flatten_iphone_kernelcache import flatten
        from patch_aries_kernelcache import EXPECTED_SOURCE_SHA256
        flat, _ = flatten(firmware.read_bytes(), EXPECTED_SOURCE_SHA256)
        flat, _ = log.patch_sink(flat)
        uc, writes = self.machine()
        # Configure VFP before the first translation, then seed every D
        # register so accidental SIMD clobbers cannot hide behind zero state.
        uc.reg_write(UC_ARM_REG_FPEXC, 0x40000000)
        self.invoke(uc, log.INIT)
        uc.mem_map(0x80000000, 0x13F4000)
        uc.mem_write(0x80001000, flat)
        vectors = [globals()[f"UC_ARM_REG_D{i}"] for i in range(32)]
        # The literal path only needs the fixed canary pointer and a stable
        # canary value; deliberately exercise a nonzero value as well.
        self.assertEqual(self.word(uc, 0x803D20A4), 0x80456000)
        self.put(uc, 0x80456000, 0xA1B2C3D4)
        kernel_before = bytes(uc.mem_read(0x80001000, len(flat)))
        uc.reg_write(UC_ARM_REG_FPSCR, 0x98000000)
        for i, register in enumerate(vectors):
            uc.reg_write(register, 0x8123456789ABCDEF ^ (i * 0x0102040801020408))
        simd_registers = vectors + [UC_ARM_REG_FPEXC, UC_ARM_REG_FPSCR]
        simd_before = [uc.reg_read(r) for r in simd_registers]
        page_before = bytes(uc.mem_read(log.VA, 0x1000))
        reached, native_entries, native_globals = set(), [], set()
        decoder = Cs(CS_ARCH_ARM, CS_MODE_THUMB)

        def native_path(machine, address, size, data):
            reached.add(address)
            instruction = next(decoder.disasm(bytes(machine.mem_read(address, size)), address))
            self.assertFalse(instruction.mnemonic.startswith("v"))
            self.assertTrue(0x80030788 <= address < 0x800307CA or
                            0x80031092 <= address < 0x800310AE,
                            f"unexpected native literal-path PC {address:#x}")
            if instruction.mnemonic in ("bl", "blx"):
                self.assertEqual((address, instruction.mnemonic, instruction.op_str),
                                 (0x800307BA, "blx", "r8"))
            global_loads = {
                0x800307A2: (UC_ARM_REG_R0, 0x803D20A4),
                0x800307A4: (UC_ARM_REG_R0, 0x80456000),
                0x8003109E: (UC_ARM_REG_R1, 0x803D20A4),
                0x800310A0: (UC_ARM_REG_R1, 0x80456000),
            }
            if address in global_loads:
                register, expected = global_loads[address]
                self.assertEqual(machine.reg_read(register), expected)
                native_globals.add(expected)
            if address == (log.FORMATTER & ~1):
                sp = machine.reg_read(UC_ARM_REG_SP)
                cursor = machine.reg_read(UC_ARM_REG_R1)
                self.assertEqual(sp & 7, 0)
                self.assertEqual(cursor, sp)
                self.assertEqual(self.word(machine, cursor), sp + 4)
                self.assertEqual(self.word(machine, sp + 4), 0)
                self.assertEqual(machine.reg_read(UC_ARM_REG_R2), log.HOOK | 1)
                self.assertEqual(machine.reg_read(UC_ARM_REG_R3), 16)
                native_entries.append(machine.reg_read(UC_ARM_REG_R0))

        uc.hook_add(UC_HOOK_CODE, native_path, begin=0x80030788, end=0x800310B1)
        def reject_code_write(machine, access, address, size, value, data):
            self.fail(f"runtime write to early log code at {address:#x}")
        uc.hook_add(UC_HOOK_MEM_WRITE, reject_code_write, begin=log.VA, end=log.VA + 0xFFF)
        for row, (address, text) in enumerate(log.STATUS):
            with self.subTest(status=text):
                # The second call checks the wrapper's alignment handling.
                self.invoke(uc, log.EMIT, address, stack=STACK + 0x2000 - 4 * (row & 1))
                self.assertEqual(self.transcript(uc, row).split(b"\0", 1)[0],
                                 text.rstrip("\n").encode("ascii"))
                self.assert_line(uc, row, text.rstrip("\n"))
                self.assertEqual([uc.reg_read(r) for r in simd_registers], simd_before)
        self.assertEqual(native_entries, [a for a, _ in log.STATUS])
        self.assertIn(0x800307BA, reached)
        self.assertIn(0x800310AC, reached)
        self.assertEqual(bytes(uc.mem_read(log.VA, 0x1000)), page_before)
        self.assertEqual(bytes(uc.mem_read(0x80001000, len(flat))), kernel_before)
        self.assertEqual(native_globals, {0x803D20A4, 0x80456000})
        self.assertEqual(self.field(uc, "row"), 3)
        self.assertEqual(self.field(uc, "accepted_characters"), sum(len(t) for _, t in log.STATUS))
        self.assertEqual(self.field(uc, "refreshes"), 3)
        self.assertEqual(writes, [(0x0510000C, 1), (0x04700090, 1)] * 3)

    def test_unmasked_svc_defers_pixels_and_mmio_until_masked_flush(self):
        uc, writes = self.machine()
        self.invoke(uc, log.INIT)
        self.put_text(uc, "irq enabled\nsecond", cpsr=0xA80F0113)
        self.assertEqual(self.field(uc, "row"), 1)
        self.assertEqual(self.field(uc, "redraw_all"), 1)
        self.assertEqual(writes, [])
        self.assertEqual(bytes(uc.mem_read(FB, FB_BYTES)), bytes(FB_BYTES))
        self.invoke(uc, log.FLUSH, cpsr=0xA80F0113)
        self.assertEqual(writes, [])
        self.invoke(uc, log.FLUSH)
        self.assertEqual(writes, [(0x0510000C, 1), (0x04700090, 1)])
        self.assert_line(uc, 0, "irq enabled")
        self.assert_line(uc, 1, "second")
        self.assertEqual(self.field(uc, "redraw_all"), 0)

    def test_scrolling_keeps_last_48_rows_and_erases_bottom(self):
        uc, writes = self.machine()
        self.invoke(uc, log.INIT)
        for i in range(50):
            self.put_text(uc, f"line{i:02}\n", cpsr=0xA80F0113)
        self.assertEqual(self.field(uc, "scrolls"), 3)
        self.assertEqual(self.field(uc, "row"), 47)
        self.assertEqual(writes, [])
        self.assertEqual(self.transcript(uc, 0)[:7], b"line03\0")
        self.assertEqual(self.transcript(uc, 46)[:7], b"line49\0")
        self.assertEqual(self.transcript(uc, 47), bytes(73))
        self.invoke(uc, log.FLUSH)
        self.assert_line(uc, 0, "line03")
        self.assert_line(uc, 46, "line49")
        self.assert_line(uc, 47, "")

    def test_other_modes_other_cpus_and_recursion_do_not_write(self):
        for mode in (0x12, 0x11, 0x17, 0x1B):
            with self.subTest(mode=mode):
                uc, writes = self.machine()
                self.invoke(uc, log.INIT)
                old = bytes(uc.mem_read(log.DATA, 0x1000))
                self.invoke(uc, log.PUTC, ord("!"), cpsr=0xA80F0180 | mode)
                self.assertEqual(bytes(uc.mem_read(log.DATA, 0x1000)), old)
                self.assertEqual(writes, [])
        uc, writes = self.machine(mpidr=1)
        self.invoke(uc, log.INIT)
        self.assertEqual(bytes(uc.mem_read(log.DATA, 0x1000)), bytes(0x1000))
        uc, writes = self.machine()
        self.invoke(uc, log.INIT)
        self.put(uc, log.DATA + 4, 1)
        old = bytes(uc.mem_read(log.DATA, 0x1000))
        self.invoke(uc, log.PUTC, ord("!"))
        self.invoke(uc, log.FLUSH)
        self.assertEqual(bytes(uc.mem_read(log.DATA, 0x1000)), old)
        self.assertEqual(writes, [])


if __name__ == "__main__":
    unittest.main()
