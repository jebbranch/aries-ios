# iPhone 5 iOS 10.3.4 ARM privileged-register census

Input: `firmware/extracted/kernelcache.iphone5.macho`, SHA-256 `bbc90ec2bd9ce1cc43c6a98b47d39348d63443b5d6c22293f23a1f43bebe4b46`, ARMv7S, entry `0x80007084`. This is a static instruction census and control-flow review, not evidence that an instruction ran on Aries.

## Count reconciliation and scanner limits

“`p15,c15`” must mean coprocessor 15, **CRn=c15**. It is different from CRm=c15, which appears in encodings such as `mrc p15, #0, r6, c9, c15, #0`. The old substring scan counted either register field and hid that distinction. The corrected `tools/audit_arm_kernelcache.py` report separates the fields.

| Audit pass | Result | Interpretation |
| --- | ---: | --- |
| Default nearest-symbol scan, ARM/Thumb modes from nlist, linear decode, skip-data off | 214 instructions | 32 with CRn=c15, 181 with CRn=c9/CRm=c15, and one `MRC2` symbol-gap literal at `0x80365370` with CRn=c12/CRm=c15. |
| Same named-symbol pass with Capstone skip-data enabled | 245 candidates | Adds 23 entry-window A32 instructions, six unlabelled Thumb `c9,c15` instructions, and two suspicious `MRC2` gap decodes. |
| Whole `__TEXT,__text` Thumb decode with skip-data | 222 candidates | 214 from the default symbol scan plus those six Thumb candidates and two suspicious `MRC2` decodes. One default-scan candidate is already identified as literal data. |
| A32 decode of the full text section | 70 candidates | 23 are the real entry stream listed below; two are plausible unlabelled A32 helpers at `0x80002904` and `0x80002978`; the other 45 are Thumb bytes misdecoded as ARM. |

The user's rough ~221 word-aligned count is consistent with a triage-scale scan, but no actual-code count follows from alignment alone. Symbols can span literals, local code can lack symbols, and decoding the Thumb section as A32 creates false positives. The exact candidate inventory below is the reproducible basis for deciding patches. The symbol scanner also stops linear decoding at embedded data in `_invalidate_icache` before it reaches the Mach-O entry, so the 23 A32 entry instructions require the separate direct window audit.

Reproduce the named-symbol census:

```sh
python3 tools/audit_arm_kernelcache.py firmware/extracted/kernelcache.iphone5.macho \
  > out/boot-probe/aries-p15-audit.json
```

The checked-in scanner now reports CRn=c15 and CRm=c15 lists separately. The exact entry window is reviewed at `0x80007084–0x80007518` from `LC_UNIXTHREAD`, not inferred from adjacent symbol names.

## Entry path and current probe boundary

The A32 entry decodes the MIDR at `0x8000735c`. The Android-reported implementer/variant/part/revision tuple gives the static selector `0x10`; this is an input to branch analysis, not evidence that the iOS entry executed. Under that selector, the unpatched entry path is:

1. At `0x800072fc`, `mov fp,#0` enters the Swift-geometry cache clean/invalidate loops `0x80007300–0x80007338` (`MCR p15,c7,c14,2` by set/way).
2. `0x8000733c` clears TPIDRURO, `0x80007344–0x80007350` sets the initial stack, and `0x80007354–0x80007358` converts `r0` from PA to VA.
3. `0x80007370` compares the selector with `0x20`; it does not match. The selected baseline c15 operations at `0x80007378/0x80007380` would run.
4. `0x80007388` compares with `0x30`; `0x10 < 0x30`, so the path branches to `0x800073c4`, skipping the alternate `0x80007394–0x800073c0` block.
5. It then executes the `0x800073c4/0x800073cc` pair and the common sequence through `0x80007448`. At `0x800074a8` it writes SCTLR with M/C and instruction-side settings, follows with DSB at `0x800074ac`, ISB at `0x800074b0`, then reaches CPACR read `0x800074b4`.

The A32 entry contains these 23 CRn=c15 instructions across selector branches:

