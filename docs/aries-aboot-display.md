# Installed Aries ABOOT: command-panel stock display control

## Current result and limit

An explicitly authorized, read-only copy of the installed ABOOT supplies the Mi-Two **`0x89100000`, 720×1280, RGB888, 2160-byte row** configuration and an explicit MDP/DSI refresh sequence. The independent stock control has now **passed visual verification and completed Android boot** on the target device.

The user reported “出现了” after the candidate RAM boot, confirming the checker appeared. The same candidate kernel boot ID subsequently reached `sys.boot_completed=1`. This proves the bounded pre-Linux framebuffer writer/refresh path, **not a persistent XNU console**. A separate one-shot XNU console v1 later displayed three lines after the MMU transition; it did not produce an Android self-report, and its fourth line was absent. `mm1` remains the last XNU checkpoint with paired Android return evidence; the stock display-control milestone was recorded at RAM-boot count **19**.

## Acquisition and identity

- Device rechecked as `aries`, `MI 2S`, both serials `433a63de`, Linux `3.4.113-perf-gd0a163f`, kernel boot ID `ee9c3f08-738d-4263-8da8-a2e7c86604d9`.
- `/dev/block/platform/msm_sdcc.1/by-name/aboot` resolves to `/dev/block/mmcblk0p8`; sysfs reports 8192 sectors / 4,194,304 bytes. The ordinary ADB shell cannot open it.
- The user explicitly approved this one ABOOT acquisition with `su`. A raw `exec-out` / `cat` attempt returned 4,201,069 bytes and was rejected; it was not treated as a valid binary. The same read-only acquisition was retried using `su -c 'base64 /dev/block/mmcblk0p8'`, with strict base64 decoding on the Mac. The decoded length is exactly 4,194,304 bytes. No heuristic byte stripping was used.
- Local copy: `out/display-research/installed-aboot.bin`; SHA-256 **`fe8d8bb01f7716b39706219df72603c46a0edc0da727865911ddc0448327c3b6`**. Acquisition report: `out/display-research/aboot-read.json`. Firmware and raw derived disassembly remain ignored and local.
- No partition write, reboot, new RAM boot, persistent adbd-root change or display-register access was performed during acquisition. A subsequent ordinary sysfs read returned SoC ID **109** at `/sys/devices/system/soc/soc0/id`.

The copy has a 40-byte MBN header: image ID 5, version 3, load base `0x88f00000`, image/code size `0x1208d4`. A code VA maps to file offset **`40 + VA - 0x88f00000`**. The first A32 instruction branches from `0x88f00000` to `0x88f00020`. Do not decode jump tables, literals or the embedded display images as instructions.

## Statically traced path

Names below describe behavior inferred from the installed instructions and public LK reference; the ABOOT copy is not symbolized.

| Installed ABOOT VA | Finding |
| --- | --- |
| `0x88f018b8–0x88f018c0` | Tests machine ID 4180 / Mi-Two and branches to `0x88f01708`. |
| `0x88f01708–0x88f0176c` | Calls panel setup `0x88f15650`, stores framebuffer base `0x89100000` at panel-data `+0xcc`, width/stride in pixels from xres, height, depth, callbacks, then initializes display. |
| `0x88f15650–0x88f15794` | Initializes width 720, height 1280, bpp 24 and panel type 9 / command mode. This is an ABOOT configuration, distinct from Android's 32-bit storage and stride 2944. |
| `0x88f0e2ac` | Display configuration dispatcher. Its type-9 jump-table entry goes to `0x88f0e334`, which calls command DSI setup and `0x88f0c640`. |
| `0x88f0c640–0x88f0c6dc` | Programs DMA-P config `0x123f`, dimensions `(1280 << 16) | 720`, buffer `0x89100000`, pitch `720*3=2160`. |
| `0x88f0b0e8–0x88f0b114` | Performs barrier → DMA-P kickoff → delay → barrier → DSI command trigger → delay. |
| `0x88f0c79c–0x88f0c7a8` | DMA-P kickoff is a write of 1 to `0x0510000c`. |
| `0x88f0b100–0x88f0b10c` | DSI trigger is a write of 1 to `0x04700090`. |
| `0x88f11dc4`, `0x88f11de4` | Kernel-jump routine calls platform cleanup, then eventually `BLX r5` to the kernel entry. |
| `0x88f0196c → 0x88f01910 → 0x88f0e594` | Platform cleanup calls the display shutdown dispatcher. Its type-9 entry goes to `0x88f0e630`. |
| `0x88f00a14–0x88f00a48` | Preservation predicate reads board SoC ID and returns 1 for 87, **109**, and 138–141; otherwise returns 0. Current Android's SoC ID 109 supports the preservation case, without directly measuring the bootloader's runtime global. |
| `0x88f0c9dc`, `0x88f0b804` | Command shutdown honors that predicate: the preserve case avoids the MDP shutdown stores and disabling DSI control/PLL, although DSI interrupt/status registers are still written. |
| `0x88f01168`, `0x88f011a4` | Mi-Two clock/power off callbacks also skip their disabling paths when the preservation predicate is true. |

