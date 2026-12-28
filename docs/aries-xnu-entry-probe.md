# Aries iOS 10 entry and page-table checkpoint

This is a RAM-only diagnostic image, not a bootable iOS system. It tests the first concrete iOS kernel milestone while retaining a return path to the installed Android zImage. It does not claim that XNU reaches `arm_init`, PExpert, drivers, or a prompt.

## Why the first candidate was rejected

The initially suggested `virtBase=0x80000000`, `physBase=0x80200000` overlaps the identity mapping needed by the CPU while it is still executing the kernel at physical PC values. The iOS 10.3.4 entry at `0x800071f0–0x80007200` first writes identity slot `0x802` for PA `0x80200000`; `0x80007204–0x80007228` then writes the virtual-to-physical linear map and overwrites that same slot with PA `0x80400000`. The cold path keeps fetching through physical-address-numbered PC values until `BX LR` near `0x80007518`, after setting SCTLR.M at `0x800074a8`. Disabling the map with `memSize<=2 MiB` is not a workaround: the initial stack calculated from the real literal at `0x803d2004` is `0x803e6fb0`, and the Thumb return routine uses it.

The independently checked probe layout uses:

- `virtBase=0x80000000`, `physBase=0x84000000`, `memSize=0x03000000` (48 MiB);
- the kernel physical window `[0x84001000, 0x853f4000)`;
- a 16 KiB-aligned initial table at `0x85400000`, with the required `0xa000` bytes below the reserved end;
- the probe prefix/state/boot-args at `0x84000000–0x84000fff`;
- the stock Android ramdisk at `0x82200000` and the extended kernel section below `0x82200000`.

The candidate kernel window, loader, table and the tested stock ramdisk do not overlap. The full proposed 48 MiB physical map is within the first reported Linux `System RAM` bank `[0x80200000, 0x88e00000)`. This is a candidate based on the recorded runtime memory map, not an ABOOT reservation map or a normal XNU memory map.

## Test image behavior

`tools/build_kernel_entry_probe.py` pins both input identities: the stock Android positive-control image SHA-256 `fd2ff865c1c5d781f417c2e8f1707d13992db1ded5ad20c67a7dd950d1ae64ff` and the iPhone kernelcache SHA-256 `bbc90ec2bd9ce1cc43c6a98b47d39348d63443b5d6c22293f23a1f43bebe4b46`. It makes one guarded A32 branch replacement in the original kernelcache at VM `0x800072fc`, just before the first cache clean-by-set/way instruction. The replacement targets the copied loader at physical `0x84000200`, using the same `+0x04000000` slide as the kernel. Before the checkpoint, XNU has built the initial L1 and high-vector tables, but has not executed its cache maintenance, Apple CP15 setup, or enabled the MMU.

At the iOS entry the payload supplies `r0=0x84000800` and `r1=r2=0`; the first argument is a deliberately minimal test block. The checkpoint callback writes `aries.xnu=cp0` before testing the table. It then checks the low unmapped descriptor (`e01` on failure), first linear descriptor (`e02`), last linear descriptor (`e03`), untouched physical-PC identity descriptor (`e04`), high-vector coarse descriptor (`e05`) and high-vector PTE (`e06`). If all comparisons pass, it writes `aries.xnu=pt1`. Every status is written into the existing, unique, equal-length `user_debug=31` word in the original Android ATAG command line. The callback restores the saved Linux entry arguments and TTBR/SCTLR state, then branches to the original zImage at `0x80209000`.

If an assertion fails, its `aries.xnu=e01` through `e06` marker identifies which check did not match. If Linux handoff validation or ATAG/token validation fails before XNU entry, the prefix directly chains to stock Android without any generated marker. Thus a successful Android return without a generated marker is inconclusive. The generated marker is not in the boot-image header.

The v3 branch is at `0x800072fc`, immediately before the cache maintenance loop. It jumps to the loader and skips `0x80007300–0x80007338` (Swift-geometry D-cache clean/invalidate), the later Krait c15 block, and SCTLR.M/C enable. The v3 run demonstrated iOS 10 A32 kernelcache entry, initial boot-argument reads, page-table construction and six matching assertions through that pre-cache checkpoint. It did not test the APQ8064 cache-by-way operations, the remaining CPU-private register path, MMU enable, virtual fetch, Thumb `arm_init`, ADT, timer/GIC, storage, rootfs or userland. The next post-MMU candidate is the entry-stage probe in [aries-xnu-mmu-probe.md](aries-xnu-mmu-probe.md); any `mm1` result would be explicitly limited to skipping the cache loop and c15 block.

## Build and validation completed