| VM | Instruction | Selector `0x10` cold path |
| --- | --- | --- |
| `0x80007378` | `mrc p15,#3,r11,c15,c0,#3` | selected |
| `0x80007380` | `mcr p15,#3,r11,c15,c0,#3` | selected |
| `0x80007394` | `mrc p15,#1,r11,c15,c0,#4` | alternate `0x20` block |
| `0x8000739c` | `mcr p15,#1,r11,c15,c0,#4` | alternate `0x20` block |
| `0x800073a4` | `mrc p15,#3,r11,c15,c0,#3` | alternate `0x20` block |
| `0x800073ac` | `mcr p15,#3,r11,c15,c0,#3` | alternate `0x20` block |
| `0x800073b4` | `mrc p15,#3,r11,c15,c0,#2` | alternate `0x20` block |
| `0x800073bc` | `mcr p15,#3,r11,c15,c0,#2` | alternate `0x20` block |
| `0x800073c4` | `mrc p15,#4,r11,c15,c0,#4` | selected |
| `0x800073cc` | `mcr p15,#4,r11,c15,c0,#4` | selected |
| `0x800073d4` | `mrc p15,#1,r11,c15,c0,#2` | common |
| `0x800073dc` | `mcr p15,#1,r11,c15,c0,#2` | common |
| `0x800073e4` | `mrc p15,#1,r11,c15,c0,#1` | common |
| `0x800073ec` | `mcr p15,#1,r11,c15,c0,#1` | common |
| `0x800073f4` | `mrc p15,#1,r11,c15,c2,#2` | common |
| `0x800073fc` | `mcr p15,#1,r11,c15,c2,#2` | common |
| `0x80007410` | `mcr p15,#1,r11,c15,c2,#0` | common constant write |
| `0x80007418` | `mrc p15,#1,r11,c15,c0,#1` | common |
| `0x80007420` | `mcr p15,#1,r11,c15,c0,#1` | common |
| `0x80007428` | `mrc p15,#1,r11,c15,c3,#6` | common |
| `0x80007430` | `mcr p15,#1,r11,c15,c3,#6` | common |
| `0x80007438` | `mrc p15,#1,r11,c15,c0,#3` | common |
| `0x80007448` | `mcr p15,#1,r11,c15,c0,#3` | common |

With selector `0x10`, the unpatched static path selects 17 of them: eight reads and nine writes. For selector `0x20`, the six alternate instructions run and then join the common code. For selector `>=0x30`, the `0x800073c4/0x800073cc` pair is skipped. None of these facts establishes the hardware meaning of Apple S5L8950X registers on Krait.

The tested v3 entry carrier replaced `0x800072fc` with a branch to a pre-cache callback and returned to Android after validating initial tables. The later corrected post-MMU v3 carrier replaced `0x72fc`, bypassed the c15 block at `0x7378`, and intercepted the first instruction after the SCTLR/DSB/ISB sequence at `0x74b4`. On the same serial-bound device session as a fresh stock control it generated `aries.xnu=mm1`, and the same kernel boot ID reached Android `sys.boot_completed=1`. This proves **skipped cache loops + skipped c15 block + MMU/cache enable + identity callback fetch + five matching table assertions + the audited state-restoring return**. It does not establish that the real cache-by-way sequence is safe on Krait or that the skipped c15 instructions are compatible.

The first v1 transfer returned fastboot OKAY without an immediate observation. A later same-image run after a stock control returned Android to completion with the original `user_debug=31` and no generated marker; it is **inconclusive** for the MMU path. v2 only relaxes the IRQ/FIQ entry guard and must be evaluated as a new carrier after its own stock control. The fresh stock control passed (boot ID `e684c305-4062-44f7-9bd9-1ad39b767dce`); the v2 run then returned Android (boot ID `6ad56cff-4377-4c52-a943-df901fe7575d`, kernel `3.4.113-perf-gd0a163f`) with `/proc/cmdline` still carrying only `user_debug=31` and no generated marker, so it is likewise **inconclusive**.

## Exact CRn=c15 candidates outside the A32 entry

