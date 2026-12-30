"""Firmware-free checks for synthetic ADT clock-contract fixture boundaries."""

from dataclasses import replace
from pathlib import Path
import struct
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from audit_xnu_clock_contract import (CASES, FREQUENCY_PROPERTIES, SYNTHETIC_SOC_BASE,
                                      SYNTHETIC_SOC_TYPE, SyntheticFrequencies, SyntheticNode,
                                      audit, decode_synthetic_adt, encode_synthetic_adt,
                                      synthetic_tree, validate_synthetic_contract)


class SyntheticClockContractTests(unittest.TestCase):
    def root(self, *, arm=None, cpu=None):
        arm = arm or SyntheticNode("arm-io", (("device_type", SYNTHETIC_SOC_TYPE),
                                             ("ranges", struct.pack("<III", 0, SYNTHETIC_SOC_BASE, 0x1000))))
        cpu = cpu or SyntheticNode("cpu0", (("device_type", b"cpu\0"),
                                            *SyntheticFrequencies().properties()))
        return SyntheticNode("device-tree", children=(arm, SyntheticNode("cpus", children=(cpu,))))

    def test_all_nonnull_fixtures_roundtrip_and_remain_synthetic(self):
        self.assertIsNone(synthetic_tree("null"))
        for case in CASES[1:]:
            with self.subTest(case=case):
                tree = synthetic_tree(case)
                self.assertEqual(decode_synthetic_adt(encode_synthetic_adt(tree)), tree)
                validate_synthetic_contract(tree, require_frequencies=case == "complete-three-frequencies")
        blob = encode_synthetic_adt(synthetic_tree("complete-three-frequencies"))
        self.assertIn(SYNTHETIC_SOC_TYPE, blob)
        self.assertNotIn(b"s5l8950", blob)

    def test_replay_rejects_wrong_firmware_before_loading_the_emulator(self):
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            audit(b"synthetic bytes are not the pinned Apple firmware")

    def test_wire_format_is_little_endian_with_four_byte_property_padding(self):
        blob = encode_synthetic_adt(SyntheticNode("x", (("flag", b"\x7f"),)))
        self.assertEqual(blob[:8], struct.pack("<II", 2, 0))
        self.assertEqual(blob[8:40], b"name".ljust(32, b"\0"))
        self.assertEqual(blob[40:48], struct.pack("<I", 2) + b"x\0\0\0")
        self.assertEqual(blob[-8:], struct.pack("<I", 1) + b"\x7f\0\0\0")

    def test_required_frequency_properties_reject_missing_wrong_lengths_and_zero(self):
        valid = (("device_type", b"cpu\0"), *SyntheticFrequencies().properties())
        for name in FREQUENCY_PROPERTIES:
            for value in (None, b"", b"\1", bytes(3), bytes(4), struct.pack("<Q", 6_750_000)):
                with self.subTest(name=name, value=value):
                    properties = tuple((key, value if key == name else old) for key, old in valid
                                       if key != name or value is not None)
                    root = self.root(cpu=SyntheticNode("cpu0", properties))
                    with self.assertRaisesRegex(ValueError, name):
                        validate_synthetic_contract(root, require_frequencies=True)

    def test_frequency_constructor_rejects_zero_negative_overflow_and_noninteger(self):
        for field in ("timebase_hz", "bus_hz", "cpu_hz"):
            for value in (0, -1, 1 << 32, 1.5, True):
                with self.subTest(field=field, value=value):
                    with self.assertRaisesRegex(ValueError, "nonzero unsigned LE32"):
                        replace(SyntheticFrequencies(), **{field: value}).properties()

    def test_contract_rejects_invalid_ranges_and_hardware_identity(self):
        for value in (b"", bytes(8), bytes(12), struct.pack("<III", 0, SYNTHETIC_SOC_BASE, 0),
                      struct.pack("<III", 0, 0x02000000, 0x1000),
                      struct.pack("<III", 0, SYNTHETIC_SOC_BASE, 0xFFFFFFFF)):
            with self.subTest(ranges=value):
                arm = SyntheticNode("arm-io", (("device_type", SYNTHETIC_SOC_TYPE), ("ranges", value)))
                with self.assertRaisesRegex(ValueError, "ranges"):
                    validate_synthetic_contract(self.root(arm=arm), require_frequencies=True)
        for value in (b"", b"s5l8950x-io\0", SYNTHETIC_SOC_TYPE[:-1]):
            arm = SyntheticNode("arm-io", (("device_type", value),
                                           ("ranges", struct.pack("<III", 0, SYNTHETIC_SOC_BASE, 0x1000))))
            with self.assertRaisesRegex(ValueError, "synthetic device_type"):
                validate_synthetic_contract(self.root(arm=arm))

    def test_complete_contract_requires_unambiguous_arm_io_and_cpu(self):
        for case in ("root-only", "arm-io-without-cpu", "cpu-without-frequencies"):
            with self.subTest(case=case):
                with self.assertRaises(ValueError):
                    validate_synthetic_contract(synthetic_tree(case), require_frequencies=True)
        root = self.root()
        for extra in root.children:
            with self.assertRaises(ValueError):
                validate_synthetic_contract(replace(root, children=(*root.children, extra)),
                                            require_frequencies=True)

    def test_decoder_rejects_truncation_nonzero_padding_and_trailing_bytes(self):
        blob = encode_synthetic_adt(SyntheticNode("x", (("flag", b"\x7f"),)))
        for end in range(len(blob)):
            with self.subTest(end=end):
                with self.assertRaises(ValueError):
                    decode_synthetic_adt(blob[:end])
        for invalid in (blob + b"\0", blob[:-1] + b"\1"):
            with self.assertRaises(ValueError):
                decode_synthetic_adt(invalid)
        flagged = bytearray(blob)
        struct.pack_into("<I", flagged, 40, 0x80000002)
        with self.assertRaisesRegex(ValueError, "flagged length"):
            decode_synthetic_adt(bytes(flagged))

    def test_codec_rejects_duplicate_or_unterminated_names(self):
        for properties in ((("name", b"other\0"),), (("flag", b"a"), ("flag", b"b")),
                           (("a" * 32, b"a"),), (("bad\0key", b"a"),)):
            with self.subTest(properties=properties):
                with self.assertRaises(ValueError):
                    encode_synthetic_adt(SyntheticNode("x", properties))
        with self.assertRaises(ValueError):
            encode_synthetic_adt(SyntheticNode(""))
        with self.assertRaises(ValueError):
            synthetic_tree("unknown")


if __name__ == "__main__":
    unittest.main()
