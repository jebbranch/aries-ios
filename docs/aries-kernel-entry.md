# iPhone 5 kernel entry contract on Aries

This is a static audit of the locally extracted iPhone 5,1 iOS 10.3.4 kernelcache. It does not claim that the kernel has been loaded or run on Mi 2S. Source artifact: `firmware/extracted/kernelcache.iphone5.macho`, SHA-256 `bbc90ec2bd9ce1cc43c6a98b47d39348d63443b5d6c22293f23a1f43bebe4b46`.

## Entry and argument pointer

The Mach-O is ARM V7S with entry address `0x80007084` and file offset `0x6084`. The entry is A32 code. It immediately sets `r1` to zero, disables IRQ/FIQ, invalidates instruction cache state, and enables instruction cache and branch prediction. It then dereferences `r0`:

| Address | Instruction | Observed use |
| --- | --- | --- |
| `0x800070b4` | `ldr r8, [r0, #8]` | reads the word at offset `0x08` |
| `0x800070b8` | `ldr sb, [r0, #4]` | reads the word at offset `0x04` |
| `0x800070bc` | `ldr sl, [r0, #0xc]` | reads the word at offset `0x0c` |
| `0x80007184` | `ldr r4, [r0, #0x10]` | reads the word at offset `0x10`; the result becomes the initial translation-table base |

The matching 32-bit ARM `boot_args` declaration in the local `xnu-4903.270.47` reference tree names these offsets `virtBase` (`0x04`), `physBase` (`0x08`), `memSize` (`0x0c`), and `topOfKernelData` (`0x10`). Its ARM `_start` comment also says `r0` carries the physical boot-args pointer and `r1` is set to zero. Those sources corroborate the iOS 10 entry's observed offsets; they are a later XNU version, so they do not prove the complete iOS 10.3.4 structure, revision values, or fields after offset `0x10`.

This is enough to reject direct Android Linux handoff: the Linux 3.4 ARM entry contract supplies `r0=0`, `r1=machine id`, and `r2=ATAGS/DTB`, while this iOS entry dereferences `r0` as a structure. A future shim must construct a valid boot-args block and pass its address in `r0`; it must not forward Linux's entry registers unchanged. The complete boot-args layout, a valid Aries memory map, and the translation-table workspace are still unresolved.

## Apple CPU setup boundary

The entry reads MIDR at `0x8000735c` and branches on its decoded field at `0x80007370`/`0x80007388`. The first implementation-defined `p15,c15` access occurs at `0x80007378`; the alternate `0x20` path begins similar accesses at `0x80007394`. Subsequent reads/writes continue through `0x80007448`, followed by more generic CP15 setup. This is not a single removable instruction: each branch must be understood and replaced or bypassed without losing required cache, MMU, or exception setup.

Do not infer that a MIDR comparison will select a Krait-safe path. The exact branch outcomes on the Mi 2S and the meaning of these Apple system-register operations on APQ8064 have not been device-tested. No kernelcache byte has been patched yet.

## Load overlap and staging blocker

The kernelcache declares `__TEXT` at `0x80001000` with size `0x003d1000`, `__DATA` at `0x803d2000` with size `0x00085000`, and `__PRELINK_TEXT` at `0x804b5000` with size `0x00e8d000`. `__PRELINK_INFO` ends at `0x813f4000`; the complete loadable VM span therefore reaches from `0x80001000` through `0x813f3fff`.

The known Aries Android boot header loads the kernel payload at `0x80208000`, inside the iPhone kernelcache's `__TEXT` range. A shim that copies the iOS image to its linked addresses while still executing from that Android kernel address would overwrite itself. The existing RAM-disk address `0x82200000` lies above the kernelcache span and has been loaded successfully by ABOOT for the stock positive control. This establishes an observed source location for boot data, but it does **not** prove what memory beyond the loaded ramdisk is free or reserved on this retail device. The shim's relocation destination, scratch space, boot-args address, and page-table workspace must wait for a verified physical RAM/carveout map.

The normal ADB shell was verified as UID 2000 on serial `433a63de`, product `aries`, model `MI 2S`. It reports 1,957,816 kB in `/proc/meminfo`, but `/proc/iomem` returns `Permission denied`. `/sbin/su` resolves to the Magisk binary, yet the one-shot read-only `su -c id` request also returned `Permission denied`; the session was not elevated and adbd was not restarted as root. Therefore the physical RAM/carveout map remains unknown from this running system.

If device-side interactive authorization is unavailable, the next evidence must come from a user-approved one-shot `su -c 'cat /proc/iomem'` invocation on the phone, or from an independently verified boot-time memory log/configuration for this exact ROM. Do not enable persistent root access for adbd, change device settings, or reboot into a different recovery merely to guess at an address. Even a complete RAM map is not sufficient by itself: accept a staging range only after it also excludes overlap with the kernelcache, ramdisk, reserved regions, boot-args, and page-table workspace.

## Reproduction

Validate the local Mach-O identity and segment metadata:

```sh
python3 tools/inspect_kernelcache.py firmware/extracted/kernelcache.iphone5.macho \
  --expect-subtype 11 --expect-entry 0x80007084
```

Review the early A32 entry and CP15 window with Capstone:

```sh
python3 tools/audit_arm_kernelcache.py firmware/extracted/kernelcache.iphone5.macho \
  --window-address 0x80007084 --window-bytes 1024
```

`tools/audit_arm_kernelcache.py` also reports a broad symbol-range census. Treat that census as triage; the entry window and listed instructions above were reviewed separately.
