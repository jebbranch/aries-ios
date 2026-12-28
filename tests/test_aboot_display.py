from dataclasses import replace
from pathlib import Path
import shutil
import sys
import unittest

from capstone import Cs, CS_ARCH_ARM, CS_MODE_ARM
from capstone.arm import ARM_REG_R0, ARM_REG_R1, ARM_REG_R2

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from audit_aries_aboot_display import audit
from build_kernel_display_probe import ABOOT_SHA256, ARIES_COMMAND_MODE, SOURCE, Scanout
from build_kernel_entry_probe import assemble


def command_screen():
    return Scanout(
        0x89100000, 2160 * 1280, 720, 1280, 2160, "rgb888",
        "offline profile-validation fixture", refresh_mode=ARIES_COMMAND_MODE,
        aboot_sha256=ABOOT_SHA256,
    )


class AbootDisplayTests(unittest.TestCase):
    def test_command_profile_is_confined_to_the_pinned_aboot_layout(self):
        screen = command_screen()
        definitions = screen.definitions(())
        self.assertEqual(definitions["FB_MARK_ADDRESS"], 0x89108730)
        self.assertEqual(definitions["FB_ARIES_DSI_CMD_V1"], 1)
        for modified in (
            replace(screen, aboot_sha256="0" * 64),
            replace(screen, physical_base=0x89101000),
            replace(screen, row_bytes=2944, reserved_bytes=2944 * 1280),
            replace(screen, pixel_format="bgr888"),
            replace(screen, refresh_mode="guess"),
        ):
            with self.subTest(profile=modified), self.assertRaises(ValueError):
                modified.definitions(())

    def test_unrecognized_firmware_cannot_emit_a_screen_profile(self):
        with self.assertRaisesRegex(ValueError, "pinned 4 MiB"):
            audit(bytes(4194304))

    def test_command_control_has_four_guards_and_two_ordered_mmio_writes(self):
        clang = shutil.which("clang")
        if not clang:
            self.skipTest("Clang is not installed")
        prefix = assemble(clang, {
            "ZIMAGE_TOTAL_SIZE": 0x600000,
            "KERNEL_LOAD": 0x80208000,
            "STOCK_ENTRY": 0x80209000,
            "TAGS_ADDRESS": 0x80200100,
            **command_screen().definitions(()),
        }, SOURCE, b".text.aries_display_probe")
        decoder = Cs(CS_ARCH_ARM, CS_MODE_ARM)
        decoder.detail = True
        # Stop at BX r3: the rest is zero padding, not executable instructions.
        instructions = []
        for item in decoder.disasm(prefix[48:], 0x80208030):
            instructions.append(item)
            if item.mnemonic == "bx" and item.op_str == "r3":
                break
        self.assertEqual(len(prefix), 4096)
        guard_reads = [item.op_str for item in instructions if item.mnemonic == "ldr" and item.op_str.startswith("r5,")]
        self.assertEqual(guard_reads, ["r5, [r4]", "r5, [r4, #4]", "r5, [r4, #8]", "r5, [r4, #0xc]"])
        stores = [item.op_str for item in instructions if item.mnemonic == "str"]
        self.assertEqual(stores, ["sb, [r8], #4", "sb, [r8], #4", "r5, [r4]", "r5, [r4]"])
        trigger_loads = [(item.mnemonic, item.op_str) for item in instructions if item.mnemonic in ("movw", "movt") and item.op_str.startswith("r4,")]
        self.assertEqual(trigger_loads[-4:], [
            ("movw", "r4, #0xc"), ("movt", "r4, #0x510"),
            ("movw", "r4, #0x90"), ("movt", "r4, #0x470"),
        ])
        for item in instructions:
            self.assertFalse(set(item.regs_access()[1]) & {ARM_REG_R0, ARM_REG_R1, ARM_REG_R2})
            self.assertNotIn(item.mnemonic, ("push", "pop", "bl", "blx", "mcr"))


if __name__ == "__main__":
    unittest.main()
