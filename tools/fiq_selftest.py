"""Terminal fiq1 mode-switch/capture fixture; never hardware FIQ delivery.

The device candidate uses no timer, GIC, SCR or SCTLR access. Its only MMIO is
an existing MDP/DSI screen-refresh sequence. The injector explicitly constructs
SPSR_FIQ/LR_FIQ after a CPS mode change; neither was stacked by hardware.
"""
from pathlib import Path
import hashlib
import struct

from build_kernel_entry_probe import assemble

SOURCE = Path(__file__).resolve().parents[1] / "shim/aries_xnu_fiq_selftest.S"
SECTION = b".text.aries_xnu_fiq_selftest"
MARKER = "aries.xnu_fiq=fiq1"
VA, PA, ENTRY, INJECTOR = 0x813F4000, 0x853F4000, 0x813F4000, 0x813F4200
RAW_LR, RECORD, BUFFER = VA + 0x3F0, 0x902A2C60, 0x902A2CA0
STACK_BOTTOM, STACK_TOP = 0x902A2CC0, 0x902A2D00
FORMAT_HEX8, DRAW_LINE = 0xFFFF01A0, 0xFFFF01B0
ARMED, COMMITTED, FIXTURE = 0x31415146, 0x31514946, 0x31545346
CANARY_A, CANARY_B = 0xA55A3CC3, 0x5AA5C33C
RECORD_SIZE, PAGE, HALT_OFFSET = 64, 4096, 0x980
FIELDS = ("cookie", "state", "commit", "entry_cpsr", "spsr_fiq", "lr_fiq",
          "shared_r0", "shared_r1", "shared_r2", "pre_svc_cpsr", "pre_svc_sp",
          "fixture", "passed", "error", "canary_a", "canary_b")
RAW_VALUES = (0x01234567, 0x89ABCDEF, 0x13579BDF)
LINES = (("FIQ TEST", None, 0), ("CPSR", 0xC, 6), ("SPSR", 0x10, 6),
         ("LR", 0x14, 4), ("R0", 0x18, 4), ("R1", 0x1C, 4), ("R2", 0x20, 4),
         ("PRE", 0x24, 5), ("SP", 0x28, 4), ("ARM", 0, 5), ("FIX", 0x2C, 5),
         ("CAN A", 0x38, 7), ("CAN B", 0x3C, 7), ("ERROR", 0x34, 7),
         ("STATE", 4, 7), ("COMMIT", 8, 8), ("PASS", 0x30, 6))
ERRORS = {1: "not armed", 2: "state not empty", 3: "stale commit", 4: "PRE not A32 SVC",
          5: "PRE IRQ unmasked", 6: "capture not FIQ", 7: "SPSR differs from PRE",
          8: "entry CPSR differs from PRE with FIQ mode", 9: "raw LR mismatch",
          10: "r0 mismatch", 11: "r1 mismatch", 12: "r2 mismatch",
          13: "fixture cookie mismatch", 14: "record canary mismatch",
          15: "initial stack canary mismatch", 16: "canary damaged by renderer"}
METADATA = (0x31544651, VA, PA, ENTRY, INJECTOR, RAW_LR, RECORD, BUFFER,
            STACK_BOTTOM, STACK_TOP, FORMAT_HEX8, DRAW_LINE, ARMED, COMMITTED,
            FIXTURE, CANARY_A, CANARY_B)


def build(clang):
    return assemble(clang, {"XNU_FIQ_SELF_TEST": 1}, SOURCE, section=SECTION)


def decode(record):
    if len(record) != RECORD_SIZE:
        raise ValueError("expected complete 64-byte fiq1 record")
    return dict(zip(FIELDS, struct.unpack("<16I", record)))


def expected_lines(record):
    words = struct.unpack("<16I", record)
    return [(label if offset is None else f"{label}: {words[offset // 4]:08X}").ljust(31)
            for label, offset, _ in LINES]


def complete(record):
    """Require every frozen semantic field, separate from pixels/stack writes."""
    f = decode(record)
    pre = f["pre_svc_cpsr"]
    return (pre & 0x3F == 0x13 and pre & 0x80 != 0 and
            f["cookie"] == ARMED and f["state"] == 2 and f["commit"] == COMMITTED and
            f["entry_cpsr"] == (pre & ~0x1F | 0x11) and f["spsr_fiq"] == pre and
            f["lr_fiq"] == RAW_LR and tuple(f[f"shared_r{i}"] for i in range(3)) == RAW_VALUES and
            f["fixture"] == FIXTURE and f["passed"] == 1 and f["error"] == 0 and
            f["canary_a"] == CANARY_A and f["canary_b"] == CANARY_B)


