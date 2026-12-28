# iPhone 5 iOS 10.3.4 kernelcache audit

Firmware source: Apple iPhone 5,1 IPSW 10.3.4, build `14G61`.

- IPSW size: `2,000,796,302` bytes
- IPSW SHA-256: `31b4e67cdeae511bd27ff8a2a285753f7ac9608b8d848e1dec68efc980108695`
- Kernel entry in `LC_UNIXTHREAD`: `0x80007084`
- First `__TEXT` segment: VM address `0x80001000`, size `0x003d1000`
- Mach-O: 32-bit ARM executable, `CPU_SUBTYPE_ARM_V7S`
- Kernel string: `Darwin Kernel Version 16.7.0 ... xnu-3789.70.16~21/RELEASE_ARM_S5L8950X`
- Kernelcache compression: IMG3 `ATAD` payload containing Apple `complzss`; decompressed Mach-O size `20,566,016` bytes
- Device tree: `N41AP`, `iPhone5,1`, model `iPhone5,1`

The kernelcache is therefore a concrete iOS 10 ARM32/v7s artifact, not a generic source build. Its Apple platform identity and S5L8950X board assumptions must be patched or bypassed for Mi 2S. The CPU subtype is a loader/ABI selection issue as well as an instruction-set question; Krait feature overlap is encouraging but does not prove all kernel code or privileged register accesses are safe.

## Static instruction audit

Using Xcode 15 `llvm-objdump` and Capstone 5, the Mach-O symbol table marked about 3,965 `__TEXT,__text` symbols; nearly all carry the Thumb marker. A symbol-bounded ARM/Thumb scan decoded about 1.08 million instructions and found 384 `UDIV` plus 45 `SDIV` instructions. Mi 2S reports `idiva`/`idivt`, so integer divide opcodes do not look like the main CPU obstacle. The count is a triage result because function boundaries are inferred from adjacent symbols and can include literal data.

The entry point is A32 at `0x80007084`. Its first instructions disable interrupts, invalidate cache state through `MCR p15, c7, c5, 0`, read SCTLR with `MRC p15, c1, c0, 0`, and set SCTLR bits. Around `0x8000735c`, it reads MIDR (`MRC p15, c0, c0, 0`), extracts a CPU/model field, and branches on values `0x20` and `0x30`. At `0x80007378` the code starts repeated reads/writes of implementation-defined `p15, c15` registers, for example `MRC p15, #3, r11, c15, c0, #3` followed by a write to the same register. Those CPU/platform-control operations are part of the Apple S5L8950X startup and are a concrete patch/shim boundary for Krait.

The scan does not prove the complete cache is Krait-compatible. Remaining work is to audit all A32/Thumb code and privileged-register assumptions, then replace or safely bypass Apple-specific cache/CPU startup before any boot attempt. Reproduce the local triage with:

```sh
python3 tools/audit_arm_kernelcache.py firmware/extracted/kernelcache.iphone5.macho
python3 tools/audit_arm_kernelcache.py firmware/extracted/kernelcache.iphone5.macho --window-address 0x80007378 --window-bytes 208
```

## Krait entry branch

The running Aries reports CPU implementer `0x51`, variant `0x1`, part `0x06f`, revision `0`. In the kernelcache entry, the MIDR is read at `0x8000735c`; the code clears MIDR bits `7:4` and `19:16`, rotates the value by 16, ORs it with the original, and masks to eight bits. For these CPU fields this yields selector `0x10` (variant in the high nibble, revision in the low nibble).

That statically selects the non-`0x20` path at `0x80007370`, then the `<0x30` branch at `0x80007388`. It executes the pair at `0x80007378`/`0x80007380` (`MRC/MCR p15, op1=3, c15, c0, opc2=3`), the pair at `0x800073c4`/`0x800073cc` (`MRC/MCR p15, op1=4, c15, c0, opc2=4`), and then the common c15 sequence from `0x800073d4` through `0x80007448`. The alternate selector-`0x20` setup at `0x80007394–0x800073c0` is skipped; the selector-`>=0x30` branch that skips the `0x800073c4` pair is also not taken for these reported Krait fields.

This narrows review to the executed Krait branch but does not make its private registers safe: APQ8064/Krait semantics for those `p15,c15` accesses remain unverified. Do not NOP them as a group without establishing which cache, SMP, coherency, or power-control behavior each operation supplies.

The extracted artifacts are kept under `firmware/extracted/` and ignored by the project. The original IPSW is also ignored; only its published checksum and audit metadata belong in project documentation.

## Guarded Krait patch candidate

For source SHA-256 `bbc90ec2bd9ce1cc43c6a98b47d39348d63443b5d6c22293f23a1f43bebe4b46`, `tools/patch_aries_kernelcache.py` checks the image identity, entry, and both instruction words before changing one word at `0x80007378` (file `0x6378`) from `0xee7fbf70` to `0xea000033` (`b 0x8000744c`). The destination is the original `ISB SY`. The result SHA-256 is `f33c5d5b54e185e1974a917fd5ee0cc86ccfa4f2e4c8b7696858196cb30f7866`. Disassembly and byte comparison verified the single replacement offline. This branch is only a Krait candidate for the observed selector; the original alternate `0x20` path still exists, and the cache-maintenance loops before the branch still use Swift geometry. This is not a boot image and does not establish that the generic continuation can run on Krait.
