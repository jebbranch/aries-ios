# Aries display handoff: installed Linux and the ABOOT evidence gap

## Result

The phone's primary display is confirmed as a **MIPI DSI command-mode panel in the installed Android kernel**. A fresh, unprivileged read of `/sys/class/graphics/fb0/msm_fb_type` returned `mipi dsi cmd panel`; `/sys/kernel/debug/msm_fb/0/type` returned `9`. This was collected on `aries` / `MI 2S`, both serial properties `433a63de`, kernel `3.4.113-perf-gd0a163f`, Android `sys.boot_completed=1`, and kernel boot ID `ee9c3f08-738d-4263-8da8-a2e7c86604d9`. No reboot, RAM boot, root, framebuffer write or display-register access was performed in this round. The RAM-boot count remains 17.

Writing pixels into RAM alone is insufficient unless the inherited ABOOT path is independently proved to keep transferring them. A command-mode panel can retain an old frame without continuous host-memory scanout, so the static fastboot picture cannot establish ongoing memory fetches. Android's command mode alone does not prove ABOOT's setup. The subsequent authorized ABOOT copy supplied the static configuration/refresh path, and its independent stock visual test now passed, as recorded in [aries-aboot-display.md](aries-aboot-display.md). XNU mapping and refresh integration remain unverified.

The original [display probe](aries-display-probe.md) only stored pixels and issued a barrier. The subsequent same-ABOOT stock command-refresh extension has now passed visual verification and Android completion; see [aries-aboot-display.md](aries-aboot-display.md). The MMU/XNU writer still lacks command refresh and rejects that profile.

## Reproducible extraction of the installed Linux kernel

The saved stock boot image contains an **XZ**, not gzip, compressed Linux Image. The first XZ magic at zImage offset `0x34db` is not a valid stream. The real stream starts at `0x35b8`; it consumes 5,159,740 bytes and leaves 60 trailing bytes in the 5,173,552-byte zImage. A failed gzip scan of the compressed kernel did not establish that IKCONFIG was absent.

Run locally:

```sh
python3 tools/extract_aries_linux.py \
  out/boot-probe/installed-android-boot.img \
  --output-dir out/display-research
```

The reader pins the stock boot SHA, validates the v0 image and ARM zImage layout, skips false XZ signatures, bounds decompression, requires exactly one complete Linux payload, and validates the embedded IKCONFIG gzip stream. It never connects to a device. All outputs remain under ignored `out/`.

| Material | Bytes | SHA-256 |
| --- | ---: | --- |
| Saved installed stock boot | 6,930,432 | `fd2ff865c1c5d781f417c2e8f1707d13992db1ded5ad20c67a7dd950d1ae64ff` |
| zImage | 5,173,552 | `fde16c955b53c19d81774ce0f3b4b7e7f0ea401b7ae898e55a448154048a27e9` |
| Uncompressed `installed-linux.Image` | 18,935,972 | `5a50c3142acde06b576b05ba8bf5df2cbfb4a9e973192a32b97a5d80060c18db` |
| `installed-linux.config` | 100,081 | `baa51f513c002ecd05b69f6807381ab3f75f2f5246c15728d40d4ed8fe4dc7bf` |

The embedded banner is Linux `3.4.113-perf-gd0a163f`, built 2019-03-01 with GCC 4.9; it matches the live kernel release. The config enables `CONFIG_ARCH_APQ8064`, `CONFIG_MACH_MITWO`, `CONFIG_FB_MSM_MDP40`, MIPI DSI, Renesas, Hitachi command-mode and Sharp video-mode panel support, triple buffering, MSM IOMMU, IKCONFIG, kallsyms and debugfs. `CONFIG_THUMB2_KERNEL` is disabled. **Both panel modes are compiled in**, so the config alone cannot select the active panel; the live `msm_fb_type` read supplies that evidence.

The snapshot also has `CONFIG_MSM_UART_HS_USE_HS=y`. This resolves the previously unknown build-time macro for this saved installed kernel, without establishing GPIO states at ABOOT handoff or a working headset UART.