All 32 entries below came from the mode-correct, nearest-symbol Thumb scan. They are path candidates in the listed ranges, not statements that normal cold boot reaches each path.

| Function/range | VM addresses | Candidate path classification |
| --- | --- | --- |
| `_flush_dcache` (`0x800d3fb2–0x800d4eb2`) | `0x800d40c2`, `0x800d40d8`, `0x800d4210`, `0x800d4226`, `0x800d42aa`, `0x800d44e8`, `0x800d4724`, `0x800d490c` | Cache-maintenance helper. Direct callers include memory-object/page operations, `pmap_find_phys`, `cpu_broadcast_xcall`, and other flush helpers. The separate A32 code island at `0x8000540c` contains `BLX 0x800d424e` into this function, but it is not on the `LC_UNIXTHREAD` flow from `0x80007084` through `BX LR` at `0x80007518`. Conditional runtime path; not proven as an `arm_init` cold-start call. |
| `_ml_get_wake_timebase` (`0x800d5b0c–0x800d8d24`) | `0x800d5c04`, `0x800d5c0c` | Wake/timebase path. Calls enter internal offsets or may use indirect paths; not proven to be part of the first `arm_init` continuation. Conditional runtime path. |
| `_clock_interval_to_absolutetime_interval` (`0x800df18c–0x800e0f5c`) | `0x800dfe6e`, `0x800dfe74`, `0x800dfe7a`, `0x800dfe80`, `0x800dfe86`, `0x800dfe8c`, `0x800dfe92`, `0x800dfe96`, `0x800dfe9a`, `0x800dfe9e`, `0x800dfea2`, `0x800e0288`, `0x800e02a0`, `0x800e02a4` | Clock/time conversion helper with direct callers including IOKit timer-event and time-conversion routines. Path-specific; no evidence that any block is on the first reset-to-`arm_init` path. |
| `_kdp_register_callout` (`0x800e0f5c–0x800e2dbc`) | `0x800e1906`, `0x800e1914`, `0x800e191a`, `0x800e1920`, `0x800e19a0`, `0x800e19aa`, `0x800e19b0`, `0x800e19b6` | Debugger/KDP callout-registration cluster. No direct `BL` to the symbol entry was found in the reproduced scan; indirect registration/control flow remains possible. Do not mark unreachable. |

The two additional unlabelled A32 writes are `0x80002904: mcr p15,0,r0,c15,c10,#2` and `0x80002978: mcr p15,0,r0,c15,c14,#2`. Each sits in a short DSB/MCR/DSB/return helper-shaped sequence, but neither has an nlist symbol or direct caller in the reproduced symbol-bounded scan. They are unresolved entry candidates, not proven reachable or dead.

`0x80365370` decodes as an `MRC2` only because the `_ZN14IOPMrootDomainD0Ev` symbol range spans a literal pool: the bytes are `0xfffffe1c`, reached after a return/NOP context. Treat it as data, not a privileged-register instruction. Two further skip-data `MRC2` candidates at `0x80329a58` (after an unconditional branch) and `0x8036a498` sit in suspect symbol gaps. They are retained in the raw candidate count, not the patch list.

The 181 other default-scan occurrences use CRn=c9, CRm=c15; they are not the Apple CRn=c15 set above. Six unlabelled Thumb instructions at `0x800bf8b0`, `b8be`, `b8ca`, `b8d6`, `b8e2`, and `b8ec` also use c9/c15. They merit separate cache/PMU review if a later path reaches them, but must not be patched as though they were part of the entry's Apple c15 block.

## Classification result and next work

