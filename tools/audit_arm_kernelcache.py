#!/usr/bin/env python3
"""Audit ARM/Thumb instructions in named functions of a 32-bit ARM Mach-O.

The symbol-bounded scan is a triage aid, not a proof that every byte in a
stripped/prelinked kernel was decoded as code. Literal pools and local symbols
can make symbol-to-symbol ranges include data. The entry-window scan is bounded
from the LC_UNIXTHREAD PC and should be reviewed directly.
"""

import argparse
import json
import re
import struct
from pathlib import Path

from capstone import CS_ARCH_ARM, CS_MODE_ARM, CS_MODE_LITTLE_ENDIAN, CS_MODE_THUMB, Cs

from inspect_kernelcache import MH_MAGIC, LC_SEGMENT, LC_UNIXTHREAD

LC_SYMTAB = 2
N_STAB = 0xE0
N_TYPE = 0x0E
N_SECT = 0x0E
N_ARM_THUMB_DEF = 0x0008

ARM_COPROCESSOR_REGISTERS = re.compile(
    r"^(?:mrc|mrc2|mcr|mcr2)\s+p15,\s*[^,]+,\s*[^,]+,\s*"
    r"c(?P<crn>\d+),\s*c(?P<crm>\d+),\s*#?(?P<opc2>[^,]+)$",
    re.IGNORECASE,
)


def coprocessor_registers(mnemonic: str, op_str: str):
    """Return (CRn, CRm) for explicit MRC/MCR p15 operands, else None."""
    match = ARM_COPROCESSOR_REGISTERS.fullmatch(f"{mnemonic} {op_str}")
    if match is None:
        return None
    return int(match.group("crn")), int(match.group("crm"))


def mach_info(data: bytes):
    magic, cpu, subtype, filetype, ncmds, sizeofcmds, flags = struct.unpack_from("<7I", data, 0)
    if magic != MH_MAGIC or cpu != 12:
        raise ValueError("expected 32-bit ARM Mach-O")
    offset = 28
    segments = []
    sections = []
    symtab = None
    entry = None
    for _ in range(ncmds):
        command, size = struct.unpack_from("<II", data, offset)
        if command == LC_SEGMENT:
            name = data[offset + 8:offset + 24].split(b"\0", 1)[0].decode("ascii", "replace")
            vmaddr, vmsize, fileoff, filesize, maxprot, initprot, nsects, segflags = struct.unpack_from(
                "<8I", data, offset + 24
            )
            segment = {"name": name, "vmaddr": vmaddr, "vmsize": vmsize, "fileoff": fileoff, "filesize": filesize}
            segments.append(segment)
            sec_off = offset + 56
            for _section in range(nsects):
                sectname = data[sec_off:sec_off + 16].split(b"\0", 1)[0].decode("ascii", "replace")
                segname = data[sec_off + 16:sec_off + 32].split(b"\0", 1)[0].decode("ascii", "replace")
                addr, sec_size, sec_fileoff, align, reloff, nreloc, sec_flags, reserved1, reserved2 = struct.unpack_from(
                    "<9I", data, sec_off + 32
                )
                sections.append({
                    "index": len(sections) + 1,
                    "segment": segname,
                    "name": sectname,
                    "addr": addr,
                    "size": sec_size,
                    "fileoff": sec_fileoff,
                    "flags": sec_flags,
                })
                sec_off += 68
        elif command == LC_UNIXTHREAD and size >= 84:
            flavor, count = struct.unpack_from("<II", data, offset + 8)
            if flavor == 1 and count >= 17:
                entry = struct.unpack_from("<I", data, offset + 76)[0]
        elif command == LC_SYMTAB and size >= 24:
            symoff, nsyms, stroff, strsize = struct.unpack_from("<4I", data, offset + 8)
            symtab = (symoff, nsyms, stroff, strsize)
        offset += size
    if offset != 28 + sizeofcmds:
        raise ValueError("invalid load-command size")
    if symtab is None:
        raise ValueError("Mach-O has no symbol table")
    return {"subtype": subtype & 0x00FFFFFF, "entry": entry, "segments": segments, "sections": sections, "symtab": symtab}


def read_symbols(data: bytes, info: dict):
    symoff, nsyms, stroff, strsize = info["symtab"]
    string_table = data[stroff:stroff + strsize]
    symbols = []
    for index in range(nsyms):
        strx, n_type, n_sect, n_desc, n_value = struct.unpack_from("<IBBHI", data, symoff + 12 * index)
        if n_type & N_STAB or (n_type & N_TYPE) != N_SECT or n_sect == 0 or n_sect > len(info["sections"]):
            continue
        section = info["sections"][n_sect - 1]
        if section["segment"] != "__TEXT" or section["name"] != "__text":
            continue
        if strx >= len(string_table):
            name = ""
        else:
            name = string_table[strx:].split(b"\0", 1)[0].decode("utf-8", "replace")
        symbols.append({"name": name, "addr": n_value & ~1, "thumb": bool(n_desc & N_ARM_THUMB_DEF or n_value & 1)})
    return symbols