The first v1 image was 27,854,848 bytes, SHA-256 `32110f79542ffe4e28c1bc73425c07b6a50b77d2ab5fd39ad6154db465245c2f`; it is an ignored local artifact, not a checked-in release. Its stock ramdisk was byte-for-byte preserved; the carrier header kept the original command line, page size, kernel and tag load addresses, and three-part legacy ID. The kernel section was `26,099,712` bytes. The standalone Krait branch candidate SHA is in [the kernelcache audit](iphone5-kernelcache.md#guarded-krait-patch-candidate); the combined payload adds the checkpoint branch.

The v1 serial-bound device run had stock positive control first (boot ID `1d6fff13-1ebe-46a0-b549-ea65c26ab453`, Android reached `sys.boot_completed=1`). The v1 carrier then returned `Sending OKAY` / `Booting OKAY`; Android re-enumerated as `aries` with serial `433a63de`, reached `sys.boot_completed=1` on Linux `3.4.113-perf-gd0a163f`, boot ID `11b035bb-98a9-4599-9eb7-69a90027c356`, but `/proc/cmdline` did not contain `aries.xnu=pt1`. This is **inconclusive** for XNU entry or the table callback. It confirms the ABOOT command accepted the enlarged container and the Android path returned; it does not prove that the appended tail was resident or that XNU executed. Logs are in the ignored `out/boot-probe/xnu-checkpoint-stock-control.log` and `aries-xnu-tables-v1-fastboot.log`.

The v2 carrier adds equal-length callback-local statuses, so the next result separates “checkpoint callback not reached” (no generated marker) from assertion failure (`aries.xnu=e01` through `e06`) and full table-check success (`aries.xnu=pt1`). Its current build SHA-256 is `c352e8949a825dbeeb1c6ecaabec0b04a53ca031e150e40e19f3be541b9b2199`; the ignored build report is `out/boot-probe/aries-xnu-tables-v2.json`.

The v2 run returned to Android with `aries.xnu=e06`, boot ID `1257317f-7b90-45ce-a749-a8c05dd1c560`, and `sys.boot_completed=1`. This proves the iOS kernelcache reached the patched checkpoint and that the first five assertions passed. Independent instruction review found the diagnostic's sixth load used the wrong L2 slot: XNU builds `0xffff0000 & 0x000ff000`, shifts right by 12 to get index `0xf0`, then indexes the PTE table at `T + 0x9000 + 0xf0*4 = T+0x93c0`. The expected descriptor at that slot is `0x84004412`. The v2 `e06` is therefore a probe-addressing error, not evidence that XNU built the wrong PTE. The run briefly lost ADB; the user reported USB showing `0123456789ABCDEF`, then replugging restored the device. All subsequent commands remained bound to `433a63de`; it again reported `aries`, serial/boot serial `433a63de`, and Android boot completion.

The v3 rebuild reads the corrected slot `T+0x93c0`, with expected descriptor `0x84004412`, and includes the exact slot address/value in its build report. SHA-256: `3be33fcd5bb441c26bb48fac4c756bb4c89bd8cb50bac19861c8c88cdc10b80b`. Its same-session stock positive control reached Android completion with boot ID `07f5e31e-4789-480b-8e9a-cd3193a72c99`. The v3 RAM-only run returned `aries.xnu=pt1`, serial `433a63de`, product `aries`, Linux `3.4.113-perf-gd0a163f`, and boot ID `08209607-1c89-4560-8128-cf594e9010ab`; that Android boot reached `sys.boot_completed=1`. The device log is under ignored `out/boot-probe/aries-xnu-tables-v3-device.log` and the fastboot output is `aries-xnu-tables-v3-fastboot.log`.

This positively confirms: ABOOT accepted and ran the enlarged carrier far enough to return through its preserved stock zImage; the iOS 10.3.4 A32 entry was executed; it read the test boot args, wrote the initial table and high-vector structures; all six values matched; and the callback returned to a complete Android boot with an unambiguous code-generated marker. The patched branch intercepts before the XNU cache set/way loop, so this does not test cache maintenance, Apple c15 setup, MMU enable, virtual fetch, Thumb `arm_init`, ADT or the rest of XNU.

The builder checks section bounds, 4-byte count, boot header, branch range, descriptor model, 16 KiB table alignment, physical range ordering, flat Mach-O identity and the branch-site instruction. Its ELF reader rejects relocation sections, and `.org 0x200` rejects a prefix too large to reach the checkpoint. The unit suite also exercises the candidate L1 write model and proves slot `0x840` retains the physical entry mapping.

The host-side section arithmetic and v3 run agree: the enlarged kernel range ends at `0x81aec000`, before the unchanged ramdisk at `0x82200000`; the original zImage still starts at `0x80209000`; the appended flat payload source is `[0x806f9000,0x81aec000)`. Reaching the generated checkpoint after copying the flat payload demonstrates ABOOT made that tested source span available. It does not establish a complete ABOOT reservation map outside the tested ranges.

The v3 run already had a same-session stock positive control. For a later candidate, rebuild from pinned files, inspect its header and hashes, recheck Android identity, and run a fresh stock positive control before it. Fastboot acceptance, silence, USB disappearance, a temporary serial, panic without a report, or Android return without the generated marker is not a passing checkpoint. No partition write is part of these tests.

Rebuild the local carrier with:

```sh
python3 tools/build_kernel_entry_probe.py \
  out/boot-probe/installed-android-boot.img \
  firmware/extracted/kernelcache.iphone5.macho \
  -o out/boot-probe/aries-xnu-tables-v3.img
```
