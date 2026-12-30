"""Offline guards for the early exception channel; no firmware or device needed."""

import hashlib
import io
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from capstone import CS_ARCH_ARM, CS_MODE_ARM, CS_MODE_LITTLE_ENDIAN, CS_MODE_THUMB, Cs

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import build_kernel_mmu_probe as probe


def clang_path():
    xcrun = shutil.which("xcrun")
    return (subprocess.check_output([xcrun, "--find", "clang"], text=True).strip()
            if xcrun else shutil.which("clang"))


def flat_fixture():
    """Only the pinned words inspected by patch_flat, with a nonempty vector prefix."""
    base = probe.VIRT_BASE + probe.PAGE
    result = bytearray(probe.ARM_INIT_ENTRY + 8 - base)
    for address, expected, _ in (probe.PRE_PATCH, probe.KRAIT_PATCH, probe.MMU_PATCH):
        struct.pack_into("<I", result, address - base, expected)
    for address, expected in ((probe.XNU_CONTINUE, 0xE3A0B000),
                              (0x8000744C, 0xF57FF06F),
                              (0x800074B8, 0xE3A0300F)):
        struct.pack_into("<I", result, address - base, expected)
    entry = probe.ARM_INIT_ENTRY - base
    result[entry:entry + 8] = probe.ARM_INIT_ENTRY_BYTES
    vector = 0x80004000 - base
    result[vector:vector + 0x108] = bytes((i * 13 + 7) & 255 for i in range(0x108))
    for slot, expected, _ in probe.XNU_VECTOR_SLOTS:
        result[vector + slot:vector + slot + 4] = expected
    result[vector + 0x100:vector + 0x108] = b"Octopus "
    result[0x80026D80 - base:0x80026D84 - base] = bytes.fromhex("83 b0 f0 b5")
    result[0x80027096 - base:0x8002709A - base] = bytes.fromhex("f0 b5 03 af")
    return bytes(result)


class XnuExceptionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.clang = clang_path()
        if not cls.clang:
            raise unittest.SkipTest("Clang is not installed")
        # assemble rejects all ELF relocation sections and enforces the 4 KiB section.
        cls.page = probe.assemble(cls.clang, {}, probe.EXCEPTION_SOURCE,
                                  section=b".text.aries_xnu_exception")

    def patch(self, original=None, **overrides):
        options = dict(console=True, exception_report=True, exception_page=self.page)
        options.update(overrides)
        return probe.patch_flat(flat_fixture() if original is None else original, **options)

    def test_vector_targets_decode_at_the_runtime_high_alias(self):
        decoder = Cs(CS_ARCH_ARM, CS_MODE_ARM | CS_MODE_LITTLE_ENDIAN)
        self.assertEqual(len(self.page), 0x1000)
        for slot, target in ((0x04, 0x200), (0x0C, 0x230), (0x10, 0x260)):
            with self.subTest(slot=hex(slot)):
                instructions = list(decoder.disasm(self.page[slot:slot + 4], 0xFFFF0000 + slot))
                self.assertEqual([(i.mnemonic, i.op_str) for i in instructions],
                                 [("b", f"#0x{0xFFFF0000 + target:x}")])

    def test_panic_veneers_load_aligned_a32_high_aliases(self):
        decoder = Cs(CS_ARCH_ARM, CS_MODE_THUMB | CS_MODE_LITTLE_ENDIAN)
        for offset, target in ((0x180, 0xFFFF0290), (0x190, 0xFFFF02C0)):
            with self.subTest(offset=hex(offset)):
                instructions = list(decoder.disasm(self.page[offset:offset + 4], 0x80004000 + offset))
                self.assertEqual([(i.mnemonic, i.op_str) for i in instructions],
                                 [("ldr.w", "pc, [pc, #0]")])
                self.assertEqual(struct.unpack_from("<I", self.page, offset + 4)[0], target)
                self.assertEqual(target & 3, 0)

    def test_patch_preserves_all_other_original_vector_bytes(self):
        original = flat_fixture()
        patched, _ = self.patch(original)
        base = probe.VIRT_BASE + probe.PAGE
        vector = 0x80004000 - base
        expected = bytearray(original[vector:vector + 0x1000])
        for slot in (0x04, 0x0C, 0x10):
            expected[slot:slot + 4] = self.page[slot:slot + 4]
        expected[0x180:] = self.page[0x180:]
        self.assertEqual(patched[vector:vector + 0x1000], bytes(expected))
        self.assertEqual(len(patched), len(original))
        decoder = Cs(CS_ARCH_ARM, CS_MODE_THUMB | CS_MODE_LITTLE_ENDIAN)
        for site, target in ((0x80026D80, 0x80004180), (0x80027096, 0x80004190)):
            branch = list(decoder.disasm(patched[site - base:site - base + 4], site))
            self.assertEqual([(i.mnemonic, i.op_str) for i in branch],
                             [("b.w", f"#0x{target:x}")])
            self.assertEqual(patched[site - base + 4:site - base + 8],
                             original[site - base + 4:site - base + 8])

    def test_vector_cave_and_each_panic_prologue_are_guarded(self):
        base = probe.VIRT_BASE + probe.PAGE
        # This includes the preserved string, unallocated space before veneers,
        # code/font/record storage, and each emergency stack.
        for address in (0x80004004, 0x8000400C, 0x80004010, 0x80004100,
                        0x80004108, 0x8000417F, 0x80004180, 0x80004800,
                        0x80004980, 0x80004D00, 0x80004FFF,
                        0x80026D80, 0x80027096):
            with self.subTest(address=hex(address)):
                mutated = bytearray(flat_fixture())
                mutated[address - base] ^= 1
                with self.assertRaises(ValueError):
                    self.patch(bytes(mutated))

    def test_incomplete_reporter_and_unmapped_configurations_are_rejected(self):
        for page in (None, self.page[:-1], self.page + b"\0"):
            with self.subTest(length=None if page is None else len(page)):
                with self.assertRaisesRegex(ValueError, "4 KiB"):
                    self.patch(exception_page=page)
        with self.assertRaisesRegex(ValueError, "guarded console"):
            self.patch(console=False)
        with self.assertRaisesRegex(ValueError, "requires.*reporter"):
            self.patch(exception_report=False, exception_self_test=True)

    def test_report_font_can_distinguish_every_hex_digit_and_label(self):
        font_map = self.page[0x800:0x840]
        font_data = self.page[0x840:0x980]

        def glyph(character):
            index = font_map[ord(character) - 32]
            return font_data[index * 8:index * 8 + 8]

        digits = [glyph(c) for c in "0123456789ABCDEF"]
        self.assertEqual(len(set(digits)), 16)
        required = set("UDF PREFETCH DATA PANIC OPT EXC LR CPSR IFSR IFAR DFSR DFAR N/A:0123456789ABCDEF")
        for character in sorted(required - {" "}):
            with self.subTest(character=character):
                self.assertTrue(any(glyph(character)), f"missing glyph for {character}")
        self.assertEqual(glyph(" "), bytes(8))

    def test_emergency_stacks_and_capture_record_start_clean(self):
        self.assertEqual(self.page[0xD00:0x1000], bytes(0x300))
        self.assertEqual(self.page[0x980:0xA00], bytes(0x80))

    def test_optional_register_rows_preserve_historical_page_and_memory_layout(self):
        # Pin the already-tested und2/exc2 reporter while adding an opt-in mode.
        self.assertEqual(hashlib.sha256(self.page).hexdigest(),
                         "da46d50666d06a458fcaf3322bc66b9f63ea0124f90918b6a3ebd4478c0756e5")
        disabled = probe.assemble(self.clang, {"XNU_EXCEPTION_REGISTERS": 0},
                                   probe.EXCEPTION_SOURCE,
                                   section=b".text.aries_xnu_exception")
        self.assertEqual(disabled, self.page)
        extended = probe.assemble(self.clang, {"XNU_EXCEPTION_REGISTERS": 1},
                                   probe.EXCEPTION_SOURCE,
                                   section=b".text.aries_xnu_exception")
        self.assertEqual(len(extended), 4096)
        self.assertEqual(extended[0x800:0x980], self.page[0x800:0x980])
        self.assertEqual(extended[0x980:0xA00], bytes(0x80))
        self.assertEqual(extended[0xC60:0x1000], bytes(0x3A0))
        for offset, label in ((0xC00, "R0"), (0xC20, "R1"), (0xC40, "R2")):
            self.assertEqual(extended[offset:offset + 32],
                             f"{label}: 00000000".ljust(31).encode() + b"\0")

    def test_diagnostic_mappings_survive_the_pinned_identity_removal(self):
        from build_kernel_entry_probe import make_table_model
        original = make_table_model(probe.VIRT_BASE, probe.PHYS_BASE, probe.MEM_SIZE,
                                    probe.PHYS_BASE + 0x7084)
        additions = probe.console_table_entries(True)
        self.assertEqual(set(additions), {0x047, 0x051, 0x900, 0x901, 0x902})
        self.assertTrue(all(index not in original for index in additions))
        original.update(additions)
        clone = dict(original)
        # Pinned arm_init 0x800d6ac0..0x800d6b0c removes 48 PA identity slots
        # after copying all 16 KiB of L1 at 0x800d6a68.
        for index in range(probe.PHYS_BASE >> 20,
                           (probe.PHYS_BASE + probe.MEM_SIZE) >> 20):
            clone[index] = 0
        for index in (*additions, 0xFFF):
            self.assertEqual(clone[index], original[index])
        self.assertEqual(clone[0x851], 0)
        scratch_pa = (clone[probe.EXCEPTION_DATA_PAGE_VA >> 20] & 0xFFF00000) + (probe.EXCEPTION_DATA_PAGE_VA & 0xFFFFF)
        self.assertEqual(scratch_pa, 0x893A2000)
        self.assertEqual(scratch_pa + 4096, 0x89100000 + 720 * 1280 * 3)
        self.assertEqual(probe.EXCEPTION_PANIC_STACK_TOP, probe.EXCEPTION_DATA_PAGE_VA + 4096)

    def test_only_self_test_prefix_contains_the_deliberate_udf(self):
        definitions = probe.loader_definitions(0x700000, 0x100000, 0x1400000)
        definitions.update({
            "XNU_CONSOLE": 1,
            "XNU_EXCEPTION_REPORT": 1,
            **{f"FB_LINE_{index}": address for index, address in enumerate(
                (0x90008730, 0x90010E30, 0x90019530, 0x90021C30,
                 0x9002A330, 0x90032A30))},
            "CONSOLE_TABLE_DSI": probe.CONSOLE_TABLE_ENTRIES[0x047],
            "CONSOLE_TABLE_MDP": probe.CONSOLE_TABLE_ENTRIES[0x051],
            "CONSOLE_TABLE_FB0": probe.CONSOLE_TABLE_ENTRIES[0x851],
            "CONSOLE_TABLE_FB1": probe.CONSOLE_TABLE_ENTRIES[0x852],
            "CONSOLE_TABLE_FB2": probe.CONSOLE_TABLE_ENTRIES[0x853],
        })
        armed = probe.assemble(self.clang, definitions, probe.SOURCE)
        injected = probe.assemble(self.clang, {**definitions, "XNU_EXCEPTION_SELF_TEST": 1}, probe.SOURCE)
        udf = struct.pack("<I", 0xE7F005FA)  # A32 UDF #0x5a, distinct from Thumb data.
        self.assertNotIn(udf, armed)
        self.assertEqual(injected.count(udf), 1)
        injection_offset = injected.index(udf)
        self.assertEqual(injection_offset & 3, 0)
        self.assertTrue(0x400 <= injection_offset < 0x600)
        decoded = list(Cs(CS_ARCH_ARM, CS_MODE_ARM | CS_MODE_LITTLE_ENDIAN).disasm(
            injected[injection_offset:injection_offset + 4], probe.PHYS_BASE + injection_offset))
        self.assertEqual([(i.mnemonic, i.op_str) for i in decoded], [("udf", "#0x5a")])
        self.assertEqual(probe.console_input_marker(False, False, True, False), "aries.xnu_exception=exc2")
        self.assertEqual(probe.console_input_marker(False, False, True, True), "aries.xnu_exception=und2")

    def test_register_option_selects_new_markers_without_changing_legacy_modes(self):
        for progress, cpu_state in ((False, False), (True, False), (True, True)):
            for self_test, old_marker, new_marker in (
                    (False, "aries.xnu_exception=exc2", "aries.xnu_exception=exc3"),
                    (True, "aries.xnu_exception=und2", "aries.xnu_exception=und3")):
                with self.subTest(progress=progress, cpu_state=cpu_state, self_test=self_test):
                    self.assertEqual(probe.console_input_marker(
                        progress, cpu_state, True, self_test), old_marker)
                    self.assertEqual(probe.console_input_marker(
                        progress, cpu_state, True, self_test, True), new_marker)

    def test_register_rows_require_reporter_and_its_console_mappings(self):
        # Invalid option combinations fail before firmware/image parsing.
        for console in (False, True):
            for self_test in (False, True):
                with self.subTest(console=console, self_test=self_test):
                    with self.assertRaisesRegex(ValueError, "--xnu-exception-report"):
                        probe.build(b"", b"", self.clang, console=console,
                                    exception_self_test=self_test, exception_registers=True)
        with self.assertRaisesRegex(ValueError, "--xnu-console"):
            probe.build(b"", b"", self.clang, exception_report=True, exception_registers=True)

    def test_cli_passes_register_and_self_test_options_to_the_builder(self):
        # A synthetic build result isolates argument parsing and output paths;
        # no Apple firmware, device, or scanout profile is required.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            stock, macho, output = root / "stock.img", root / "kernel.macho", root / "new.img"
            stock.write_bytes(b"stock fixture")
            macho.write_bytes(b"macho fixture")
            for self_test in (False, True):
                argv = ["build_kernel_mmu_probe.py", str(stock), str(macho), "-o", str(output),
                        "--xnu-console", "--xnu-exception-report", "--exception-registers"]
                if self_test:
                    argv.append("--exception-self-test")
                with self.subTest(self_test=self_test):
                    with patch.object(sys, "argv", argv), patch.object(
                            probe, "build", return_value=(b"new image", {"fixture": True})) as build:
                        with redirect_stdout(io.StringIO()):
                            probe.main()
                    self.assertEqual(build.call_args.args[:2], (b"stock fixture", b"macho fixture"))
                    self.assertEqual(build.call_args.kwargs["exception_registers"], True)
                    self.assertEqual(build.call_args.kwargs["exception_report"], True)
                    self.assertEqual(build.call_args.kwargs["exception_self_test"], self_test)
                    self.assertEqual(output.read_bytes(), b"new image")

            output.unlink()
            argv = ["build_kernel_mmu_probe.py", str(stock), str(macho), "-o", str(output),
                    "--xnu-console", "--exception-registers"]
            error = io.StringIO()
            with patch.object(sys, "argv", argv), redirect_stderr(error):
                with self.assertRaises(SystemExit) as result:
                    probe.main()
            self.assertEqual(result.exception.code, 1)
            self.assertIn("require --xnu-exception-report", error.getvalue())
            self.assertFalse(output.exists())


if __name__ == "__main__":
    unittest.main()
