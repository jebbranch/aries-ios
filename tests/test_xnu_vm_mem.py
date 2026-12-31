"""Firmware-free MB1 tests for the layout, linked lists and mapping callbacks."""
from pathlib import Path
import struct
import sys
import unittest

from capstone import CS_ARCH_ARM, CS_MODE_ARM, CS_MODE_THUMB, Cs
from unicorn import Uc, UC_ARCH_ARM, UC_MODE_ARM, UC_HOOK_CODE
from unicorn import arm_const as arm

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import arm_init as ai
import audit_xnu_arm_init as audit
import audit_xnu_vm_mem as host
import build_kernel_mmu_probe as mm
import vm_mem_bootstrap as mb
from test_xnu_exception import clang_path


def model_words():
    words = list(mb.FIXED)
    words[3], words[4], words[28] = 0x803E6F40, 0x803E6E80, 0x60000193
    return words


class MemoryContractTests(unittest.TestCase):
    def test_manifest_has_exactly_one_name_and_word_per_slot(self):
        self.assertEqual(len(mb.FIELDS), 31)
        self.assertEqual(len(set(mb.FIELDS)), 31)
        self.assertTrue(all(len(name) <= 9 for name in mb.FIELDS))
        self.assertEqual((mb.COUNT, mb.STRIDE, mb.COUNT*mb.STRIDE, mb.PPN+mb.COUNT),
                         (7008, 40, 0x44700, 0x87000))
        self.assertEqual(mb.ARRAY+mb.STRIDE*mb.COUNT, 0xC005A700)
        self.assertEqual(mb.PA_START+91*4096, mb.PPN*4096)
        self.assertEqual(mb.COUNT+0x14A0, 48*256)
        self.assertEqual((len(mb.LABELS), len(mb.THREAD_READS), len(mb.SITES)), (23, 31, 9))
        self.assertNotIn(ai.ENDPOINT, {pc for pc, *_ in mb.SITES})
        self.assertEqual(ai.SITES[:5], mb.SITES[:5])

    def test_entry_requires_prior_phases(self):
        with self.assertRaisesRegex(ValueError, "MB1"):
            mm.build(b"", b"", "clang", vm_mem_bootstrap=True)
        with self.assertRaisesRegex(ValueError, "identity"):
            audit.replay(b"", {"image_sha256": ""}, vm_mem=True)
        self.assertEqual(len(set(audit.MB_VARIANTS)), len(audit.MB_VARIANTS))
        self.assertEqual(set(audit.MB_VARIANTS)-set(host.GOOD)-set(host.BROKEN)-set(host.SILENT)
                         -set(host.CACHE_CASES)-set(audit.ERRORS),
                         {"vm rejection", "short input", "zero input", host.PANIC})

    def test_screen_rejects_each_wrong_word_and_partial_reports(self):
        valid = model_words()
        self.assertTrue(all(mb.screen_checks(valid).values()))
        for i, name in enumerate(mb.FIELDS):
            bad = valid.copy()
            bad[i] ^= 1
            self.assertFalse(all(mb.screen_checks(bad).values()), name)
        for bad in (valid[:-1], valid+[0], [False]+valid[1:], [-1]+valid[1:], [2**32]+valid[1:]):
            with self.assertRaises(ValueError):
                mb.screen_checks(bad)
        valid[3], valid[4], valid[28] = 0x803E1F80, 0x803E1EC0, 0x1D3
        self.assertTrue(all(mb.screen_checks(valid).values()))
        for bad in (0x803E0FF0, 0x803E2008, 0x803E7010):
            valid[3:5] = [bad, bad-192]
            self.assertFalse(all(mb.screen_checks(valid).values()))

    def test_transcription_refuses_ocr_guesses_reordered_and_incomplete_lines(self):
        rows = [mb.TITLE]+[(name+":").ljust(10)+f"{v:08X}" for name, v in zip(mb.FIELDS, model_words())]
        self.assertEqual(mb.parse_screen("\n".join(rows)+"\n"), model_words())
        for invalid in (rows[:-1], rows+[""], [ai.TITLE]+rows[1:], rows[:10]+rows[11:],
                        rows[:2]+rows[1:2]+rows[3:], rows[:1]+rows[2:3]+rows[1:2]+rows[3:],
                        rows[:-1]+["COMMIT: 31424D5G"], rows[:-1]+["COMMIT: 31424d56"]):
            with self.assertRaises(ValueError):
                mb.parse_screen("\n".join(invalid)+"\n")

    def test_all_preimages_and_odd_halfword_branch_sites(self):
        code = bytearray(0xE0000)
        for pc, before, *_ in mb.SITES:
            code[pc-ai.BASE:pc-ai.BASE+4] = bytes.fromhex(before)
        patched, edits = ai.patch_hooks(code, mm.thumb_branch_w, mb.SITES)
        thumb = Cs(CS_ARCH_ARM, CS_MODE_THUMB)
        self.assertEqual(len(edits), 9)
        for i, (pc, _, target, _) in enumerate(mb.SITES):
            ins = next(thumb.disasm(patched[pc-ai.BASE:pc-ai.BASE+4], pc))
            self.assertEqual((ins.mnemonic, ins.op_str), ("b.w", f"#{ai.VENEERS+i*8:#x}"))
            self.assertEqual(int(edits[i]["interworking_target_va"], 16), target)
            bad = code.copy()
            bad[pc-ai.BASE] ^= 1
            with self.assertRaisesRegex(ValueError, f"{pc:#x}"):
                ai.patch_hooks(bad, mm.thumb_branch_w, mb.SITES)

    def test_queue_oracle_visits_every_node_once_in_both_directions(self):
        for n in (mb.COUNT, mb.FREE):
            for colors in (1, 2, 4, 8, 16, 32, 64, 128):
                links = host.expected_links(n, colors)
                self.assertEqual(len(links), n+colors)
                if colors == 2:
                    self.assertEqual(links, host.expected_links(n))
                for direction in (0, 1):
                    visited = []
                    for color in range(colors):
                        head = mb.QUEUE+color*8
                        current = head
                        # Modulo physical page numbers independently specifies
                        # membership, including PPN's nonzero low bits at 64/128.
                        order = [i for i in range(n) if (mb.PPN+i) % colors == color]
                        for i in (reversed(order) if direction == 0 else order):
                            current = links[current][direction]
                            self.assertEqual(current, mb.ARRAY+i*40)
                            visited.append(current)
                        self.assertEqual(links[current][direction], head)
                    self.assertEqual(len(visited), n)
                    self.assertEqual(set(visited), set(range(mb.ARRAY, mb.ARRAY+n*40, 40)))
        with self.assertRaises(ValueError):
            host.expected_links(0)

    def test_queue_oracle_rejects_invalid_color_counts(self):
        for invalid in (-1, 0, 3, 129, 256, True, 2.0, None):
            with self.subTest(colors=invalid), self.assertRaises(ValueError):
                host.expected_links(mb.COUNT, invalid)

    def test_synthetic_cache_geometry_distinguishes_the_first_failing_link(self):
        fixed = host.expected_links(mb.COUNT)[mb.ARRAY]
        self.assertEqual(fixed, [0x80435A74, 0xC0016050])
        self.assertEqual(set(host.CACHE_CASES), {f"cache colors {n}" for n in (1, 4, 64, 128)})
        for name, (ccsidr, colors, error) in host.CACHE_CASES.items():
            with self.subTest(case=name):
                line_bytes = 1 << ((ccsidr & 7)+4)
                sets = ((ccsidr >> 13) & 0x7FFF)+1
                self.assertEqual((line_bytes, (ccsidr >> 3) & 0x3FF), (64, 3))
                self.assertEqual(line_bytes*sets//4096, colors)
                actual = host.expected_links(mb.COUNT, colors)[mb.ARRAY]
                self.assertEqual(actual[1], mb.ARRAY+colors*40)
                if colors in (64, 128):
                    self.assertEqual(actual[0], 0x80435B74)
                    self.assertNotEqual(actual[0], fixed[0])
                    self.assertEqual(error, 79)
                else:
                    self.assertEqual(actual[0], fixed[0])
                    self.assertNotEqual(actual[1], fixed[1])
                    self.assertEqual(error, 80)

    def test_valid_other_color_queues_do_not_satisfy_the_fixed_two_color_contract(self):
        m = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        m.mem_map(mb.QUEUE & ~4095, 4096)
        m.mem_map(mb.ARRAY, 0x45000)
        for colors in (1, 4, 64, 128):
            for n in (mb.COUNT, mb.FREE):
                with self.subTest(colors=colors, count=n):
                    m.mem_write(mb.QUEUE, bytes(128*8))
                    desc = bytearray(mb.COUNT*40)
                    for i in range(mb.COUNT):
                        state = 0x30000 if i < n else 0x40000 if i < n+2 else 0x10001
                        struct.pack_into("<10I", desc, i*40, 0, 0, 0, 0, 0xFFFFFFFF,
                                         0xFFFFFFFF, 0, state, 0, 1)
                    for va, pair in host.expected_links(n, colors).items():
                        if va < mb.ARRAY:
                            m.mem_write(va, struct.pack("<II", *pair))
                        else:
                            struct.pack_into("<II", desc, va-mb.ARRAY, *pair)
                    m.mem_write(mb.ARRAY, bytes(desc))
                    self.assertEqual(host.queue_checks(m, n, colors), (True, True, True))
                    self.assertEqual(host.queue_checks(m, n), (False, True, True))

    def test_independent_queue_oracle_catches_middle_corruption(self):
        m = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        m.mem_map(mb.QUEUE & ~4095, 4096)
        m.mem_map(mb.ARRAY, 0x45000)
        desc = bytearray(mb.COUNT*40)
        for p, (prev, nxt) in host.expected_links(mb.COUNT).items():
            if p < mb.ARRAY:
                m.mem_write(p, struct.pack("<II", prev, nxt))
            else:
                struct.pack_into("<10I", desc, p-mb.ARRAY, prev, nxt, 0, 0, 0xFFFFFFFF, 0xFFFFFFFF,
                                 0, 0x30000, 0, 1)
        m.mem_write(mb.ARRAY, bytes(desc))
        self.assertEqual(host.queue_checks(m, mb.COUNT), (True, True, True))
        audit.put(m, mb.ARRAY+4000*40+4, mb.ARRAY)
        self.assertEqual(host.queue_checks(m, mb.COUNT), (False, True, True))
        audit.put(m, mb.ARRAY+3999*40+28, 0)
        self.assertEqual(host.queue_checks(m, mb.COUNT), (False, False, True))


class MemoryControllerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        clang = clang_path()
        if not clang:
            raise unittest.SkipTest("clang required")
        cls.pages = mb.assemble_pages(clang)
        cls.ai_pages = ai.assemble_pages(clang)

    def test_pages_keep_role_boundaries(self):
        self.assertEqual([len(p) for p in self.pages], [4096]*4)
        self.assertEqual(self.pages[0], self.ai_pages[0])
        self.assertEqual(self.pages[1][:0x800], self.ai_pages[1][:0x800])
        self.assertEqual(self.pages[2][0x100:0x104], bytes.fromhex("feffffea"))
        self.assertFalse(any(self.pages[2][0x104:0x200]))
        self.assertEqual(self.pages[3][:32].strip(b" " + bytes(1)).decode(), mb.TITLE)
        for i, field in enumerate(mb.FIELDS, 1):
            text = self.pages[3][i*32:i*32+18].decode()
            self.assertEqual(text, (field+":").ljust(10)+"00000000")

    def test_cp15_is_limited_to_three_table_reads(self):
        decoder = Cs(CS_ARCH_ARM, CS_MODE_ARM)
        found = {}
        for off in range(0x200, 0x1000, 4):
            ins = next(decoder.disasm(self.pages[2][off:off+4], ai.REPORT+off), None)
            if ins and ins.mnemonic.startswith(("mcr", "mrc", "mrrc", "mcrr")):
                self.assertEqual(ins.mnemonic, "mrc")
                found[ins.address] = ins.op_str
        self.assertEqual(found, host.EXTRA_CP)

    def draw_gate(self, low=0x8540406a, high=0x8540406a, n=2, broken=None):
        # Run the actual final error-report gate. Only MRC reads are modeled.
        m = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        m.mem_map(ai.REPORT, 4096)
        m.mem_map(0x81404000, 0x30000)
        m.mem_write(ai.REPORT, self.pages[2])
        m.reg_write(arm.UC_ARM_REG_CPSR, 0x60000193)
        cp = dict(zip(host.EXTRA_CP, [(arm.UC_ARM_REG_R1, low), (arm.UC_ARM_REG_R2, high),
                                     (arm.UC_ARM_REG_R1, n)]))
        for pc in cp:
            m.mem_write(pc, bytes.fromhex("0000a0e1"))
        fixed = {0x81407FFC: 0x85409001, 0x814093C0: 0x84004612, 0x8140604C: 0x85431001,
                 0x81406400: 0x89110416, 0x81406404: 0x89210416, 0x81406408: 0x89310416,
                 0x81404080: 0x0201041E, 0x8140411C: 0x0471041E, 0x81404144: 0x0511041E}
        fixed.update({0x814313D0+4*i: 0x853F4000+4096*i+(0x612 if i < 6 else 0x413) for i in range(8)})
        for addr, value in fixed.items():
            audit.put(m, addr, value if addr != broken else 0)

        def code(machine, pc, size, data):
            if pc in cp:
                machine.reg_write(*cp[pc])
            if pc in (ai.REPORT, host.SILENT_STOP):
                machine.emu_stop()

        m.hook_add(UC_HOOK_CODE, code)
        m.emu_start(host.ERROR_REPORT, 0, count=500)
        return m.reg_read(arm.UC_ARM_REG_PC)

    def test_ttbr0_n2_rejects_both_bits_lost_by_16k_mask(self):
        self.assertEqual(self.draw_gate(), ai.REPORT)
        for off in (0x1000, 0x2000, 0x3000, 0x4000):
            self.assertEqual(self.draw_gate(low=0x8540406A+off), host.SILENT_STOP)
        self.assertEqual(self.draw_gate(high=0x8540806A), host.SILENT_STOP)
        for split in (0, 1, 3, 0x80000002):
            self.assertEqual(self.draw_gate(n=split), host.SILENT_STOP)

    def test_no_renderer_if_any_mapping_for_drawing_is_missing(self):
        for addr in (0x81407FFC, 0x814093C0, 0x8140604C, 0x81406400, 0x81406404, 0x81406408,
                     0x81404080, 0x8140411C, 0x81404144, *range(0x814313D0, 0x814313F0, 4)):
            self.assertEqual(self.draw_gate(broken=addr), host.SILENT_STOP, hex(addr))

    def mapping_return(self, i, change=None):
        m = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        for base in (ai.REPORT, ai.TREE, 0x803E6000, 0x80456000, 0x80435000, 0x80437000,
                     mb.PTE, mb.RETURN & ~4095):
            m.mem_map(base, 4096)
        m.mem_write(ai.REPORT, self.pages[2])
        m.reg_write(arm.UC_ARM_REG_CPSR, 0xA80F0193)
        regs = {5: mb.CURSOR, 6: mb.VM_START+i*4096, 8: 0x80456044, 11: 0x80435FD4}
        for n, value in regs.items():
            m.reg_write(getattr(arm, "UC_ARM_REG_R"+str(n)), value)
        m.reg_write(arm.UC_ARM_REG_SP, 0x803E6E48)
        m.reg_write(arm.UC_ARM_REG_LR, 0x800CEC97)
        inputs = {mb.STATE+4: 1, mb.STATE+24: i, mb.CURSOR: mb.PA_START+4096*(i+1),
                  0x80456044: i, 0x80435FD4: i, mb.PTE+4*i: mb.PA_START+4096*i+0x413}
        for addr, val in {**inputs, **(change or {})}.items():
            audit.put(m, addr, val)
        before = audit.context(m)
        target = host.ERROR_REPORT if change or i >= 91 else mb.RETURN+4
        m.emu_start(mb.MAPPED, target, count=200)
        self.assertEqual(m.reg_read(arm.UC_ARM_REG_PC), target)
        state = struct.unpack("<31I", m.mem_read(mb.STATE, 124))
        if not state[0]:
            self.assertEqual(m.reg_read(arm.UC_ARM_REG_PC), mb.RETURN+4)
            regs, sp, lr, cpsr, fp = before
            regs[0] = i
            self.assertEqual(audit.context(m), (regs, sp, lr, cpsr | 32, fp))
        return state

    def test_mapping_return_preserves_context_and_replays_displaced_load(self):
        for i in range(91):
            state = self.mapping_return(i)
            self.assertEqual((state[0], state[1], state[6], state[29]), (0, 1+(i == 90), i+1, 0))
            if not i:
                self.assertEqual(state[7], mb.FIXED[7])
            if i == 90:
                self.assertEqual(state[8], mb.FIXED[8])

    def test_reject_counter_cursor_and_pte_mismatch_without_stale_success(self):
        for i, change, err in ((91, {}, 46), (1, {mb.STATE+4: 0}, 46), (0, {0x80456044: 1}, 49),
                               (45, {mb.CURSOR: 0}, 51), (90, {mb.PTE+360: 0}, 52),
                               (90, {mb.PTE+364: 1}, 53)):
            state = self.mapping_return(i, {mb.STATE+120: mb.COOKIE, **change})
            self.assertEqual((state[0], state[6], state[29], state[30]), (err, i, i+1, 0))


if __name__ == "__main__":
    unittest.main()
