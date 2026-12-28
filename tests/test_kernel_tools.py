import struct
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from extract_iphone_kernelcache import lzss_decode
from inspect_kernelcache import inspect_macho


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


if __name__ == "__main__":
    unittest.main()
