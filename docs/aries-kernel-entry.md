# iPhone 5 kernel entry contract on Aries

This is the static entry/layout audit for the locally extracted iPhone 5,1 iOS 10.3.4 kernelcache, updated with the Mi 2S v3 A32 entry/initial-page-table result and the later v3 post-MMU `mm1` checkpoint. It does not claim normal XNU initialization or Thumb `arm_init` execution. Source artifact: `firmware/extracted/kernelcache.iphone5.macho`, SHA-256 `bbc90ec2bd9ce1cc43c6a98b47d39348d63443b5d6c22293f23a1f43bebe4b46`; device evidence is in [aries-xnu-entry-probe.md](aries-xnu-entry-probe.md) and [aries-xnu-mmu-probe.md](aries-xnu-mmu-probe.md).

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

On the `LC_UNIXTHREAD` entry flow, the code reads MIDR at `0x8000735c` and branches on its decoded field at `0x80007370`/`0x80007388`. Its first implementation-defined `p15,c15` access occurs at `0x80007378`; the alternate `0x20` path begins similar accesses at `0x80007394`. Subsequent reads/writes continue through `0x80007448`, followed by more generic CP15 setup. Whole-kernel candidates are separately classified in [docs/aries-p15-audit.md](aries-p15-audit.md).

