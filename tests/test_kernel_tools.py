import hashlib
import struct
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from extract_iphone_kernelcache import lzss_decode
from inspect_kernelcache import inspect_macho
from aries_bootimg import build as build_aries_bootimg, inspect as inspect_aries_bootimg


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


class KernelToolTests(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()
