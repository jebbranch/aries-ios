# Aries post-MMU iOS 10 entry probe

This is the next diagnostic after [the verified initial-table checkpoint](aries-xnu-entry-probe.md). It tests whether the patched iPhone 5 iOS 10.3.4 entry can cross SCTLR.M/C enable, run from the identity mapping, inspect the table via its linear alias, and safely return to the original Android zImage. It is not a normal XNU boot or a tested APQ8064 cache port.

## Guarded kernel changes

`tools/build_kernel_mmu_probe.py` pins the stock Android carrier and the iOS kernelcache SHA-256 and verifies all three original words before writing any branch:

| iOS 10.3.4 VM site | Original | Replacement | Purpose |
| --- | --- | --- | --- |
| `0x800072fc` | `0xe3a0b000` | `b 0x80000240` | Enter a loader checkpoint and skip the Apple Swift set/way cache-clean loops. The Linux handoff guard requires M=0 and C=0; this test has no dirty D-cache state to clean. |
| `0x80007378` | `0xee7fbf70` | `b 0x8000744c` | Bypass the Apple `p15,c15` CPU initialization on Krait. This remains an unproven CPU compatibility hypothesis. |
| `0x800074b4` | `0xee112f50` | `b 0x80000400` | Intercept immediately after XNU sets SCTLR.M/C and executes DSB/ISB at `0x800074ac–0x800074b0`. |

At this point the processor still fetches using physical-address-numbered PC values. Each A32 replacement is relative to the original linked address; with the verified `+0x04000000` slide, the first and third branches arrive at identity aliases `0x84000240` and `0x84000400`. The v3 test proved that the `0x84000000` identity section exists in the initial table. The MMU-on callback reads table data through VA alias `0x81400000`, which maps to physical table `0x85400000`.

## Checkpoint and return

Before entering XNU, the loader saves the original Linux `r0-r2`, CPSR, SVC SP, TTBR0/1, TTBCR, SCTLR, DACR, PRRR, NMRR, TPIDRURO, CPACR, and the physical pointer to the unique `user_debug=31` ATAG token. It masks IRQ/FIQ itself, requires SVC mode, and requires M/C disabled. The early callback writes `aries.xnu=pre`, saves the live XNU registers needed after `0x8000733c`, and resumes XNU. It preserves `r0-r2`, `r4-r12`, and LR; exact A32 disassembly of `0x8000733c–0x800074b4` shows the incoming `r3` is not read, and it is overwritten at `0x800074b8`, after the post-MMU branch. Therefore omitting original `r3` from this callback save is valid for this patched continuation only.

After SCTLR.M/C enable, the second callback checks the first and final linear descriptors, the retained identity descriptor, the high-vector coarse descriptor, and its PTE through the linear alias. Its possible results are `aries.xnu=m01` through `m05`, or `aries.xnu=mm1` after every check passes. It branches under the still-active XNU page tables to the copied loader's identity alias at `0x84000600` before clearing M/C, so instruction fetch stays in the same physical section across the switch.

The audited `identity_exit` sequence writes the original SCTLR first (M/C were guarded off at Linux handoff), then executes DSB/ISB; with translation disabled it restores TTBCR, TTBR0, TTBR1, DACR, PRRR, NMRR, and TPIDRURO; then invalidates TLB, I-cache and branch predictor and executes DSB/ISB. CPACR is saved but not restored because the branch replaces its first XNU read at `0x800074b4`, so this probe never changes CPACR. It writes the final status into the original physical ATAG buffer only after D-cache and MMU are disabled, restores Linux `r0-r2`, SVC SP and CPSR, then branches to the original zImage at `0x80209000`. This avoids writing to the unmapped low physical ATAG address while XNU's MMU is on and avoids changing TTBRs under an active translation regime.

## Limits and acceptance

The v3 run below observed `aries.xnu=mm1` in the generated Android command line and then saw the same kernel boot ID reach `sys.boot_completed=1`. This proves XNU executed through SCTLR.M/C enable and its DSB/ISB, fetched the identity-mapped callback, read the page-table descriptors through the linear alias, and returned through the audited identity exit. It does not prove Apple c15 behavior (the candidate explicitly skips it), APQ8064 cache maintenance, VFP handoff beyond the checkpoint, the virtual branch to Thumb `arm_init`, ADT parsing, PExpert, timer/GIC, storage, rootfs, or userland.

A `pre` marker means the earlier callback ran but the post-MMU status was not written; `m01`–`m05` identifies a post-MMU descriptor mismatch. No generated status is inconclusive. Fastboot `OKAY`, USB disappearance, a temporary placeholder serial, panic without a marker, or Android returning with only the original `user_debug=31` does not pass the MMU checkpoint. Every device command must remain bound to serial `433a63de`, verify fastboot product `MSM8960`, and run a fresh stock positive control in the same device session before this candidate. Do not issue another boot while device state is unknown.

Local build command:

```sh
python3 tools/build_kernel_mmu_probe.py \
  out/boot-probe/installed-android-boot.img \
  firmware/extracted/kernelcache.iphone5.macho \
  -o out/boot-probe/aries-xnu-mmu-v3.img
```