def manifest(page):
    if len(page) != PAGE or struct.unpack_from("<17I", page, 0xF00) != METADATA:
        raise ValueError("unexpected fiq1 page/metadata")
    if page[0xE80:0xE80 + len(MARKER) + 1] != MARKER.encode() + b"\0":
        raise ValueError("fiq1 marker changed")
    expected_table = tuple(value for i, (_, offset, column) in enumerate(LINES)
                           for value in (VA + 0xA00 + i * 32,
                                         0xFFFFFFFF if offset is None else offset, column))
    if struct.unpack_from("<51I", page, 0xD00) != expected_table:
        raise ValueError("fiq1 screen table changed")
    for i, (label, offset, _) in enumerate(LINES):
        expected = (label if offset is None else label + ": 00000000").ljust(31).encode() + b"\0"
        if page[0xA00 + i * 32:0xA00 + i * 32 + len(expected)] != expected:
            raise ValueError("fiq1 source label changed")
    capture_size, injector_size, validate_size, report_size, delay_a, delay_b, nlines = struct.unpack_from("<7I", page, 0xF44)
    return {
        "marker": MARKER, "code_va": hex(VA), "code_pa": hex(PA), "entry_va": hex(ENTRY),
        "injector_va": hex(INJECTOR), "raw_lr": hex(RAW_LR),
        "code_page_sha256": hashlib.sha256(page).hexdigest(),
        "record_va": hex(RECORD), "record_size": RECORD_SIZE, "buffer_va": hex(BUFFER),
        "buffer_size": 32, "stack_bottom": hex(STACK_BOTTOM), "stack_top": hex(STACK_TOP),
        "stack_size": 64, "renderer_push_bytes": 40, "post_draw_stack_canary_bytes": 24,
        "record_fields": [{"name": name, "offset": hex(i * 4)} for i, name in enumerate(FIELDS)],
        "format_hex8_va": hex(FORMAT_HEX8), "draw_line_va": hex(DRAW_LINE),
        "code_ranges": {"capture": [0, capture_size], "injector": [0x200, 0x200 + injector_size],
                        "validate": [0x400, 0x400 + validate_size], "report": [0x600, 0x600 + report_size]},
        "delay_offsets": [delay_a, delay_b], "halt_va": hex(VA + HALT_OFFSET),
        "screen_lines": nlines, "line_source_va": hex(VA + 0xA00), "screen_table_va": hex(VA + 0xD00),
        "success": {"state": 2, "commit": hex(COMMITTED), "passed": 1, "error": 0,
                    "raw_r0_r1_r2": [hex(v) for v in RAW_VALUES], "raw_lr": hex(RAW_LR),
                    "spsr": "exact PRE", "cpsr": "exact PRE with mode replaced by FIQ (0x11)"},
        "errors": ERRORS, "mmio_writes": {"0x0510000c": 1, "0x04700090": 1},
        "termination": "terminal report; no exception return, source clear or WFI",
        "scope": "synthetic CPS mode switch into FIQ; injector writes SPSR/LR explicitly",
        "not_validated": ["real FIQ delivery/routing", "SCR/NMFI/FIQ mask behavior", "FIQ nesting",
                          "original XNU FIQ chain", "interrupt return", "SMP exclusion", "normal printf"],
    }


