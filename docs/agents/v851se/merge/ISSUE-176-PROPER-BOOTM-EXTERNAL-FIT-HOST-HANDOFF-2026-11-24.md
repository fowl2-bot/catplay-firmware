# ISSUE-176: external-data FIT and native U-Boot initrd handoff tests

2026-11-24 AEDT. Partial offline implementation; not a working target boot path. Source and existing private build artifacts only. No hardware, NAND, RTC or device activity.

## Actual artifact

Run python3 tools/v851se-ram-diag/proper_handoff.py using the retained ISSUE173 private artifacts and SHA-pinned existing v851-main proper U-Boot. The existing native mkimage -E produces a genuine external-data FIT, 8,403,492 bytes, SHA256 64039c003aeacc8e53d0170aa4b346003d8fd596d01e75d120df9b4c0e6b24ba. Its actual FDT header is 1,248 bytes rather than 8,403,708: no size-forced 1MiB SPL header fallback. This does not prove actual SPL allocator lifetime or direct SPL ramdisk delivery. Exact original kernel, DTB and gzip initrd payloads are retained and CRC32 checked. 17MB private output, no full kernel/Yocto/bootloader rebuild.

Initial load ranges (end exclusive), based on actual Image, DTB, initrd and System.map _end including BSS:

| Region | Start | End |
|---|---|---|
| Kernel including BSS | 40008000 | 40856b14 |
| FDT | 40c00000 | 40c04e24 |
| Initial ramdisk | 40d00000 | 40d00378 |
| FIT source | 41000000 | 41803a24 |
| Host-modeled relocated ramdisk | 40e00000 | 40e00378 |

Existing U-Boot proper links at 42000000; exact original ARM ELF, u-boot.bin, resolved configuration and four source files pinned. Proper bootm source selects FIT_RAMDISK_PROP and calls fit_image_load, boot_get_ramdisk, boot_ramdisk_high, image_setup_libfdt and fdt_initrd. The built simple SPL still cannot deliver this initrd. Staging-proper is not interchangeable because it reads MTD.

## Executed host code

Compile verbatim pinned boot_ramdisk_high and fdt_initrd (plus original helper functions) with existing native GCC/libfdt into a private shared library. A clearly labeled host shim models LMB allocation, environment and RAM copying. Real FIT-selected 888-byte gzip is copied byte-for-byte through the original relocation function; original fdt_initrd creates /chosen/linux,initrd-start/end and corresponding memreserve for the modeled relocated range. Allocator failure, missing ramdisk, zero/overflow/out-of-range/overlap, corrupted external payload and truncation are rejected by seven focused regression tests. This is actual native C function execution with simulated allocation, NOT execution of full ARM bootm or real target LMB.

Proper bootargs are taken from its environment by default. Review-only candidate environment in proof.json explicitly sets rdinit=/init and bounded bootm/relocation limits; never applied to hardware. Do not assume default board environment, runtime FDT relocation or CMA placement. The host range model is not actual runtime memory proof.

## Remaining concrete blocker

The ARM proper entry, initialization/relocation and actual allocator path have not been exercised. Next work must establish a real RAM-only entry route and execute or otherwise independently prove the full selected ARM bootm path, including bootargs override, FDT/ramdisk lifetime and LMB reservations. Existing pinned proper binary is a candidate, not a proven target loader. No emulator currently found on shell PATH; no large build or install undertaken. Retain ISSUE176 READY for continuation, not DONE or review-of-review. No live trial, ISSUE5 remains blocked.
