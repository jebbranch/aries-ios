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

At the iOS entry the payload supplies `r0=0x84000800` and `r1=r2=0`; the first argument is a deliberately minimal test block. The checkpoint callback verifies the table-base/last linear descriptor, the untouched physical-PC identity descriptor, a low unmapped descriptor, and the high-vector coarse descriptor/PTE. If all comparisons pass, the callback replaces exactly the existing, unique `user_debug=31` word in the original Android ATAG command line with the equal-length `aries.xnu=pt1` marker. It restores the saved Linux entry arguments and TTBR/SCTLR state, then branches to the original zImage at `0x80209000`.

If the callback comparison fails, it returns to the same Android path without writing the XNU marker. If Linux handoff validation, ATAG validation, or marker uniqueness fails before entering XNU, the prefix directly chains to stock Android. Thus a successful Android return without the marker is inconclusive; the marker in `/proc/cmdline` on the new Android boot is the positive checkpoint result. The marker is not in the boot-image header.

Even with that marker, the only demonstrated iOS activity would be: entered the iOS 10 A32 kernelcache and executed its initial boot-argument reads and page-table construction through the injected pre-cache checkpoint, with the listed table assertions passing. This does not test the APQ8064 cache-by-way operations, the remaining CPU-private register path, MMU enable, Thumb `arm_init`, ADT, timer/GIC, storage, rootfs or userland.

## Build and validation completed

The rebuilt image is 27,854,848 bytes, SHA-256 `32110f79542ffe4e28c1bc73425c07b6a50b77d2ab5fd39ad6154db465245c2f`; it is an ignored local artifact, not a checked-in release. Its stock ramdisk is byte-for-byte preserved; the carrier header keeps the original command line, page size, kernel and tag load addresses, and three-part legacy ID. The kernel section is `26,099,712` bytes. The Krait branch candidate has a standalone SHA in [the kernelcache audit](iphone5-kernelcache.md#guarded-krait-patch-candidate); the final combined payload adds the checkpoint branch.

The builder checks section bounds, 4-byte count, boot header, branch range, descriptor model, 16 KiB table alignment, physical range ordering, flat Mach-O identity and the branch-site instruction. Its ELF reader rejects relocation sections, and `.org 0x200` rejects a prefix too large to reach the checkpoint. The unit suite also exercises the candidate L1 write model and proves slot `0x840` retains the physical entry mapping.

The host-side section arithmetic was independently checked: the enlarged kernel range ends at `0x81aec000`, before the unchanged ramdisk at `0x82200000`; the original zImage still starts at `0x80209000`; the appended flat payload source is `[0x806f9000,0x81aec000)`. ABOOT has not yet been tested with this 26 MiB kernel section, so its contiguous load and the absence of unreported ABOOT reservations remain device questions.

Required preflight for the first test is to rebuild the image from the pinned files, inspect its header and exact hashes, recheck Android identity, and run a fresh stock positive control in the same device session before the candidate. Fastboot acceptance, silence, a disconnected device, panic without a report, or Android return without the generated marker is not a passing checkpoint. No partition write is part of this test.

Rebuild the local carrier with:

```sh
python3 tools/build_kernel_entry_probe.py \
  out/boot-probe/installed-android-boot.img \
  firmware/extracted/kernelcache.iphone5.macho \
  -o out/boot-probe/aries-xnu-tables-v1.img
```