## Installed-binary checks

For this offline audit, `vmlinux-to-elf==1.4.0` was installed only under `out/display-research/host-tools/` and its `KallsymsFinder` recovered **94,226 symbols**. It is optional investigation tooling, not a project or CI dependency. The derived symbol table and disassembly remain local. The tool's generic upstream-Linux database result is not evidence for the Xiaomi source revision.

The symbolized Image base is `0xc0008000`; checks against the actual instruction bytes and PC-relative string literals give:

| Installed Linux function | VA | Evidence / use |
| --- | --- | --- |
| `msm_fb_detect_panel` | `0xc016a620` | Compares machine IDs 3949 and 4180; that branch resolves the literal to `mipi_cmd_hitachi_720p` at `0xc0d023fd`. The public mach-types file names those IDs APQ8064 MTP and Mi-Two. |
| `msm_fb_msm_fb_type` | `0xc042e25c` | Its type-9 branch resolves to `mipi dsi cmd panel\n` at `0xc0d3b76e`; matches live sysfs and debugfs. |
| `mdp_probe` | `0xc0435c14` | Actual installed display initialization, available for further static comparison. |
| `mdp4_overlay_dmap_cfg` | `0xc043ac28` | Actual DMA configuration routine. |
| `mdp4_overlay_dmap_xy` | `0xc043acf4` | Actual DMA address/geometry setup routine. |
| `mdp4_overlay_dma_commit` | `0xc043eef0` | Actual commit routine. |
| `mdp4_dsi_cmd_overlay` | `0xc0444130` | Actual command-mode update path. |
| `apq8064_allocate_fb_region` | `0xc0f10cf0` | Linux framebuffer allocator, distinct from ABOOT buffer ownership. |
| `apq8064_init_fb` | `0xc0f10e50` | Linux board display registration. |
| `mipi_cmd_hitachi_720p_pt_init` | `0xc0f261f8` | Writes 720/1280 and type 9; resolves the same Hitachi command-mode client string. |

These are **Linux virtual function addresses**, not physical framebuffer addresses or XNU patch locations. The public tree's short revision `d0a163f` was not available at the tested raw URL; do not claim an exact source checkout for this binary.

## Fresh unprivileged runtime readings

The inventories were saved locally in `out/device-info-20261229_023645/` and `out/device-info-20261229_023946/`; the latter includes software-state debugfs values. `tools/aries_device_inventory.sh` now records these read-only attributes for future rounds.

| Interface | Value | Interpretation |
| --- | --- | --- |
| `fb0/name` | `msmfb44_90801` | Linux framebuffer ID. |
| `fb0/msm_fb_type` | `mipi dsi cmd panel` | Current Linux panel mode. |
| `fb0/bits_per_pixel`, `fb0/stride` | 32, 2944 | Linux memory layout. |
| `fb0/virtual_size`, `fb0/modes` | `720,3840`, `U:720x1280p-0` | Triple-height Linux allocation / visible mode. |
| debugfs `type`, `xres`, `yres`, `bpp` | 9, 720, 1280, 24 | Panel-side format is distinct from 32-bit framebuffer storage. |
| debugfs `clk_rate` | 450,000,000 | Panel-info clock field; do not label it as a measured MDP/core clock. |
| debugfs `panel_power_on`, `frame_count` | 0, 0 | Software-state readings at collection time, not ABOOT state or proof of a broken panel. |

The ABOOT symlink resolves to `/dev/block/mmcblk0p8`. Its sysfs size is 8192 sectors, or **4,194,304 bytes**. It is `root:root`, mode `0600`; the ordinary ADB shell is UID 2000 and cannot read it. After these unprivileged readings the user explicitly authorized one read-only ABOOT acquisition; the validated local copy, transport details and static results are in [aries-aboot-display.md](aries-aboot-display.md).

## Public source cross-checks and limits

