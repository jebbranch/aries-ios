# Aries RAM boot probe

This was a temporary boot test on the Mi 2S only. Every device command was bound to fastboot serial `433a63de`; its fastboot product was `MSM8960`, and Android reported serial `433a63de`, product `aries`, model `MI 2S` before and after the test.

The read-only copy of the installed Android boot partition was 31,457,280 bytes with SHA-256 `6d5d494db6867192f731f7fa94b148bc3b44a93cced7e7480c8ca68bd5b447da`. Its v0 header specified page size `2048`, kernel load `0x80208000`, ramdisk load `0x82200000`, and tags address `0x80200100`. The kernel section is 5,173,552 bytes and the ramdisk is 1,751,492 bytes. The sections and alignment bytes end at 6,930,432; the rest of the block partition is zero padding.

`tools/aries_chainprobe.py` compiled a standalone A32 prefix with Apple Clang for `armv7-none-eabi -mcpu=krait -marm`. Its first eight instructions are register-preserving `MOV r0,r0`; the next is `B` to offset `0x1000`, where the unmodified, position-independent stock zImage begins. The 4 KiB prefix makes no memory or MMIO accesses and uses no stack. Its 32-bit branch instruction is `0xea0003f6`; assembly and layout validation reject relocations or any unexpected code. The wrapped boot image is 6,934,528 bytes, loads at `0x80208000`, and chains to the original zImage at `0x80209000`.

The original 5,173,552 kernel bytes, 1,751,492 ramdisk bytes, and all section padding were byte-for-byte retained. The boot image ID was recomputed and checked against the sections. The legacy command line preserves its original arguments and adds `aries.ram_probe=a32-chain-v1`.

| Image | SHA-256 | Result |
| --- | --- | --- |
| Stock boot sections repacked to their exact end, 6,930,432 bytes | `fd2ff865c1c5d781f417c2e8f1707d13992db1ded5ad20c67a7dd950d1ae64ff` | `fastboot -s 433a63de boot` returned `Sending OKAY`, `Booting OKAY`; Android 7.1.2 reached `sys.boot_completed=1` |
| A32 chain probe, 6,934,528 bytes | `0ae7054eb9018b0c0d8fa5e08b885128c274b7b6d47ab8d6548f3f806cfe4f0f` | Same Android kernel reached `sys.boot_completed=1`; `/proc/cmdline` contained the probe marker |

Probe boot evidence: boot ID `f7de0c38-c1f1-46b1-8638-21a8528ba809`, kernel `3.4.113-perf-gd0a163f`, and serials in Android and `ro.boot.serialno` both matched `433a63de`. The files `out/boot-probe/` are git-ignored and remain local.

This establishes that the current ABOOT accepts this standard RAM boot-image shape and that a small ARMv7 prefix can chain through the installed ROM's Linux zImage entry into a complete Android boot. The command-line marker is an input marker carried by the boot header; it is not emitted by the probe itself, so it does not independently report a register or timing observation at the probe instruction. The result says nothing yet about entering or adapting the iPhone 5 kernelcache, iOS `boot_args`, hardware drivers, root filesystem, or iOS userland. Two RAM boot attempts were made in total (one stock positive control and one chain probe); no fastboot flash or erase was issued.
