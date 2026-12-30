"""Pinned CPU0 inline-VM continuation and bounded verification report.

This candidate preserves two appended ROX pages and stops before the later
clock-function installation and architected-timer enable. No device access.
"""
from pathlib import Path
import hashlib
import struct

SOURCE = Path(__file__).resolve().parents[1] / "shim" / "aries_xnu_vm_bootstrap.S"
SECTION = b".text.aries_xnu_vm"
MARKER = "aries.xnu_vm=vm1"
VA = 0x813F5000
PA = 0x853F5000
DATA = 0x902A2000
PATCHES = (
    (0x800D73F4, bytes.fromhex("4ef61450"), 0x80000E60,
     "prebuild two appended ROX pages with original page-granular helper; replay MOVW"),
    (0x800D7AE8, bytes.fromhex("d0f80080"), 0x80000E70,
     "exclude only two appended ROX pages from tail RWNX; replay LDR and add 0x2000"),
    (0x800D8710, bytes.fromhex("4ff00100"), 0x80000E80,
     "stop after inline VM bootstrap before later clock callback installation and timer enable"),
)
STATE_FIELDS = (
    ("VM1", 0x60), ("STATE", 0x64), ("PC", 0x68), ("TTE", 0x6C),
    ("PTE A", 0x70), ("PTE B", 0x74), ("TIMER", 0x78), ("DSI", 0x7C),
    ("MDP", 0x80), ("FB A", 0x84), ("FB B", 0x88), ("FB C", 0x8C),
    ("HIGH", 0x90), ("G V", 0x94), ("G P", 0x98), ("MEM", 0x9C),
    ("AVAIL", 0xA0), ("TOP", 0xA4), ("CLOCK", 0xA8), ("DGT1", 4), ("HELPER", 0),
)
ERRORS = {0: "success only with STATE=8 and all frozen checks", 1: "DGT provider state changed",
          2: "unexpected TTBR0/TTBR1 or TTBCR", 3: "provider L1 descriptor invalid",
          4: "appended pages are not exact ROX mappings", 5: "timer/display mapping changed",
          6: "high vector mapping changed", 7: "boot memory globals changed",
          8: "allocator boundary does not preserve boot tables and appended pages",
          9: "CPUData clockread callback changed"}


def patch_payload(payload: bytes, page: bytes, thumb_branch) -> tuple[bytes, list[dict]]:
    if len(payload) != VA - 0x80001000 or len(page) != 0x1000:
        raise ValueError("VM page must immediately follow the pinned DGT page")
    if PA + len(page) > 0x85400000:
        raise ValueError("VM page overlaps bootstrap tables")
    result = bytearray(payload)
    plan = []
    for address, expected, target, meaning in PATCHES:
        offset = address - 0x80001000
        if result[offset:offset + len(expected)] != expected:
            raise ValueError(f"unexpected VM hook instructions at {address:#x}")
        replacement = thumb_branch(address, target)
        result[offset:offset + 4] = replacement
        plan.append({"vm_address": address, "expected_bytes": expected.hex(),
                     "replacement_bytes": replacement.hex(), "target_vm_address": target,
                     "kind": meaning})
    plan.append({"vm_address": VA, "physical_address": hex(PA),
                 "kind": "appended bounded inline VM candidate page",
                 "page_sha256": hashlib.sha256(page).hexdigest()})
    return bytes(result) + page, plan


def manifest(page: bytes) -> dict:
    if len(page) != 0x1000 or struct.unpack_from("<21I", page, 0xF00) != tuple(o for _, o in STATE_FIELDS):
        raise ValueError("VM report page or frozen field layout changed")
    return {"marker": MARKER, "code_va": hex(VA), "code_pa": hex(PA),
            "data_va": hex(DATA), "endpoint": "0x800d8710",
            "prebuild_hook": "0x800d73f4", "tail_exclusion_hook": "0x800d7ae8",
            "preserved_rox_va": ["0x813f4000", "0x813f6000"],
            "preserved_rox_pa": ["0x853f4000", "0x853f6000"],
            "end_kern_unchanged": "0x813f4000", "top_of_kernel_data_unchanged": "0x85400000",
            "screen_fields": [{"label": s, "state_offset": hex(o)} for s, o in STATE_FIELDS],
            "errors": ERRORS,
            "success": {"VM1": 0, "STATE": 8, "PC": "0x800d8710",
                        "TTE_mask_ffffc000": "0x85404000", "TTBCR_hidden": 2, "PTE A": "0x853f4612",
                        "PTE B": "0x853f5612", "TIMER": "0x0201041e", "DSI": "0x0471041e",
                        "MDP": "0x0511041e", "FB A": "0x89110416", "FB B": "0x89210416",
                        "FB C": "0x89310416", "HIGH": "0x85409001",
                        "HIGH_PTE_hidden": "0x84004612", "G V": "0x80000000",
                        "G P": "0x84000000", "MEM": "0x03000000", "TOP": "0x85400000",
                        "CLOCK": "0x813f4700", "DGT1": 0, "HELPER": 6,
                        "AVAIL": "page aligned; 0x8540a000 <= AVAIL < 0x87000000"},
            "scope": "CPU0 bounded inline VM bootstrap with empty boot args and null ADT; RAM only",
            "not_validated": ["complete arm_init", "interrupt/decrementer and later CNTV enable",
                              "Aries ADT, drivers, rootfs or userland", "long term clock behavior"]}
