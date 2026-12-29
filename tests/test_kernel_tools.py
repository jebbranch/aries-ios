import hashlib
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from capstone import CS_ARCH_ARM, CS_MODE_ARM, CS_MODE_LITTLE_ENDIAN, CS_MODE_THUMB, Cs

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from extract_iphone_kernelcache import lzss_decode
from inspect_kernelcache import inspect_macho
from aries_bootimg import (
    build as build_aries_bootimg,
    image_id as aries_bootimg_id,
    inspect as inspect_aries_bootimg,
)
from aries_chainprobe import MARKER, PREFIX_SIZE, build as build_aries_chainprobe
from flatten_iphone_kernelcache import flatten as flatten_iphone_kernelcache
from aries_staging_probe import (
    KERNEL_LOAD_ADDRESS,
    PROBE_TOKEN,
    STAGING_START,
    build as build_aries_staging_probe,
)
from patch_aries_kernelcache import a32_branch as encode_aries_a32_branch
from build_kernel_entry_probe import (
    CHECKPOINT_MARKERS,
    HIGH_VECTOR_L2_INDEX,
    HIGH_VECTOR_PTE_OFFSET,
    make_table_model,
)
from build_kernel_display_probe import (
    SOURCE as DISPLAY_PROBE_SOURCE,
    Scanout as DisplayScanout,
)
from build_kernel_mmu_probe import (
    ARM_INIT_ENTRY,
    ARM_INIT_ENTRY_BYTES,
    ARM_INIT_HOOK_OFFSET,
    ARM_INIT_PROGRESS_BYTES,
    ARM_INIT_PROGRESS_HOOK_OFFSET,
    ARM_INIT_PROGRESS_LINE,
    ARM_INIT_PROGRESS_SITE,
    ARM_INIT_PROGRESS_THUNK_OFFSET,
    ARM_INIT_CPU_STATE_BYTES,
    ARM_INIT_CPU_STATE_HOOK_OFFSET,
    ARM_INIT_CPU_STATE_LINE,
    ARM_INIT_CPU_STATE_SITE,
    ARM_INIT_CPU_STATE_THUNK_OFFSET,
    CONSOLE_PROGRESS_INPUT_MARKER,
    CONSOLE_CPU_STATE_INPUT_MARKER,
    CONSOLE_TABLE_ENTRIES,
    MMU_PATCH,
    POST_MMU_CONTINUE,
    PAGE as MMU_PROBE_PAGE,
    PRE_CALLBACK_OFFSET as MMU_PRE_CALLBACK_OFFSET,
    PRE_PATCH,
    KRAIT_PATCH,
    PHYS_BASE as MMU_PROBE_PHYS_BASE,
    SOURCE as MMU_PROBE_SOURCE,
    VIRT_BASE as MMU_PROBE_VIRT_BASE,
    XNU_CONTINUE,
    assemble as assemble_mmu_loader,
    console_input_marker,
    loader_definitions as mmu_loader_definitions,
    patch_flat as patch_mmu_probe_flat,
    patch_plan as build_mmu_patch_plan,
    thumb_branch_w as encode_thumb_branch_w,
)
from audit_arm_kernelcache import coprocessor_registers


def minimal_arm_macho():
    text = bytearray(0x100)
    # ARM_THREAD_STATE r15 points at the first byte of this __TEXT segment.
    segment = struct.pack(
        "<II16s8I",
        1,
        56,
        b"__TEXT\0" + bytes(9),
        0x80001000,
        len(text),
        0,
        len(text),
        5,
        5,
        0,
        0,
    )
    state = struct.pack("<21I", 5, 84, 1, 17, *([0] * 15), 0x80001000, 0)
    uuid = struct.pack("<II16s", 0x1B, 24, bytes(range(16)))
    commands = segment + state + uuid
    header = struct.pack("<7I", 0xFEEDFACE, 12, 11, 2, 3, len(commands), 0)
    return header + commands + text


def segmented_arm_macho():
    first = struct.pack(
        "<II16s8I", 1, 56, b"__TEXT\0" + bytes(9),
        0x80001000, 0x120, 0, 0x120, 5, 5, 0, 0,
    )
    second = struct.pack(
        "<II16s8I", 1, 56, b"__DATA\0" + bytes(9),
        0x80002000, 0x20, 0x120, 0x10, 3, 3, 0, 0,
    )
    prelink = struct.pack(
        "<II16s8I", 1, 56, b"__PRELINK_TEXT\0" + bytes(2),
        0x80003000, 0x30, 0x130, 8, 3, 3, 0, 0,
    )
    registers = [0] * 17
    registers[15] = 0x80001020
    thread = struct.pack("<IIII", 5, 84, 1, 17) + struct.pack("<17I", *registers)
    commands = first + second + prelink + thread
    header = struct.pack("<7I", 0xFEEDFACE, 12, 11, 2, 4, len(commands), 0)
    data = bytearray(0x138)
    data[:len(header)] = header
    data[len(header):len(header) + len(commands)] = commands
    data[0x120:0x130] = bytes(range(16))
    data[0x130:0x138] = b"PRELINK!"
    return bytes(data)


