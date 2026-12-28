# Prior ARM/XNU ports

## `darwin-on-arm/xnu`

Repository: <https://github.com/darwin-on-arm/xnu>

- Historical XNU source tree with ARMv6/ARMv7 and AArch64 build support. `config/MasterVersion` says `13.0.0`; the README says the maintainer no longer maintains the project.
- ARM machine targets include OMAP boards, `ARMPBA8`, and older Apple S5L boards. It also contains an APQ8060/MSM8960-related source file, but no Mi 2S/APQ8064 target or board configuration.
- Useful as generic ARMv7 kernel and old Qualcomm reference code. It is not a complete iOS port for Mi 2S.

Evidence: [README](https://github.com/darwin-on-arm/xnu/blob/master/README), [`machine_configuration`](https://github.com/darwin-on-arm/xnu/blob/master/machine_configuration), [`config/MasterVersion`](https://github.com/darwin-on-arm/xnu/blob/master/config/MasterVersion), [`pe_apq8060.c`](https://github.com/darwin-on-arm/xnu/blob/master/pexpert/arm/pe_apq8060.c).

## `Garysss123/xnu-hd2`

Repository: <https://github.com/Garysss123/xnu-hd2>

- Targets the HTC HD2/Leo, Qualcomm QSD8250/Scorpion, ARMv7 Thumb. It has board code for CPU, interrupts, timers, RAM mapping, SDCC storage, display scanout and touch.
- The README does not identify a precise XNU tag or iOS release. `SOURCE-AUDIT.md` explicitly says the audit checks source completeness only; it does not compile the tree or establish a hardware boot.
- Useful as a Qualcomm ARMv7 platform-code reference. Mi 2S uses APQ8064T/Krait and needs its own board setup and drivers; the Leo files are not drop-in code.

Evidence: [README](https://github.com/Garysss123/xnu-hd2/blob/xnu/hd2-source/README.md), [source audit](https://github.com/Garysss123/xnu-hd2/blob/xnu/hd2-source/SOURCE-AUDIT.md), [Leo platform code](https://github.com/Garysss123/xnu-hd2/blob/xnu/hd2-source/xnu/pexpert/arm/pe_qsd8250_leo.c), [Leo timer](https://github.com/Garysss123/xnu-hd2/blob/xnu/hd2-source/xnu/pexpert/arm/leo_qsd8250_timer.c).

## `square3ang/m0xnu`

Repository: <https://github.com/square3ang/m0xnu>

- Targets Samsung Galaxy S3 3G / SHW-M440S with Exynos 4412/Cortex-A9. The README reports iOS 9.3.5 (`iPhone4,1`, build `13G36`) reaching SpringBoard/Safari on SHW-M440S; GT-I9300 is listed as untested.
- It uses the original iPhone 4S 32-bit ARM kernelcache and root filesystem supplied by the user, patches the kernelcache with `tools/mkxnu.py`, and injects an Exynos-specific shim. This is the closest demonstrated method for keeping an iOS kernel/userland pair while adapting to non-Apple hardware.
- Its installation guide flashes `boot`, `CACHE`, `SYSTEM`, and `USERDATA` on the Samsung. Those images and commands are specific to the Exynos board and must not be used on Mi 2S.

Evidence: [README](https://github.com/square3ang/m0xnu/blob/main/README.md), [installation guide](https://github.com/square3ang/m0xnu/blob/main/docs/INSTALL.md), [kernelcache patcher](https://github.com/square3ang/m0xnu/blob/main/tools/mkxnu.py).

## Route for Mi 2S

Prefer an `m0xnu`-style port: pair an iPhone 5 iOS 10 kernelcache/root filesystem with a new Mi 2S/APQ8064 board shim and kernel patches. Keep `darwin-on-arm/xnu` and `xnu-hd2` as source references for ARM and Qualcomm platform work.

The iPhone 5 kernelcache's ARMv7s subtype is not an automatic CPU-level rejection. The Mi 2S reports `idiva`, `idivt`, `vfpv4`, and `neon` in `/proc/cpuinfo`. A local Apple Clang 15 probe emitted `SDIV` for both `armv7s-apple-ios10` and `armv7-unknown-linux-gnueabihf -mcpu=krait`; a generic Cortex-A9/ARMv7 iOS target lowered division to a helper call. This confirms feature overlap for the probe, not full kernel compatibility. The exact iPhone 5 kernelcache still needs an instruction/CP15 audit, and its Apple SoC startup, device tree, interrupt/timer, storage and peripherals need Mi 2S replacements.

Apple's XNU source labels the `ARM_V7S` subtype as Swift-specific and has separate Mach-O slice-ranking logic. The subtype affects loader selection; it does not by itself prove that Krait cannot execute the code. Krait's reported IDIV/VFPv4/NEON overlap is encouraging, but the exact kernelcache must be disassembled and its CP15/privileged-register use checked before treating it as runnable.

First milestones:

1. Inspect an iPhone 5 iOS 10 kernelcache's architecture, entry, segments and patchable early-boot interfaces.
2. Audit its ARMv7s opcodes and privileged-register assumptions against the Mi 2S Krait features.
3. Build a Mi 2S shim for APQ8064 memory/interrupt/timer and a RAM-only Android boot image.
4. Test only with `fastboot -s 433a63de boot ...` after confirming the exact fastboot serial; do not write a partition during bring-up.
5. Add storage/display/touch support, then start the iOS 10 rootfs/userland compatibility work.

The Mi 2S fastboot interface exists, but `fastboot boot` support and lock state are still unconfirmed. The iOS 10 kernelcache's ARMv7s/Krait compatibility also remains unproven.