def entry_window(data: bytes, info: dict, count: int, start_address=None, thumb=False):
    start_address = info["entry"] if start_address is None else start_address
    if start_address is None:
        return []
    for section in info["sections"]:
        if section["segment"] == "__TEXT" and section["name"] == "__text" and section["addr"] <= start_address < section["addr"] + section["size"]:
            fileoff = section["fileoff"] + start_address - section["addr"]
            code = data[fileoff:fileoff + count]
            mode = CS_MODE_THUMB if thumb else CS_MODE_ARM
            decoder = Cs(CS_ARCH_ARM, mode | CS_MODE_LITTLE_ENDIAN)
            return [
                {"address": insn.address, "mnemonic": insn.mnemonic, "op_str": insn.op_str}
                for insn in decoder.disasm(code, start_address)
            ]
    return []


def scan_symbols(data: bytes, info: dict):
    text = next(
        section for section in info["sections"]
        if section["segment"] == "__TEXT" and section["name"] == "__text"
    )
    symbols = sorted(read_symbols(data, info), key=lambda symbol: symbol["addr"])
    symbols = [symbol for symbol in symbols if text["addr"] <= symbol["addr"] < text["addr"] + text["size"]]
    totals = {
        "symbols": 0,
        "decoded_instructions": 0,
        "sdiv": 0,
        "udiv": 0,
        "mrc_p15": 0,
        "mcr_p15": 0,
        "mrc_mcr_p15_crn15": [],
        "mrc_mcr_p15_crm15": [],
    }
    for index, symbol in enumerate(symbols):
        if index + 1 < len(symbols):
            end = min(symbols[index + 1]["addr"], text["addr"] + text["size"])
        else:
            end = text["addr"] + text["size"]
        start = symbol["addr"]
        if end <= start:
            continue
        offset = text["fileoff"] + start - text["addr"]
        code = data[offset:offset + end - start]
        mode = CS_MODE_THUMB if symbol["thumb"] else CS_MODE_ARM
        decoder = Cs(CS_ARCH_ARM, mode | CS_MODE_LITTLE_ENDIAN)
        decoded = list(decoder.disasm(code, start))
        if not decoded:
            continue
        totals["symbols"] += 1
        totals["decoded_instructions"] += len(decoded)
        for insn in decoded:
            mnemonic = insn.mnemonic.lower()
            if mnemonic == "sdiv":
                totals["sdiv"] += 1
            elif mnemonic == "udiv":
                totals["udiv"] += 1
            if mnemonic in ("mrc", "mrc2", "mrrc") and insn.op_str.lower().startswith("p15"):
                totals["mrc_p15"] += 1
                registers = coprocessor_registers(mnemonic, insn.op_str)
                if registers is not None:
                    crn, crm = registers
                    record = {"address": insn.address, "instruction": f"{mnemonic} {insn.op_str}"}
                    if crn == 15:
                        totals["mrc_mcr_p15_crn15"].append(record)
                    if crm == 15:
                        totals["mrc_mcr_p15_crm15"].append(record)
            elif mnemonic in ("mcr", "mcr2", "mcrr") and insn.op_str.lower().startswith("p15"):
                totals["mcr_p15"] += 1
                registers = coprocessor_registers(mnemonic, insn.op_str)
                if registers is not None:
                    crn, crm = registers
                    record = {"address": insn.address, "instruction": f"{mnemonic} {insn.op_str}"}
                    if crn == 15:
                        totals["mrc_mcr_p15_crn15"].append(record)
                    if crm == 15:
                        totals["mrc_mcr_p15_crm15"].append(record)
    return totals


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("macho", type=Path)
    parser.add_argument("--entry-bytes", type=int, default=160)
    parser.add_argument("--window-address", type=lambda value: int(value, 0))
    parser.add_argument("--window-thumb", action="store_true")
    parser.add_argument("--window-bytes", type=int, default=160)
    args = parser.parse_args()
    data = args.macho.read_bytes()
    info = mach_info(data)
    report = {
        "path": str(args.macho),
        "cpu_subtype": info["subtype"],
        "entry": info["entry"],
        "entry_a32_window": entry_window(data, info, args.entry_bytes),
        "requested_window": entry_window(
            data, info, args.window_bytes, start_address=args.window_address, thumb=args.window_thumb
        ) if args.window_address is not None else [],
        "symbol_bounded_thumb_arm_scan": scan_symbols(data, info),
        "scan_limit": "symbol ranges can include literal pools/data and omit unlabelled local functions; review the entry window directly",
    }
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
