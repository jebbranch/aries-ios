#!/usr/bin/env python3
"""Copied from marble-ios/scripts/fdt_dump.py for Linux DTB inspection.

This handles Linux Flattened Device Tree (FDT/DTB), not Apple's iPhone Device
Tree format. It is intended for a DTB extracted from an aries Android boot
image; no such Linux DTB is currently checked into this project.
"""
import struct
import sys

FDT_MAGIC = 0xD00DFEED
FDT_BEGIN_NODE = 1
FDT_END_NODE = 2
FDT_PROP = 3
FDT_NOP = 4
FDT_END = 9

STRING_PROPS = {
    "compatible", "model", "status", "name", "device_type", "method",
    "label", "bootargs", "stdout-path", "linux,stdout-path",
}


def u32(b, o):
    return struct.unpack_from(">I", b, o)[0]


class Node:
    def __init__(self, name, parent=None):
        self.name = name
        self.parent = parent
        self.props = []
        self.children = []
        self.path = "/" if parent is None else (
            parent.path.rstrip("/") + "/" + name if parent.path != "/" else "/" + name
        )

    def prop(self, name):
        for n, d in self.props:
            if n == name:
                return d
        return None

    def u32prop(self, name, default=None):
        d = self.prop(name)
        if d is None or len(d) < 4:
            return default
        return u32(d, 0)


def parse(path):
    with open(path, "rb") as source:
        b = source.read()
    (magic, totalsize, off_struct, off_strings, off_rsv, version,
     last_comp, bootcpu, size_strings, size_struct) = struct.unpack_from(">10I", b, 0)
    if magic != FDT_MAGIC:
        raise SystemExit(f"not an FDT: magic={magic:#x}")
    strings = b[off_strings:off_strings + size_strings]
    o = off_struct
    root = None
    stack = []
    while True:
        token = u32(b, o)
        o += 4
        if token == FDT_BEGIN_NODE:
            end = b.index(b"\0", o)
            name = b[o:end].decode("utf-8", "replace")
            o = (end + 1 + 3) & ~3
            n = Node(name, stack[-1] if stack else None)
            if stack:
                stack[-1].children.append(n)
            else:
                root = n
            stack.append(n)
        elif token == FDT_END_NODE:
            stack.pop()
        elif token == FDT_PROP:
            length = u32(b, o)
            nameoff = u32(b, o + 4)
            o += 8
            pname = strings[nameoff:].split(b"\0", 1)[0].decode("utf-8", "replace")
            data = b[o:o + length]
            o = (o + length + 3) & ~3
            stack[-1].props.append((pname, data))
        elif token == FDT_NOP:
            pass
        elif token == FDT_END:
            break
        else:
            raise SystemExit(f"bad token {token:#x} at {o - 4:#x}")
    return root


def fmt_cells(data, width=4):
    if len(data) == 0:
        return "<>"
    vals = []
    for i in range(0, len(data) - width + 1, width):
        if width == 8:
            vals.append(f"0x{struct.unpack_from('>Q', data, i)[0]:x}")
        else:
            vals.append(f"0x{struct.unpack_from('>I', data, i)[0]:x}")
    return "<" + " ".join(vals) + ">"


def fmt_reg(data, ac, sc):
    """Decode reg tuples using parent's #address-cells / #size-cells."""
    if ac <= 0 or sc < 0:
        return fmt_cells(data)
    addr_bytes = 4 * ac
    size_bytes = 4 * sc
    one = addr_bytes + size_bytes
    if one <= 0 or len(data) % one:
        return fmt_cells(data)
    out = []
    for off in range(0, len(data), one):
        addr = int.from_bytes(data[off:off + addr_bytes], "big")
        size = int.from_bytes(data[off + addr_bytes:off + one], "big")
        out.append(f"<0x{addr:x} 0x{size:x}>")
    return " ".join(out)


def fmt_prop(node, name, data):
    if name in STRING_PROPS or name.endswith("-names"):
        parts = [p.decode("utf-8", "replace") for p in data.split(b"\0") if p]
        return ", ".join(f'"{p}"' for p in parts)
    if name in ("bootargs",):
        return '"' + data.split(b"\0", 1)[0].decode("utf-8", "replace") + '"'
    if name == "reg" and node.parent is not None:
        ac = node.parent.u32prop("#address-cells", 2)
        sc = node.parent.u32prop("#size-cells", 2)
        return fmt_reg(data, ac, sc)
    if name in ("ranges", "dma-ranges"):
        return fmt_cells(data)
    if name in ("interrupts", "interrupts-extended", "clocks", "resets",
                "assigned-clocks", "assigned-clock-rates", "gpios", "reset-gpios",
                "interrupt-parent", "phandle", "linux,phandle"):
        return fmt_cells(data)
    if len(data) % 4 == 0 and len(data) <= 64:
        return fmt_cells(data)
    if len(data) <= 64:
        return "[" + " ".join(f"{x:02x}" for x in data) + "]"
    return f"/* {len(data)} bytes */"


def emit(node, out, depth=0):
    ind = "    " * depth
    name = node.name if node.name else "/"
    out.append(f"{ind}{name} {{")
    for pname, data in node.props:
        out.append(f"{ind}    {pname} = {fmt_prop(node, pname, data)};")
    for child in node.children:
        emit(child, out, depth + 1)
    out.append(f"{ind}}};")


def main():
    if len(sys.argv) < 2:
        raise SystemExit("usage: fdt_dump.py <file.dtb>")
    root = parse(sys.argv[1])
    out = []
    emit(root, out)
    sys.stdout.write("\n".join(out) + "\n")


if __name__ == "__main__":
    main()
