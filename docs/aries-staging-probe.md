# Aries relocated staging probe

This probe was tested once as a RAM-only image on the Mi 2S. It determines whether a small A32 stub can relocate from the ABOOT kernel address into the candidate physical staging range and return to the stock Android zImage while leaving an unambiguous code-generated marker.

The source is the read-only stock boot image from the installed ROM (SHA-256 `fd2ff865c1c5d781f417c2e8f1707d13992db1ded5ad20c67a7dd950d1ae64ff`). The new image is 6,934,528 bytes with SHA-256 `ca8a25b046d09967fab7508454e843dc92f3c593a7fa50df24676d9b079c162c`. It keeps the 2 KiB legacy header, page size, ramdisk, and original kernel bytes. The boot header itself does not contain `aries.probe=1`.

The 4 KiB first stage starts at the normal Aries kernel load address `0x80208000`, copies itself to candidate RAM at `0x81600000`, synchronizes and invalidates the instruction cache, then executes the relocated copy. The relocated code accepts a bounded legacy ATAG list, finds `ATAG_CMDLINE`, replaces the equal-length argument `user_debug=31` with `aries.probe=1`, and branches to the original zImage at physical address `0x80209000`. `r0`, `r1`, and `r2` remain unchanged for the Linux zImage handoff. The staging area is based on the live `/proc/iomem` map; the image does not load or enter the iOS kernelcache.

Expected positive result after a test boot on serial `433a63de`:

- `fastboot -s 433a63de boot` accepts the image;
- Android re-enumerates with serial and product still matching `433a63de` / `aries` / `MI 2S`;
- `/proc/cmdline` contains `aries.probe=1` and no longer contains `user_debug=31`;
- `getprop sys.boot_completed` reaches `1` on Linux `3.4.113-perf-gd0a163f`.

The marker was written by the relocated A32 code into the in-memory ATAG command line; it was not placed in the boot-image command-line field. Android booted with the marker, so the stub executed from `0x81600000`, changed the ATAG token, and chained to the original zImage. This verifies the tested staging address and handoff path; it does **not** verify the candidate iOS `virtBase` / `physBase`, an Aries Apple Device Tree, or entry into the iOS kernelcache. No flash or erase command was used.

Observed run: fastboot returned `Sending ... OKAY` and `Booting OKAY`. Android re-enumerated as serial `433a63de`, product `aries`, model `MI 2S`; kernel `3.4.113-perf-gd0a163f`; `sys.boot_completed=1`; boot ID `219720bb-4d5e-48ea-9d9b-27c549ff1ea4`. The post-boot command line contained `aries.probe=1` and did not contain `user_debug=31`. The exact serial-bound command and result log are in git-ignored `out/boot-probe/aries-staging-probe-v1.log`.

Local validation completed: ELF32 ARM assembly with no unresolved relocation sections, header/magic/size checks, ATAG token and absolute re-entry-target disassembly assertions, boot-image inspection, Python compilation, and all 11 unit tests. The generated image remains under git-ignored `out/boot-probe/aries-staging-probe-v1.img`.