- **Entry A32 block:** exact branch conditions are known. The current MMU probe bypasses it wholesale. The c15 system-register semantics and the skipped cache-by-way loop remain unvalidated on Krait.
- **Other named Thumb functions:** real decoded, path-specific candidates; they require call-path review as startup advances. Their mere presence does not justify an unconditional patch.
- **Unlabelled helper sequences and skip-data MRC2s:** unresolved or likely data as stated above; no new patch based only on the decode.
- **The visible `arm_init` progress checkpoints are `0x800d61ae` and `0x800d63e2`:** console v2 displayed `ARM_INIT ENTERED` before resuming at `0x800d6158`. Console v3 drew its fifth line at `0x800d61ae`, proving the first platform-dependent call and return store completed, but not its own replay. V4 fixed both the `movt r0,#0x2f` immediate and APSR-changing alignment fill, then displayed `ARM STATE` at `0x800d63e2` after CPU-data/TTBR saves. That line is before replay/resume at `0x800d63ea`; the user reported no visible progress afterward and manually rebooted. The XNU path does not automatically return to Android. Do not mistake USB disappearance or a user-initiated restart for a probe-generated result.

### Exact continuation through console v3

The no-console MMU probe branches away at `0x800074b4` and returns to Android. The separate console v1–v3 candidates continue the XNU path. The local iOS 10.3.4 flat image and entry audit show:

| Address | Observed cold-path action | Why it matters |
| --- | --- | --- |
| `0x800074b8–0x80007518` | Continues A32 setup. With entry `r1=0`, the compare/branch at `0x800074c8–0x800074cc` takes the path through `0x80007500–0x80007514` to initialize VFP state, then `BX LR` at `0x80007518`. | `mm1` does not test this continuation. The entry's LR comes from literal `0x803d2034`, value `0x800d6151`, so the next fetch is Thumb at `0x800d6150`. |
| `0x800d6150–0x800d6158` | The v2 hook emulates the exact first three prologue instructions, draws its fourth line, restores `r0`/LR, and branches to Thumb `0x800d6158`. | The visible line occurs before the branch; execution of the resumed instruction is not yet proven. |
| `0x800d6158–0x800d6162` | Aligns the stack, installs it, then executes `vst1.64 {d8,d9}, [r4:0x80]` at `0x800d6162`. | This is the first short continuation milestone after the visible entry hook and exercises the VFP state enabled by the A32 cold path. |
| `0x800d6178–0x800d6180` | Prepares and calls `_memmove` at `0x80008fa6` with `r2=0x13c` bytes of boot arguments. | Its return at `0x800d6184` proves the initial argument copy completed; later XNU uses the copied block. |
| `0x800d619e` | Calls a stripped helper at `0x800d5862` using the processor object. | It initializes fields and calls `bzero`; the exact high-level symbol name is not established. |
| `0x800d61a8` | Calls Thumb `0x8036ed06` with `r0=0`, `r1=r8` (the original boot-args pointer). Its behavior matches the first `PE_init_platform(FALSE, args)` call in later ARM XNU, but that attribution is corroborated inference, not a symbol in this stripped iOS 10 image. | This is a substantive platform-dependent gate. The candidate boot-args template has zero-filled bytes after `topOfKernelData`; if the later-version `deviceTreeP` offset is the same, it is null. Audit exact callee behavior and this ABI assumption before interpreting a return as platform compatibility. |
| `0x800d61ac–0x800d61ae` | On return from the call, stores `r6=0` as a halfword through `r5`, then continues at `0x800d61ae`. | The v3 fifth line proves this call returned and the store completed. It does not prove instructions after the progress trampoline resumes at `0x800d61b6`. |

The exact call path was further traced. Current boot-args bytes at `+0x30` are zero, the stripped call target at `0x8036ed06` reads/caches that pointer and follows the `vm_initialized=0` branch. The null-tree state sends lookup to an explicit error return at `0x8036e20e–0x8036e23c`; later boot-arg parser calls see the zero command-line field, then the callee reaches its epilogue at `0x8036f604–0x8036f60a` and returns to `0x800d61ac`. Later ARM XNU source corroborates the likely `PE_init_platform(FALSE,args)` identity. Confidence is medium-high that this initial call returns with the null-tree template, but it does not establish valid Aries platform setup.

