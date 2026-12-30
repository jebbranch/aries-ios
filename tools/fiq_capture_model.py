"""Isolated A32 FIQ register-bank fixture; no firmware, MMIO or device access.

These addresses are host simulation inputs, not proposed Aries allocations.
Unicorn does not establish Krait FIQ routing, nesting, masks or MMU attributes.
"""
from pathlib import Path
import struct

from build_kernel_entry_probe import assemble

SOURCE = Path(__file__).resolve().parents[1] / "shim/aries_xnu_fiq_capture_model.S"
SECTION = b".text.aries_fiq_model"
MARKER = b"aries.xnu_fiq=host1\0"
CODE = 0x10000000
DATA = 0x20000000
RECORD = DATA + 0x100
PAGE = 0x1000
RECORD_SIZE = 64
HALT_OFFSET = 0x180
BODY_SIZE_OFFSET = 0xF20
ARMED = 0x31415146
COMMITTED = 0x31514946
FIELDS = ("cookie", "state", "commit", "entry_cpsr", "spsr_fiq", "lr_fiq",
          "shared_r0", "shared_r1", "shared_r2")


def build(clang, record=RECORD):
    if not isinstance(record, int) or record & 3 or not 0 <= record <= 0xFFFFFFFF - RECORD_SIZE:
        raise ValueError("record must be word aligned within the 32-bit address space")
    return assemble(clang, {"ARIES_FIQ_OFFLINE_ONLY": 1, "FIQ_MODEL_RECORD": record},
                    SOURCE, section=SECTION)


def initial_record(cookie=ARMED, state=0, commit=0):
    return struct.pack("<3I", cookie, state, commit) + bytes([0xA7]) * (RECORD_SIZE - 12)


def decode(record):
    if len(record) != RECORD_SIZE:
        raise ValueError("expected a complete 64-byte model record")
    return dict(zip(FIELDS, struct.unpack_from("<9I", record)))


def complete(record):
    """Protocol shape only. Tests must ALSO match raw fields and exact writes.

    A supplied stale record or a second pre-claim writer can satisfy this.
    It is not a first-event, freshness, atomicity or hardware validity proof.
    """
    fields = decode(record)
    return (fields["cookie"], fields["state"], fields["commit"]) == (ARMED, 2, COMMITTED)


class Fixture:
    """Synthetic exception entry, with real Unicorn SVC/FIQ register banks.

    Code is RX and the separate data page is RW/XN. No stack or MMIO is mapped.
    Injected entries are constructed by the host, not delivered by hardware.
    """
    def __init__(self, page, record=None, code=CODE, address=RECORD, readonly=False,
                 shared=None):
        from unicorn import (Uc, UC_ARCH_ARM, UC_MODE_ARM, UC_PROT_READ,
                             UC_PROT_WRITE, UC_PROT_EXEC, UC_HOOK_CODE,
                             UC_HOOK_MEM_WRITE, UC_HOOK_MEM_READ)
        from unicorn import arm_const as arm
        self.arm = arm
        self.code, self.address = code, address
        self.uc = uc = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        uc.mem_map(code, PAGE, UC_PROT_READ | UC_PROT_WRITE)
        uc.mem_write(code, page)
        uc.mem_protect(code, PAGE, UC_PROT_READ | UC_PROT_EXEC)
        self.data_page = address & -PAGE
        uc.mem_map(self.data_page, PAGE, UC_PROT_READ | UC_PROT_WRITE)
        uc.mem_write(self.data_page, bytes([0xCC]) * PAGE)
        uc.mem_write(address, initial_record() if record is None else record)
        if readonly:
            uc.mem_protect(self.data_page, PAGE, UC_PROT_READ)
        self.shared = ([0xA1000000 + i * 0x101 for i in range(8)]
                       if shared is None else list(shared))
        if len(self.shared) != 8 or any(not 0 <= value <= 0xFFFFFFFF for value in self.shared):
            raise ValueError("expected eight u32 shared registers")
        self.svc_bank = [0xB2000000 + i * 0x101 for i in range(7)]
        uc.reg_write(arm.UC_ARM_REG_CPSR, 0xA0000193)
        for i, value in enumerate(self.shared):
            uc.reg_write(getattr(arm, f"UC_ARM_REG_R{i}"), value)
        for i, value in enumerate(self.svc_bank, 8):
            uc.reg_write(getattr(arm, f"UC_ARM_REG_R{i}"), value)
        self.trace, self.writes, self.reads = [], [], []
        self.stopped_at = None
        self.stop_before = None
        def code_hook(machine, pc, size, data):
            self.trace.append(pc)
            if pc == code + HALT_OFFSET or pc == self.stop_before:
                self.stopped_at = pc
                machine.emu_stop()
        def write_hook(machine, access, location, size, value, data):
            self.writes.append((location, size, value))
        def read_hook(machine, access, location, size, value, data):
            self.reads.append((location, size))
        uc.hook_add(UC_HOOK_CODE, code_hook)
        uc.hook_add(UC_HOOK_MEM_WRITE, write_hook)
        uc.hook_add(UC_HOOK_MEM_READ, read_hook)

    def enter(self, entry=0x600001D1, saved=0x60000193, lr=0x81234568,
              stop_before=None):
        # Called OUTSIDE emulation, including for synthetic nested entries.
        arm, uc = self.arm, self.uc
        uc.reg_write(arm.UC_ARM_REG_CPSR, entry)
        uc.reg_write(arm.UC_ARM_REG_SPSR, saved)
        uc.reg_write(arm.UC_ARM_REG_LR, lr)
        self.stop_before, self.stopped_at = stop_before, None
        uc.emu_start(self.code, self.code + PAGE, count=128)
        return self.record()

    def record(self):
        return bytes(self.uc.mem_read(self.address, RECORD_SIZE))

    def preserved(self):
        arm, uc = self.arm, self.uc
        shared = [uc.reg_read(getattr(arm, f"UC_ARM_REG_R{i}")) for i in range(8)]
        cpsr = uc.reg_read(arm.UC_ARM_REG_CPSR)
        uc.reg_write(arm.UC_ARM_REG_CPSR, 0xA0000193)
        svc = [uc.reg_read(getattr(arm, f"UC_ARM_REG_R{i}")) for i in range(8, 15)]
        uc.reg_write(arm.UC_ARM_REG_CPSR, cpsr)
        return shared == self.shared and svc == self.svc_bank