class Fixture:
    """Execute injector -> actual vector bytes -> capture -> actual renderer.

    CPS changes the emulator's bank, but routing/masks/MMU/hardware are absent.
    Only screen refresh waits are shortened; rendering/capture are unmodified.
    """
    def __init__(self, page, vectors, initial=0x55):
        from unicorn import (Uc, UC_ARCH_ARM, UC_MODE_ARM, UC_HOOK_CODE,
                             UC_HOOK_MEM_WRITE, UC_PROT_READ, UC_PROT_WRITE, UC_PROT_EXEC)
        from unicorn import arm_const as arm
        self.arm, self.page, self.vectors = arm, page, vectors
        self.uc = uc = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        for address, data in ((VA, page), (0xFFFF0000, vectors)):
            uc.mem_map(address, PAGE, UC_PROT_READ | UC_PROT_WRITE)
            uc.mem_write(address, data)
            uc.mem_protect(address, PAGE, UC_PROT_READ | UC_PROT_EXEC)
        uc.mem_map(0x90000000, 0x300000, UC_PROT_READ | UC_PROT_WRITE)
        uc.mem_write(0x90000000, bytes([initial]) * 0x300000)
        for address in (0x05100000, 0x04700000):
            uc.mem_map(address, PAGE, UC_PROT_READ | UC_PROT_WRITE)
        self.trace, self.writes, self.mmio, self.draws = [], [], [], []
        self.stopped_at, self.stop_before, self.on_code = None, None, None
        self.details = manifest(page)
        delays = {VA + offset for offset in self.details["delay_offsets"]}
        def code_hook(machine, pc, size, data):
            self.trace.append(pc)
            if pc in delays:
                machine.reg_write(arm.UC_ARM_REG_R3, 1)
            if pc == DRAW_LINE:
                pointer = machine.reg_read(arm.UC_ARM_REG_R0)
                text = bytes(machine.mem_read(pointer, 32)).split(b"\0", 1)[0].decode("ascii")
                self.draws.append((machine.reg_read(arm.UC_ARM_REG_R1), text))
            if self.on_code:
                self.on_code(self, pc)
            if pc in (VA + HALT_OFFSET, self.stop_before):
                self.stopped_at = pc
                machine.emu_stop()
        def write_hook(machine, access, address, size, value, data):
            if RECORD <= address < STACK_TOP:
                self.writes.append((address, size, value))
            if address < 0x90000000:
                self.mmio.append((address, size, value))
        uc.hook_add(UC_HOOK_CODE, code_hook, begin=VA, end=VA + PAGE - 1)
        for address in (0xFFFF001C, 0xFFFF01C0, DRAW_LINE):
            uc.hook_add(UC_HOOK_CODE, code_hook, begin=address, end=address)
        uc.hook_add(UC_HOOK_MEM_WRITE, write_hook, begin=RECORD, end=STACK_TOP - 1)
        for address in (0x05100000, 0x04700000):
            uc.hook_add(UC_HOOK_MEM_WRITE, write_hook, begin=address, end=address + PAGE - 1)

    def run(self, cpsr=0x60000193, sp=0x81238000, stop_before=None, on_code=None):
        self.stop_before, self.on_code = stop_before, on_code
        self.uc.reg_write(self.arm.UC_ARM_REG_CPSR, cpsr)
        self.uc.reg_write(self.arm.UC_ARM_REG_SP, sp)  # Not mapped or accessed.
        self.uc.emu_start(INJECTOR, VA + PAGE, count=10_000_000)
        return self.record()

    def record(self):
        return bytes(self.uc.mem_read(RECORD, RECORD_SIZE))


