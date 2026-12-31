"""Firmware-free checks for the explicit host-only A/B queue intervention."""
from pathlib import Path
import struct
import sys
import unittest

from unicorn import arm_const as arm

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import audit_xnu_arm_init as audit
import audit_xnu_vm_page_queue as study
import vm_mem_bootstrap as mb
import vm_mem_diagnostic as md
from test_xnu_vm_page_queue import snapshot


class BoundedMachine:
    """Scalar registers and disjoint bounded buffers, with no executable code."""
    def __init__(self, geometry=64, *, final=False):
        colors = min(geometry or 32, 128)
        batch = max(8, 4*colors)
        held = range(mb.COUNT-batch+6, mb.COUNT) if final else ()
        used = range(mb.COUNT-batch, mb.COUNT-batch+6) if final else ()
        records, heads = snapshot(mb.COUNT, colors, held, used)
        self.buffers = {
            mb.ARRAY: bytearray(records), mb.QUEUE: bytearray(heads),
            mb.PTE: bytearray(struct.pack("<91I", *(
                mb.PA_START+i*4096+0x413 for i in range(mb.MAP_COUNT)))),
            md.GEOMETRY: bytearray(struct.pack("<II", geometry, 4*colors)),
            md.COLOR_MASK: bytearray(struct.pack("<I", colors-1)),
        }
        self.registers = {getattr(arm, f"UC_ARM_REG_R{i}"): 0x11000000+i for i in range(13)}
        self.registers.update({getattr(arm, f"UC_ARM_REG_D{i}"): 0x1234567800000000+i
                               for i in range(32)})
        self.registers.update({arm.UC_ARM_REG_SP: 0x803E6E80,
                               arm.UC_ARM_REG_LR: 0x8003D93F,
                               arm.UC_ARM_REG_PC: mb.PAGES,
                               arm.UC_ARM_REG_CPSR: 0x600001B3})
        self.register_writes, self.reads = [], []

    def mem_read(self, address, size):
        self.reads.append((address, size))
        for base, data in self.buffers.items():
            if base <= address and address+size <= base+len(data):
                return bytearray(data[address-base:address-base+size])
        raise AssertionError(f"fixture read outside bounded buffers: {address:#x}/{size}")

    def reg_read(self, register):
        return self.registers[register]

    def reg_write(self, register, value):
        self.register_writes.append((register, value))
        self.registers[register] = value

    def translate(self, address):
        if mb.VM_START <= address < mb.VM_START+mb.MAP_COUNT*4096:
            return mb.PA_START+address-mb.VM_START
        raise AssertionError("fixture translation outside descriptor mapping")

    def replace(self, base, offset, value):
        struct.pack_into("<I", self.buffers[base], offset, value)


class QueueExperimentTests(unittest.TestCase):
    def test_valid_a_replays_only_movw_and_preserves_every_other_register_and_buffer(self):
        machine, experiment = BoundedMachine(), study.Experiment(64)
        before = dict(machine.registers)
        buffers = {base: bytes(data) for base, data in machine.buffers.items()}
        self.assertEqual(experiment.on_pc(machine, mb.PAGES, machine.translate), "continue")
        expected = dict(before)
        expected.update({arm.UC_ARM_REG_R0: 0x76F2, arm.UC_ARM_REG_PC: mb.PAGES+5})
        self.assertEqual(machine.registers, expected)
        self.assertEqual(machine.register_writes,
                         [(arm.UC_ARM_REG_R0, 0x76F2), (arm.UC_ARM_REG_PC, mb.PAGES+5)])
        self.assertEqual(machine.buffers, buffers)
        self.assertEqual(len(experiment.bypasses), 1)
        self.assertTrue(experiment.bypasses[0]["context"])
        self.assertTrue(experiment.bypasses[0]["data_intact"])
        self.assertEqual(experiment.snapshots[0]["validation"]["counts"],
                         dict(free=7008, held=0, used=0))
        self.assertTrue(experiment.snapshots[0]["corruption_checks"]["passed"])
        self.assertGreater(experiment.snapshots[0]["corruption_checks"]["cases"], 0)

    def test_rejected_a_never_changes_registers_or_resumes(self):
        for base, offset, value in ((mb.ARRAY, 0, 0), (mb.QUEUE, 0, 0),
                                    (md.GEOMETRY, 0, 3), (md.COLOR_MASK, 0, 1),
                                    (md.GEOMETRY, 4, 8)):
            with self.subTest(base=base, offset=offset):
                machine, experiment = BoundedMachine(), study.Experiment(64)
                machine.replace(base, offset, value)
                before = dict(machine.registers)
                self.assertEqual(experiment.on_pc(machine, mb.PAGES, machine.translate), "stop")
                self.assertFalse(experiment.snapshots[0]["passed"])
                self.assertEqual(experiment.bypasses, [])
                self.assertEqual(machine.register_writes, [])
                self.assertEqual(machine.registers, before)

    def test_mapping_or_pte_failure_stops_before_any_descriptor_snapshot_read(self):
        for bad_pte in (False, True):
            machine, experiment = BoundedMachine(), study.Experiment(64)
            if bad_pte:
                machine.replace(mb.PTE, 0, mb.PA_START+0x612)
            translate = machine.translate if bad_pte else lambda address: None
            self.assertEqual(experiment.on_pc(machine, mb.PAGES, translate), "stop")
            self.assertEqual(experiment.snapshots, [dict(phase="A", passed=False, mappings=False)])
            self.assertFalse(any(address in (mb.ARRAY, mb.QUEUE) for address, _ in machine.reads))
            self.assertEqual(machine.register_writes, [])
            self.assertEqual(experiment.bypasses, [])

    def test_b_is_terminal_for_valid_and_invalid_complete_snapshots(self):
        for corrupt in (False, True):
            machine, experiment = BoundedMachine(final=True), study.Experiment(64)
            if corrupt:
                machine.replace(mb.ARRAY, 0, 0)
            self.assertEqual(experiment.on_pc(machine, mb.ENDPOINT, machine.translate), "stop")
            self.assertEqual(experiment.snapshots[0]["passed"], not corrupt)
            self.assertEqual(experiment.snapshots[0]["phase"], "B")
            self.assertEqual(machine.register_writes, [])
            self.assertEqual(experiment.bypasses, [])
            self.assertEqual(experiment.snapshots[0]["validation"]["counts"],
                             dict(free=6752, held=250, used=6))
            negative = experiment.snapshots[0]["corruption_checks"]
            if corrupt:
                self.assertIsNone(negative)
            else:
                self.assertTrue(negative["passed"])
                self.assertGreater(negative["cases"], 0)

    def test_geometry_contract_includes_default_and_cap_and_rejects_invalid_types(self):
        for geometry in study.GEOMETRIES:
            experiment = study.Experiment(geometry)
            colors = min(geometry or 32, 128)
            self.assertEqual(experiment.colors, colors)
            self.assertEqual(experiment.batch, max(8, 4*colors))
        for geometry in (-1, 3, 129, True, 64.0, None, "64"):
            with self.subTest(geometry=geometry):
                with self.assertRaisesRegex(ValueError, "unsupported"):
                    study.Experiment(geometry)

    def test_replay_rejects_wrong_mode_and_variant_before_reading_image(self):
        for options in ({}, {"vm_mem": True}, {"vm_mem_diag": True, "variant": "F0"},
                        {"vm_mem_diag": True, "variant": "cache colors 64"}):
            with self.subTest(options=options):
                with self.assertRaisesRegex(ValueError, "original MB2 model"):
                    audit.replay(None, None, queue_experiment=object(), **options)


if __name__ == "__main__":
    unittest.main()