Linux reference: [XKYMKXY/android_kernel_xiaomi_msm8960, lineage-18.1](https://github.com/XKYMKXY/android_kernel_xiaomi_msm8960/tree/lineage-18.1). Copies are local under `out/display-research/linux/`.

- `board-aries-display.c:102–106` selects the Hitachi command client for Mi-Two; `:145–155` allocates a new Linux framebuffer; `:241–254` selects MDP revision 4.4 and split IOMMU domains.
- `mipi_hitachi_cmd_720p_pt.c:44–55,85–116` configures 720×1280, command mode and software/TE triggers. The client label is not a live manufacturer-ID read.
- `msm_fb.c:299–343,444` exports the read-only panel type attribute. Its software-state debugfs fields are created at `:1772–1815`.
- `devices-8960.c:2844–2876` assigns MDP base `0x05100000` and DSI base `0x04700000`.
- `mdp4_overlay.c:638–651` programs DMA-P address/stride/size at MDP offsets `0x90008` / `0x9000c` / `0x90004`. These correspond to **register addresses** `0x05190008`, `0x0519000c`, `0x05190004`; none of those constants is a framebuffer address. Runtime buffer addresses can also belong to an IOMMU domain.
- `mdp.c:2937–2978` has a *conditional* continuous-splash import path reading size/address from DMA-P registers. It then copies the buffer and changes the address. Its existence does not establish that the installed board enables it or that its old buffer survives Linux boot.
- `mdp4_overlay_dsi_cmd.c:600–608,651–657` explicitly kicks DMA in its blit paths, illustrating why passive pixel stores are not a complete command-panel updater.
- `mdp_debugfs.c:167–215` shows that reading its register endpoint also controls clocks. The ordinary inventory intentionally excludes raw-register debugfs reads and all offset writes.

LK reference: [msm8916-mainline/lk2nd](https://github.com/msm8916-mainline/lk2nd), master snapshot, **not Xiaomi's installed ABOOT**. `app/aboot/aboot.c:1283–1304` calls display shutdown before entry; `platform/msm_shared/mdp4.c:376–402` conditionally preserves video output but its command-off path stops DMA; `platform/msm_shared/display.c:454–456` can retain panel power under continuous splash. Thus even “panel kept alive” does not by itself prove that DMA still updates pixels. Its evaluation-board framebuffer constants are not Aries candidates.

| Reference file | SHA-256 |
| --- | --- |
| Linux `board-aries-display.c` | `9d6c0a697f8dbd6badc7da124dc6a41063de53b966520060e3681cceb7be1b62` |
| Linux `mipi_hitachi_cmd_720p_pt.c` | `916f57bd5b3b314c9c842f62ce7c5beeda6ff6131d6fac30295b5298d8fcd825` |
| Linux `mdp.c` | `697b571c2b26154796e42ebe60656d67bd40aff394367892a02ce3f369bfd0ec` |
| Linux `mdp4_overlay.c` | `e7f39a06c029711256c702a203e4eb09d36ddd4e946cd62866a38cbee64f276c` |
| Linux `devices-8960.c` | `1b8caa5e143d65e2169cbbec083a39eac4e96174a1a6ffd7c4fcfabc2d2542bf` |
| LK `app/aboot/aboot.c` | `856014e10205d5108ba414d7ab756af894f9e69498a2ae5816312002a0284a47` |
| LK `platform/msm_shared/mdp4.c` | `c85018c55965ad4079723cb68603af8765d7d9de685d919633b461636cd0a184` |

## Next gate

1. **Completed offline:** obtained and pinned this device's ABOOT, traced Mi-Two framebuffer setup/refresh/cleanup, and built a bounded independent stock command-panel control. No bootloader update was needed.
2. **Completed on device:** same-session stock positive control, then command-panel checker visibly confirmed by the user and Android completion verified in the candidate boot ID. The runtime register guards alone were not the success evidence.
3. **Next:** carry the confirmed mechanism into continuing XNU execution and across its MMU mappings, with an embedded bitmap font. Keep `mm1` as the final Android-return XNU checkpoint; do not add another entry micro-checkpoint. No further device operation until the next candidate is ready and the user is notified.

UART remains an optional route with unresolved wiring/electrical gates. No headphone adapter or disassembly is needed for the software investigation described here.
