"""Bounded raw FIQ capture checks; synthetic entry is not hardware delivery."""
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest

from capstone import Cs, CS_ARCH_ARM, CS_MODE_ARM
from unicorn import UcError
from unicorn import arm_const as arm

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import fiq_capture_model as model
from test_xnu_exception import clang_path


class FiqCaptureModelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.clang = clang_path()
        if not cls.clang:
            raise unittest.SkipTest("Clang is not installed")
        cls.page = model.build(cls.clang)

    def fixture(self, **kwargs):
        return model.Fixture(self.page, **kwargs)

    def test_raw_snapshot_uses_fiq_bank_without_an_interrupted_stack(self):
        for entry, saved, lr, shared in (
                (0x600001D1, 0x60000193, 0x81234568, None),
                (0xA0000191, 0x800001B3, 0x87654322,
                 [0, 0xFFFFFFFF, 0x13579BDF, 0x89ABCDEF, 4, 5, 6, 7]),
                (0x20000011, 0xF0000013, 0x80000004,
                 [0xFFFFFFFF, 0, 0x2468ACE0, 0x76543210, 0, 0xFFFFFFFF, 1, 2])):
            with self.subTest(entry=hex(entry), saved=hex(saved)):
                fixture = self.fixture(shared=shared)
                record = fixture.enter(entry=entry, saved=saved, lr=lr)
                self.assertTrue(model.complete(record))
                self.assertEqual(model.decode(record), dict(zip(model.FIELDS,
                    (model.ARMED, 2, model.COMMITTED, entry, saved, lr,
                     *fixture.shared[:3]))))
                self.assertTrue(fixture.preserved())
                self.assertEqual(fixture.stopped_at, model.CODE + model.HALT_OFFSET)
                # SP_FIQ is scratch, with no mapped memory at either SP value.
                self.assertEqual(fixture.uc.reg_read(arm.UC_ARM_REG_SP), model.ARMED)
                self.assertEqual(fixture.uc.reg_read(arm.UC_ARM_REG_LR), lr)

    def test_exact_writes_and_canaries_are_separate_from_completion_cookie(self):
        fixture = self.fixture()
        before = bytes(fixture.uc.mem_read(model.DATA, model.PAGE))
        fixture.enter()
        self.assertEqual(fixture.writes, [
            (model.RECORD + 4, 4, 1),
            (model.RECORD + 12, 4, 0x600001D1),
            (model.RECORD + 16, 4, 0x60000193),
            (model.RECORD + 20, 4, 0x81234568),
            *((model.RECORD + 24 + i * 4, 4, value)
              for i, value in enumerate(fixture.shared[:3])),
            (model.RECORD + 4, 4, 2),
            (model.RECORD + 8, 4, model.COMMITTED),
        ])
        expected = bytearray(before)
        for address, size, value in fixture.writes:
            struct.pack_into("<I", expected, address - model.DATA, value)
        self.assertEqual(bytes(fixture.uc.mem_read(model.DATA, model.PAGE)), expected)
        self.assertEqual(fixture.reads, [(model.RECORD + offset, 4) for offset in (0, 4, 8)])

    def test_unarmed_entry_has_no_record_writes(self):
        for cookie in (0, model.ARMED ^ 1):
            fixture = self.fixture(record=model.initial_record(cookie=cookie))
            before = fixture.record()
            self.assertEqual(fixture.enter(), before)
            self.assertEqual(fixture.writes, [])
            self.assertFalse(model.complete(fixture.record()))
            self.assertTrue(fixture.preserved())

    def test_busy_done_rejected_and_stale_commit_cannot_be_reused(self):
        for state, commit in ((1, 0), (2, model.COMMITTED), (3, 0),
                              (0, model.COMMITTED), (0, 0xFFFFFFFF)):
            with self.subTest(state=state, commit=hex(commit)):
                fixture = self.fixture(record=model.initial_record(state=state, commit=commit))
                payload = fixture.record()[12:]
                record = fixture.enter()
                self.assertEqual(model.decode(record)["state"], 3)
                self.assertEqual(model.decode(record)["commit"], 0)
                self.assertEqual(record[12:], payload)
                self.assertEqual(fixture.writes, [(model.RECORD + 8, 4, 0),
                                                 (model.RECORD + 4, 4, 3)])
                self.assertFalse(model.complete(record))

    def test_other_interrupted_modes_including_fiq_are_rejected(self):
        for mode in (0x10, 0x11, 0x12, 0x16, 0x17, 0x1B, 0x1F):
            fixture = self.fixture()
            record = fixture.enter(saved=0x600001C0 | mode)
            self.assertFalse(model.complete(record))
            self.assertEqual(model.decode(record)["state"], 3)
            self.assertEqual(record[12:], model.initial_record()[12:])
            self.assertTrue(fixture.preserved())

    def test_non_fiq_entry_is_out_of_scope_and_does_not_claim_a_fresh_record(self):
        fixture = self.fixture()
        before = fixture.record()
        self.assertEqual(fixture.enter(entry=0x60000193), before)
        self.assertEqual(fixture.writes, [])
        # This early halt is NOT an invalidate-old-record guarantee.
        # r8-r12 are not banked in SVC: preservation is only promised in FIQ.

    def test_serial_second_entry_invalidates_completion_without_replacing_payload(self):
        fixture = self.fixture()
        first = fixture.enter()
        second = fixture.enter(lr=0x81239998)
        self.assertTrue(model.complete(first))
        self.assertFalse(model.complete(second))
        self.assertEqual(second[12:], first[12:])
        self.assertEqual(model.decode(second)["state"], 3)

    def test_every_incomplete_instruction_prefix_lacks_completion(self):
        reference = self.fixture()
        reference.enter()
        for stop in reference.trace:
            fixture = self.fixture()
            record = fixture.enter(stop_before=stop)
            self.assertEqual(fixture.stopped_at, stop)
            if stop != model.CODE + model.HALT_OFFSET and stop != reference.trace[-2]:
                self.assertFalse(model.complete(record), hex(stop))
        # The last STR is the commit. Before it, DONE alone is insufficient.
        commit_pc = reference.trace[-3]
        partial = self.fixture().enter(stop_before=commit_pc)
        self.assertEqual(model.decode(partial)["state"], 2)
        self.assertEqual(model.decode(partial)["commit"], 0)

    def test_modeled_fiq_reentry_at_each_boundary_poisoned_without_outer_resume(self):
        reference = self.fixture()
        reference.enter()
        for stop in reference.trace:
            with self.subTest(offset=hex(stop - model.CODE)):
                fixture = self.fixture()
                fixture.enter(stop_before=stop)
                # emulation has stopped; construct a NEW synthetic exception.
                # No old translated-block instruction runs after this change.
                saved = fixture.uc.reg_read(arm.UC_ARM_REG_CPSR)
                record = fixture.enter(saved=saved, lr=stop + 4)
                self.assertFalse(model.complete(record))
                self.assertEqual(model.decode(record)["state"], 3)
                self.assertEqual(model.decode(record)["commit"], 0)
                self.assertEqual(fixture.stopped_at, model.CODE + model.HALT_OFFSET)
                self.assertTrue(fixture.preserved())

    def test_preclaim_second_svc_writer_is_an_explicit_first_event_counterexample(self):
        reference = self.fixture()
        reference.enter()
        claim_pc = next(pc for pc in reference.trace if self.page[pc-model.CODE:pc-model.CODE+4]
                        == bytes.fromhex("04c08be5"))
        fixture = self.fixture()
        fixture.enter(stop_before=claim_pc)
        record = fixture.enter(lr=0x89999998)
        self.assertTrue(model.complete(record))
        self.assertEqual(model.decode(record)["lr_fiq"], 0x89999998)
        # This latch cannot certify first-event preservation or SMP exclusion.

    def test_missing_payload_store_is_detected_by_raw_fields_even_if_cookie_completes(self):
        decoder = Cs(CS_ARCH_ARM, CS_MODE_ARM)
        decoder.detail = True
        body_size, = struct.unpack_from("<I", self.page, model.BODY_SIZE_OFFSET)
        stores = [i for i in decoder.disasm(self.page[:body_size], model.CODE)
                  if i.mnemonic == "str" and 12 <= i.operands[1].mem.disp <= 32]
        self.assertEqual(len(stores), 6)
        expected = (0x600001D1, 0x60000193, 0x81234568, 0xA1000000, 0xA1000101, 0xA1000202)
        for instruction in stores:
            with self.subTest(store=instruction.op_str):
                faulty = bytearray(self.page)
                offset = instruction.address - model.CODE
                faulty[offset:offset + 4] = bytes.fromhex("0000a0e1")
                record = model.Fixture(bytes(faulty)).enter()
                # Completion shape alone cannot detect arbitrary missing data.
                self.assertTrue(model.complete(record))
                self.assertNotEqual(struct.unpack_from("<6I", record, 12), expected)

    def test_record_permissions_and_unmapped_record_fail_before_completion(self):
        fixture = self.fixture(readonly=True)
        with self.assertRaises(UcError):
            fixture.enter()
        self.assertFalse(model.complete(fixture.record()))
        fixture = self.fixture()
        fixture.uc.mem_unmap(model.DATA, model.PAGE)
        with self.assertRaises(UcError):
            fixture.enter()
        self.assertEqual(fixture.writes, [])

    def test_code_is_rx_data_is_xn_and_no_other_memory_is_required(self):
        from unicorn import UC_PROT_READ, UC_PROT_WRITE, UC_PROT_EXEC
        fixture = self.fixture()
        self.assertEqual(list(fixture.uc.mem_regions()), [
            (model.CODE, model.CODE + model.PAGE - 1, UC_PROT_READ | UC_PROT_EXEC),
            (model.DATA, model.DATA + model.PAGE - 1, UC_PROT_READ | UC_PROT_WRITE)])
        fixture.enter()
        with self.assertRaises(UcError):
            fixture.uc.emu_start(model.RECORD, model.RECORD + 4, count=1)

    def test_code_and_record_relocation_only_changes_explicit_record_immediates(self):
        record = 0x30000200
        relocated = model.build(self.clang, record=record)
        self.assertEqual(self.page[:0x18], relocated[:0x18])
        self.assertEqual(self.page[0x20:], relocated[0x20:])
        fixture = model.Fixture(relocated, code=0x11000000, address=record)
        self.assertTrue(model.complete(fixture.enter()))
        self.assertTrue(fixture.preserved())

    def test_offline_compile_gate_no_relocations_marker_and_instruction_budget(self):
        with tempfile.TemporaryDirectory() as temporary:
            for definitions in ([], ["-DARIES_FIQ_OFFLINE_ONLY=1"]):
                result = subprocess.run([self.clang, "-target", "armv7-none-eabi",
                    "-mcpu=krait", *definitions, "-c", str(model.SOURCE),
                    "-o", str(Path(temporary) / "reject.o")], capture_output=True)
                self.assertNotEqual(result.returncode, 0)
        self.assertEqual(len(self.page), model.PAGE)
        self.assertEqual(self.page[0xF00:0xF00 + len(model.MARKER)], model.MARKER)
        body_size, = struct.unpack_from("<I", self.page, model.BODY_SIZE_OFFSET)
        self.assertLess(body_size, model.HALT_OFFSET)
        decoder = Cs(CS_ARCH_ARM, CS_MODE_ARM)
        decoder.detail = True
        instructions = list(decoder.disasm(self.page[:body_size], model.CODE))
        self.assertEqual(sum(i.size for i in instructions), body_size)
        self.assertEqual(len(instructions) * 4, body_size)
        for instruction in instructions:
            self.assertIn(instruction.mnemonic, {"mrs", "and", "cmp", "bne", "mov", "movw",
                                                "movt", "ldr", "str", "dmb", "b"})
            if instruction.mnemonic in ("ldr", "str"):
                self.assertIn("[fp", instruction.op_str)  # r11 base, never SP.
            _, written = instruction.regs_access()
            self.assertLessEqual({instruction.reg_name(r) for r in written},
                                 {"r8", "sb", "sl", "fp", "ip", "sp", "pc", "cpsr"})
        self.assertEqual(self.page[model.HALT_OFFSET:model.HALT_OFFSET + 4], bytes.fromhex("feffffea"))
        for invalid in (-4, 1, 0x100000000, 0xFFFFFFFC):
            with self.assertRaises(ValueError):
                model.build(self.clang, record=invalid)


if __name__ == "__main__":
    unittest.main()