class KernelToolTests(unittest.TestCase):
    def test_p15_register_census_separates_crn_from_crm(self):
        self.assertEqual(coprocessor_registers("mrc", "p15, #1, r4, c15, c0, #2"), (15, 0))
        self.assertEqual(coprocessor_registers("mcr", "p15, #0, r0, c9, c15, #3"), (9, 15))
        self.assertIsNone(coprocessor_registers("ldr", "r0, [r1]"))

    def test_lzss_literal_and_back_reference(self):
        pos = 4096 - 18
        encoded = bytes([0b00000111, ord("a"), ord("b"), ord("c"), pos & 0xFF, ((pos >> 4) & 0xF0)])
        self.assertEqual(lzss_decode(encoded, 6), b"abcabc")

    def test_macho_header_segment_uuid_and_entry(self):
        result = inspect_macho(minimal_arm_macho())
        self.assertEqual(result["cpu_type"], 12)
        self.assertEqual(result["cpu_subtype"], 11)
        self.assertEqual(result["entry"], 0x80001000)
        self.assertEqual(result["entry_file_offset"], 0)
        self.assertEqual(result["segments"][0]["name"], "__TEXT")
        self.assertEqual(result["uuid"], bytes(range(16)).hex())

    def test_flatten_iphone_kernelcache_maps_segments_by_vmaddr(self):
        flat, report = flatten_iphone_kernelcache(segmented_arm_macho())

        self.assertEqual(report["load_base"], "0x80001000")
        self.assertEqual(report["load_end_exclusive"], "0x80003030")
        self.assertEqual(report["entry_offset"], "0x20")
        self.assertEqual(len(flat), 0x2030)
        self.assertEqual(flat[0x1000:0x1010], bytes(range(16)))
        self.assertEqual(flat[0x1010:0x1020], bytes(16))
        self.assertEqual(flat[0x2000:0x2008], b"PRELINK!")
        self.assertEqual(flat[0x2008:0x2030], bytes(0x28))

    def test_flatten_iphone_kernelcache_rejects_overlapping_virtual_segments(self):
        data = bytearray(segmented_arm_macho())
        # The second LC_SEGMENT starts after the first 56-byte segment command.
        struct.pack_into("<I", data, 28 + 56 + 24, 0x80001100)
        with self.assertRaisesRegex(ValueError, "virtual segments overlap"):
            flatten_iphone_kernelcache(bytes(data))

    def test_aries_krait_skip_branch_encoding(self):
        self.assertEqual(encode_aries_a32_branch(0x80007378, 0x8000744C), 0xEA000033)
        with self.assertRaisesRegex(ValueError, "out of range"):
            encode_aries_a32_branch(0x10000000, 0x20000000)

    def test_aries_xnu_candidate_preserves_entry_identity_mapping(self):
        self.assertTrue(all(len(marker) == 13 for marker in CHECKPOINT_MARKERS))
        old_layout = make_table_model(0x80000000, 0x80200000, 0x03000000, 0x80207084)
        self.assertEqual(old_layout[0x802], 0x80410402)  # The linear write clobbers identity.
        table = make_table_model(0x80000000, 0x84000000, 0x03000000, 0x84007084)
        self.assertEqual(table[0x800], 0x84010402)
        self.assertEqual(table[0x82F], 0x86F10402)
        self.assertEqual(table[0x840], 0x84010402)
        self.assertEqual(table[0xFFF], 0x85409001)
        self.assertEqual(HIGH_VECTOR_L2_INDEX, 0xF0)
        self.assertEqual(HIGH_VECTOR_PTE_OFFSET, 0x93C0)
        self.assertEqual((0x84004000 | 0x412), 0x84004412)
        with self.assertRaisesRegex(ValueError, "whole 1 MiB"):
            make_table_model(0x80000000, 0x84001000, 0x03000000, 0x84007084)

    def test_aries_mmu_probe_patch_plan_is_guarded_and_identity_relative(self):
        plan = build_mmu_patch_plan()
        self.assertEqual([item["vm_address"] for item in plan], [0x800072FC, 0x80007378, 0x800074B4])
        self.assertEqual([item["expected_word"] for item in plan], [0xE3A0B000, 0xEE7FBF70, 0xEE112F50])
        self.assertEqual([item["replacement_word"] for item in plan], [0xEAFFE3CF, 0xEA000033, 0xEAFFE3D1])
        runtime_targets = []
        for item in plan:
            source_pa = MMU_PROBE_PHYS_BASE + item["vm_address"] - MMU_PROBE_VIRT_BASE
            word = item["replacement_word"]
            offset = (word & 0xFFFFFF) << 2
            if offset & (1 << 25):
                offset -= 1 << 26
            runtime_targets.append(source_pa + 8 + offset)
        self.assertEqual(runtime_targets, [0x84000240, 0x8400744C, 0x84000400])
        self.assertEqual((PRE_PATCH[2], XNU_CONTINUE), (0x80000240, 0x8000733C))
        self.assertEqual(KRAIT_PATCH[2], 0x8000744C)
        self.assertEqual(MMU_PATCH[2], 0x80000400)

    def test_aries_mmu_probe_pre_checkpoint_returns_to_physical_continuation(self):
        clang = shutil.which("clang")
        xcrun = shutil.which("xcrun")
        if xcrun:
            clang = subprocess.check_output([xcrun, "--find", "clang"], text=True).strip()
        if not clang:
            self.skipTest("Clang is not installed")
        expected = MMU_PROBE_PHYS_BASE + XNU_CONTINUE - MMU_PROBE_VIRT_BASE
        self.assertEqual(expected, 0x8400733C)
        prefix = assemble_mmu_loader(
            clang, mmu_loader_definitions(0x600000, 0x500000, 0x1400000), MMU_PROBE_SOURCE,
        )
        disassembler = Cs(CS_ARCH_ARM, CS_MODE_ARM | CS_MODE_LITTLE_ENDIAN)
        start = MMU_PRE_CALLBACK_OFFSET
        instructions = list(disassembler.disasm(
            prefix[start:start + 0x80], start,
        ))
        matches = [
            index
            for index, instruction in enumerate(instructions[:-2])
            if instruction.mnemonic == "movw" and instruction.op_str == "r3, #0x733c"
            and instructions[index + 1].mnemonic == "movt"
            and instructions[index + 1].op_str == "r3, #0x8400"
            and instructions[index + 2].mnemonic == "bx"
            and instructions[index + 2].op_str == "r3"
        ]
        self.assertEqual(len(matches), 1)
        self.assertNotIn(b"\x3c\x73\x00\x08", prefix[:4])

    def test_aries_display_profile_confines_writes_to_evidenced_scanout(self):
        profile = DisplayScanout(
            0x88000000, 0x400000, 720, 1280, 2944, "rgbx8888",
            "synthetic offline fixture; not device evidence",
        )
        self.assertEqual(
            profile.definitions(((0x84000000, 0x87000000),)),
            {
                "FB_MARK_ADDRESS": 0x8800B840,
                "FB_ROW_BYTES": 2944,
                "FB_HALF_WORDS": 32,
            },
        )
        with self.assertRaisesRegex(ValueError, "overlaps"):
            profile.definitions(((0x88000000, 0x88400000),))
        with self.assertRaisesRegex(ValueError, "opaque linear RGB"):
            DisplayScanout(
                0x88000000, 0x400000, 720, 1280, 2944, "argb8888",
                "fixture",
            ).definitions(())
        with self.assertRaisesRegex(ValueError, "complete row"):
            DisplayScanout(
                0x88000000, 0x400000, 720, 1280, 2000, "rgbx8888",
                "fixture",
            ).definitions(())

    def test_aries_display_probe_compiles_a_guarded_4k_prefix(self):
        clang = shutil.which("clang")
        xcrun = shutil.which("xcrun")
        if xcrun:
            clang = subprocess.check_output([xcrun, "--find", "clang"], text=True).strip()
        if not clang:
            self.skipTest("Clang is not installed")
        profile = DisplayScanout(
            0x88000000, 0x400000, 720, 1280, 2944, "rgbx8888",
            "synthetic offline fixture; not device evidence",
        )
        prefix = assemble_mmu_loader(
            clang,
            {
                "ZIMAGE_TOTAL_SIZE": 0x600000,
                "KERNEL_LOAD": KERNEL_LOAD_ADDRESS,
                "STOCK_ENTRY": KERNEL_LOAD_ADDRESS + 0x1000,
                "TAGS_ADDRESS": 0x80200100,
                **profile.definitions(()),
            },
            DISPLAY_PROBE_SOURCE,
            b".text.aries_display_probe",
        )
        self.assertEqual(len(prefix), 0x1000)
        self.assertEqual(struct.unpack_from("<I", prefix, 36)[0], 0x016F2818)
        instructions = list(Cs(CS_ARCH_ARM, CS_MODE_ARM | CS_MODE_LITTLE_ENDIAN).disasm(
            prefix[48:0x180], 48,
        ))
        address_loads = [
            index for index, item in enumerate(instructions[:-1])
            if item.mnemonic == "movw" and item.op_str == "r4, #0xb840"
            and instructions[index + 1].mnemonic == "movt"
            and instructions[index + 1].op_str == "r4, #0x8800"
        ]
        self.assertEqual(len(address_loads), 1)

    def test_aries_mmu_display_markers_are_opt_in_and_relocation_free(self):
        clang = shutil.which("clang")
        xcrun = shutil.which("xcrun")
        if xcrun:
            clang = subprocess.check_output([xcrun, "--find", "clang"], text=True).strip()
        if not clang:
            self.skipTest("Clang is not installed")
        definitions = mmu_loader_definitions(0x600000, 0x500000, 0x1400000)
        baseline = assemble_mmu_loader(clang, definitions, MMU_PROBE_SOURCE)
        screen = DisplayScanout(
            0x88000000, 0x400000, 720, 1280, 2944, "rgbx8888",
            "synthetic offline fixture; not device evidence",
        )
        marked = assemble_mmu_loader(
            clang, {**definitions, **screen.definitions(((0x84000000, 0x87000000),))},
            MMU_PROBE_SOURCE,
        )
        self.assertEqual(len(baseline), 0x1000)
        self.assertEqual(len(marked), 0x1000)
        self.assertNotEqual(baseline, marked)
        instructions = list(Cs(CS_ARCH_ARM, CS_MODE_ARM | CS_MODE_LITTLE_ENDIAN).disasm(
            marked[0x900:0x980], 0x900,
        ))
        self.assertTrue(any(item.mnemonic == "mrc" and "c1, c0, #0" in item.op_str
                            for item in instructions))
        self.assertTrue(all(
            struct.pack("<I", 0xE3A0A000 | pattern) in marked[:0x780]
            for pattern in (3, 9)
        ))
        self.assertTrue(all(
            struct.pack("<I", 0x03A0A000 | pattern) in marked[0x900:0xA00]
            for pattern in (1, 2, 4, 8, 6, 5)
        ))
        helper = list(Cs(CS_ARCH_ARM, CS_MODE_ARM | CS_MODE_LITTLE_ENDIAN).disasm(
            marked[0x900:0xA00], 0x900,
        ))
        loaded_status_offsets = [
            int(item.op_str.rsplit("#", 1)[1], 0)
            for index, item in enumerate(helper[:-1])
            if item.mnemonic == "movw" and item.op_str.startswith("r4, #")
            and helper[index + 1].mnemonic == "movt"
            and helper[index + 1].op_str == "r4, #0x8400"
            and int(item.op_str.rsplit("#", 1)[1], 0) < 0x800
        ]
        self.assertEqual(loaded_status_offsets, [0x71A, 0x727, 0x734, 0x741, 0x74E, 0x75B])
        entry_window = list(Cs(CS_ARCH_ARM, CS_MODE_ARM | CS_MODE_LITTLE_ENDIAN).disasm(
            marked[0x1A0:0x224], 0x1A0,
        ))
        self.assertTrue(any(item.mnemonic == "mov" and item.op_str == "ip, lr"
                            for item in entry_window))
        self.assertTrue(any(item.mnemonic == "mov" and item.op_str == "lr, ip"
                            for item in entry_window))

    def test_aries_mmu_probe_flat_patches_only_guarded_sites(self):
        vm_base = MMU_PROBE_VIRT_BASE + MMU_PROBE_PAGE
        size = max(item[0] - vm_base for item in (PRE_PATCH, KRAIT_PATCH, MMU_PATCH)) + 4
        size = max(size, (0x8000744C - vm_base) + 4)
        size = max(size, (0x800074B8 - vm_base) + 4)
        original = bytearray(size)
        for address, expected, _ in (PRE_PATCH, KRAIT_PATCH, MMU_PATCH):
            struct.pack_into("<I", original, address - vm_base, expected)
        struct.pack_into("<I", original, XNU_CONTINUE - vm_base, 0xE3A0B000)
        struct.pack_into("<I", original, 0x8000744C - vm_base, 0xF57FF06F)
        struct.pack_into("<I", original, 0x800074B8 - vm_base, 0xE3A0300F)

        patched, plan = patch_mmu_probe_flat(bytes(original))
        self.assertEqual(len(patched), len(original))
        self.assertEqual(len(plan), 3)
        self.assertEqual(
            [struct.unpack_from("<I", patched, item["vm_address"] - vm_base)[0] for item in plan],
            [item["replacement_word"] for item in plan],
        )
        self.assertEqual(struct.unpack_from("<I", patched, 0x8000744C - vm_base)[0], 0xF57FF06F)

        for address, expected, _ in (PRE_PATCH, KRAIT_PATCH, MMU_PATCH):
            mutated = bytearray(original)
            struct.pack_into("<I", mutated, address - vm_base, expected ^ 1)
            with self.subTest(site=hex(address)), self.assertRaisesRegex(ValueError, "unexpected instruction"):
                patch_mmu_probe_flat(bytes(mutated))

        mutated = bytearray(original)
        struct.pack_into("<I", mutated, 0x8000744C - vm_base, 0)
        with self.assertRaisesRegex(ValueError, "after the guarded Krait c15 bypass"):
            patch_mmu_probe_flat(bytes(mutated))

        for address, message in (
            (XNU_CONTINUE, "after the pre-MMU checkpoint"),
            (0x800074B8, "after the post-MMU checkpoint"),
        ):
            mutated = bytearray(original)
            struct.pack_into("<I", mutated, address - vm_base, 0)
            with self.subTest(continuation=hex(address)), self.assertRaisesRegex(ValueError, message):
                patch_mmu_probe_flat(bytes(mutated))

    def test_xnu_console_mapping_descriptors_are_nonoverlapping_and_xn(self):
        self.assertEqual(CONSOLE_TABLE_ENTRIES, {
            0x047: 0x0471041E,
            0x051: 0x0511041E,
            0x851: 0x89110416,
            0x852: 0x89210416,
            0x853: 0x89310416,
        })
        self.assertEqual(
            [CONSOLE_TABLE_ENTRIES[index] & 0xFFF00000 for index in (0x851, 0x852, 0x853)],
            [0x89100000, 0x89200000, 0x89300000],
        )
        self.assertTrue(all(value & 0x10 for value in CONSOLE_TABLE_ENTRIES.values()))
        self.assertEqual(0x89100000 + 0x300000, 0x89400000)

    def test_xnu_console_thumb_hook_is_guarded_and_emulates_the_original_prologue(self):
        vm_base = MMU_PROBE_VIRT_BASE + MMU_PROBE_PAGE
        size = max(ARM_INIT_ENTRY + 8, 0x800074B8 + 4) - vm_base
        original = bytearray(size)
        for address, expected, _ in (PRE_PATCH, KRAIT_PATCH, MMU_PATCH):
            struct.pack_into("<I", original, address - vm_base, expected)
        struct.pack_into("<I", original, XNU_CONTINUE - vm_base, 0xE3A0B000)
        struct.pack_into("<I", original, 0x8000744C - vm_base, 0xF57FF06F)
        struct.pack_into("<I", original, 0x800074B8 - vm_base, 0xE3A0300F)
        original[ARM_INIT_ENTRY - vm_base:ARM_INIT_ENTRY - vm_base + 8] = ARM_INIT_ENTRY_BYTES

        patched, plan = patch_mmu_probe_flat(bytes(original), console=True)
        self.assertEqual(len(plan), 4)
        self.assertEqual(
            patched[ARM_INIT_ENTRY - vm_base:ARM_INIT_ENTRY - vm_base + 8],
            bytes.fromhex("df f8 00 f0") + struct.pack("<I", MMU_PROBE_PHYS_BASE + ARM_INIT_HOOK_OFFSET),
        )
        self.assertEqual(plan[-1]["resume_vm_address"], "0x800d6158")
        mutated = bytearray(original)
        mutated[ARM_INIT_ENTRY - vm_base] ^= 1
        with self.assertRaisesRegex(ValueError, "unexpected Thumb arm_init prologue"):
            patch_mmu_probe_flat(bytes(mutated), console=True)

    def test_xnu_console_progress_hook_is_guarded_and_emulates_two_mov_instructions(self):
        vm_base = MMU_PROBE_VIRT_BASE + MMU_PROBE_PAGE
        size = max(ARM_INIT_PROGRESS_SITE + 8, ARM_INIT_ENTRY + 8, 0x800074B8 + 4) - vm_base
        original = bytearray(size)
        for address, expected, _ in (PRE_PATCH, KRAIT_PATCH, MMU_PATCH):
            struct.pack_into("<I", original, address - vm_base, expected)
        struct.pack_into("<I", original, XNU_CONTINUE - vm_base, 0xE3A0B000)
        struct.pack_into("<I", original, 0x8000744C - vm_base, 0xF57FF06F)
        struct.pack_into("<I", original, 0x800074B8 - vm_base, 0xE3A0300F)
        original[ARM_INIT_ENTRY - vm_base:ARM_INIT_ENTRY - vm_base + 8] = ARM_INIT_ENTRY_BYTES
        original[ARM_INIT_PROGRESS_SITE - vm_base:ARM_INIT_PROGRESS_SITE - vm_base + 8] = ARM_INIT_PROGRESS_BYTES

        patched, plan = patch_mmu_probe_flat(bytes(original), console=True, arm_init_progress=True)
        self.assertEqual(len(plan), 5)
        self.assertEqual(
            patched[ARM_INIT_PROGRESS_SITE - vm_base:ARM_INIT_PROGRESS_SITE - vm_base + 8],
            encode_thumb_branch_w(
                ARM_INIT_PROGRESS_SITE,
                MMU_PROBE_VIRT_BASE + ARM_INIT_PROGRESS_THUNK_OFFSET,
            ) + ARM_INIT_PROGRESS_BYTES[4:],
        )
        self.assertEqual(
            plan[-1]["target_vm_address"],
            MMU_PROBE_VIRT_BASE + ARM_INIT_PROGRESS_THUNK_OFFSET,
        )
        patched_branch = list(Cs(CS_ARCH_ARM, CS_MODE_THUMB | CS_MODE_LITTLE_ENDIAN).disasm(
            patched[ARM_INIT_PROGRESS_SITE - vm_base:ARM_INIT_PROGRESS_SITE - vm_base + 4],
            ARM_INIT_PROGRESS_SITE,
        ))
        self.assertEqual(len(patched_branch), 1)
        self.assertEqual((patched_branch[0].mnemonic, patched_branch[0].op_str),
                         ("b.w", "#0x80000e40"))
        self.assertEqual(plan[-1]["resume_vm_address"], "0x800d61b6")
        self.assertEqual(plan[-1]["emulated_instructions"], ["movw r0, #0xbe8e", "movt r0, #0x2f"])

        mutated = bytearray(original)
        mutated[ARM_INIT_PROGRESS_SITE - vm_base] ^= 1
        with self.assertRaisesRegex(ValueError, "unexpected Thumb arm_init continuation"):
            patch_mmu_probe_flat(bytes(mutated), console=True, arm_init_progress=True)

        with self.assertRaisesRegex(ValueError, "requires the XNU console mappings"):
            patch_mmu_probe_flat(bytes(original), arm_init_progress=True)

    def test_xnu_cpu_state_hook_is_guarded_and_replays_pinned_bytes(self):
        vm_base = MMU_PROBE_VIRT_BASE + MMU_PROBE_PAGE
        size = max(ARM_INIT_CPU_STATE_SITE + 8, ARM_INIT_ENTRY + 8, 0x800074B8 + 4) - vm_base
        original = bytearray(size)
        for address, expected, _ in (PRE_PATCH, KRAIT_PATCH, MMU_PATCH):
            struct.pack_into("<I", original, address - vm_base, expected)
        struct.pack_into("<I", original, XNU_CONTINUE - vm_base, 0xE3A0B000)
        struct.pack_into("<I", original, 0x8000744C - vm_base, 0xF57FF06F)
        struct.pack_into("<I", original, 0x800074B8 - vm_base, 0xE3A0300F)
        original[ARM_INIT_ENTRY - vm_base:ARM_INIT_ENTRY - vm_base + 8] = ARM_INIT_ENTRY_BYTES
        original[ARM_INIT_PROGRESS_SITE - vm_base:ARM_INIT_PROGRESS_SITE - vm_base + 8] = ARM_INIT_PROGRESS_BYTES
        original[ARM_INIT_CPU_STATE_SITE - vm_base:ARM_INIT_CPU_STATE_SITE - vm_base + 8] = ARM_INIT_CPU_STATE_BYTES

        patched, plan = patch_mmu_probe_flat(
            bytes(original), console=True, arm_init_progress=True, arm_init_cpu_state=True,
        )
        self.assertEqual(len(plan), 6)
        branch = list(Cs(CS_ARCH_ARM, CS_MODE_THUMB | CS_MODE_LITTLE_ENDIAN).disasm(
            patched[ARM_INIT_CPU_STATE_SITE - vm_base:ARM_INIT_CPU_STATE_SITE - vm_base + 4],
            ARM_INIT_CPU_STATE_SITE,
        ))
        self.assertEqual(len(branch), 1)
        self.assertEqual((branch[0].mnemonic, branch[0].op_str), ("b.w", "#0x80000f00"))
        self.assertEqual(
            plan[-1]["target_vm_address"],
            MMU_PROBE_VIRT_BASE + ARM_INIT_CPU_STATE_THUNK_OFFSET,
        )
        self.assertEqual(plan[-1]["resume_vm_address"], "0x800d63ea")
        self.assertEqual(plan[-1]["emulated_instructions"], ["movw r0, #0x139a", "movt r0, #0x36"])

        mutated = bytearray(original)
        mutated[ARM_INIT_CPU_STATE_SITE - vm_base] ^= 1
        with self.assertRaisesRegex(ValueError, "unexpected Thumb arm_init CPU-state continuation"):
            patch_mmu_probe_flat(
                bytes(mutated), console=True, arm_init_progress=True, arm_init_cpu_state=True,
            )

    def test_xnu_console_prefix_adds_guarded_maps_and_reaches_arm_init_hook(self):
        clang = shutil.which("clang")
        xcrun = shutil.which("xcrun")
        if xcrun:
            clang = subprocess.check_output([xcrun, "--find", "clang"], text=True).strip()
        if not clang:
            self.skipTest("Clang is not installed")
        definitions = mmu_loader_definitions(0x700000, 0x100000, 0x1400000)
        definitions.update({
            "XNU_CONSOLE": 1,
            "FB_LINE_0": 0x85108730,
            "FB_LINE_1": 0x85110E30,
            "FB_LINE_2": 0x85119530,
            "FB_LINE_3": 0x85121C30,
            "CONSOLE_TABLE_DSI": CONSOLE_TABLE_ENTRIES[0x047],
            "CONSOLE_TABLE_MDP": CONSOLE_TABLE_ENTRIES[0x051],
            "CONSOLE_TABLE_FB0": CONSOLE_TABLE_ENTRIES[0x851],
            "CONSOLE_TABLE_FB1": CONSOLE_TABLE_ENTRIES[0x852],
            "CONSOLE_TABLE_FB2": CONSOLE_TABLE_ENTRIES[0x853],
        })
        prefix = assemble_mmu_loader(clang, definitions, MMU_PROBE_SOURCE)
        self.assertEqual(len(prefix), 0x1000)
        self.assertEqual(POST_MMU_CONTINUE, 0x800074B8)
        for marker in (b"aries.xnu=pre", b"aries.xnu=mm1", b"aries.xnu=map"):
            self.assertEqual(prefix.count(marker), 1)
        for text in (b"ARIES XNU 10\0", b"MMU ACTIVE\0", b"ARM_INIT 800D6151\0", b"ARM_INIT ENTERED\0"):
            self.assertIn(text, prefix)
        post = list(Cs(CS_ARCH_ARM, CS_MODE_ARM | CS_MODE_LITTLE_ENDIAN).disasm(
            prefix[0x4EC:0x50C], 0x4EC,
        ))
        self.assertEqual(
            [(item.mnemonic, item.op_str) for item in post],
            [("push", "{r3, lr}"), ("add", "lr, pc, #0"), ("b", "#0xaec"),
             ("pop", "{r3, lr}"),
             ("mrc", "p15, #0, r2, c1, c0, #2"),
             ("movw", "r3, #0x74b8"), ("movt", "r3, #0x8400"),
             ("bx", "r3")],
        )
        pre_fail = list(Cs(CS_ARCH_ARM, CS_MODE_ARM | CS_MODE_LITTLE_ENDIAN).disasm(
            prefix[0x2AC:0x2B8], 0x2AC,
        ))
        self.assertEqual(
            [(item.mnemonic, item.op_str) for item in pre_fail],
            [("movw", "ip, #0x75b"), ("movt", "ip, #0x8400"), ("b", "#0x550")],
        )
        arm_hook = list(Cs(CS_ARCH_ARM, CS_MODE_ARM | CS_MODE_LITTLE_ENDIAN).disasm(
            prefix[0xC70:0xD00], 0xC70,
        ))
        self.assertIn(("movw", "ip, #0x7f4"), [(item.mnemonic, item.op_str) for item in arm_hook])
        self.assertIn(("ldr", "lr, [sp, #0x1c]"), [(item.mnemonic, item.op_str) for item in arm_hook])
        self.assertNotIn(struct.pack("<I", 0x84000820), prefix)
        stores = [index for index, item in enumerate(arm_hook)
                  if item.mnemonic == "str" and item.op_str == "r2, [ip]"]
        delays = [index for index, item in enumerate(arm_hook) if item.mnemonic == "bne"]
        dsi_base = next(index for index, item in enumerate(arm_hook)
                        if item.mnemonic == "movt" and item.op_str == "ip, #0x470")
        self.assertEqual(len(stores), 2)
        self.assertEqual(len(delays), 2)
        self.assertLess(stores[0], delays[0])
        self.assertLess(delays[0], dsi_base)
        self.assertLess(dsi_base, stores[1])
        self.assertLess(stores[1], delays[1])

        progress_definitions = dict(definitions)
        progress_definitions.update({"ARM_INIT_PROGRESS": 1, "FB_LINE_4": ARM_INIT_PROGRESS_LINE})
        progress_prefix = assemble_mmu_loader(clang, progress_definitions, MMU_PROBE_SOURCE)
        self.assertIn(b"ARM_INIT RESUMED\0", progress_prefix)
        self.assertEqual(CONSOLE_PROGRESS_INPUT_MARKER, "aries.xnu_console=con3")
        progress_thumb = list(Cs(CS_ARCH_ARM, CS_MODE_THUMB | CS_MODE_LITTLE_ENDIAN).disasm(
            progress_prefix[0xE40:0xE80], 0xE40,
        ))
        progress_thumb_decoded = [(item.mnemonic, item.op_str) for item in progress_thumb]
        self.assertIn("push.w", [item.mnemonic for item in progress_thumb])
        self.assertIn("pop.w", [item.mnemonic for item in progress_thumb])
        self.assertIn(("mrs", "r3, apsr"), progress_thumb_decoded)
        self.assertIn(("msr", "apsr_nzcvq, r3"), progress_thumb_decoded)
        self.assertIn(("blx", "ip"), progress_thumb_decoded)
        self.assertIn(("movw", "r0, #0xbe8e"), progress_thumb_decoded)
        pinned_progress_bytes = bytes.fromhex("4b f6 8e 60 c0 f2 2f 00")
        self.assertEqual(ARM_INIT_PROGRESS_BYTES, pinned_progress_bytes)
        pinned_progress_instructions = list(Cs(CS_ARCH_ARM, CS_MODE_THUMB | CS_MODE_LITTLE_ENDIAN).disasm(
            pinned_progress_bytes, ARM_INIT_PROGRESS_SITE,
        ))
        self.assertEqual(
            [(item.mnemonic, item.op_str) for item in pinned_progress_instructions],
            [("movw", "r0, #0xbe8e"), ("movt", "r0, #0x2f")],
        )
        self.assertEqual(progress_prefix[0xE62:0xE6A], pinned_progress_bytes)
        self.assertIn(("movt", "r0, #0x2f"), progress_thumb_decoded)
        self.assertIn(("nop", ""), progress_thumb_decoded)
        self.assertIn(("ldr.w", "pc, [pc, #4]"), progress_thumb_decoded)
        resume_load = next(item for item in progress_thumb if item.mnemonic == "ldr.w" and item.op_str == "pc, [pc, #4]")
        resume_load_address = resume_load.address & ~1
        resume_literal_offset = ((resume_load_address + 4) & ~3) + 4
        self.assertEqual(
            struct.unpack_from("<I", progress_prefix, resume_literal_offset)[0],
            0x800D61B7,
        )
        post_restore = [(item.mnemonic, item.op_str) for item in progress_thumb
                        if 0xE56 <= item.address < 0xE74]
        self.assertEqual(post_restore, [
            ("ldr", "r3, [sp, #4]"), ("msr", "apsr_nzcvq, r3"), ("add", "sp, #8"),
            ("pop.w", "{r0, r1, r2, r3, r4, r5, r6, r7, r8, sb, sl, fp, ip, lr}"),
            ("movw", "r0, #0xbe8e"), ("movt", "r0, #0x2f"), ("nop", ""),
            ("ldr.w", "pc, [pc, #4]"), ("nop", ""), ("nop", ""),
        ])
        self.assertEqual(len(progress_prefix), 0x1000)
        progress_hook = list(Cs(CS_ARCH_ARM, CS_MODE_ARM | CS_MODE_LITTLE_ENDIAN).disasm(
            progress_prefix[0xE80:0xF20], 0xE80,
        ))
        progress_hook_decoded = [(item.mnemonic, item.op_str) for item in progress_hook]
        self.assertIn(("push", "{r3, lr}"), progress_hook_decoded)
        self.assertIn(("pop", "{r3, lr}"), progress_hook_decoded)
        self.assertIn(("bx", "lr"), progress_hook_decoded)
        self.assertEqual(len(progress_prefix), 0x1000)

        cpu_definitions = dict(progress_definitions)
        cpu_definitions.update({"ARM_INIT_CPU_STATE_PROGRESS": 1, "FB_LINE_5": ARM_INIT_CPU_STATE_LINE})
        cpu_prefix = assemble_mmu_loader(clang, cpu_definitions, MMU_PROBE_SOURCE)
        self.assertIn(b"ARM STATE\0", cpu_prefix)
        self.assertNotIn(b"CPU STAT\0", cpu_prefix)
        self.assertIn(b"ARIES XNU 10\0", cpu_prefix)
        self.assertIn(b"MMU ACTIVE\0", cpu_prefix)
        self.assertIn(b"ARM_INIT 800D6151\0", cpu_prefix)
        console_boot = list(Cs(CS_ARCH_ARM, CS_MODE_ARM | CS_MODE_LITTLE_ENDIAN).disasm(
            cpu_prefix[0xAEC:0xB50], 0xAEC,
        ))
        console_boot_ops = [(item.mnemonic, item.op_str) for item in console_boot]
        for address in ("#0xd00", "#0xd0d", "#0xd18"):
            index = console_boot_ops.index(("movw", f"r0, {address}"))
            self.assertEqual(console_boot_ops[index + 1], ("movt", "r0, #0x8400"))
        self.assertEqual(CONSOLE_CPU_STATE_INPUT_MARKER, "aries.xnu_console=con4")
        self.assertEqual(console_input_marker(True, True), "aries.xnu_console=con4")
        self.assertEqual(console_input_marker(True, False), "aries.xnu_console=con3")
        self.assertEqual(console_input_marker(False, False), "aries.xnu_console=con2")
        self.assertEqual(len(cpu_prefix), 0x1000)

        cpu_thumb = list(Cs(CS_ARCH_ARM, CS_MODE_THUMB | CS_MODE_LITTLE_ENDIAN).disasm(
            cpu_prefix[0xF00:0xF40], 0xF00,
        ))
        cpu_decoded = [(item.mnemonic, item.op_str) for item in cpu_thumb]
        pinned_cpu_bytes = bytes.fromhex("41 f2 9a 30 c0 f2 36 00")
        self.assertEqual(ARM_INIT_CPU_STATE_BYTES, pinned_cpu_bytes)
        pinned_cpu_instructions = list(Cs(CS_ARCH_ARM, CS_MODE_THUMB | CS_MODE_LITTLE_ENDIAN).disasm(
            pinned_cpu_bytes, ARM_INIT_CPU_STATE_SITE,
        ))
        self.assertEqual(
            [(item.mnemonic, item.op_str) for item in pinned_cpu_instructions],
            [("movw", "r0, #0x139a"), ("movt", "r0, #0x36")],
        )
        self.assertEqual(cpu_prefix[0xF22:0xF2A], pinned_cpu_bytes)
        self.assertIn(("movt", "r0, #0x36"), cpu_decoded)
        self.assertIn(("nop", ""), cpu_decoded)
        self.assertIn(("ldr.w", "pc, [pc, #4]"), cpu_decoded)
        cpu_resume = next(item for item in cpu_thumb if item.mnemonic == "ldr.w" and item.op_str == "pc, [pc, #4]")
        cpu_resume_literal = ((cpu_resume.address + 4) & ~3) + 4
        self.assertEqual(struct.unpack_from("<I", cpu_prefix, cpu_resume_literal)[0], 0x800D63EB)
        cpu_hook = list(Cs(CS_ARCH_ARM, CS_MODE_ARM | CS_MODE_LITTLE_ENDIAN).disasm(
            cpu_prefix[ARM_INIT_CPU_STATE_HOOK_OFFSET:0x1000], ARM_INIT_CPU_STATE_HOOK_OFFSET,
        ))
        self.assertEqual(cpu_hook[0].mnemonic, "push")
        self.assertIn(("pop", "{r3, lr}"), [(item.mnemonic, item.op_str) for item in cpu_hook])
        self.assertIn(("bx", "lr"), [(item.mnemonic, item.op_str) for item in cpu_hook])

    def test_aries_bootimg_v0_roundtrip(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "aries-boot.img"
            kernel = bytes(range(251)) * 7
            ramdisk = b"ramdisk fixture"
            build_aries_bootimg(
                kernel,
                ramdisk,
                output,
                command_line="console=ttyHSL0,115200,n8 root=/dev/ram0",
            )
            image = output.read_bytes()
            report = inspect_aries_bootimg(image)
        self.assertEqual(
            hashlib.sha256(image).hexdigest(),
            "c7a7d025f1169f4db37649097101d2836fd319090cf74bcc500a14e20e90321d",
        )
        self.assertEqual(report["board_name"], "aries")
        self.assertEqual(report["header_version"], 0)
        self.assertEqual(report["page_size"], 2048)
        self.assertEqual(report["kernel_address"], "0x80208000")
        self.assertEqual(report["ramdisk_address"], "0x82200000")
        self.assertEqual(report["tags_address"], "0x80200100")
        self.assertEqual(report["cmdline"], "console=ttyHSL0,115200,n8 root=/dev/ram0")
        self.assertTrue(report["padding_valid"])
        self.assertFalse(report["kernel_payload_executable"])

    def test_aries_bootimg_inspection_accepts_address_for_empty_second_stage(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "aries-boot.img"
            build_aries_bootimg(b"kernel", b"ramdisk", output)
            image = bytearray(output.read_bytes())
            struct.pack_into("<I", image, 8 + 5 * 4, 0x81100000)

        report = inspect_aries_bootimg(bytes(image))
        self.assertEqual(report["second_stage_size"], 0)
        self.assertEqual(report["second_stage_address"], "0x81100000")

    def test_aries_bootimg_inspection_accepts_legacy_three_part_id(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "aries-boot.img"
            kernel = b"kernel fixture"
            ramdisk = b"ramdisk fixture"
            build_aries_bootimg(kernel, ramdisk, output)
            image = bytearray(output.read_bytes())
            struct.pack_into("<32s", image, 576, aries_bootimg_id([kernel, ramdisk, b""]))

        report = inspect_aries_bootimg(bytes(image))
        self.assertEqual(report["image_id_components"], 3)

    def test_aries_chainprobe_wraps_a_position_independent_zimage(self):
        clang = shutil.which("clang")
        xcrun = shutil.which("xcrun")
        if xcrun:
            clang = subprocess.check_output([xcrun, "--find", "clang"], text=True).strip()
        if not clang:
            self.skipTest("Clang is not installed")

        with tempfile.TemporaryDirectory() as temporary:
            source_path = Path(temporary) / "stock-aries-boot.img"
            source_kernel = bytearray(0x2000)
            struct.pack_into("<III", source_kernel, 36, 0x016F2818, 0, len(source_kernel))
            source_ramdisk = b"\x1f\x8b\x08fixture ramdisk"
            build_aries_bootimg(
                bytes(source_kernel), source_ramdisk, source_path,
                command_line="console=ttyHSL0,115200,n8 androidboot.hardware=aries",
            )

            result, report = build_aries_chainprobe(source_path.read_bytes(), clang)

        kernel_size = len(source_kernel)
        wrapped_size = kernel_size + PREFIX_SIZE
        self.assertEqual(report["entry_address"], "0x80208000")
        self.assertEqual(report["chained_zimage_address"], "0x80209000")
        self.assertEqual(result[2048 + PREFIX_SIZE:2048 + wrapped_size], source_kernel)
        self.assertEqual(
            result[2048 + 32:2048 + 48],
            struct.pack("<IIII", 0xEA0003F6, 0x016F2818, 0, PREFIX_SIZE + kernel_size),
        )
        self.assertEqual(struct.unpack_from("<I", result, 8)[0], wrapped_size)
        self.assertIn(MARKER, result[64:576])
        self.assertIn(b"androidboot.hardware=aries", result[64:576])
        inspected = inspect_aries_bootimg(result)
        self.assertEqual(inspected["kernel_size"], wrapped_size)
        self.assertEqual(inspected["ramdisk_sha256"], hashlib.sha256(source_ramdisk).hexdigest())

    def test_aries_staging_probe_self_reports_after_relocation(self):
        clang = shutil.which("clang")
        xcrun = shutil.which("xcrun")
        if xcrun:
            clang = subprocess.check_output([xcrun, "--find", "clang"], text=True).strip()
        if not clang:
            self.skipTest("Clang is not installed")

        with tempfile.TemporaryDirectory() as temporary:
            source_path = Path(temporary) / "stock-aries-boot.img"
            source_kernel = bytearray(0x2000)
            struct.pack_into("<III", source_kernel, 36, 0x016F2818, 0, len(source_kernel))
            source_ramdisk = b"\x1f\x8b\x08fixture ramdisk"
            build_aries_bootimg(
                bytes(source_kernel), source_ramdisk, source_path,
                command_line="console=ttyHSL0,115200,n8 androidboot.hardware=aries user_debug=31",
            )

            result, report = build_aries_staging_probe(
                source_path.read_bytes(), clang, STAGING_START,
            )

        self.assertEqual(report["staging_address"], "0x81600000")
        self.assertFalse(report["marker_in_boot_header"])
        self.assertEqual(report["generated_atag_marker"], PROBE_TOKEN.decode("ascii"))
        self.assertEqual(result[2048 + PREFIX_SIZE:2048 + PREFIX_SIZE + len(source_kernel)], source_kernel)
        self.assertIn(b"user_debug=31", result[64:576])
        self.assertNotIn(PROBE_TOKEN, result[64:576])
        disassembler = Cs(CS_ARCH_ARM, CS_MODE_ARM | CS_MODE_LITTLE_ENDIAN)
        prefix = result[2048:2048 + PREFIX_SIZE]
        instructions = list(disassembler.disasm(prefix[48:0x180], 48))
        branches_to_original_zimage = [
            index
            for index, instruction in enumerate(instructions[:-2])
            if instruction.mnemonic == "movw" and instruction.op_str == "r4, #0x9000"
            and instructions[index + 1].mnemonic == "movt"
            and instructions[index + 1].op_str == "r4, #0x8020"
            and instructions[index + 2].mnemonic == "bx"
            and instructions[index + 2].op_str == "r4"
        ]
        self.assertEqual(len(branches_to_original_zimage), 1)
        self.assertEqual(KERNEL_LOAD_ADDRESS + PREFIX_SIZE, 0x80209000)
        inspected = inspect_aries_bootimg(result)
        self.assertEqual(inspected["kernel_size"], len(source_kernel) + PREFIX_SIZE)
        self.assertEqual(inspected["ramdisk_sha256"], hashlib.sha256(source_ramdisk).hexdigest())


if __name__ == "__main__":
    unittest.main()
