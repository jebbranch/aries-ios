# Aries on-device display progress probe

## Current result

The display-progress code is an offline-only, opt-in extension of the RAM MMU probe. No physical framebuffer address has been established for the current Aries ABOOT handoff, so no usable screen profile exists and this feature has not been run on the phone. The MMU v3 result itself was verified via generated ATAG status; the candidate did not draw any screen marker.

Fresh unprivileged reads now confirm that the installed Android display is a **MIPI DSI command-mode panel** (`msm_fb_type=mipi dsi cmd panel`, debugfs type 9). The current pixel writer does not trigger MDP/DSI transfers. Before using it, independently prove that the same ABOOT handoff keeps updating the buffer, or implement and validate the required refresh path. A retained fastboot frame is not that evidence. Installed-Linux extraction, live readings and the ABOOT investigation plan are recorded in [aries-display-handoff.md](aries-display-handoff.md).

The observed Android mode (`msmfb44_90801`, 720×1280, 2944-byte stride, 32 bpp) is not an ABOOT video contract. The public Aries Linux board code allocates a framebuffer during Linux machine setup (`apq8064_allocate_fb_region()` / `apq8064_init_fb()` in `board-aries-display.c`), so its address and pixel layout cannot be attributed to the earlier bootloader. Workspace searches found no matching ABOOT/LK binary and no bootloader-provided scanout metadata in the saved device reports. The Marble note in [display-notes.md](display-notes.md) documents the useful sequencing idea, not values that can be copied.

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

The writer is ARMv7 code and performs no allocation, stack access, timer/MMIO access, panel reset, or backlight operation. It accepts only opaque linear RGB formats with word-aligned row pitch and a full, non-overlapping reserved range. The MMU probe also refuses a profile whose `stock_probe_sha256` does not match the exact stock control image that the profile builds. This binds later XNU visual output to the stock display probe that must first be visibly confirmed.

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
  "evidence": "same-ABOOT source or direct handoff evidence",
  "stock_probe_sha256": null
}
```

Values must come from the same ABOOT image / boot mode being tested and must establish that the panel is scanning this range, its geometry/format/pitch, and the complete range's ownership. Linux `/dev/fb0` values are not acceptable evidence for those fields. The first profile leaves `stock_probe_sha256` null. Build a stock display probe, run it only after the normal serial/product identity and same-session stock positive-control checks, and update the profile with its SHA-256 only if the on-device checker is visibly confirmed and Android completes. The XNU display build then checks that SHA before adding any screen writes to the MMU carrier. If the stock image is not visibly confirmed, do not continue to the XNU display candidate.

The current tree contains neither this profile nor same-ABOOT evidence for it. Therefore no screen-writing image has been emitted. The separately documented no-display MMU v3 did run and generated `aries.xnu=mm1`, but that result does not test framebuffer handoff. Resolving the address by guessing or by substituting Android's `fb0` is explicitly out of scope. Once the profile is available, the next screen test is the independent stock positive control followed by the stock display probe in the same one-device session; only a visibly confirmed stock marker can unlock the XNU screen build.

## Validation already performed

- Unit tests exercise the geometry/overlap/format gates and assemble the standalone 4 KiB prefix against a synthetic profile. The synthetic address is test data, not an Aries device estimate.
- The no-profile MMU image rebuilt locally at 27,854,848 bytes and SHA-256 `6eb4e3679d5582af2a072618d845ff88c529ed84052562477830c05dc5161115`, byte-identical to the separately rebuilt no-display candidate from the same pinned inputs.
- The optional screen-enabled MMU carrier also assembled successfully in memory against a synthetic profile; it was not written as an output artifact, run on hardware, or treated as scanout evidence.