Console v3 at `0x800d61ae` displayed its fifth-line checkpoint and proves the first platform-dependent call returned. It does not prove the trampoline replay or later initialization. The local source bytes `4b f6 8e 60 c0 f2 2f 00` decode as `movw r0,#0xbe8e; movt r0,#0x2f`; v3 encoded `movt #0x2f00`. Its `.balign 4` after APSR restoration also emitted `00 00`, decoded as `movs r0,r0`, changing N/Z. V4 byte-compares both replay pairs to their pinned source bytes, inserts flag-preserving NOPs, and resumes through aligned PC-relative loads. V4's `ARM STATE` line reached `0x800d63e2` after the `0x800d63aa` CPU-data helper and TTBR0/TTBR1/TTBCR saves at `0x800d63ba–0x800d63ce`; it does not prove the MOV replay or resume at `0x800d63ea`. If resumed, the path builds a timebase input from global object `0x80456a80 + 0x24` and calls Thumb helper `0x800de7d0` at `0x800d6420`. The earlier `PE_init_platform` body has a branch at `0x8036f1e1` that stores `0x186a0` (100000) to that field; with denominator 1, the helper's validation is statically consistent with returning. Boot-argument parser calls follow at `0x800d643e` and `0x800d646a`, entering `0x8036e4f4`; the zero-filled command-line area has a parser early-return path. No definite failure in these calls is established by static review. Later Aries ADT/PExpert, device and driver initialization remain unverified. The console probe does not reuse `identity_exit` to return to Android: that exit was designed for pre-MMU/post-MMU guard failure, before CPACR/VFP and `arm_init` state changes. Android after v4 was a user-initiated reboot; its boot ID is not candidate self-report. No one-checkpoint-at-a-time probe is planned.

### Observation-channel gate

Neither candidate channel has a verified physical handoff today:

- **HSL UART:** the stock ROM config contains `CONFIG_SERIAL_MSM_HSL=y`, `CONFIG_SERIAL_MSM_HSL_CONSOLE=y`, and the Android command line uses `console=ttyHSL0,115200,n8`. Later user-provided Mi-Two schematics and the public Aries pinmux/device/driver sources identify an AP candidate: GPIO82/83 `DEBUG_UART_TXD/RXD`, GSBI7 / reference `ttyHSL0`, U708 headset/UART switch selected by GPIO62, then J700 headphone connector. This replaces the earlier software-only uncertainty; the Mi 2S board revision, actual populated path, plug contacts, electrical level, and ABOOT handoff state remain unverified. The separate `MSM_DEBUG_UART_PHYS=0x16440000` macro is not this APQ8064 GSBI7 resource (`0x16640000` in the reference tree). Full source/page evidence and limits are in [aries-uart-notes.md](aries-uart-notes.md). No adapter or voltage selection follows from the schematic alone.
- **Inherited ABOOT framebuffer:** Android's `/dev/fb0` parameters do not identify ABOOT scanout. The installed ABOOT provided same-binary Mi-Two layout/refresh evidence, and the stock command-panel control subsequently passed user visual confirmation plus Android completion in boot ID `01f04119-f2ba-4357-92f2-21c64102b4b6`. This bounded pre-Linux test does not establish continuing XNU framebuffer ownership. See [aries-aboot-display.md](aries-aboot-display.md) and [aries-display-probe.md](aries-display-probe.md).
- **Command-panel update gate:** the pre-Linux display gate and post-MMU text through the CPU-data/TTBR stage are visually positive. V4 does not prove its continuation at `0x800d63ea`; the later timebase helper and parser are static landmarks within the broad XNU path audit, not planned screen stops. Any Android recovery after a screen observation remains user-initiated; no automatic return is part of these candidates.

#### Is a Mi 2 schematic enough for the Mi 2S UART?

