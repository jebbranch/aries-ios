import struct
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import adt
import fdt_dump


def minimal_fdt():
    strings = b"compatible\0"
    value = b"xiaomi,aries\0"
    structure = bytearray()
    structure += struct.pack(">I", fdt_dump.FDT_BEGIN_NODE)
    structure += b"\0\0\0\0"  # empty root name, padded to four bytes
    structure += struct.pack(">III", fdt_dump.FDT_PROP, len(value), 0)
    structure += value + b"\0" * (-len(value) & 3)
    structure += struct.pack(">II", fdt_dump.FDT_END_NODE, fdt_dump.FDT_END)
    reserve_offset = 40
    structure_offset = reserve_offset + 16
    strings_offset = structure_offset + len(structure)
    total_size = strings_offset + len(strings)
    header = struct.pack(
        ">10I",
        fdt_dump.FDT_MAGIC,
        total_size,
        structure_offset,
        strings_offset,
        reserve_offset,
        17,
        16,
        0,
        len(strings),
        len(structure),
    )
    return header + bytes(16) + bytes(structure) + strings


class AdtFdtTests(unittest.TestCase):
    def test_apple_adt_parse_and_serialize(self):
        root = adt.Node()
        root.props.append(("name", 0, b"device-tree\0"))
        root.props.append(("compatible", 0, b"N41AP\0iPhone5,1\0AppleARM\0"))
        chosen = adt.Node()
        chosen.props.append(("name", 0, b"chosen\0"))
        chosen.props.append(("board-id", 0, struct.pack("<I", 0x8950)))
        root.children.append(chosen)

        blob = adt.serialize(root)
        reparsed, end = adt.parse(blob)
        self.assertEqual(end, len(blob))
        self.assertEqual(reparsed.prop("compatible"), b"N41AP\0iPhone5,1\0AppleARM\0")
        self.assertEqual(reparsed.children[0].name, "chosen")

    def test_linux_fdt_dump_parser(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "aries.dtb"
            path.write_bytes(minimal_fdt())
            root = fdt_dump.parse(str(path))
        self.assertEqual(root.path, "/")
        self.assertEqual(root.prop("compatible"), b"xiaomi,aries\0")
        output = []
        fdt_dump.emit(root, output)
        self.assertIn('compatible = "xiaomi,aries";', "\n".join(output))


if __name__ == "__main__":
    unittest.main()