Offline v1 image after the initial CPSR/SP/physical-marker audit is 27,854,848 bytes, SHA-256 `3cc4aebaf1e6fe40ad9d4d4925ed15505343f659d519190bd31c30ad50e025a1`. Its first serial-bound fastboot run returned OKAY; a later same-image run followed a fresh stock control (`boot ID fc6dc7ab-6079-4b43-921a-1e0c0fe3c903`, Android reached `sys.boot_completed=1`). The MMU v1 run returned as Android `aries`, serial/boot serial `433a63de`, Linux `3.4.113-perf-gd0a163f`, boot ID `9474c284-1b9b-477b-a49b-f950ff7ea133`, and eventually `sys.boot_completed=1`; `/proc/cmdline` retained the original `user_debug=31` and had no generated `pre` or MMU status. This is **inconclusive**: it shows the Android path returned but does not distinguish a pre-XNU guard fallback from failure to persist a generated status. No `mm1` or assertion marker was observed.

After that markerless run, v2 changes one preflight assumption: the carrier masks IRQ/FIQ itself and no longer requires those bits to have already been set on Linux entry; SVC and MMU/cache-off checks remain. This is a diagnostic guard adjustment, not a confirmed root cause. The rebuilt v2 hash is `65bb5bac937652e267e41f32d72ff0130fe9d074632581e3219244e5a1feb38f`; its host build, header inspection, and 16 tests passed.

A fresh stock control was run before v2: fastboot returned `Sending OKAY` / `Booting OKAY`, and Android returned as `aries` / serial `433a63de` / kernel `3.4.113-perf-gd0a163f` / boot ID `e684c305-4062-44f7-9bd9-1ad39b767dce`. The v2 carrier itself also returned `Sending OKAY` / `Booting OKAY` and came back as Android `aries`, serial/boot serial `433a63de`, Linux `3.4.113-perf-gd0a163f`, boot ID `6ad56cff-4377-4c52-a943-df901fe7575d`; `/proc/cmdline` retained the original `user_debug=31` and contained no generated `aries.xnu=pre`, `m01`–`m05`, or `mm1`. Like v1 this is **inconclusive**: the Android path returned, but there is no evidence that the pre-MMU checkpoint executed or wrote a marker. Logs are in `out/boot-probe/aries-xnu-mmu-v2-*.log` and the build report is `out/boot-probe/aries-xnu-mmu-v2.json`.

An offline review after v2 found a bug in the pre-MMU checkpoint return path: `XNU_CONTINUE_PHYS` already contained the physical base (`0x8400733c`), but `shim/aries_ios_mmu_probe.S` added `PHYS_BASE` again before the `load32`, yielding `0x0800733c`. The assembly now loads `XNU_CONTINUE_PHYS` directly, and a unit test disassembles the compiled prefix to require `movw r3, #0x733c` / `movt r3, #0x8400` / `bx r3`. This did not explain the earlier v1/v2 missing markers; the later v3 `mm1` result confirms the corrected carrier reached both callbacks.

The corrected no-display carrier was then rebuilt as v3: 27,854,848 bytes, SHA-256 `6eb4e3679d5582af2a072618d845ff88c529ed84052562477830c05dc5161115`. In the same device session, a fresh stock control returned `Sending OKAY` / `Booting OKAY`, remained `aries` / serial `433a63de` / kernel `3.4.113-perf-gd0a163f`, and reached `sys.boot_completed=1`; `/proc/sys/kernel/random/boot_id` was `ab90cf32-ffde-4348-8d59-2c4008ef9d44`. Fastboot `product` was `MSM8960` before each RAM boot.

The v3 candidate returned `Sending OKAY` / `Booting OKAY`. Android re-enumerated as `aries`, serial and boot serial `433a63de`, kernel `3.4.113-perf-gd0a163f`, and `/proc/sys/kernel/random/boot_id=ee9c3f08-738d-4263-8da8-a2e7c86604d9`. Its `/proc/cmdline` contained the generated `aries.xnu=mm1`; that same boot ID reached `sys.boot_completed=1`. The Android property `ro.boot.boot_id` was empty, so the kernel's read-only `/proc/sys/kernel/random/boot_id` was used to pair the final marker and completion check. The probe deliberately restores state and branches to the stock zImage after writing its result, so returning to Android is expected. This used two `fastboot boot` operations in one session: one stock positive control, then the MMU candidate. It did not draw screen markers; no verified ABOOT scanout profile was available.

This closes the post-MMU entry checkpoint. It does not establish a normal XNU boot or narrow execution beyond the five descriptor assertions. Later console v1 showed its post-MMU display stage; static review found v1 overwrote the original LR around its local renderer call. V2 preserved/restored LR and displayed the guarded Thumb entry-hook stage. V3's fifth line showed return from the first platform-dependent call at `0x800d61a8`, reaching `0x800d61ae` before its progress trampoline. A later audit found the historical v3 trampoline replayed `movt r0,#0x2f` as `#0x2f00` and executed a flag-changing alignment fill after APSR restoration. The fifth line precedes both defects and does not prove resumption at `0x800d61b6`. V4 corrected both replays and its sixth `ARM STATE` line reached the `0x800d63e2` renderer after CPU-data/TTBR setup; the user then reported no visible progress and manually rebooted. The line precedes replay/resume at `0x800d63ea`; there is no v4 candidate self-report, and the post-reboot Android ID belongs to the manual restart. The next offline checkpoint is `0x800d6424`, after the timebase helper return and before boot-argument parsing. This does not establish completion of `arm_init` or a normal XNU boot. Details are in [aries-xnu-console.md](aries-xnu-console.md).
