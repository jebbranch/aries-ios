# Aries XNU early text probe

## Current result

An offline-only candidate now adds a one-shot 8×8 bitmap text path to the XNU post-MMU transition and a guarded hook at the beginning of Thumb `arm_init`. It is built from the pinned iPhone 5 iOS 10.3.4 kernelcache and the visually verified same-ABOOT command-panel profile. **This candidate has not been booted on the phone.** The screen result, MMU mappings, and `arm_init` hook remain unverified on Krait hardware.

Candidate image: `out/boot-probe/aries-xnu-console-v1.img` (ignored local output), SHA-256 **`a9e95be04e6aa223f7f949a52764d97b3a6fe872568895c266ad156f763248f1`**, 27,854,848 bytes. Its 26,099,712-byte kernel payload has SHA-256 `84a1d6dd42b8b952eae4a70a7cd2025ce37bb0d72f04c4dbd80b8aef0f0623f9`. Its unique boot-header input marker is `aries.xnu_console=con1`; that marker identifies the image and is not an execution result. The no-console MMU v3 build remains byte-for-byte identical to `6eb4e3679d5582af2a072618d845ff88c529ed84052562477830c05dc5161115`.

## Mapping and continuation

The first callback at `0x800072fc` runs after XNU has filled its initial short-descriptor L1 table, while M and C are still off. The pinned table is at physical `0x85400000`; its already checked linear alias is `0x81400000`. The callback first requires the four installed ABOOT DMA-P registers to match the previously visible stock-control values. It then requires each target L1 slot to be fault before adding mappings:

| L1 index | Virtual section | Physical section | Descriptor | Attribute selected by XNU's PRRR/NMRR |
| --- | --- | --- | --- | --- |
| `0x047` | `0x04700000` | `0x04700000` | `0x0471041e` | Strongly ordered, shareable, privileged read/write, XN (DSI) |
| `0x051` | `0x05100000` | `0x05100000` | `0x0511041e` | Strongly ordered, shareable, privileged read/write, XN (MDP) |
| `0x851` | `0x85100000` | `0x89100000` | `0x89110416` | Normal non-cacheable, shareable, privileged read/write, XN |
| `0x852` | `0x85200000` | `0x89200000` | `0x89210416` | Normal non-cacheable, shareable, privileged read/write, XN |
| `0x853` | `0x85300000` | `0x89300000` | `0x89310416` | Normal non-cacheable, shareable, privileged read/write, XN |

The framebuffer alias spans `[0x85100000,0x85400000)`, which covers the ABOOT plane `[0x89100000,0x893a3000)`. TEX remap uses the exact kernel values PRRR `0x1f08022a`, NMRR `0x01210121`, and SCTLR.TRE set. For `0x10416`, TEXCB index 1 selects normal memory via PRRR.TR1; NMRR.IR1 and OR1 are zero, the non-cacheable encoding. For `0x1041e`, TEXCB index 3 selects strongly ordered memory via PRRR.TR3. This is a static ARM short-descriptor interpretation, not a verified Krait bus result.

After the callback returns to `0x8400733c`, XNU continues its cold path, performs its own TLB invalidation at `0x80007460`, configures memory attributes and enables M/C. At the post-MMU branch site `0x800074b4`, the candidate rechecks all five new descriptors. It executes the displaced CPACR read into `r2`, preserves the boot-args pointer `r0`, path selector `r1`, and original LR, then resumes at **`0x840074b8`**. XNU therefore still runs its CPACR/VFP setup and original `BX LR`; the console does not branch directly around that path.

The post-MMU callback draws `ARIES XNU 10`, `MMU ACTIVE`, and `ARM_INIT 800D6151` in the top-left. It writes RGB888 pixels through the non-cacheable framebuffer alias and triggers MDP then DSI with barriers and bounded waits. The font is locally authored; glyphs are scaled 2×.

The pinned Thumb bytes at `0x800d6150` are guarded as `f0 b5 03 af 2d e9 00 0d`. The candidate replaces those eight bytes with `LDR.W PC,[PC,#0]` and a literal for the identity-mapped A32 hook at `0x84000c70`. The hook saves `r0` in unused loader state below the boot-args structure, emulates the original `push {r4-r7,lr}`, `add r7,sp,#0xc`, and `push.w {r8,r10,r11}`, draws `ARM_INIT ENTERED`, performs the same ordered MDP/DSI refresh, restores the boot-args pointer and original LR from the stack, then resumes Thumb at `0x800d6158`. A visible fourth line would prove that execution reached the guarded entry hook; it would not prove the rest of `arm_init` completed.

If the pre-MMU ABOOT or empty-slot guards fail, the candidate writes `aries.xnu=map` into the saved ATAG token and uses the existing identity exit to restore the original SCTLR, TTBRs, TPIDRURO, Linux `r0-r2`, SVC stack, and CPSR before chaining to the stock zImage. A post-MMU descriptor mismatch follows the same restoration path.

## Limits

The ABOOT display profile and two-register refresh were proven in the independent pre-Linux checker test. They have not been tested through the iOS page tables. The framebuffer lies above the Linux System RAM range recorded in `docs/aries-display-handoff.md`; ABOOT owns the buffer for its display path, but its reservation through XNU startup is not established. The five new mappings and memory attributes have not been exercised on this device.

This is a one-shot early display diagnostic, not a persistent XNU framebuffer console. It does not hook exception vectors or print PC/LR/CPSR/FAR/FSR. The exact kernelcache already contains XNU high-vector instructions at `0x80004000`, and their early stubs depend on CPU-data state; the candidate leaves them unchanged. The Krait c15 block and cache-maintenance loop remain bypassed as in the prior MMU probe. No normal XNU initialization, ADT/PExpert path, timer/GIC, storage, rootfs, or iOS userland is established.

## Offline checks and device gate

The builder requires the pinned stock carrier, exact kernelcache digest, exact installed-ABOOT profile, and the profile's matching visible stock-control image digest. The offline checks pass: **30 unit tests**, Python and shell syntax, ARMv7/Krait smoke compile, and the pinned kernelcache audit. The candidate inspects as a 2 KiB-page, three-part boot image with original kernel/ramdisk sizes and valid padding. A separate no-console rebuild remains byte-identical to the known MMU v3 hash. Before any device run, the same device session needs a fresh stock positive control; all commands must remain bound to serial `433a63de` and verify fastboot product `MSM8960`. No new device run has yet been made for this image.

For a candidate run, the visible evidence is the text itself. The expected progression is the first three lines after the post-MMU transition and the fourth line only after the Thumb `arm_init` entry hook. Android returning with `aries.xnu_console=con1` alone is only the boot-header input marker. A missing display, a partial text set, or a hang must be recorded as inconclusive or a bounded failure; do not infer more execution from `fastboot boot` acceptance. The visually confirmed stock command-panel control remains the positive display reference in [docs/aries-aboot-display.md](aries-aboot-display.md).
