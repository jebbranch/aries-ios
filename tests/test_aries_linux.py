import gzip
import lzma
from pathlib import Path
import struct
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from extract_aries_linux import extract, extract_ikconfig, extract_xz_image


def zimage(payload: bytes) -> bytes:
    # Include a false XZ magic before the actual stream, as the real zImage does.
    data = bytearray(48) + b"\xfd7zXZ\x00not-an-xz-stream" + payload + b"trailer"
    struct.pack_into("<III", data, 36, 0x016F2818, 0, len(data))
    return bytes(data)


class AriesLinuxTests(unittest.TestCase):
    def test_xz_skips_literal_magic_and_reports_consumed_stream(self):
        image = b"ARM image\x00Linux version 3.4.113-test\x00" + bytes(512)
        compressed = lzma.compress(image)
        result, report = extract_xz_image(zimage(compressed))
        self.assertEqual(result, image)
        self.assertEqual(report["xz_bytes"], len(compressed))
        self.assertEqual(report["xz_trailing_bytes"], len(b"trailer"))

    def test_xz_rejects_truncated_ambiguous_and_oversized_payloads(self):
        compressed = lzma.compress(b"Linux version test\x00" + bytes(4096))
        for payload, limit in ((compressed[:-8], 10000), (compressed * 2, 10000), (compressed, 64)):
            with self.subTest(limit=limit, length=len(payload)):
                with self.assertRaisesRegex(ValueError, "exactly one complete"):
                    extract_xz_image(zimage(payload), max_bytes=limit)
        with self.assertRaisesRegex(ValueError, "zImage"):
            extract_xz_image(b"bad-header")

    def test_ikconfig_requires_complete_gzip_and_delimiters(self):
        config = b"# Kernel configuration\nCONFIG_FB_MSM=y\n"
        stream = gzip.compress(config, mtime=0)
        self.assertEqual(extract_ikconfig(b"prefixIKCFG_ST" + stream + b"IKCFG_EDtail"), config)
        for data in (b"missing", b"IKCFG_ST" + stream[:-2] + b"IKCFG_ED", b"IKCFG_ST" + stream + b"junkIKCFG_ED"):
            with self.subTest(length=len(data)), self.assertRaises(ValueError):
                extract_ikconfig(data)

    def test_wrong_stock_image_is_rejected_before_extraction(self):
        with self.assertRaisesRegex(ValueError, "pinned installed"):
            extract(bytes(2048))


if __name__ == "__main__":
    unittest.main()