The framebuffer span used by that configuration is **`[0x89100000,0x893a3000)`**, 2,764,800 bytes. It is owned by this ABOOT display setup for the proposed pre-Linux test and does not overlap the tested stock carrier/tags/ramdisk or XNU workspace. This does not make it part of Linux's allocatable RAM map or prove its ownership after later XNU initialization. No evaluation-board framebuffer constant is substituted.

## Independent stock control

The existing standalone 4 KiB display prefix now has an opt-in `aries-aboot-dsi-cmd-v1` mode. It requires the exact ABOOT digest and exact layout above; arbitrary command-refresh addresses, geometry or register lists are not accepted. Existing autonomous/synthetic fixtures and the no-screen MMU build retain their previous bytes.

After its existing SVC/endian/MMU/D-cache/load-address/ATAG guards, the command control reads four DMA-P registers and requires:

| Physical register | Required value | Purpose |
| --- | --- | --- |
| `0x05190000` | `0x0000123f` | Expected DMA format/config. |
| `0x05190004` | `0x050002d0` | Expected 1280×720 dimensions. |
| `0x05190008` | `0x89100000` | Expected actual DMA source. |
| `0x0519000c` | `0x00000870` | Expected 2160-byte pitch. |

Any mismatch chains directly to stock without painting or writing a trigger. Matching state permits the same 64×32 monochrome checker at `(16,16)` used by the existing probe, starting at `0x89108730`. It then writes **only** the two audited transfer triggers, in ABOOT order with barriers and a bounded settling loop. It holds for a finite, uncalibrated busy loop, then chains to the byte-preserved stock zImage. It does not reset the panel, program its clocks/PHY, change brightness, poll indefinitely or call back into ABOOT code. The guard reads still rely on the statically traced preservation path leaving the display block accessible; they are not a bus-fault recovery mechanism.

Boot-header input marker: **`aries.display=aboot-cmd-v1`**. It identifies the selected image after Android boots; it does not prove a guard passed, pixels were written or a transfer completed. This image contains no XNU payload. The ordinary MMU probe still rejects command-mode profiles. A separate `--xnu-console` mode accepts only this exact profile and integrates guarded MMU mappings, a one-shot text renderer and a Thumb `arm_init` entry hook. Its v1 showed three lines after MMU enable; its LR-preserving v2 is pending a device run. See [docs/aries-xnu-console.md](aries-xnu-console.md).

## Rebuild and offline evidence

```sh
python3 tools/audit_aries_aboot_display.py \
  out/display-research/installed-aboot.bin \
  --profile-output out/display-research/aboot-command-profile.json \
  > out/display-research/aboot-display-audit.json
python3 tools/build_kernel_display_probe.py \
  out/boot-probe/installed-android-boot.img \
  --screen-profile out/display-research/aboot-command-profile.json \
  -o out/boot-probe/aries-display-aboot-cmd-v1.img
```

The audit pins the complete ABOOT digest/header and checks selected instruction decodes before emitting an initially unverified profile. After the successful test, the local profile's `stock_probe_sha256` was set to the tested candidate digest below; rebuilding with that evidence field populated leaves the image bytes unchanged.

