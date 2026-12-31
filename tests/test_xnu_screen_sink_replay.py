"""SL1 terminal routing and reporting checks with no phone dependency."""
import json
from pathlib import Path
import sys
import unittest

from unicorn import Uc, UC_ARCH_ARM, UC_MODE_ARM, UC_HOOK_MEM_WRITE
from unicorn import arm_const as a

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/"tools"))
from test_xnu_exception import clang_path
from build_kernel_entry_probe import assemble
import audit_xnu_screen_sink as audit
import build_screen_sink_probe as build
import fiq_window as fw
import printf_log as plog
import screen_sink as sl
import vm_bootstrap as vm


class ReplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        clang = clang_path()
        if not clang:
            raise unittest.SkipTest("clang required")
        cls.pages = sl.assemble_pages(clang)
        flags = {"XNU_PRINTF_LOG": 1, "XNU_PRINTF_ENTRY_DIAGNOSTICS": 1, "XNU_PRINTF_SCTLR_DIAGNOSTICS": 1,
                 "XNU_SHIM_CODE_END": 0x813FA000, "XNU_SHIM_RESERVED_BYTES": 0x8000}
        cls.vm = assemble(clang, flags, vm.SOURCE, vm.SECTION)
        cls.old = assemble(clang, flags, plog.SOURCE, plog.SECTION)

    def test_all_nine_vm_rejections_use_vm_report_not_fiq(self):
        u = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        u.mem_map(vm.VA, 4096)
        u.mem_map(vm.DATA, 4096)
        u.mem_write(vm.VA, self.vm)
        for addr, old, new in sl.edits():
            if addr in (0x813F5818, 0x813F5A04):
                self.assertEqual(u.mem_read(addr, 4), old)
                u.mem_write(addr, new)
        for error in range(1, 10):
            u.reg_write(a.UC_ARM_REG_R4, vm.DATA)
            u.emu_start(0x813F581C+8*(error-1), sl.VM_FALLBACK, count=12)
            self.assertEqual(u.reg_read(a.UC_ARM_REG_PC), sl.VM_FALLBACK)
            self.assertEqual(u.mem_read(vm.DATA+0x60, 4), sl.u32(error))
        u.emu_start(0x813F5814, sl.VM_FALLBACK, count=2)
        self.assertEqual(u.reg_read(a.UC_ARM_REG_PC), sl.VM_FALLBACK)

    def test_dormant_legacy_control_retains_guard_and_f1_skip(self):
        u = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        u.mem_map(plog.VA, 8192)
        u.mem_map(0x803E6000, 4096)
        u.mem_write(plog.VA, self.old)
        u.mem_write(sl.OBSERVER, self.pages[0])
        u.mem_write(0x813F603C, dict((pc, new) for pc, old, new in sl.edits())[0x813F603C])
        self.assertEqual(u.mem_read(fw.GUARD, 12), fw.GUARD_BYTES)
        for cpsr, stage in ((0x60000193, 2), (0x600001D3, 5)):
            u.reg_write(a.UC_ARM_REG_CPSR, cpsr)
            u.reg_write(a.UC_ARM_REG_SP, 0x803E6F00)
            u.reg_write(a.UC_ARM_REG_LR, 0x813F57F4)
            u.emu_start(plog.VA, fw.END, count=100)
            self.assertEqual(u.reg_read(a.UC_ARM_REG_PC), fw.END)
            self.assertEqual(u.reg_read(a.UC_ARM_REG_SP), 0x803E6F00)
            self.assertEqual(u.mem_read(0x803E6F00-72, 4), sl.u32(stage))

    def test_unarmed_fiq_never_writes_or_displays(self):
        u = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        u.mem_map(sl.OBSERVER, 4096)
        u.mem_map(fw.GATE, 4096)
        u.mem_write(sl.OBSERVER, self.pages[0])
        u.reg_write(a.UC_ARM_REG_CPSR, 0x600001D1)
        u.reg_write(a.UC_ARM_REG_SPSR, 0x60000193)
        writes = []
        u.hook_add(UC_HOOK_MEM_WRITE, lambda m, mode, addr, size, value, unused: writes.append(addr))
        u.emu_start(sl.OBSERVER, sl.HALT, count=100)
        self.assertEqual(u.reg_read(a.UC_ARM_REG_PC), sl.HALT)
        self.assertEqual(writes, [])

    def test_final_image_reaches_full_report_and_rejects_nested_event(self):
        image = ROOT/"out/boot-probe/aries-xnu-sink-sl1.img"
        stock = image.with_name("installed-android-boot.img")
        base = image.with_name("aries-xnu-read-rf1.img")
        kc = ROOT/"firmware/extracted/kernelcache.iphone5.macho"
        if not all(p.is_file() for p in (image, image.with_suffix(".json"), stock, base, kc)):
            self.skipTest("local firmware and RAM artifacts required")
        info = json.loads(image.with_suffix(".json").read_text())
        data = image.read_bytes()
        self.assertTrue(build.verify(stock.read_bytes(), base.read_bytes(), data, info)["passed"])
        for variant in ("F0", "nested"):
            with self.subTest(variant=variant):
                result, observer = audit.audit(kc.read_bytes(), data, info, variant)
                self.assertTrue(result["passed"], [k for k, v in result["checks"].items() if not v])
                if variant == "F0":
                    self.assertEqual(len(result["screen_rows"]), 40)
                    self.assertEqual(result["active_writes"], 72904)
                    self.assertEqual(result["pixel_writes"], 69120)
                    self.assertEqual(result["log_result"], (6, 103, 103, 0, sl.DONE))
                else:
                    self.assertEqual(observer.invalidations, [(0x813F764C, 0x902A2C68, 4, 0)])
                    self.assertEqual(result["screen_rows"], [])
