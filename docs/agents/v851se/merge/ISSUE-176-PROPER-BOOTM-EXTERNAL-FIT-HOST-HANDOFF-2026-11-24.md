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

## Second attempt: actual dedicated proper-only ARM executable

The original normal proper binary is unsuitable as a state-preserving diagnostic candidate: its board_init calls sunxi_fel_set with recovery enabled, and board_boot_failure can request recovery/reset. The standalone diagnostic configuration now resolves those hooks OFF, alongside SPL, MTD, SPI, MMC, WATCHDOG, WDT and SYSRESET_WATCHDOG. The standard production config and original peer source tree were not changed.

A real bounded GNU ARM GCC12 LTO U-Boot build succeeded in the integration-private proper-ram-only output directory. Reproduction: bash tools/v851se-ram-diag/build-proper-ram-only.sh (isolated out-of-tree build, pinned original config, existing DTC and native pylibfdt, no network). Actual u-boot.bin 139256 bytes SHA256 816175a5a8d0cd3b0409c78cdefd645d8f67a168d8fe78a80484518ef6c2bba3; genuine ELF32 ARM EABI executable SHA256 a564271d6308a06bdb10b916034a518b321dc5e595d05a004ff7d5afba7c9ad1; resolved config SHA256 ba04e353a87946df750dbcba1547b7cfee1554d27983f6f01d8a9da5738815a5. Actual linked entry and initial copy start 0x42000000, image copy end 0x4201ced8, BSS end 0x4201d898, image_binary_end 0x420209e8, binary with board DTB end 0x42021ff8. Actual binary contains the RAM-only bootcmd, rdinit=/init, and Linux initrd bounds strings; no FEL RTC marker or mtd read string. Config and binary negative tests reject re-enabled recovery/storage/watchdog, incorrect entry and missing bootargs/command. These are configuration/linkage checks, not proof of absence of all possible hardware effects.

Actual initial image is distinct from external FIT 0x41000000..0x41803a24 and kernel including BSS 0x40008000..0x40856b14. Compiled bootm environment bounds relocation candidates below the FIT source; real allocator/stack/relocation remain unmeasured. Total private scratch about 59MiB. No hardware.

**Remaining blocker:** a real RAM-only FEL entry context is not yet proven. The new proper still depends on valid SRAM SPL metadata/DRAM initialization and board startup; invalid SPL metadata can cause dram_init to probe RAM, and the inherited DRAM maximum is 128MiB rather than measured 64MiB. Existing FEL-only SPL fix ISSUE175 has not been independently integrated into a compatible built pair. The FEL environment import can override compiled defaults. Actual ARM bootm execution, relocation lifetime, actual LMB, FDT and CMA are not established by the host shim. The dedicated binary is a candidate and must NOT be loaded on hardware. Continue same ISSUE176; consider bounding the diagnostic DRAM cap and validating FEL handoff metadata in next offline implementation. No additional review-of-review task required.

## Third attempt: compiled strict 64MiB metadata and environment gate

The diagnostic proper now uses a separately copied private U-Boot source tree. Only the SHA-pinned original board.c and SoC Kconfig are altered by the tracked preparation recipe. The resolved diagnostic DRAM maximum is 0x04000000. Its actual dram_init refuses missing/old SPL signature, any reported DRAM size other than 64MiB, nonzero FEL script or uEnv fields, and non-FEL boot classification. It does not fall back to RAM probing. misc_init_r no longer imports the FEL environment or follows the SPL DT-name offset. The normal source/build remains unchanged. This is a necessary metadata check, not authentication of SPL or proof of physical DRAM initialization.

Actual compiled ARM binary 139320 bytes SHA256 23962d2ac3f73dd743ac2cb8ce826695d679312efc0c30bab2260e736011682b; ELF SHA256 c986c5a2f7141e949a54f5cc6045af09c5315a553a084ed18188c16a6fad0cca; resolved config SHA256 b22314b1abbe9bf0bfa23882bb4f4fe4f8db2f7ab5f38913b7ff7e82948c7ca2. Linked entry 0x42000000. New actual board.c dram_init and get_spl_header execute natively in a mocked SRAM/boot classification harness: four groups pass for valid exact 64MiB, invalid signatures/old versions, smaller/larger/overflowing size, script/uEnv/non-FEL input. Existing four actual compiled artifact tests also pass. Private scratch 428MiB remains below the 512MiB allowance. No device access or external fetch.

