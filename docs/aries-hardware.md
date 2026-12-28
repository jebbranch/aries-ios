# Mi 2S / aries hardware bring-up references

The most useful public board reference found so far is [XKYMKXY/android_kernel_xiaomi_msm8960](https://github.com/XKYMKXY/android_kernel_xiaomi_msm8960/tree/lineage-18.1), a Linux 3.4.113 tree with Mi 2 / `aries` board files. It is Android/Linux code, not an iOS port; use it for hardware addresses and initialization order, then independently validate every register and assumption.

## Board facts

- [LineageOS `BoardConfig.mk`](https://github.com/LineageOS/android_device_xiaomi_aries/blob/cm-11.0/BoardConfig.mk): `TARGET_ARCH=arm`, `armv7-a-neon`, `CPU_VARIANT=krait`, kernel image base `0x80200000`, boot page size `2048`.
- The same board config overrides `BOARD_MKBOOTIMG_ARGS=--ramdisk_offset 0x02000000`; with legacy AOSP mkbootimg defaults this gives kernel address `0x80208000`, ramdisk address `0x82200000`, and tags address `0x80200100`.
- [`board-aries.c`](https://github.com/XKYMKXY/android_kernel_xiaomi_msm8960/blob/lineage-18.1/arch/arm/mach-msm/board-aries.c): the APQ8064 machine descriptor is named `MI 2`; it maps APQ8064 I/O and initializes GIC/MPM interrupt handling.
- [`msm_iomap-8960.h`](https://github.com/XKYMKXY/android_kernel_xiaomi_msm8960/blob/lineage-18.1/arch/arm/mach-msm/include/mach/msm_iomap-8960.h): Qualcomm GIC distributor `0x02000000`, CPU interface `0x02002000`, MSM timer `0x0200A000`, TMR0 `0x0208A000`.
- [`timer.c`](https://github.com/XKYMKXY/android_kernel_xiaomi_msm8960/blob/lineage-18.1/arch/arm/mach-msm/timer.c): the APQ8064 path configures DGT at 6.75 MHz and GPT at 32,768 Hz; timer PPIs are GIC PPI start +1 and +2.
- [`board-aries-storage.c`](https://github.com/XKYMKXY/android_kernel_xiaomi_msm8960/blob/lineage-18.1/arch/arm/mach-msm/board-aries-storage.c): SDCC1 is the internal non-removable eMMC path; SDCC3 is the external card path. APQ8064 exposes four SDCC controllers.

## Porting limits

This Android kernel uses board files and ATAG-derived memory banks, not a Mi 2S DTS. The `0x80000000` shared-RAM mapping is not the full DRAM map, and its `meminfo_init` constants are not proof of retail RAM layout. The local Mi 2S reports about 1.97 GiB visible RAM and has `boot`, `recovery`, `aboot`, and Qualcomm SBL partitions. Treat this source as a register map and bring-up reference, not a bootable image.

The device has a fastboot endpoint (product `MSM8960`), but the old ABOOT does not report lock-state variables and `fastboot boot` has not been tested. A RAM-only test image must use the confirmed Mi 2S serial `433a63de` explicitly.

`tools/aries_bootimg.py` now builds and inspects an Android boot image v0 container with the BoardConfig parameters above. The packaged kernel bytes must still be a real ARMv7 entry shim compatible with the bootloader handoff; a raw iPhone kernelcache is not an executable Linux `zImage`, and the builder does not transform it into one.

For reference, the Linux ARM `head.S` entry contract expects MMU/D-cache off and registers `r0=0`, `r1=machine number`, `r2=ATAGS/DTB`; that describes the Linux kernel entry, not a guarantee about this ABOOT's `fastboot boot` behavior. Source: [Linux 3.4.113 aries kernel `head.S`](https://github.com/XKYMKXY/android_kernel_xiaomi_msm8960/blob/lineage-18.1/arch/arm/kernel/head.S). The host builder output for a deterministic fixture was byte-for-byte identical to the workspace AOSP `mkbootimg.py` using base `0x80200000`, kernel offset `0x8000`, ramdisk offset `0x02000000`, tags offset `0x100`, and page size `2048`.
