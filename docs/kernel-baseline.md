# Kernel baseline research

## Pinned source

- Repository: `apple-oss-distributions/xnu`
- Tag: `xnu-4903.270.47`
- Tag commit from GitHub: `f746d8344654d1ee0fc7c2a7914143d806603c9b`
- Snapshot: `third_party/xnu-4903.270.47/`
- Fetch: GitHub archive through `ghproxy.net`
- Integrity check: archive paths were checked for absolute paths and `..`; the SHA-256 of `config/MASTER.arm` (`8c132aba20adf3531ddcbf943a63c7ef5c4af7a5fafe4ca340efb342c7b6ea2a`) and `osfmk/arm/Makefile` (`8101a11bd8c4e32fa0bad242ed84e055aab7d25ac5b1b6581ac6374ceb582610`) matches the contents returned by the GitHub API for this tag.

## Finding

`xnu-4903` is not a ready ARMv7-A kernel base for Mi 2S. It has 32-bit ARM source and recognizes ARMv7, ARMv7s, ARMv7f, and ARMv7k, but the generic ARM board path has explicit ARMv7k assumptions:

- `osfmk/arm/proc_reg.h` selects `CPU_ARCH_ARMv7k`.
- `osfmk/arm/locore.s` calls out the ARMv7k ABI.
- `osfmk/arm/commpage/commpage.c` has an ARMv7k branch gated on `PLATFORM_WatchOS`.

The tree also contains generic ARMv7/ARMv7s support; it is not accurate to label every ARM file watchOS-only. But `config/MASTER.arm` alone does not provide an `aries`/Krait machine config, and the current `ARMA7` path selects ARMv7k. Mi 2S reports ARMv7-A / Krait, so its machine config and ABI assumptions need a deliberate port. Treat `xnu-4903` as a code reference until that audit is done.

The public `osfmk` directories in `xnu-3248.60.10` and `xnu-3789.70.16` contain no ARM directory. There is no direct public iOS 10 ARM32 XNU source baseline in these releases. An iPhone 5 iOS 10 kernelcache is an Apple A6/v7s device-specific binary, not a buildable Qualcomm kernel, but an `m0xnu`-style shim/patch port is a separate path.

## Current route

Use `xnu-4903` as an ARM32 source reference, not the primary kernel baseline. The preferred route is documented in `docs/prior-ports.md`: adapt an iPhone 5 iOS 10 kernelcache/root filesystem with a Mi 2S/APQ8064 shim and kernel patches, then separately audit kernelcache instructions and early boot. Do not infer that a minimal kernel boot means iOS 10 services or SpringBoard will run.