ISSUE175 is independently approved, but its patched FEL SPL has not yet been paired with this proper. Next verify actual FEL SPL binary, header promotion and 64MiB DRAM metadata, return-to-ROM and proper entry context; establish the real allocator/relocation and bootm path. The strict candidate intentionally refuses an incompatible SPL instead of guessing memory size or accepting an imported boot command. Physical ROM FEL and target boot remain unverified. No hardware trial authorized by this work.

## Fourth attempt: compiled FEL-helper/proper diagnostic pair

The reviewed ISSUE175 source fix is applied equivalently in the private build recipe (forced BOARD bypasses the early RTC request hook; resolved SUNXI_FEL_RECOVERY disabled). The production Yocto recipe is unchanged; this is not a cherry-pick of its production integration. The two actual images use a dedicated 128-byte-aligned DRAM record at 0x40f00000..0x40f00080 rather than relying on the unrelated stale SRAM A1 eGON header. On the forced BOARD loader path, after DDR initialization and watchdog stop, the helper refuses any gd->ram_size other than 64MiB, initializes its own record with CPRAMv01 and v0.3 SPL metadata, zero environment/DT offset fields, and flushes the cache range before returning to ROM. The private proper reads this record, refuses malformed data, and deliberately selects BOARD mode instead of classifying stale SRAM. BOARD selection and record magic are **not evidence of physical FEL entry or authentication**. Record freshness/retention across ROM transfers, actual DDR measurement accuracy, return context, cache state and runtime allocator remain unverified. A valid stale record is possible; never treat it as permission to run a device operation.

Real compiled FEL helper: 49152 bytes SHA256 7555b3b7a1204218d4146ae15a4ee400ebf4adabfc488360e0e431110f7cae0d, ARM ELF entry 0x28060, actual LOAD 0x28060..0x32070 and BSS 0x43e00000..0x43e09000. eGON extent and checksum pass. Paired proper: 139192 bytes SHA256 3320f5de929e77a2e17312bf7f971cb528f9909dc252b17c5767fd41165258f6, linked entry 0x42000000. Actual pair verifier reports all physical verification flags false. Native extracted source producer/consumer test executes using mocked memory/cache/boot device, accepts 64MiB and rejects wrong sizes; existing metadata negatives still pass. The 8.4MB external FIT is unchanged. Private scratch approx 482MiB, within 512MiB cap. Reproduce via bash tools/v851se-ram-diag/build-fel-pair.sh; no USB calls. No device activity. Remaining: independent review of pair, actual ROM entry and record lifetime, proper relocation and runtime LMB. Do not use this candidate on hardware based on these results.

## Fifth attempt: consume the diagnostic record once

Kernel review correctly flagged stale-record reuse. After validating the dedicated record, diagnostic proper now zeroes its complete boot_file_head and flushes the containing cache range before setting gd->ram_size and proceeding to relocation. The native publisher/consumer harness verifies a successful 64MiB handoff followed by rejection of an immediate replay without republishing. This reduces replay after successful consumption only; a stale *unconsumed* record, interrupted cache flush, or forged record still cannot authenticate ROM entry or the current boot epoch. No target retention or cache behavior has been proven. Actual rebuilt proper SHA256 c96ff38f2542a35c3a9a16244ddd79abd25c19501e7c841f5005bdce8e4907ec, 139192 bytes; SPL binary unchanged SHA256 7555b3b7a1204218d4146ae15a4ee400ebf4adabfc488360e0e431110f7cae0d. Submit the concrete offline pair for independent review, not for physical execution approval. Remaining real entry/relocation, cache retention and allocator behavior require separate evidence; do not infer them from the host harness.