The public Xiaomi APQ8064 board source has `MACHINE_START(APQ8064_MTP, "MI 2")` and routes it through the same generic APQ8064/MiTwo init callbacks used by this Aries Linux build ([source](https://github.com/XKYMKXY/android_kernel_xiaomi_msm8960/blob/lineage-18.1/arch/arm/mach-msm/board-aries.c#L4514-L4524)). This makes a Mi 2 document potentially useful as a **generic SoC/board-family reference**. It does not identify the PCB revision, prove that the Mi 2 and Mi 2S netlists match, or establish that their UART pads, connector routing, resistor options, and I/O voltage are identical. The software tree contains no Mi 2 vs Mi 2S UART-SKU selection that resolves those hardware questions either.

The subsequently supplied PDFs establish a concrete Mi-Two circuit: GPIO82/83 → U708 → J700, independently corroborated by the public software's headset/UART selector. This is enough to continue targeted analysis. A package labeled **Mi 2** still does not establish the user's Mi 2S board revision, actual populated circuit, or a verified adapter pinout. The exact Mi 2/Mi 2S hardware match remains unconfirmed; see [aries-uart-notes.md](aries-uart-notes.md).

Two user-provided point-map files were later inspected read-only without installing their large viewer:

| File | SHA-256 | Raw model/point and signal clues |
| --- | --- | --- |
| `小米点位图+小米M2移动版.pcb` | `f009a50763f1f59add5409542a157850113380bb8c7ff595d49c2d98c04b0861` | Internal title `M2移动版.pcb`; 47 distinct literal `M2S_X…` labels (157 occurrences), plus `UART_RX`, `UART_TX`, `DEBUG_UART_RXD`, `DEBUG_UART_TXD`, and U704 UART labels. |
| `小米点位图+小米2A.pcb` | `3a89ddf33f693ba8273df4df28889eb6e8e5748e2482e0090249099f027123f4` | Internal title `小米2A__思源电子_R.pcb`; 10 distinct `M2S_X…` labels (30 occurrences) and debug-UART net names, but no standalone `UART_RX/TX` pair. |

The files share a proprietary binary signature and contain PCB/CAM metadata such as `DOC_TESTPOINTS`, `CAM_VERSION=V2007.0`, and `PPCB_NOT_CONNECTED_NET_NAME`. The M2 mobile file's `M2S_X…` labels include structured objects: `M2S_X51` at file offset `0xB4EE01` carries object ID `0x19F72`, repeated in another table at `0x5B41D1`; `M2S_X54` has a further cross-table ID. Do not generalize this repetition to every `M2S_X` label. The file also contains `UART_RX` / `UART_TX` records at `0x1041725` / `0x1041795` and nearby `TP815`, `TP812`, and `TP806` records (IDs `0x1F992`, `0x1F993`, `0x1F994`). Those UART/TP object IDs are a different namespace from the `M2S_X` IDs, and no explicit connectivity edge between them has been identified. Text-table proximity does not prove those test points carry UART. The same file also contains `DEBUG_UART_RXD/TXD`, while the 2A file contains only those debug-UART names and no standalone `UART_RX/TX` pair. Later Mi-Two schematics distinguish the MDM9215M `UART_RX/TX` pair from the AP `DEBUG_UART_*` pair, with only NM-marked optional bridges between the nets; see [aries-uart-notes.md](aries-uart-notes.md).

The raw evidence supports continuing to inspect the M2 mobile file without immediately downloading the 200+ MB Baidu viewer, but does not yet prove the board revision, connect any UART net to a physical pad, establish voltage, or certify the exact Mi 2S PCB. Those relationships still need a reliable decoder/viewer or seller-provided preview of the relevant board layer. Do not wire from the strings alone. The large Baidu viewer has not been downloaded or run.

#### Local partial viewer test

To test whether a small open-source decoder could display this file, the user-authorized local preview page `out/pcb-viewer/index.html` was built with the MIT-licensed [tscircuit/padsts](https://github.com/tscircuit/padsts) parser bundle. No 200+ MB viewer was installed. Served only on loopback at `http://127.0.0.1:8765/out/pcb-viewer/index.html`, it loaded both local files as PADS native binary `0x2027`. The parser output is useful as a **placement-only coordinate view**:

| File | Parsed placements | Parsed paths / pads / holes | Parser geometry warnings |
| --- | ---: | ---: | --- |
| M2 mobile | 1,176 | 0 / 0 / 0 | 214,958 unassigned vertex candidates; outline not decoded for 0x2027; route marker not identified; 170 text candidates rejected. |
| Mi 2A comparison | 1,052 | 0 / 0 / 0 | 214,393 unassigned vertex candidates; outline not decoded for 0x2027; route marker not identified; 149 text candidates rejected. |

In the M2 mobile placement records, `UART_RX` is at the experimental parser coordinate `(-48.14, 12.48) mm` and `UART_TX` at `(-49.26, 12.49) mm`. Nearest TP-* placement labels by Euclidean distance in that same parser output are:

| UART placement | Nearby TP placement labels | Parser-coordinate distances |
| --- | --- | --- |
| UART_RX | TP809, TP610, TP805 | 2.52 mm, 2.65 mm, 3.54 mm |
| UART_TX | TP809, TP610, TP805 | 3.57 mm, 3.61 mm, 4.35 mm |

The page displays this as “坐标邻近度（不是连通性）”. These are distances between experimental **placement origins**, not pad-center measurements. The parser's section-24 connection records are explicitly experimental; it recovered zero connections for this file. It also decoded zero pads, zero board outline paths, and zero copper/route paths. Thus the page can support visual triage of placement neighborhoods but cannot prove TP809/TP610/TP805 is on either UART signal, show where to solder, or report electrical levels. No pad/net connectivity was inferred from proximity. The page and bundled parser stay under ignored `out/pcb-viewer/`; `pcb/` is local and untracked (not covered by the current `.gitignore`) and must not be staged or published with the documentation.

Once either channel is supported by physical evidence, add output that can remain active from the loader through the Thumb entry and the next platform call. Until then, do not guess a UART pin/voltage or framebuffer address, and do not drop the Android return path for a supposedly observable boot.

After an `arm_init` path is observable, the smallest platform plan is:

1. **Establish the exact handoff data.** Same-version iBoot statically writes `boot_args.Revision=2`, places `DeviceTree` pointer/length at offsets `+0x30/+0x34`, and obtains `Version` from a SoC MMIO field at `0x3f500000` (actual value not yet known). Preserve those observed field offsets; do not invent a fixed version or tree length.
2. **Build a deliberately small Aries ADT.** Use the existing N41 parser only to learn Apple ADT serialization/property types. Add root identity, `/chosen/memory-map`, `/cpus` with Krait identity/state, and a bounded memory description consistent with this tested boot's `physBase=0x84000000`, `memSize=0x03000000`. Add `arm-io` ranges and master interrupt-controller/timer nodes for APQ8064. Avoid Swift/S5L8950X nodes and the 16 Apple `MemoryMapReserved-*` placeholders from N41. Do not emit frequency properties until source and encoding are verified.
3. **Add an explicit APQ8064 platform path.** Later ARM XNU shows `PE_init_platform`→`DTInit`/machine identify, reads `arm-io/ranges`, and maps the master interrupt-controller and timer `reg` entries. Its generic timer selector has no APQ8064 branch. A minimal port therefore needs a QCOM-specific identify/map path plus timer/decrementer callbacks, rather than labeling Aries as an Apple SoC. Linux 3.4.113 sources corroborate GICD/GICC `0x02000000/0x02002000`, MSM timer `0x0200a000`, DGT/GPT `6.75 MHz/32768 Hz`, and PPI `17/18`.
4. **Use continuing observation.** Before dropping the Android return path, verify an externally accessible output channel and its electrical/mechanical handoff. If HSL pads and levels are independently established, capture a minimal `115200` UART stream through `arm_init`/timer tests. If a same-ABOOT scanout profile is established, first pass the stock screen-positive-control gate in [aries-display-probe.md](aries-display-probe.md). The stock kernel config alone does not satisfy either gate.

Exact iOS 10 ADT property encoding, active PExpert call sites, GIC interrupt tuples/acknowledgement, `tbd_ops` timer callbacks, and UART pad/pinout remain blockers. The iPhone N41AP ADT and Swift timer ops cannot be reused unchanged. The first objective after the verified `mm1` is sustained, externally observable entry into Thumb `arm_init`; do not add more return-to-ATAG micro-checkpoints.