def replay_image(image, build_metadata):
    """Replay exact image-contained code/vector pages and return bound evidence.

    The build metadata supplies the fixed payload source offset. Image hash and
    both page hashes bind this report to the artifact; no modeled instructions
    replace capture, mode switch, vector, hex formatter or pixel renderer.
    Only the two long screen-refresh delay loop counters are shortened.
    """
    from capstone import Cs, CS_ARCH_ARM, CS_MODE_ARM
    import aries_bootimg as boot
    inspected = boot.inspect(image)
    image_hash = hashlib.sha256(image).hexdigest()
    if image_hash != build_metadata["image_sha256"]:
        raise ValueError("build metadata is not bound to supplied image")
    payload = inspected["page_size"] + (int(build_metadata["ios_kernel_source_pa"], 16)
                                         - int(inspected["kernel_address"], 16))
    page = image[payload + VA - 0x80001000:payload + VA - 0x80001000 + PAGE]
    vectors = image[payload + 0x3000:payload + 0x4000]
    details = manifest(page)
    if details["code_page_sha256"] != build_metadata["console"]["fiq_self_test"]["code_page_sha256"]:
        raise ValueError("image fiq1 page differs from build manifest")
    fixture = Fixture(page, vectors)
    record = fixture.run()
    f = decode(record)
    lines = expected_lines(record)
    reference = bytearray([0x55]) * 0x300000
    font_map, glyphs = vectors[0x800:0x840], vectors[0x840:0x980]
    for index, line in enumerate(lines):
        for y in range(16):
            raster = bytearray()
            for char in line:
                bits = glyphs[font_map[ord(char) - 32] * 8 + y // 2]
                for x in range(8):
                    raster.extend(bytes([255 if bits & (0x80 >> x) else 0]) * 6)
                raster.extend(bytes(6))
            start = 0x8730 + index * 0x8700 + y * 2160
            reference[start:start + len(raster)] = raster
    actual = bytes(fixture.uc.mem_read(0x90000000, 0x300000))
    checks = {
        "complete_stored_raw_semantics": complete(record),
        "terminal_halt": fixture.stopped_at == VA + HALT_OFFSET,
        "actual_vector_slot_and_veneer": all(pc in fixture.trace for pc in (0xFFFF001C, 0xFFFF01C0)),
        "actual_renderer_17_rows": fixture.draws == [(0x90008730 + i * 0x8700, line) for i, line in enumerate(lines)],
        "independent_full_visible_framebuffer_reference": actual[:0x2A2000] == reference[:0x2A2000],
        "framebuffer_after_private_page_unchanged": actual[0x2A3000:] == reference[0x2A3000:],
        "final_low24_stack_canary": bytes(fixture.uc.mem_read(STACK_BOTTOM, 24)) == struct.pack("<6I", *([CANARY_A] * 6)),
        "both_exact_screen_refresh_writes": fixture.mmio == [(0x0510000C, 4, 1), (0x04700090, 4, 1)],
        "q_and_every_nonspace_character_has_glyph": all(font_map[ord(c) - 32] != 0 for line in lines for c in line if c != " "),
        "svc_sp_is_unmapped_data_only": f["pre_svc_sp"] == 0x81238000,
    }
    negative = {}
    decoder = Cs(CS_ARCH_ARM, CS_MODE_ARM)
    decoder.detail = True
    stores = [i for i in decoder.disasm(page[:details["code_ranges"]["capture"][1]], VA)
              if i.mnemonic == "str" and 12 <= i.operands[1].mem.disp <= 32]
    if len(stores) != 6:
        raise ValueError("expected six explicit raw payload stores")
    for instruction in stores:
        damaged = bytearray(page)
        offset = instruction.address - VA
        damaged[offset:offset + 4] = bytes.fromhex("0000a0e1")
        case = Fixture(bytes(damaged), vectors)
        bad = decode(case.run())
        negative[f"omit_raw_str_{instruction.operands[1].mem.disp:02x}"] = (
            bad["state"] == 3 and bad["commit"] == 0 and bad["passed"] == 0 and bad["error"] != 0
            and case.stopped_at == VA + HALT_OFFSET)
    def poison_final_stack(case, pc):
        if pc == DRAW_LINE and len(case.draws) == 17:
            case.uc.mem_write(STACK_BOTTOM + 20, bytes(4))
    case = Fixture(page, vectors)
    bad = decode(case.run(on_code=poison_final_stack))
    negative["canary_after_final_pass_row"] = ((bad["state"], bad["commit"], bad["passed"], bad["error"]) == (3, 0, 0, 16)
                                               and case.draws[-1] == (0x90008730, "FIQ FAIL".ljust(31)))
    def stale_commit(case, pc):
        if pc == ENTRY:
            case.uc.mem_write(RECORD + 8, struct.pack("<I", COMMITTED))
    case = Fixture(page, vectors)
    bad = decode(case.run(on_code=stale_commit))
    negative["stale_commit_cannot_pass"] = (bad["state"], bad["commit"], bad["passed"], bad["error"]) == (3, 0, 0, 3)
    return {
        "image_sha256": image_hash, "passed": all(checks.values()) and all(negative.values()),
        "checks": checks, "negative_checks": negative, "raw_record": {k: hex(v) for k, v in f.items()},
        "screen_rows": [text.rstrip() for _, text in fixture.draws],
        "code_page_sha256": hashlib.sha256(page).hexdigest(),
        "vector_page_sha256": hashlib.sha256(vectors).hexdigest(),
        "visible_framebuffer_sha256": hashlib.sha256(actual[:0x2A2000]).hexdigest(),
        "actual_mmio_writes": [{"address": hex(a), "size": size, "value": value} for a, size, value in fixture.mmio],
        "modified_execution": "Only two MDP/DSI delay loop counters shortened to one iteration; all other executed instructions from exact image pages",
        "scope": "synthetic CPS/SPSR/LR fixture under Unicorn, not hardware FIQ, MMU or panel validation",
    }
