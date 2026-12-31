"""Offline AI1 image and runtime guards, no firmware or device required."""
from pathlib import Path
import struct
import sys
import unittest

from capstone import CS_ARCH_ARM, CS_MODE_THUMB, Cs
from unicorn import Uc, UC_ARCH_ARM, UC_MODE_ARM
from unicorn import arm_const as a

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import adt
import arm_init as ai
import build_kernel_mmu_probe as mm
from test_xnu_exception import clang_path, flat_fixture


class ArmInitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        clang = clang_path()
        if not clang:
            raise unittest.SkipTest("clang required")
        cls.pages = ai.assemble_pages(clang)
        cls.vectors = mm.assemble(clang, {"XNU_ARM_INIT": 1, "XNU_DGT_PROVIDER": 1},
                                  mm.EXCEPTION_SOURCE, b".text.aries_xnu_exception")

    def test_tree_roundtrip_and_explicit_size(self):
        fixture = bytes(range(64))
        tree = ai.tree(fixture)
        root, end = adt.parse(tree)
        self.assertEqual((root.name, end, len(tree)), ("device-tree", 208, 208))
        self.assertEqual([c.name for c in root.children], ["chosen"])
        self.assertEqual(root.children[0].prop("random-seed"), fixture)
        self.assertEqual(tree[0x90:], fixture)
        self.assertEqual(tree[:0x90], ai.tree(fixture[::-1])[:0x90])
        self.assertEqual(adt.serialize(root), tree)

    def test_malformed_input_rejected(self):
        for bad in (bytes(64), b"X"*63, b"Y"*65, b"", bytearray(range(64)), None):
            with self.subTest(kind=type(bad), size=len(bad) if bad else 0):
                with self.assertRaises(ValueError):
                    ai.tree(bad)

    def test_invalid_modes_rejected_before_opening_firmware(self):
        kwargs = dict(console=True, exception_report=True, screen=object(),
                      vm_bootstrap=True, dgt_clock_provider=True, arm_init_seed=bytes(range(64)))
        for name in ("exception_registers", "board_clock", "printf_log", "panic_log", "fiq_self_test",
                     "generic_timer_probe", "exception_self_test", "arm_init_progress", "arm_init_cpu_state"):
            with self.subTest(name=name):
                with self.assertRaisesRegex(ValueError, "AI1"):
                    mm.build(b"", b"", "", **dict(kwargs, **{name: True}))
        for name in ("screen", "console", "exception_report", "vm_bootstrap", "dgt_clock_provider"):
            with self.subTest(name=name):
                with self.assertRaisesRegex(ValueError, "AI1"):
                    mm.build(b"", b"", "", **dict(kwargs, **{name: False}))

    def test_exact_preimage_for_each_hook_and_thumb_target(self):
        fixture = bytearray(0xe0000)
        dec = Cs(CS_ARCH_ARM, CS_MODE_THUMB)
        for pc, expected, _, _ in ai.SITES:
            fixture[pc-ai.BASE:pc-ai.BASE+4] = bytes.fromhex(expected)
        result, edits = ai.patch_hooks(bytes(fixture), mm.thumb_branch_w)
        self.assertEqual(len(edits), 6)
        for index, (pc, before, target, _) in enumerate(ai.SITES):
            self.assertEqual(edits[index]["interworking_target_va"], hex(target))
            ins = next(dec.disasm(result[pc-ai.BASE:pc-ai.BASE+4], pc))
            self.assertEqual((ins.mnemonic, ins.op_str), ("b.w", f"#{ai.VENEERS+index*8:#x}"))
            broken = bytearray(fixture)
            broken[pc-ai.BASE+3] ^= 1
            with self.assertRaisesRegex(ValueError, f"{pc:#x}"):
                ai.patch_hooks(bytes(broken), mm.thumb_branch_w)
        with self.assertRaises(ValueError):
            ai.patch_hooks(bytes(fixture), lambda pc, target: b"\0\0")

    def test_interrupt_stop_owns_both_slots_and_never_enables_irq(self):
        fixture = bytearray(flat_fixture())
        where = 0x80004018 - ai.BASE
        fixture[where:where+8] = bytes.fromhex("60f08fe26cf08fe2")
        kwargs = dict(console=True, exception_report=True, exception_page=self.vectors, arm_init=True)
        img, _ = mm.patch_flat(bytes(fixture), **kwargs)
        self.assertEqual(img[where:where+8], self.vectors[0x18:0x20])
        self.assertEqual(self.vectors[0x1c0:0x1c8], bytes.fromhex("c0010cf1feffffea"))
        for idx in (where, where+4):
            corrupted = bytearray(fixture)
            corrupted[idx] ^= 1
            with self.assertRaises(ValueError):
                mm.patch_flat(bytes(corrupted), **kwargs)
        with self.assertRaises(ValueError):
            mm.patch_flat(bytes(fixture), board_clock=True, **kwargs)

    def test_readable_report_geometry(self):
        self.assertEqual([len(p) for p in self.pages], [4096]*4)
        lines = self.pages[3][:1024]
        self.assertEqual(lines.count(b"\0"), 32)
        self.assertEqual(lines[:31].rstrip().decode(), ai.TITLE)
        for i, label in enumerate(ai.FIELDS, 1):
            line = lines[i*32:i*32+32]
            self.assertEqual(line[:10], (label+":").ljust(10).encode())
            self.assertEqual(line[10:18], b"00000000")
        for ch in set(lines) - {0, 32}:
            self.assertNotEqual(self.vectors[0x800+ch-32], 0)
        self.assertLessEqual(16 + 31*19 + 16, 640)

    def test_static_field_overlap_is_rejected_before_building_a_carrier(self):
        self.assertEqual(self.vectors[0x480:0x500], bytes(128))
        for offset in (0x480, 0x4b4, 0x4b8, 0x4ff):
            changed = bytearray(self.vectors)
            changed[offset] = 1
            with self.assertRaisesRegex(ValueError, "lowGlo"):
                mm.patch_flat(bytes(flat_fixture()), console=True, exception_report=True,
                              exception_page=bytes(changed), arm_init=True)

    def test_screen_requires_all_fixed_words_and_relations(self):
        words = list(ai.FIXED)
        words[4], words[5], words[21], words[29] = 0x80000000, 0x803e6f40, 0x803e6e80, 0x60000193
        self.assertTrue(all(ai.screen_checks(words).values()))
        for index in range(len(words)):
            broken = list(words)
            broken[index] ^= 1
            self.assertFalse(all(ai.screen_checks(broken).values()), ai.FIELDS[index])
        words[29] |= 0x40
        self.assertTrue(all(ai.screen_checks(words).values()))
        for invalid in (words[:-1], words+[0], [-1]+words[1:], [True]+words[1:]):
            with self.assertRaises(ValueError):
                ai.screen_checks(invalid)

    def terminal(self, fault=None):
        uc = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        for base, size in ((ai.CODE, 0x5000), (0x803D2000, 0x1000), (0x803E6000, 4096),
                           (0x803ea000, 4096), (0x80456000, 4096), (0x80407000, 0x2000),
                           (0x80402000, 4096), (0x902a2000, 4096)):
            uc.mem_map(base, size)
        init_sp = 0x803e6f40
        sp = init_sp - 0xc0
        uc.reg_write(a.UC_ARM_REG_CPSR, 0x60000193)
        uc.reg_write(a.UC_ARM_REG_R0, 0x80392F7A)
        uc.reg_write(a.UC_ARM_REG_LR, 0x8003CC8F)
        uc.reg_write(a.UC_ARM_REG_SP, sp)
        uc.reg_write(a.UC_ARM_REG_R7, init_sp-28)
        uc.mem_write(ai.CODE, self.pages[1])
        words = {ai.STATE+4: 6, ai.STATE+0x14: init_sp, init_sp-4: 0x800D87A1,
                 init_sp-24: 0x800DBA11, 0x803D20A4: 0x80456000, 0x80456000: 0x170000AB,
                 sp+0x84: 0x170000AB, 0x803ea91c: 1, 0x902a205c: 4, 0x80407b78: 0x3000000,
                 0x80402328: 0x205, 0x8040232c: 0xb440, 0x80402330: 0xec8, 0x804087f8: 0x5a20}
        if fault:
            words.update(fault)
        for addr, value in words.items():
            uc.mem_write(addr, struct.pack("<I", value))
        uc.emu_start(ai.CODE+0x800, ai.REPORT, count=2000)
        self.assertEqual(uc.reg_read(a.UC_ARM_REG_PC), ai.REPORT)
        return struct.unpack("<31I", uc.mem_read(ai.STATE, 124))

    def test_terminal_reaches_report_and_does_not_emit_protector(self):
        words = self.terminal()
        self.assertNotIn(0x170000AB, words)
        self.assertEqual(words[:2], (0, 8))
        self.assertEqual(words[16:29], (64, 4, 1, 0x800d87a1, 0x800dba11, 0x803e6e80,
                        0x3000000, 0x205, 0xb440, 0xec8, 0x5a20, 0x80392f7a, 0x8003cc8f))
        self.assertEqual(words[30], 0x3149414b)

    def test_terminal_rejects_every_milestone_and_revokes_stale_commit(self):
        for fault, err in (({ai.STATE+4: 5}, 31), ({ai.STATE+0x14: 0}, 32),
                           ({0x803e6f3c: 0}, 33), ({0x803e6f28: 0}, 34),
                           ({0x803d20a4: 0}, 35), ({0x80456000: 0}, 35),
                           ({0x803e6f04: 0}, 35), ({ai.SEED+60: 1}, 36),
                           ({0x803ea91c: 0}, 36), ({0x902a205c: 3}, 37),
                           ({0x80407b78: 0}, 38), ({0x80402330: 1}, 39),
                           ({0x804087f8: 0x5a21}, 39), ({0x902a2004: 1}, 40)):
            with self.subTest(err=err, address=next(iter(fault))):
                words = self.terminal({**fault, ai.STATE+0x78: 0x3149414b})
                self.assertEqual((words[0], words[30]), (err, 0))


if __name__ == "__main__":
    unittest.main()
