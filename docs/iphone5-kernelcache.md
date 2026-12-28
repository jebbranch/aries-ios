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

The extracted artifacts are kept under `firmware/extracted/` and ignored by the project. The original IPSW is also ignored; only its published checksum and audit metadata belong in project documentation.