Do not infer that a MIDR comparison will select a Krait-safe path. The exact branch outcomes on the Mi 2S and the meaning of these Apple system-register operations on APQ8064 have not been device-tested. `tools/patch_aries_kernelcache.py` produces a local CPU compatibility candidate only; see [the guarded Krait patch](iphone5-kernelcache.md#guarded-krait-patch-candidate).

## Load overlap and staging blocker

The kernelcache declares `__TEXT` at `0x80001000` with size `0x003d1000`, `__DATA` at `0x803d2000` with size `0x00085000`, and `__PRELINK_TEXT` at `0x804b5000` with size `0x00e8d000`. `__PRELINK_INFO` ends at `0x813f4000`; the complete loadable VM span therefore reaches from `0x80001000` through `0x813f3fff`.

The known Aries Android boot header loads the kernel payload at `0x80208000`, inside the iPhone kernelcache's `__TEXT` range. A shim that copies the iOS image to its linked addresses while still executing from that Android kernel address would overwrite itself. The existing RAM-disk address `0x82200000` lies above the kernelcache span. v3's 26,099,712-byte carrier ran far enough to copy the flat kernelcache payload, construct page tables at `0x85400000`, emit `aries.xnu=pt1`, and return to Android. This validates those tested intervals; it is not a complete ABOOT reservation map.

The normal ADB shell is UID 2000. With one-shot user-authorized Magisk `su` on serial `433a63de`, model `MI 2S`, product `aries`, the command `adb -s 433a63de shell "su -c 'id; cat /proc/iomem'"` ran as UID 0 and returned the live kernel memory resource map. This was the same completed Android boot as probe boot ID `f7de0c38-c1f1-46b1-8638-21a8528ba809`. The first combined attempt did not preserve the remote shell quotes: only `id` ran under `su`, while later semicolon-separated commands ran unprivileged. No `adb root`, reboot, settings change, or device write was performed.

The current Android kernel reports these physical `System RAM` ranges:

| Start | Inclusive end | Size |
| --- | --- | ---: |
| `0x80200000` | `0x88dfffff` | 140 MiB |
| `0x89000000` | `0x8d9fffff` | 74 MiB |
| `0x8ec00000` | `0x8effffff` | 4 MiB |
| `0x8f700000` | `0x8fdfffff` | 7 MiB |
| `0x8ff00000` | `0x9fdfffff` | 255 MiB |
| `0xa0000000` | `0xa57fffff` | 88 MiB |
| `0xa5900000` | `0xfe9fefff` | about 1,425 MiB |

Named children include current Android kernel code `0x80208000–0x810899e3`, kernel data `0x8121a000–0x81adf1c3`, and `rmtfs` `0x8ff00000–0x8ff3ffff`. The boot log also identifies fixed ION/CMA reservations at `0x9fe00000–0x9fffffff`, `0xa0000000–0xa57fffff`, and `0xa5800000–0xa58fffff`, plus other heaps in higher RAM. These are runtime Linux resource reports, not an iBoot reservation list.

The Mach-O segment addresses above are **virtual addresses**. They cannot be used as direct physical load addresses here: the first `System RAM` range starts at `0x80200000`, while the linked `__TEXT` starts at VM `0x80001000`. The initially suggested pair `virtBase=0x80000000`, `physBase=0x80200000` is now rejected: the virtual linear map overwrites the physical-PC identity section before the MMU is enabled. This follows from the exact iOS 10.3.4 instruction order, not a device boot.

The prior slide left a 12 MiB staging envelope below the stock ramdisk; its first 4 KiB was tested by the RAM-only Android probe. The v3 carrier separately exercised the kernel source through `0x81aec000`, destination `[0x84001000,0x853f4000)`, and page-table area `[0x85400000,0x8540a000)` with a code-generated marker and Android return. Physical RAM membership is backed by `/proc/iomem`; regions beyond those tested intervals are not established free of ABOOT reservations.

The iOS 10 entry itself gives a concrete minimum for its first page-table workspace. At `0x800071a8–0x800071c0`, it computes a zero count of `0x2800` words, or `0xa000` bytes, starting at `boot_args.topOfKernelData`; the later high-vector setup uses the tenth 4 KiB page at `topOfKernelData + 0x9000`. This agrees with the later ARM XNU `start.s` comments describing eight table pages plus two PTE pages. The diagnostic layout reserves those `0xa000` bytes at `0x85400000`; see [the checkpoint map](aries-xnu-entry-probe.md). This is not yet a full iOS memory map or proof of ABOOT reservations.

## Apple Device Tree dependency

The exact iOS 10 kernelcache contains the strings `device-tree`, `target-type`, `model`, `/chosen/memory-map`, `arm-io`, `device_type`, `ranges`, `state`, `timebase-frequency`, `bus-frequency`, `memory-frequency`, `peripheral-frequency`, and `clock-frequency`. Strings alone do not establish every active lookup, but they agree with the later ARM XNU reference implementation: [`pe_init.c`](https://github.com/apple-oss-distributions/xnu/blob/xnu-4903.270.47/pexpert/arm/pe_init.c#L316-L344) takes `boot_args.deviceTreeP`, calls `DTInit`, and starts platform identification; [`pe_identify_machine.c`](https://github.com/apple-oss-distributions/xnu/blob/xnu-4903.270.47/pexpert/arm/pe_identify_machine.c#L238-L258) looks up `/arm-io`, reads its `device_type` and `ranges`, and for an unrecognized SoC type inspects `/cpus` properties including state and clock frequencies. Later [`arm_vm_init.c`](https://github.com/apple-oss-distributions/xnu/blob/xnu-4903.270.47/osfmk/arm/arm_vm_init.c#L468-L481) asserts that `/chosen/memory-map` exists. This later source is corroborating context, not the missing iOS 10 ARM source.

The local Apple Device Tree `DeviceTree.n41ap` describes `arm-io,s5l8950x`, Swift CPUs, and Apple MMIO ranges, so it cannot be passed unchanged to Aries. Its `/chosen/memory-map` child contains 16 `MemoryMapReserved-*` placeholders; those Apple boot reservations must not be copied as though they describe Aries. An Aries-compatible Apple ADT needs a deliberate CPU/memory description and must either avoid presenting false S5L8950X `arm-io` properties or supply a narrowly verified APQ8064 representation. The Linux `/proc/iomem` snapshot gives memory-bank ranges, but it does not establish the ADT property encoding expected by this exact kernelcache. No Aries ADT has been constructed or loaded yet.

The platform-expert boundary is wider than a tree parser. In the later ARM XNU reference, [`pe_arm_map_interrupt_controller`](https://github.com/apple-oss-distributions/xnu/blob/xnu-4903.270.47/pexpert/arm/pe_identify_machine.c#L546-L584) expects a master interrupt-controller entry and a timer entry under `arm-io`, each with `reg` offsets interpreted relative to the SoC `ranges` base. [`pe_arm_init_timer`](https://github.com/apple-oss-distributions/xnu/blob/xnu-4903.270.47/pexpert/arm/pe_identify_machine.c#L602-L697) only selects timer operations for a list of known Apple/BCM device types; an unknown type returns without configuring a timer. The exact iOS 10 kernelcache contains the relevant `arm-io`, `device_type`, `ranges`, and clock-property strings, although its stripped ARM symbols do not identify the exact call graph. Aries already has independently documented APQ8064 GIC/timer addresses, but that does not make the Apple timer routines compatible with them. A real kernel patch must provide an APQ8064 interrupt/timer path (or an evidence-backed safe early-boot bypass) in addition to an Aries ADT.

The APQ8064 reference values are specific enough to define that patch interface. The Linux 3.4.113 Aries board files map GIC distributor `0x02000000`, GIC CPU interface `0x02002000`, and MSM timer base `0x0200a000`; `timer.c` places GPT at timer base `+0x4` and DGT at `+0x24`, uses `DGT_CLK_CTL` at `+0x34` with divide-by-four, and assigns DGT `6,750,000 Hz` and GPT `32,768 Hz` for APQ8064. Its IRQ header assigns the debug timer to PPI `17` and general-purpose timer to PPI `18`. These are source-derived inputs for a QCOM implementation, not proof that Apple `tbd_ops` or FIQ acknowledgements already match.

| Aries Linux source item | Value / contract |
| --- | --- |
| [`msm_iomap-8960.h`](https://github.com/XKYMKXY/android_kernel_xiaomi_msm8960/blob/lineage-18.1/arch/arm/mach-msm/include/mach/msm_iomap-8960.h) GICD / GICC | `0x02000000` / `0x02002000` |
| Same header timer base / TMR0 | `0x0200a000` / `0x0208a000` |
| [`timer.c`](https://github.com/XKYMKXY/android_kernel_xiaomi_msm8960/blob/lineage-18.1/arch/arm/mach-msm/timer.c) GPT / DGT base offset | `+0x4` / `+0x24` |
| Timer register offsets | match `+0x00`, count `+0x04`, enable `+0x08`, clear `+0x0c`, status `+0x88`, DGT clock control `+0x34` |
| APQ8064 DGT/GPT rates | `6,750,000 Hz` / `32,768 Hz` |
| [`irqs-8960.h`](https://github.com/XKYMKXY/android_kernel_xiaomi_msm8960/blob/lineage-18.1/arch/arm/mach-msm/include/mach/irqs-8960.h) timer PPIs | debug/DGT `17`; GP/GPT `18` |
| XNU timer callback interface | `tbd_ops`: FIQ handler, get decrementer, set decrementer; [later ARM XNU declaration](https://github.com/apple-oss-distributions/xnu/blob/xnu-4903.270.47/osfmk/arm/machine_routines.h#L249-L256) |

The remaining implementation work is not just filling these addresses into an ADT: a QCOM-specific `tbd_ops`/interrupt acknowledgement path must be reconciled with the iOS 10 binary's actual `PE_init_platform` path. The open XNU 4903 implementation is guidance only because the iOS 10 ARM source is not public.

## Segment flattening

The Mach-O file is not a flat memory image. After `__DATA`, its remaining segments use a consistent `0x56000` file-to-VM displacement. For example, `__KLD` has file offset `0x400000` but VM address `0x80457000`; `__PRELINK_INFO` has file offset `0x12eb000` but VM address `0x81342000`. Copying the whole file to `0x80001000` would place these segments too low.

`tools/flatten_iphone_kernelcache.py` validates all non-empty ARM V7S segments, maps each file-backed region to its declared VM address, zero-fills segment tails and gaps, and rejects overlap or truncated input. Against the local kernelcache SHA-256 `bbc90ec2bd9ce1cc43c6a98b47d39348d63443b5d6c22293f23a1f43bebe4b46`, it produced a `20,918,272`-byte (`0x13f3000`) flat image spanning `0x80001000–0x813f3fff`; the entry is at flat offset `0x6084`. The v3 carrier copied that image to `[0x84001000,0x853f4000)` and reached its initial-table checkpoint. Directly placing a raw flat blob at `0x82200000` remains a separate, untested layout calculation.

The flat VM image is verified and the exact low-slide mapping conflict is recorded. The new entry/page-table carrier is a bounded diagnostic checkpoint rather than a guessed normal boot; build checks, limits and acceptance criteria are in [docs/aries-xnu-entry-probe.md](aries-xnu-entry-probe.md).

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
