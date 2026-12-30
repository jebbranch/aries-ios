"""Actual rf1 controller/observer bytes with explicit system-register inputs."""
from pathlib import Path
import struct
import sys
import unittest

from capstone import Cs, CS_ARCH_ARM, CS_MODE_ARM
from unicorn import (Uc, UC_ARCH_ARM, UC_MODE_ARM, UC_HOOK_CODE, UC_HOOK_MEM_WRITE,
                     UC_PROT_READ, UC_PROT_EXEC)
from unicorn import arm_const as arm

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"tools"))
from test_xnu_exception import clang_path
from build_kernel_entry_probe import assemble
from patch_aries_kernelcache import a32_branch
import audit_xnu_printf_readiness as audit
import build_printf_readiness_probe as build
import fiq_window as fw
import printf_readiness as rd
import printf_log as plog
import vm_bootstrap as vm


class ControllerFixture:
    """A32 controller execution; MRC/VMRS have explicit documented inputs."""
    SP, THREAD, RETURN = 0x803E1F00, 0x804090F0, 0x82001000

    def __init__(self,page,error=0,cpsr=0xA0000193):
        self.uc = u = Uc(UC_ARCH_ARM,UC_MODE_ARM)
        u.mem_map(0x80000000,0x3000000)
        u.mem_map(0x902A2000,0x1000)
        u.mem_write(rd.VA,page)
        self.inputs = {"cpsr":cpsr,"mpidr":0x80000000,"thread":self.THREAD,
                       "tcount":0,"pcount":0,"oscount":0,"lock":0,
                       "cb0":0xF000F8DF,"cb1":0x813F8100,"fpexc":0x40000000,
                       "vm1":0,"vmstate":8,"pc":0x800D8710,"dgtstate":6,"dgtstatus":0,
                       "entry_sp":self.SP,"frame_arg":self.SP,"frame_cpsr":0x600001D3}
        mutations = {1:("cpsr",0x600001D3),2:("mpidr",0x80000001),
                     3:("frame_arg",self.SP+8),4:("entry_sp",self.SP+4),
                     5:("entry_sp",0x80004000),6:("entry_sp",0x82FFE008),
                     7:("frame_cpsr",0x600001B3),8:("vm1",1),9:("vmstate",7),
                     10:("pc",0x800D8714),11:("dgtstate",5),12:("dgtstatus",1),
                     13:("thread",self.THREAD|1),14:("thread",0),15:("thread",0x83000000),
                     16:("tcount",1),17:("pcount",1),18:("oscount",1),19:("lock",1),
                     20:("cb0",0xF000F8DE),21:("cb1",0x813F8104),22:("fpexc",0)}
        if error:
            name,value = mutations[error]
            self.inputs[name] = value
            if name == "entry_sp":
                self.inputs["frame_arg"] = value
        for name,address in audit.MEMORY_INPUTS.items():
            self.put(address,self.inputs[name])
        self.put(self.THREAD+0x5A0,self.inputs["tcount"])
        self.put(self.inputs["frame_arg"],self.inputs["frame_cpsr"])
        u.reg_write(arm.UC_ARM_REG_CPSR,self.inputs["cpsr"])
        for i in range(13):
            u.reg_write(getattr(arm,f"UC_ARM_REG_R{i}"),self.inputs["frame_arg"] if i == 0 else 0x12345600+i)
        u.reg_write(arm.UC_ARM_REG_SP,self.inputs["entry_sp"])
        u.reg_write(arm.UC_ARM_REG_LR,self.RETURN)
        u.reg_write(arm.UC_ARM_REG_C1_C0_2,0xF << 20)
        u.reg_write(arm.UC_ARM_REG_FPEXC,0x40000000)
        u.reg_write(arm.UC_ARM_REG_FPSCR,0x12340000)
        for i in range(32):
            u.reg_write(getattr(arm,f"UC_ARM_REG_D{i}"),0x12340000AABB0000+i)
        self.before = audit.context(u,rd.ENTRY)
        self.writes,self.trace,self.reads = [],[],[]
        self.stopped = False
        u.hook_add(UC_HOOK_CODE,self._code)
        u.hook_add(UC_HOOK_MEM_WRITE,lambda m,a,p,s,v,d:self.writes.append((p,s,v)))

    def put(self,address,value):
        self.uc.mem_write(address,struct.pack("<I",value))

    def _code(self,m,pc,size,data):
        self.trace.append(pc)
        if pc == self.RETURN:
            self.stopped = True
            m.emu_stop()
        for address,name,_,_ in audit.SPECIAL_READS:
            if pc == address:
                self.reads.append(name)
                m.reg_write(arm.UC_ARM_REG_R8,self.inputs[name])
                m.reg_write(arm.UC_ARM_REG_PC,pc+4)

    def run(self):
        self.uc.emu_start(rd.ENTRY,0,count=1000)
        return rd.decode(bytes(self.uc.mem_read(rd.STATE,rd.RECORD_SIZE)))

    def stack_writes(self):
        return [(self.before["sp"]-56+i*4,4,v) for i,v in enumerate(self.before["gprs"]+[self.before["lr"]])]+[
            (self.before["sp"]-64,4,self.before["cpsr_api_raw"]),(self.before["sp"]-60,4,self.before["lr"])]