- Candidate: **6,934,528 bytes**, SHA-256 **`b65d1dcbe2efa8b5a82528a5329285ec6949b1099e3cb55aa569fb5033b20016`**.
- v0 inspect: page 2048, kernel `0x80208000`, ramdisk `0x82200000`, tags `0x80200100`; all original cmdline arguments retained and the unique input marker appended.
- Stock zImage, ramdisk and all original section padding are preserved byte-for-byte after the new 4096-byte prefix; only the necessary header fields change.
- **27 unit tests pass**, including command-mode profile rejection, prefix guards, the two ordered MMIO stores, preservation of r0–r2, no stack/call/CP15-write instructions, and relocation rejection by the shared assembler.
- Python/shell syntax and ARMv7 smoke compilation pass. The original iPhone kernelcache audit was rerun. The no-screen MMU v3 rebuild remains SHA-256 `6eb4e3679d5582af2a072618d845ff88c529ed84052562477830c05dc5161115`.

## Predeclared device test and acceptance

Use one device session, explicit serial `433a63de`, verify product `MSM8960` before **each** RAM boot, and confirm the existing Vol Down + Power / recovery / battery recovery path. First RAM boot the unchanged stock image and require normal Android identity and `sys.boot_completed=1`. Only then RAM boot the command-panel stock control while the user watches the **top-left** of the phone. These are two intentional boots; neither writes a partition.

Acceptance requires **both** a visibly observed white/black checker near the top-left edge **before Android** and a subsequent complete Android boot with matching identity, fresh boot ID and `aries.display=aboot-cmd-v1`. A visible marker would establish this bounded pre-Linux writer/refresh path; it would not prove continuous XNU drawing, timer/GIC, `arm_init` or iOS userland.

No marker with a completed Android boot is inconclusive between guard rejection and an ineffective refresh; stop and record it, rather than guessing a new framebuffer address or treating the input marker as success. A hang or panic requires recovery and recording the result; do not blindly repeat boots. A missing/failed stock control cancels the candidate test. This predeclared gate applied to the stock-only checker; the later one-shot XNU console result and v2 follow-up are recorded below and in [docs/aries-xnu-console.md](aries-xnu-console.md).

## Device result: stock and command control passed

Logs are local under `out/display-test-20261229_025122/`; the test used baseline commit `2995392` and the predeclared criteria above.

| RAM boot ordinal | Image / SHA-256 | Device evidence | Result |
| --- | --- | --- | --- |
| 18 | Unchanged stock / `fd2ff865c1c5d781f417c2e8f1707d13992db1ded5ad20c67a7dd950d1ae64ff` | `product=MSM8960`; Sending/Booting OKAY; boot ID `cca0dd61-e591-431e-b33f-b44b566458d3`; `aries`, both serials `433a63de`, Linux `3.4.113-perf-gd0a163f`, `sys.boot_completed=1` | Same-session positive control passed. |
| 19 | Command-panel stock control / `b65d1dcbe2efa8b5a82528a5329285ec6949b1099e3cb55aa569fb5033b20016` | `product=MSM8960`; Sending/Booting OKAY; user visually confirmed checker; boot ID `01f04119-f2ba-4357-92f2-21c64102b4b6`; same device/serial/kernel, `aries.display=aboot-cmd-v1`, `sys.boot_completed=1` | Pre-Linux writer plus explicit refresh passed. |

The visual output, rather than the input cmdline marker, is the execution evidence. The candidate's later Android completion is paired with its new boot ID and exact image digest. There was no panic report, partition write or additional privileged acquisition in this test. Both RAM boots were deliberate; this was not an unexpected duplicate restart.

The XNU console v1 has now been RAM-booted after a fresh stock positive control. The user saw its first three post-MMU text lines, giving bounded evidence for the mapped framebuffer and ordered MDP/DSI refresh; the fourth line was absent and the v1 LR bug found by static review means this run is not an `arm_init` result. v2 preserves the original LR and awaits its own stock control plus candidate test. The display path still does not establish buffer reservation through XNU startup or normal XNU initialization; remaining assumptions and the test gate are recorded in [docs/aries-xnu-console.md](aries-xnu-console.md).
