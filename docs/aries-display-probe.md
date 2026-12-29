# Aries on-device display progress probe

## Current result

The independent stock command-panel control has now **passed on hardware**: the user saw the checker, and the same candidate boot completed Android with verified identity and marker. The installed ABOOT supplies the Mi-Two layout (`0x89100000`, 720×1280 RGB888, stride 2160) and refresh path; the exact artifact, predeclared acceptance criteria and paired boot IDs are in [aries-aboot-display.md](aries-aboot-display.md). This proves pre-Linux output, not an XNU console. MMU v3 itself was verified via generated ATAG status and drew no screen marker.

Fresh unprivileged reads confirm that the installed Android display is a **MIPI DSI command-mode panel** (`msm_fb_type=mipi dsi cmd panel`, debugfs type 9). The generic MMU pixel writer does not trigger MDP/DSI transfers, so the ordinary MMU build still rejects command-mode profiles. The separate `--xnu-console` path accepts only the pinned, visibly confirmed ABOOT command profile and adds early mappings plus ordered refreshes. Console v1 reached the post-MMU renderer; v2 reached the Thumb entry hook; v3 reached the renderer at `0x800d61ae` after the first platform-dependent call returned. Later audit found v3's MOVT replay and APSR alignment-fill defects after that fifth-line renderer. V4 fixed those issues; two attempts reached the `ARM STATE` renderer at the CPU/TTBR checkpoint `0x800d63e2`, without proving continuation at `0x800d63ea`. The user manually rebooted after both; no panic was reported. This diagnostic writes text once to the ABOOT framebuffer and triggers MDP/DSI; it is not evidence that XNU's own display driver, UI, or live console initialized. Later calls need not each get a screen checkpoint; audit the broader XNU path and use concrete failure evidence. No console candidate Android self-report is available; details and limits are in [aries-xnu-console.md](aries-xnu-console.md). Installed-Linux extraction and live readings are recorded in [aries-display-handoff.md](aries-display-handoff.md).

The observed Android mode (`msmfb44_90801`, 720×1280, 2944-byte stride, 32 bpp) is not an ABOOT video contract. The public Aries Linux board code allocates a framebuffer during Linux machine setup (`apq8064_allocate_fb_region()` / `apq8064_init_fb()` in `board-aries-display.c`), so its address and pixel layout cannot be attributed to the earlier bootloader. The new profile comes from the authorized installed ABOOT copy rather than Linux framebuffer values. The Marble note in [display-notes.md](display-notes.md) documents the useful sequencing idea, not values that can be copied.

## Offline implementation

`shim/aries_display_probe.S` is a standalone 4 KiB stock-carrier probe. After checking SVC mode, little-endian access, MMU/cache disabled, the actual prefix load address, the expected ATAG pointer, and `ATAG_CORE`, it paints only a 64×32 monochrome checker at the profile's `(16,16)` pixel position, issues `DSB SY`, waits a bounded loop, and chains to the appended, byte-preserved stock zImage. A failed entry guard skips all framebuffer writes and chains to stock.

`shim/aries_display_mark.inc` is shared by the standalone probe and an optional build of `shim/aries_ios_mmu_probe.S`. With no screen profile, the MMU source's conditional blocks assemble away and the carrier remains byte-for-byte identical to the no-display build. With a verified profile, the same rectangle changes shape at these points:

| Screen shape | Meaning |
| --- | --- |
| Checker | The loader copied the XNU payload and is about to enter its A32 entry. |
| Horizontal split | XNU reached the already-patched pre-MMU callback at the initial-table checkpoint. |
| Vertical split | The post-MMU callback matched all five table descriptors, wrote `mm1`, and returned to identity code with MMU/cache disabled. |
| One white quadrant | `m01` through `m04`, respectively top-left, top-right, bottom-left, bottom-right, identifies the first four descriptor assertions that failed. |
| Opposite diagonal pair | `m05`: the high-vector PTE assertion failed. |

These are finite checkpoints, not a live PC trace. A frozen checker only proves the shim got far enough to draw it; a frozen horizontal split means XNU reached the pre-MMU callback but has not returned a post-MMU result. A held quadrant or diagonal pattern identifies an `m01`–`m05` descriptor mismatch; the vertical pattern means all five checks passed. Lack of ADB, the static fastboot page, or the absence of a shape cannot identify an exact faulting instruction.

The shared pixel writer is ARMv7 code and performs no allocation, stack access, timer/MMIO access, panel reset, or backlight operation. It accepts only opaque linear RGB formats with word-aligned row pitch and a full, non-overlapping reserved range. The **stock-only command extension** additionally reads four audited DMA registers and writes two fixed refresh triggers; it cannot be enabled with an arbitrary layout or ABOOT digest. For autonomous profiles the MMU probe also requires `stock_probe_sha256` to match the visibly confirmed stock control; this does not yet enable command refresh inside XNU.

## Required profile and test order

The builder has no default framebuffer address or geometry. `--screen-profile` must name a JSON file containing:

```json
{
  "physical_base": "0x...",
  "reserved_bytes": "0x...",
  "width": 0,
  "height": 0,
  "row_bytes": 0,
  "pixel_format": "rgbx8888",
  "refresh_mode": "autonomous",
  "aboot_sha256": null,
  "evidence": "same-ABOOT source or direct handoff evidence",
  "stock_probe_sha256": null
}
```

Values must come from the same ABOOT image / boot mode being tested and must establish that the panel is scanning this range, its geometry/format/pitch, and the complete range's ownership. Linux `/dev/fb0` values are not acceptable evidence for those fields. The first profile leaves `stock_probe_sha256` null. Build a stock display probe, run it only after the normal serial/product identity and same-session stock positive-control checks, and update the profile with its SHA-256 only if the on-device checker is visibly confirmed and Android completes. The XNU display build then checks that SHA before adding any screen writes to the MMU carrier. If the stock image is not visibly confirmed, do not continue to the XNU display candidate.

The same-ABOOT command-mode profile under local `out/` records the visibly confirmed stock image SHA. The no-display MMU v3 generated `aries.xnu=mm1` but did not test display. XNU console v1 reached the post-MMU renderer; v2 reached the Thumb entry hook; v3 reached the fifth-line renderer after the first platform-dependent call returned. The historical v3 trampoline's replay defects occur after that line, so later XNU continuation remains unverified. V4 corrected replay and twice reached `0x800d63e2`, without proving its resume. This one-shot loader diagnostic is not an XNU UI. Resolving addresses by guessing or substituting Android's `fb0` remains out of scope.

## Validation already performed

- Unit tests exercise the geometry/overlap/format gates and assemble the standalone 4 KiB prefix against a synthetic profile. The synthetic address is test data, not an Aries device estimate.
- The no-profile MMU image rebuilt locally at 27,854,848 bytes and SHA-256 `6eb4e3679d5582af2a072618d845ff88c529ed84052562477830c05dc5161115`, byte-identical to the separately rebuilt no-display candidate from the same pinned inputs.
- The former optional screen-enabled MMU carrier was assembled only against a synthetic profile and was not treated as scanout evidence. The command-profile path uses the exact ABOOT digest and visible stock-control SHA. XNU console v1 reached the post-MMU renderer, v2 the Thumb entry hook, v3 the first platform-call return checkpoint, and v4 twice reached the CPU-data/TTBR checkpoint. No console candidate has Android self-report; Android after v4 belongs to manual reboots. The one-shot output does not show later XNU UI or continued execution.