class WindowFixture:
    """Final local VM/controller/vector/report bytes; no original arm_init."""
    SP = 0x803E1F00

    def __init__(self,pages):
        vm_page,old_controller,code,templates,vectors = pages
        self.details = build.observer_manifest(code,templates)
        self.uc = u = Uc(UC_ARCH_ARM,UC_MODE_ARM)
        u.mem_map(0x80000000,0x3000000)
        for address,data in ((vm.VA,vm_page),(plog.VA,old_controller),(fw.VA,code),(rd.VA,templates)):
            u.mem_write(address,data)
            u.mem_protect(address,0x1000,UC_PROT_READ|UC_PROT_EXEC)
        u.mem_map(0xFFFF0000,0x1000)
        u.mem_write(0xFFFF0000,vectors)
        u.mem_protect(0xFFFF0000,0x1000,UC_PROT_READ|UC_PROT_EXEC)
        u.mem_map(0x90000000,0x300000)
        u.mem_write(0x90000000,b"\xA7"*0x300000)
        for address in (0x05100000,0x04700000):
            u.mem_map(address,0x1000)
        for name,address in audit.MEMORY_INPUTS.items():
            self.put(address,{"vmstate":8,"pc":0x800D8710,"dgtstate":6,
                              "cb0":0xF000F8DF,"cb1":0x813F8100}.get(name,0))
        self.put(ControllerFixture.THREAD+0x5A0,0)
        u.reg_write(arm.UC_ARM_REG_CPSR,0x60000193)
        u.reg_write(arm.UC_ARM_REG_SP,self.SP)
        u.reg_write(arm.UC_ARM_REG_LR,0xDEADBEE0)
        for i in range(13):
            u.reg_write(getattr(arm,f"UC_ARM_REG_R{i}"),0x12340000+i)
        u.reg_write(arm.UC_ARM_REG_C1_C0_2,0xF << 20)
        u.reg_write(arm.UC_ARM_REG_FPEXC,0x40000000)
        # The VM frame already exists when START is reached.
        self.put(self.SP,0x600001D3)
        self.trace,self.writes,self.draws = [],[],[]
        self.stop_before = None
        u.hook_add(UC_HOOK_CODE,self._code)
        u.hook_add(UC_HOOK_MEM_WRITE,lambda m,a,p,s,v,d:self.writes.append((m.reg_read(arm.UC_ARM_REG_PC),p,s,v)))

    def put(self,address,value):
        self.uc.mem_write(address,struct.pack("<I",value))

    def _code(self,m,pc,size,data):
        self.trace.append(pc)
        if pc in {fw.VA+o for o in self.details["delay_offsets"]}:
            m.reg_write(arm.UC_ARM_REG_R3,1)
        for address,name,_,_ in audit.SPECIAL_READS:
            if pc == address:
                m.reg_write(arm.UC_ARM_REG_R8,{"mpidr":0x80000000,"thread":ControllerFixture.THREAD,"fpexc":0x40000000}[name])
                m.reg_write(arm.UC_ARM_REG_PC,pc+4)
        if pc == fw.DRAW_LINE:
            self.draws.append(bytes(m.mem_read(m.reg_read(arm.UC_ARM_REG_R0),32)))
        if pc in (fw.HALT,self.stop_before):
            m.emu_stop()

    def run(self,pc=fw.START,stop_before=None):
        self.stop_before = stop_before
        # Exercise all 32 draws. Exhausting the instruction budget is not a halt.
        self.uc.emu_start(pc,0,count=3_000_000)
        expected_pc = fw.HALT if stop_before is None else stop_before
        if self.uc.reg_read(arm.UC_ARM_REG_PC) != expected_pc:
            raise AssertionError(f"rf1 did not reach {expected_pc:#x}")
        return fw.decode(bytes(self.uc.mem_read(fw.RECORD,64)))

    def enter_fiq(self,saved=0x60000193):
        self.uc.reg_write(arm.UC_ARM_REG_CPSR,(saved&~0x3F)|0x11)
        self.uc.reg_write(arm.UC_ARM_REG_SPSR,saved)
        self.uc.reg_write(arm.UC_ARM_REG_LR,fw.RESUME+4)
        self.uc.reg_write(arm.UC_ARM_REG_SP,0x76543000)
        self.trace.clear(); self.writes.clear(); self.draws.clear()


class PrintfReadinessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        compiler = clang_path()
        if not compiler:
            raise unittest.SkipTest("Clang is not installed")
        cls.page = rd.build(compiler)
        cls.meta = rd.manifest(cls.page)
        code,templates = build.observer_pages(compiler)
        definitions = {"XNU_PRINTF_LOG":1,"XNU_PRINTF_ENTRY_DIAGNOSTICS":1,"XNU_PRINTF_SCTLR_DIAGNOSTICS":1,
                       "XNU_SHIM_CODE_END":0x813FA000,"XNU_SHIM_RESERVED_BYTES":0x8000}
        vm_page = bytearray(assemble(compiler,definitions,vm.SOURCE,section=vm.SECTION))
        old = bytearray(assemble(compiler,definitions,plog.SOURCE,section=plog.SECTION))
        for address,target in ((fw.START,fw.ARM_WINDOW),(fw.END,fw.FINISH_WINDOW)):
            struct.pack_into("<I",vm_page,address-vm.VA,a32_branch(address,target))
        if vm_page[build.DISPATCH-vm.VA:build.DISPATCH-vm.VA+4] != build.DISPATCH_BEFORE:
            raise AssertionError("VM dispatch preimage changed")
        vm_page[build.DISPATCH-vm.VA:build.DISPATCH-vm.VA+4] = build.DISPATCH_AFTER
        struct.pack_into("<I",old,0x3C,a32_branch(plog.VA+0x3C,fw.F1_SKIP))
        vectors = bytearray(assemble(compiler,{"XNU_DGT_PROVIDER":1,"XNU_EXCEPTION_REGISTERS":1},
                                   ROOT/"shim/aries_xnu_exception_report.S",section=b".text.aries_xnu_exception"))
        struct.pack_into("<I",vectors,0x1C,a32_branch(0xFFFF001C,0xFFFF01C0))
        vectors[0x1C0:0x1C8] = bytes.fromhex("04f01fe5")+struct.pack("<I",fw.ENTRY)
        cls.pages = (bytes(vm_page),bytes(old),code,templates,bytes(vectors))

    def test_positive_reads_actual_controller_preserves_all_context_and_exact_writes(self):
        for cpsr in (0xA0000193,0x60000093,0x20000193):
            with self.subTest(cpsr=hex(cpsr)):
                f = ControllerFixture(self.page,cpsr=cpsr)
                state = f.run()
                expected = audit.expected_state(f.inputs,0,self.meta)
                self.assertTrue(f.stopped)
                self.assertEqual(state,expected)
                self.assertEqual(audit.comparable(f.before),audit.comparable(audit.context(f.uc,f.RETURN)))
                self.assertEqual(f.writes,f.stack_writes()+audit.expected_data_writes(expected,0))
                self.assertEqual(f.reads,["mpidr","thread","fpexc"])

    def test_all_22_first_rejections_store_full_raw_inputs_and_leave_later_sentinels(self):
        for error in range(1,23):
            with self.subTest(error=error,name=self.meta["errors"][error]["name"]):
                f = ControllerFixture(self.page,error)
                actual = f.run()
                expected = audit.expected_state(f.inputs,error,self.meta)
                self.assertTrue(f.stopped)
                self.assertEqual(actual,expected)
                self.assertEqual(actual["done"],0)
                self.assertEqual(audit.comparable(f.before),audit.comparable(audit.context(f.uc,f.RETURN)))
                self.assertEqual(f.writes,f.stack_writes()+audit.expected_data_writes(expected,error))
                self.assertIn(int(self.meta["errors"][error]["branch_pc"],16),f.trace)

    def test_a_done_cookie_does_not_replace_snapshot_and_precise_write_checks(self):
        page = bytearray(self.page)
        instructions = Cs(CS_ARCH_ARM,CS_MODE_ARM).disasm(page[0x800:0x800+self.meta["body_size"]],rd.ENTRY)
        store = next(i for i in instructions if (i.mnemonic,i.op_str) == ("str","r8, [r4, #0x1c]"))
        page[store.address-rd.VA:store.address-rd.VA+4] = bytes.fromhex("0000a0e1")
        f = ControllerFixture(bytes(page))
        state = f.run()
        self.assertEqual((state["error"],state["done"],state["cb0"]),(0,rd.DONE,rd.UNKNOWN))
        expected = audit.expected_state(f.inputs,0,self.meta)
        self.assertNotEqual(state,expected)
        self.assertNotEqual(f.writes,f.stack_writes()+audit.expected_data_writes(expected,0))

    def test_manifest_rejects_missing_abi_marker_or_reserved_prefix(self):
        for offset in (0,0xE80,0xEC0):
            with self.subTest(offset=hex(offset)):
                page = bytearray(self.page)
                page[offset] ^= 1
                with self.assertRaises(ValueError):
                    rd.manifest(bytes(page))
        with self.assertRaises(ValueError):
            rd.decode(bytes(rd.RECORD_SIZE-4))

    def test_controller_contains_no_call_or_cp_write_and_exact_read_whitelist(self):
        code = list(Cs(CS_ARCH_ARM,CS_MODE_ARM).disasm(self.page[0x800:0x800+self.meta["body_size"]],rd.ENTRY))
        self.assertEqual(sum(i.size for i in code),self.meta["body_size"])
        self.assertFalse(any(i.mnemonic in ("bl","blx","mcr","mcrr") for i in code))
        self.assertEqual([(i.address,i.mnemonic,i.op_str) for i in code if i.mnemonic in ("mrc","vmrs")],
                         [(pc,mnemonic,operands) for pc,_,mnemonic,operands in audit.SPECIAL_READS])

    def test_local_window_runs_new_controller_and_32_rows_with_old_guard_unchanged(self):
        f = WindowFixture(self.pages)
        state = f.run()
        ready = rd.decode(bytes(f.uc.mem_read(rd.STATE,rd.RECORD_SIZE)))
        self.assertEqual((state["state"],state["commit"],state["error"]),(4,fw.RETURNED,0))
        self.assertEqual((ready["error"],ready["done"]),(0,rd.DONE))
        self.assertIn(rd.ENTRY,f.trace)
        self.assertNotIn(plog.ENTRY,f.trace)
        self.assertEqual(len(f.draws),32)
        self.assertEqual(f.draws[0],b"RF1 RETURN".ljust(31)+b"\0")
        self.assertEqual(bytes(f.uc.mem_read(fw.GUARD,12)),fw.GUARD_BYTES)
        # The only user of these pointers is the observer; no callable logger
        # backend claim follows from the callback words being equal.
        self.assertEqual(ready["cb1"],0x813F8100)

    def test_unarmed_entry_performs_no_writes_calls_or_stack_access(self):
        f = WindowFixture(self.pages)
        before = bytes(f.uc.mem_read(fw.RECORD,160))
        f.enter_fiq()
        state = f.run(0xFFFF001C)
        self.assertFalse(f.writes)
        self.assertFalse(f.draws)
        self.assertNotIn(rd.ENTRY,f.trace)
        self.assertEqual(bytes(f.uc.mem_read(fw.RECORD,160)),before)
        self.assertEqual(state,fw.decode(before[:64]))

    def test_saved_fiq_rejects_before_shared_renderer_stack_or_controller(self):
        f = WindowFixture(self.pages)
        f.run(stop_before=fw.RESUME)
        before = bytes(f.uc.mem_read(fw.BUFFER,96))
        f.enter_fiq(saved=0x60000191)
        state = f.run(0xFFFF001C)
        self.assertEqual((state["state"],state["commit"],state["error"]),(3,0,1))
        self.assertEqual(f.uc.reg_read(arm.UC_ARM_REG_SP),0x76543000)
        self.assertFalse(f.draws)
        self.assertNotIn(rd.ENTRY,f.trace)
        self.assertNotIn(fw.FORMAT_HEX8,f.trace)
        self.assertEqual(bytes(f.uc.mem_read(fw.BUFFER,96)),before)
        self.assertEqual({a for _,a,_,_ in f.writes if fw.RECORD <= a < fw.STACK_TOP},
                         {fw.RECORD+4,fw.RECORD+8,fw.RECORD+0x30})


if __name__ == "__main__":
    unittest.main()
