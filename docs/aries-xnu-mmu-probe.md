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

Before entering XNU, the loader saves the original Linux `r0-r2`, CPSR, SVC SP, TTBR0/1, TTBCR, SCTLR, DACR, PRRR, NMRR, TPIDRURO, CPACR, and the physical pointer to the unique `user_debug=31` ATAG token. Its handoff guard requires SVC mode, IRQ/FIQ masked, and M/C disabled. The early callback writes `aries.xnu=pre`, saves the live XNU registers needed after `0x8000733c`, and resumes XNU. It preserves `r0-r2`, `r4-r12`, and LR; exact A32 disassembly of `0x8000733c–0x800074b4` shows the incoming `r3` is not read, and it is overwritten at `0x800074b8`, after the post-MMU branch. Therefore omitting original `r3` from this callback save is valid for this patched continuation only.

After SCTLR.M/C enable, the second callback checks the first and final linear descriptors, the retained identity descriptor, the high-vector coarse descriptor, and its PTE through the linear alias. Its possible results are `aries.xnu=m01` through `m05`, or `aries.xnu=mm1` after every check passes. It branches under the still-active XNU page tables to the copied loader's identity alias at `0x84000600` before clearing M/C, so instruction fetch stays in the same physical section across the switch.

The audited `identity_exit` sequence writes the original SCTLR first (M/C were guarded off at Linux handoff), then executes DSB/ISB; with translation disabled it restores TTBCR, TTBR0, TTBR1, DACR, PRRR, NMRR, and TPIDRURO; then invalidates TLB, I-cache and branch predictor and executes DSB/ISB. CPACR is saved but not restored because the branch replaces its first XNU read at `0x800074b4`, so this probe never changes CPACR. It writes the final status into the original physical ATAG buffer only after D-cache and MMU are disabled, restores Linux `r0-r2`, SVC SP and CPSR, then branches to the original zImage at `0x80209000`. This avoids writing to the unmapped low physical ATAG address while XNU's MMU is on and avoids changing TTBRs under an active translation regime.

## Limits and acceptance

Passing `mm1` in Android's `/proc/cmdline`, with the same boot ID reaching `sys.boot_completed=1`, would prove XNU executed through SCTLR.M/C enable and its DSB/ISB, fetched the identity-mapped callback, and accessed the page table through the linear alias. It would not prove Apple c15 behavior (the candidate explicitly skips it), APQ8064 cache maintenance, VFP handoff beyond the checkpoint, the virtual branch to Thumb `arm_init`, ADT parsing, PExpert, timer/GIC, storage, rootfs, or userland.

A `pre` marker means the earlier callback ran but the post-MMU status was not written; `m01`–`m05` identifies a post-MMU descriptor mismatch. No generated status is inconclusive. Fastboot `OKAY`, USB disappearance, a temporary placeholder serial, panic without a marker, or Android returning with only the original `user_debug=31` does not pass the MMU checkpoint. Every device command must remain bound to serial `433a63de`, verify fastboot product `MSM8960`, and run a fresh stock positive control in the same device session before this candidate. Do not issue another boot while device state is unknown.

Local build command:

```sh
python3 tools/build_kernel_mmu_probe.py \
  out/boot-probe/installed-android-boot.img \
  firmware/extracted/kernelcache.iphone5.macho \
  -o out/boot-probe/aries-xnu-mmu-v1.img
```

Offline v1 image after the current CPSR, SP, and physical-marker fixes is 27,854,848 bytes, SHA-256 `3cc4aebaf1e6fe40ad9d4d4925ed15505343f659d519190bd31c30ad50e025a1`. The image header inspection and 16 host unit tests pass. Its serial-bound fastboot command ran after a stock control (boot ID `07a1b3d4-7141-43ff-afef-d9efbcd8f7a3`, `sys.boot_completed=1`) and returned `Sending OKAY` / `Booting OKAY`. No post-boot ADB state or status marker was collected, so this run is **unobserved/inconclusive**. The only positively observed iOS-stage result remains v3's pre-MMU `pt1` callback.
