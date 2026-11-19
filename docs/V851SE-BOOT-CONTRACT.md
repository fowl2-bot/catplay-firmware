# V851SE boot/restore contract — offline checkpoint 1

**2026-11-19 — NOT FLASHABLE.** Host/static results do not prove BootROM execution, FEL entry, NAND geometry, or recovery. Do not operate a device based on this model. The installed stock firmware remains untouched.

## Two different boot chains

| Stage | Stock Yunlian (observed facts + explicit inferences) | Experimental CatPlay path (source contract) |
|---|---|---|
| Immutable BootROM | Datasheet describes SPI0 NAND and USB FEL; *exact block scan/ECC and dongle FEL access not verified* | Must recognise a correctly encoded eGON image on physical NAND; **not demonstrated** |
| First stage | Private read-only `boot0` MTD backup: eight identical checksum-valid `eGON.BT0` copies, each occupying a 128 KiB data-stream slot; internal image length 45,056 bytes | CatPlay `spl/sunxi-spl.bin` with eGON wrapper, intended as Boot0 replacement, DRAM initialisation and raw SPI-NAND reader. Compile-only. |
| Second stage | Private `uboot` MTD backup: three identical 1 MiB `sunxi-package` slots. Public sun8iw21p1 Brandy source invokes `load_package()`/`load_image()`; whether the target uses that exact code is unverified, and package loader details are not reviewable in the public snapshot. | The SPL's SPI-NAND reader begins at **logical** offset zero of a bounded **physical** block range, skipping bad-block markers, and on V851SE is configured to accept **FIT (`FDT_MAGIC`) only**. Legacy (`IH_MAGIC`) parsing remains available to other boards only if explicitly enabled by their Kconfig. It does **not** decode `sunxi-package`. |
| OS handoff | Stock `sys` is UBI; the `boot`/`recovery` volumes exist. Exactly which package component loads which volume is not independently traced. | Standard CatPlay U-Boot/FIT path or SPL Linux path; no V851SE execution evidence. |

The stock copies prove **ECC-corrected MTD data-stream redundancy**, not physical page positions or a restore image. Both chains may initialise DRAM and flash differently. There is no evidence that stock `sunxi-package` can simply replace the FIT expected by the CatPlay loader.


### New public sun8iw21p1 Brandy corroboration (not this target's ROM)

Public source is available at [`lindenis-org/lindenis-v853-lichee-brandy-2.0-spl-pub@d36b228278e6`](https://github.com/lindenis-org/lindenis-v853-lichee-brandy-2.0-spl-pub/tree/d36b228278e654d7d7bfa2f5f777311b6d9dc61b); a second snapshot including the same V851SE-family header is [`CrealityTech/sonic_pad_os@7f37a7fbf4ad`](https://github.com/CrealityTech/sonic_pad_os/tree/7f37a7fbf4ad59907034715e3d967b9177de1cd4/lichee/brandy-2.0/spl). This is historical public **vendor first-stage bootloader code**, not a published V851SE BootROM, nor proof the Yunlian stock binary contains that revision.

- [`include/arch/sun8iw21p1/spinand_boot0.h`](https://github.com/lindenis-org/lindenis-v853-lichee-brandy-2.0-spl-pub/blob/d36b228278e654d7d7bfa2f5f777311b6d9dc61b/include/arch/sun8iw21p1/spinand_boot0.h) defines `BOOT0_START_BLK_NUM=0` and **`SPINAND_BOOT1_START_BLK_NUM=8`**. The actual SPI-NAND package loader and chip-specific read implementation are not available as reviewable source in this snapshot: the board build uses a precompiled `board/v851se/libsun8iw21p1_nand.a`. This header does **not** establish the ROM's eight-copy scan rules or raw ECC/OOB layout.
- [`nboot/main/boot0_main.c`](https://github.com/lindenis-org/lindenis-v853-lichee-brandy-2.0-spl-pub/blob/d36b228278e654d7d7bfa2f5f777311b6d9dc61b/nboot/main/boot0_main.c) initialises DRAM, invokes `load_package()` followed by `load_image()`, then jumps to U-Boot or an optional OP-TEE/monitor. Its error path calls `boot0_jmp(FEL_BASE)`; this path requires **executing Boot0 first** and is not a way to recover from Boot0 corruption. Whether the target's installed Boot0 has the same code is unknown.
- [`include/private_toc.h`](https://github.com/lindenis-org/lindenis-v853-lichee-brandy-2.0-spl-pub/blob/d36b228278e654d7d7bfa2f5f777311b6d9dc61b/include/private_toc.h) specifies the TOC1 package header fields (`name[16]`, `magic`, checksum, item count, length) and per-image records (`name[64]`, data offset/length, load address, encryption/type). It provides concrete prior art for a **separate, bounded offline stock package-format study**, not a license to interpret it as FIT or bypass signature checks.
- Independently, a [public 2023 V851SE Boot0 log](https://bbs.aw-ol.com/topic/2991/v851se-%E4%BF%AE%E6%94%B9%E4%B8%BA-spi-nand-flash-%E6%97%A0%E6%B3%95%E6%AD%A3%E5%B8%B8%E5%90%AF%E5%8A%A8) reports **`UBOOT_START_BLK_NUM 8 UBOOT_LAST_BLK_NUM 32`**, then package members `optee`, `u-boot`, `dtb`, then U-Boot, and the same 1 MiB/3 MiB/1 MiB/123 MiB partition topology and 4 KiB/256 KiB MTD geometry. This *other board's* 24-block scan reinforces the candidate physical mapping, but does **not** prove the Yunlian chip, scan, ECC, physical placement, Boot0 revision or FEL capability.

**Consequence:** the evidence for an open standalone eGON SPL + standard FIT route is stronger than any assumption that the stock Boot0 loader can load an arbitrary CatPlay FIT. The former still needs NAND/ROM format validation and must remain compile-only; the latter would require implementing/reusing the separate TOC1 package protocol and validating signed/secure-boot variants. Neither is a flash-ready design.

## NAND address-space mismatch

| Value | MTD-exposed *logical* geometry (observed) | Candidate *physical* geometry (inferred, not confirmed) | Current SPL defconfig (compile-only) |
|---|---:|---:|---:|
| Page data / spare | 4,096 / 128 B | 2,048 / 64 B | 4,096 / 128 B |
| Erase block | 256 KiB (64 pages) | 128 KiB (64 pages) | 256 KiB |
| Pages in 128 MiB | 32,768 | 65,536 | 32,768 |
| Boot0 data-stream slots in 1 MiB | 8 × 128 KiB | potentially 8 physical blocks | no BootROM layout implemented |
| 1 MiB U-Boot start block | 4 (logical) | 8 (physical) | **4** |
| 3 MiB U-Boot range | 12 logical blocks | 24 physical blocks | **12** |

This two-to-one transformation matches `CONFIG_AW_SPINAND_SIMULATE_MULTIPLANE` in pinned TinyVision but is not proof of the target binary's configuration. Its driver explicitly handles boot-region pages separately from `sys` super-pages, so the *same* MTD sizes do not certify that sequential MTD offsets equal raw page addressing. The physical hypothesis also matches the published FORESEE F35SQA001G geometry and candidate `CD 71 71`, but the **actual target NAND ID is unverified**. Do not silently replace the configured `D8 81` two-byte ID or its ECC mask with the FORESEE candidate. The loader only reads two ID bytes and uses per-model ECC status/bad-block assumptions; full model identification is a separate requirement.

**Important:** Even setting first physical block to 8 and count to 24 would not establish a usable boot sequence. The stock `sunxi-package` format is not CatPlay SPL's FIT format, and a known-good writer-side bad-block/ECC/ROM layout agreement is absent. The loader is not a general SPI-NAND recovery utility.

## Concrete implementation checkpoint

The existing `0039-sunxi-spinand-spl-loader.patch` formerly *commented out* its `-ENODEV` mismatch branch. This checkpoint makes it fail closed before NAND payload reads. It also restricts image dispatch to FIT or **explicitly enabled** legacy-image magic: an unknown header (including stock `sunxi-package`) returns `-EINVAL` before `spl_parse_image_header()`. The V851SE main defconfig now explicitly disables `CONFIG_SPL_RAW_IMAGE_SUPPORT` (which upstream U-Boot Kconfig defaults to **yes**) and `CONFIG_SPL_LEGACY_IMAGE_FORMAT`; this makes the target intentionally FIT-only, without changing the legacy route of boards that select it. The latter matters because pinned U-Boot `common/spl/spl.c` explicitly supports a raw-image fallback when `CONFIG_SPL_RAW_IMAGE_SUPPORT` is enabled. A random or vendor package must not be interpreted as a raw U-Boot executable.

These changes are **format/identity safety improvements**, not a functional boot port. In particular, configured NAND identity, geometry, clock/sampling, ECC interpretation, bad-block marking, FIT placement and BootROM eGON loading remain experimental.

Host-only regression command (Python standard library; no firmware images):

```sh
python3 .ci/boot/check-v851se-boot.py --json
python3 -m unittest discover -s .ci/boot -p 'test_*.py' -v
python3 tools/carlinkit-diag/verify-sunxi-boot-copies.py --selftest
python3 .ci/check-v851se-config.py
```

`.ci/boot/check-v851se-boot.py` checks the quilt patch's hunk counts, fail-closed C source patterns, FIT-only flags and geometry/config assumptions. Its machine-readable output explicitly marks all device/recovery gates `false` and `resolved_config_validated=false` until an actual main-build `.config` is supplied. **161 host-side synthetic/source/libfdt/mkimage/ELF/component/native-C tests** intentionally reintroduce ID bypass, raw fallback, enabled legacy/raw image handlers, disabled FIT hash verification, wrong NAND ID and wrong board/SRAM settings. A passing static test alone does **not** substitute for an actual patched U-Boot build, emulator, ROM analysis or hardware validation. See the separate **local GCC build** evidence below; that build is still not an on-device test or Yocto BitBake compile.

### FIT hash presence is now mandatory on V851SE

The earlier `shared/0043-spl-fit-verify-image-hashes.patch` only verified *present* hashes. U-Boot's `fit_image_verify_with_data()` succeeds for images with **no image hash nodes** and ignores any `hash*` node carrying the `ignore` property. A new V851S-optional `spl/0061-v851s-spl-require-fit-image-hashes.patch` adds `CONFIG_SPL_FIT_REQUIRE_IMAGE_HASHES` and refuses both cases **before** trusting a loaded image. Only `v851se_yunlian_defconfig` enables it. The already-present underlying verifier still checks supported algorithms and rejects wrong digests. The source and negative-mutation gate covers both cases. This is **data integrity**, not authentication: anyone capable of rewriting the FIT can also recompute an unkeyed hash. A signed image policy is separate work.

All **59 U-Boot recipe patches** (20 shared, 26 V851S, 13 V821) now apply in recipe order to the actual pinned `u-boot/u-boot@3cb2cbbc` source with GNU patch **`--fuzz=0`**. The isolated test is reproducible and does not modify the supplied checkout:

```sh
python3 .ci/boot/check-v851se-patchstack.py --source /path/to/pinned/u-boot --json
```

This uses an automatically removed temporary Git worktree and `patch --fuzz=0` to match the actual quilt patch formats. It is a **patch-application proof**, not Kconfig generation or a C compilation; those must still run inside BitBake.

### NAND ECC and bad-block failure-path contract

The existing `shared/nand/0038-spinand-spl-nodm-poc.patch` has a read-only, bounded callback reader. The source checker now rejects regression mutations that would: turn uncorrectable ECC into success; treat a block as bad only when *both* raw OOB marker bytes are set instead of either; silently return from a bad-block map when physical blocks are exhausted; weaken the logical offset+size overflow bound; or fail to restore the original SPI-NAND ECC feature state. The reader's logic includes early failures on broken feature transfers and `-EBADMSG` for the configured uncorrectable status. These are **source assertions**, not a mock NAND controller or a verified on-die ECC register profile.

Caveats remain decisive: `PAGE_SIZE=4096`, `PAGES_PER_BLOCK=64`, `FIRST_BLOCK=4`, `BLOCK_COUNT=12`, `MFR=D8/DEVID=81` and `ECC_MASK=0x70` are **experimental logical-MTD-derived choices**; the actual raw page/OOB addresses and chip-specific ECC bits are unknown. The public Brandy library contains opaque NAND functions and does not establish these values for Yunlian. Even an entirely correct read-only reader cannot identify or restore the chip without validated physical geometry and a separate writer-side bad-block convention. No writable NAND operations are added.

### Build-output eGON and 64 MiB memory checks

A separate `.ci/boot/check-v851se-artifacts.py` validates **only build-produced files**: exact ARM eGON.BT0 magic and 96-byte U-Boot SPL header (not the vendor's 48-byte stock Boot0 header), 512-byte length alignment, the additive checksum with stamp `0x5f0a6c39`, the configured SRAM/size bounds and `CONFIG_SPL_TEXT_BASE=0x20060`. Optional `--u-boot` checks its file extent against the assumed 64 MiB DDR window (0x40000000..0x44000000); optional `--fit` checks only the FDT header/offsets, not its images or signatures. The source `bootm 0x41000000`, `SYS_BOOTM_LEN=0x01000000`, U-Boot `TEXT_BASE=0x42000000`, SPL BSS `0x43e00000..0x43e80000` and stack pointer `0x43c00000` are checked for the **configured** RAM floor, not validated runtime DRAM. This staging window ends exactly where U-Boot text begins; an extra byte of FIT staging beyond its allowed budget is refused.

When integration has real, **non-published** `sunxi-spl.bin`/`u-boot.bin`/FIT outputs:

```sh
python3 .ci/boot/check-v851se-artifacts.py \
  --spl /real/build/v851-main/spl/sunxi-spl.bin \
  --u-boot /real/build/v851-main/u-boot.bin \
  --fit /real/generated/fit.itb \
  --resolved-config /real/build/v851-main/.config
```

Omit `--fit` if the build did not generate one; **do not substitute a stock `sunxi-package`**. The optional `--load-map` accepts a JSON object with exactly `kernel`, `fdt`, `initrd` regions, each with `load` (hex string or integer) and `size` (positive bytes), to check they fit in 64 MiB and avoid overlapping SPL BSS, U-Boot text, staged FIT and one another. Such metadata must be populated from a genuine build/packaging step, not guessed. Even if provided, the tool explicitly records `runtime_load_addresses_proven=false` and `flashable=false`; external BootROM/FEL and proper NAND OOB backup still need separate evidence. The **15 new additional** eGON/FDT/RAM negative/positive fixtures are synthetic and cannot prove the real artifacts.

Note: signed FIT authentication is not configured. Hash presence+matching alone does not prevent deliberate FIT replacement, and checking the FDT header alone does not prove the embedded images' hashes.

### Actual FIT image hash and 64 MiB load validation

`check-v851se-artifacts.py --fit` historically examines **only** the FDT header and explicitly says zero payload images verified; that is insufficient to accept the image. Use the independent, **strict** `.ci/boot/check-v851se-fit.py` whenever BitBake generates an actual FIT. It uses upstream **`libfdt.so.1`** via Python `ctypes` (no new FDT parser and no copying private FIT bytes into Git). The script checks the full FDT structure, every image's embedded or externally referenced payload, and all non-ignored `hash*` children. Each hash must actually match the bytes (`crc32`, or SHA1/SHA256 only if the real SPL configuration enables that algorithm), and every image must have a hash. For this V851SE defconfig `SPL_CRC32=y`, while SPL SHA1/SHA256 are disabled. It also verifies `/images`, `/configurations`, image count, and a resolvable `/configurations/default` with existing referenced images (rather than just a placeholder name), and pre-handoff explicit `load`/`entry` addresses against the **configured** minimum DDR map. It reports only counts/algorithms/boolean contracts, never payload, stock firmware or image-derived identifiers.

Example **inside the trusted, non-publishing BitBake job**, with `libfdt1` installed:

```sh
python3 .ci/boot/check-v851se-fit.py \
  --fit /private/build/deploy/fitImage \
  --resolved-config /private/build/v851-main/.config
```

For reproducible local CI fixtures, `V851SE_LIBFDT=/path/to/libfdt.so.1 python3 -m unittest discover -s .ci/boot -p 'test_*.py' -v` includes **45 FIT tests** (real `libfdt`, synthetic payloads); tests skip with a dependency warning when `libfdt` is unavailable. One independent, **external `dtc`-generated** 590-byte synthetic FIT with CRC32 passed the same command. This validates the inspector, **not the hardware/production FIT**. Actual upstream `libfdt` validates the FDT structure; the script now checks **every** configuration's mandatory description, valid image references and existence of a bootable entry for the current `CONFIG_SPL_OS_BOOT` policy, not just the default. The runtime board-compatibility selector still has not executed. Never publish a generated production FIT while it may contain opaque radio/EROFS material; only output text-only validation results.

For 64 MiB placement, the script rejects declared image loads outside `0x40000000..0x44000000`, overlaps between explicit loads, collisions with configured FIT staging at `0x41000000..0x42000000`, active SPL BSS `0x43e00000..0x43e80000`, and crossing the SPL stack pointer at `0x43c00000`. Those ranges are **phase assumptions**: actual stack extent, scratch allocation success, U-Boot relocation and runtime image lifetime are not proven. Gzip expansion is now *bounded and decoded offline* using the generated SPL's `SYS_BOOTM_LEN`; this does not prove actual `gunzip()` behavior on target. In particular, `UBOOT_DTB_LOADADDRESS=0x43000000` would be in a *hypothetical* top-of-DDR 16 MiB CMA window (`0x43000000..0x44000000`); the checker flags this overlap rather than claiming CMA is allocated there or vetoing a build. Kernel-owned compiled DTS/CMA and a real FIT's selected image placements are needed to resolve it. Hash validity supplies *integrity*, not signed *authentication* or NAND recovery.

### Second offline safety pass: executable FIT selection, decompression and malloc (2026-11-19)

The checker was previously too optimistic about valid-but-unbootable FIT configurations and compressed image memory. **New source-backed requirements** (all remain software-only):

- **Every config, not just `/configurations/default`:** pinned `boot/common_fit.c:fit_find_config_node()` examines each configuration and unconditionally fails if one has no `description`, even if a different config would otherwise be selected. Its `board_fit_config_name_match()` may choose a non-default. The host checker therefore requires nonempty descriptions, existing hashed `/images` references and a viable `firmware`/`loadables` or `kernel` reference **when** the SPL's `CONFIG_SPL_OS_BOOT=y` permits it, for *all* configurations. It reports the number checked without claiming which one hardware selects. Synthetic tests cover missing descriptions, invalid alternate references, selection policy drift and two valid alternate configs. In the real U-Boot `mkimage`-generated synthetic FITs, config descriptions are now explicit.
- **Real post-inflation bounds:** pinned `common/spl/spl_fit.c:load_simple_fit()` calls `gunzip()` with a `CONFIG_SYS_BOOTM_LEN=16MiB` destination limit on `CONFIG_SPL_GZIP=y`. A tiny gzip blob can expand past the 64 MiB boundary, FIT staging window, heap or SPL BSS even if its *compressed* input did not. The host validator strictly decompresses gzip in a 16 MiB output-bound `zlib` stream, requires valid trailer/CRC and no extra/truncated stream, and measures the **expanded** load/entry/overlap footprint. It rejects unsupported `lzma` and gzip when the generated SPL lacks support. This is a host equivalent memory bound, not an exact emulation of U-Boot's inflate code.
- **Gzip scratch and SPL malloc:** for this board, actual generated config uses `CONFIG_SYS_LOAD_ADDR=0x42000000` for compressed input; the checker rejects source/destination overlap within any one gzip image. The relocated SPL stack uses `SPL_STACK_R_ADDR=0x43c00000`, with `SPL_STACK_R_MALLOC_SIMPLE_LEN=0x100000`, reserving active malloc arena **`0x43b00000..0x43c00000`**; explicit payload loads overlapping that arena are rejected, and the unknown stack extent below it remains unproved. The weak `board_spl_fit_buffer_addr()` in pinned U-Boot first attempts a heap allocation and, on failure, falls back to `spl_get_load_buffer(0,size)` at `CONFIG_TEXT_BASE=0x42000000`. An **embedded FIT whose FDT totalsize exceeds 1 MiB must exceed this configured simple-heap budget**. The checker flags that case as requiring fallback and rejects image loads overlapping its modeled fallback header buffer; it does **not** claim smaller allocations succeed, exact runtime buffer positioning, availability of that DRAM, or safe FIT execution. Prefer external-data FITs when they can reduce the header footprint; the **actual production FIT's embedded/external layout remains unknown**.

For integration's *private* production FIT, run the same `check-v851se-fit.py` on the file with actual generated `v851-main/.config`; share **text-only** `image_count`, `hash_count`, compression/decompressed footprint status, `configurations_checked`, `fit_header_bytes`, `fit_header_exceeds_spl_malloc_simple_budget` and relevant non-sensitive ranges. Do not copy the FIT, EROFS/UBI, radio firmware or production firmware into Git or any public build artifact. The historical report's total FIT size (**3,733,855 B**) does **not** reveal FDT header totalsize or whether data are external; therefore it cannot settle the heap-fallback risk.

### Variant-specific SRAM checks and actual compiled DTB

The standalone `check-v851se-artifacts.py` now distinguishes **main** eGON SPL (SRAM base `0x20000`, image maximum `0x1e000`, entry `0x20060`) from **FEL**/**staging** (`0x28000`, maximum `0x18000`, entry `0x28060`). A valid checksum alone does not distinguish these images: the built eGON header contains no guaranteed variant label. For non-main, `--variant fel|staging` **requires** the corresponding real `v851-fel/.config` or `v851-staging/.config`; it cannot silently use the main defconfig and report the wrong SRAM endpoint.

The independent `.ci/boot/check-v851se-dtb.py` uses the shared upstream libfdt loader to parse an **actual** compiled DTB's board compatibility, root address/size cells and memory-node `reg`. It rejects any memory declaration other than exactly `0x40000000..0x44000000`, and counts but does not guess the base of reserved-memory and dynamically allocated CMA nodes. For example:

```sh
python3 .ci/boot/check-v851se-dtb.py --dtb /actual/deploy/v851se-yunlian.dtb
python3 .ci/boot/check-v851se-artifacts.py --variant main \
  --spl /actual/v851-main/spl/sunxi-spl.bin \
  --resolved-config /actual/v851-main/.config
python3 .ci/boot/check-v851se-artifacts.py --variant fel \
  --spl /actual/v851-fel/spl/sunxi-spl.bin \
  --resolved-config /actual/v851-fel/.config
```

**Actual build evidence:** downloaded the already-public, open-source-only baseline output of integration CI #44428782779 (not the latest boot branch) and validated the real main `sunxi-spl` eGON at 57,344 bytes, U-Boot proper at 208,240 bytes, and Yunlian DTB at 32,323 bytes. The DTB's real `/memory@40000000` node specifies `reg = <0x40000000 0x4000000>` and has no fixed CMA reservation. The kernel's dynamic CMA position is not proven by this absence. The real main eGON structural check passed; the FEL/staging images also have correct 57,344-byte eGON headers and checksums, but need their own resolved `.config` before **variant-specific SRAM** certification. Neither this DTB nor the older baseline proves boot on the dongle.

### Cross-check real published components against source/build provenance

The additional `.ci/boot/check-v851se-provenance.py` can validate **already-approved open-source public components only** against the **text-only** `v851se-build-report-1/manifest.json`. It requires a successful build report (`exit=0`, `problems=[]`, machine `v851se-yunlian`), an exact 40-character firmware Git SHA, and an unambiguous path/byte count/SHA256 for each supplied main SPL, U-Boot proper and nested Yunlian DTB. It refuses stock dumps, proprietary radio firmware and FIT bytes as inputs. This demonstrates internal report/artifact consistency; **neither the report nor these checks constitute cryptographic attestation, reproducibility, a complete-image integrity check or boot proof**.

```sh
python3 .ci/boot/check-v851se-provenance.py \
  --manifest /downloaded/text-report/manifest.json \
  --spl /downloaded/public/v851se-yunlian-u-boot-spl.egon.bin \
  --u-boot /downloaded/public/v851se-yunlian-u-boot-proper.bin \
  --dtb /downloaded/public/v851se-yunlian.dtb \
  --expected-head f8ff8b1e63f5183dc579c4d0b8b5bdb6487e9f3e
```

Using **actual** GitHub Actions baseline #44428782779 artifacts downloaded only to an isolated directory: the three public outputs matched every reported size and SHA256. The real main eGON image is **57,344 bytes against a 122,880-byte SRAM cap**, leaving exactly **65,536 bytes (64 KiB) headroom** in the configured eGON budget. The report records a separate `fitImage` of **3,733,855 bytes**, safely below the build-time **16 MiB staging ceiling**, and both the deploy FIT and `tmp-c2a` FIT copies have matching reported size/hash. The validator rejects FITs over budget or mismatched reported copies; these are report-side consistency checks **not** inspection of the withheld FIT. Those FIT bytes were **not obtained** and embedded CRC32/image hashes were **not reverified**. The private BitBake job should call `check-v851se-fit.py` against its own generated image and publish only text results, with no FIT or radio firmware attachments.

### DawnHA local pinned ARM cross-compile — completed 2026-11-19, build-only

With GitHub Actions unavailable, a standalone **GNU GCC 12.2.0 ARM hard-float cross compiler** and standard host build utilities were obtained from Debian Bookworm packages into `/data/workspace/v851se-boot-local-toolchain/` **outside the repository**; none were installed into HAOS, written to another stream or checked into Git. The public U-Boot source was checked out separately at pinned `u-boot/u-boot@3cb2cbbc75aa7fe2391f662607d6b2f46c1292a7`, **all 59 `u-boot_%.bbappend` patch files applied successfully in recipe order with fuzz=0**, and the existing recipe's copied Yunlian defconfig/board DTS and FEL/staging overlays were used. `make` generated actual Kconfig, and the main config passed `check-v851se-boot.py --resolved-config` with `resolved_config_validated=true`.

The exact **main** compile targets `u-boot.bin` (`KCFLAGS=-Oz`) and `spl/sunxi-spl.bin` (`KCFLAGS=-O3`) each completed with **exit 0**, with `LTO_FINAL_LDFLAGS="-fuse-linker-plugin -flto=2 -no-pie"`. The recipe-specific **FEL** and **staging** SPL variants likewise compiled with `-O3`, and **staging-proper U-Boot** with `-Oz`: **five real outputs from four isolated Kconfig variants**. These are actual ELF/ARM GCC C compilation and links, **not** mock source checks and **not** the pinned Yocto BitBake toolchain/environment. A real Yocto build of these newest commits remains an independent integration requirement.

| Private local output | Bytes | Entry in linked ELF | eGON/SRAM ceiling |
| --- | ---: | --- | --- |
| Main SPL (`v851-main/spl/sunxi-spl.bin`) | 57,344 | `0x20060` | 122,880 bytes, **64 KiB headroom** |
| FEL SPL (`v851-fel/spl/sunxi-spl.bin`) | 57,344 | `0x28060` | 98,304 bytes, **40 KiB headroom** |
| Staging SPL (`v851-staging/spl/sunxi-spl.bin`) | 57,344 | `0x28060` | 98,304 bytes, **40 KiB headroom** |
| Main proper U-Boot (`v851-main/u-boot.bin`) | 212,192 | `0x42000000` | 64 MiB modeled DRAM |
| Staging proper (`v851-staging-proper/u-boot.bin`) | 212,232 | `0x42000000` | 64 MiB modeled DRAM |

The newly implemented `.ci/boot/check-v851se-elf.py` runs **external GNU `readelf -hW/-lW`** rather than parsing ELF itself; with a *matching generated* `.config`, it checks ARM ELF32 little-endian entry/physical LOAD addresses, SPL SRAM and BSS size, U-Boot PT_LOAD placement, 64 MiB bounds, entry mismatches, segment overlaps and the FIT staging window. All **five linked ELFs passed**. Both proper U-Boot ELFs load from `0x42000000`; main proper's highest linked LOAD address is `0x42044ca0`. The three SPLs have **36,864 bytes of linked DDR BSS** at `0x43e00000..0x43e09000`, inside the configured 16 MiB-CMA-unknown 64 MiB address model; actual runtime relocation/CMA overlap remains untested.

```sh
python3 .ci/boot/check-v851se-elf.py --kind spl --variant main \
  --elf /private/build/v851-main/spl/u-boot-spl \
  --resolved-config /private/build/v851-main/.config \
  --readelf /path/to/arm-linux-gnueabihf-readelf
python3 .ci/boot/check-v851se-elf.py --kind u-boot --variant staging-proper \
  --elf /private/build/v851-staging-proper/u-boot \
  --resolved-config /private/build/v851-staging-proper/.config \
  --readelf /path/to/arm-linux-gnueabihf-readelf
```

**Mandatory FIT hash codegen checked:** actual SPL preprocessing shows `CONFIG_SPL_FIT_REQUIRE_IMAGE_HASHES` compiles as `if (1)` and the underlying image verifier as `if (0 || 1)`. With only that guard disabled in a throwaway alternate Kconfig/rebuild, the linked `load_simple_fit.constprop.0` shrank from **`0x690` bytes to `0x5f6` bytes** and the linked `.text` from `0xa4e2` to `0xa438`; this establishes that the guard does affect the final LTO-linked SPL. Logging strings were optimised away and are **not** a reliable code-presence test. This is not a proof of correct runtime rejection without executing SPL.

**Actual compiler cleanup:** the SPI-NAND loader previously read `get_timer(0)` unconditionally into `start_ms`, although its sole use is behind `CONFIG_SPL_SUNXI_SPI_NAND_BENCH_RTC`. Guarding the declaration/timer start within that same compile-time option removes the confirmed `-Wunused-variable` warning and unnecessary normal-path timer read. Main/FEL/staging SPLs were rebuilt and revalidated after this narrow fix; no other boot IDs or NAND parameters changed. The unresolved `MMC_SUNXI_HAS_NEW_MODE` Kconfig select/dependency warning is upstream/SoC-config related, and the build still passes; it is not an observed MMC driver failure.

**FIT producer-versus-verifier interoperability:** the actual freshly compiled `mkimage 2027.01-rc2-g3cb2cbbc75aa-dirty` generated two **synthetic, deliberately non-bootable** `crc32` FITs (embedded and `-E` external payload), both verified via `check-v851se-fit.py` plus upstream libfdt. Corrupting either FIT's synthetic payload fails CRC32 verification. The opt-in `test_mkimage_fit.py` repeats these cases when `V851SE_MKIMAGE` points to an executable, `dtc` is on `PATH` and `V851SE_LIBFDT` can be loaded. With all tools present, the entire `.ci/boot/` suite ran **119/119 PASS** including the 18 synthetic linked-ELF tests. Without mkimage/libfdt, optional tests skip; do not report skips as execution. **No production FIT was accessed or exported**, so its real image hashes and final payload memory placements remain unresolved and should be checked privately by integration.

**Recovery caveat:** successfully compiling a target named *FEL* or *staging* does **not** demonstrate independent BootROM FEL entry, an accessible board USB recovery mechanism, raw NAND chip ID/geometry or recoverability after Boot0 corruption. All five outputs remain `NOT FLASHABLE`, and no target/device access was performed.

### 60-patch Kconfig/MMC correction and measured fast rebuild (2026-11-19)

After the original 59-patch compile, `make olddefconfig` emitted an unmet dependency warning: both `SUNXI_GEN_NCAT2` and `MACH_SUN8I_V851S` unconditionally selected `MMC_SUNXI_HAS_NEW_MODE` although the V851SE bootloader deliberately has `MMC=n`. The new **60th quilt patch**, `spl/0062-v851s-conditional-mmc-new-mode.patch`, changes only those selections to `select MMC_SUNXI_HAS_NEW_MODE if MMC_SUNXI`. This does not enable a speculative MMC device or change SPI-NAND/Boot0 policy. A real generated main Kconfig **with MMC disabled** and a separate temporary **MMC-enabled** config confirmed no warnings in either mode, `MMC_SUNXI_HAS_NEW_MODE=n` when MMC is off and `=y` when `MMC_SUNXI=y`. The full 60-patch series again applies to the exact pinned upstream at **fuzz=0**.

The main U-Boot and SPL rebuilt incrementally in **16 seconds** after patch 60, and FEL, staging and staging-proper variants rebuilt in **10 + 9 + 6 seconds**, respectively, all with exit 0 and **no compiler/Kconfig warnings**. The generated eGON/ELF entry/physical memory checks still pass. All five outputs use the latest source; no firmware or binaries were committed or uploaded. These timings measure cached local GCC builds **not** Yocto/BitBake or an independent clean toolchain build. The previous standalone offline suite was **140/140 PASS** with real host libfdt and pinned-source `mkimage`, including all FIT/config/compression/heap and 60-patch source regressions.

### Complete offline generated boot-chain evidence and limits (2026-11-19)

The new `.ci/boot/check-v851se-generated.py` is a **single text-only private-build gate**, combining the existing real U-Boot configuration/eGON/SRAM/ELF, board-DTB and strict FIT integrity/memory validators. It **requires** all four resolved Kconfigs, three SPL eGON binaries, five linked ELF outputs, two proper U-Boot binaries, a real compiled board DTB **and** an actual FIT. It refuses missing files and does **not** manufacture production FIT input from fixtures. It checks the FIT default configuration's FDT payload against the separately deployed board DTB; if the FDT is gzip-compressed in FIT, it compares the **bounded decompressed** bytes. Missing default FDT or a different, even structurally valid DTB fails closed. Text-only stdout contains no input paths or binary data, explicitly flags no provenance attestation and no physical boot/recovery/flashability proof.

**Inside a trusted integration build environment**, supply the U-Boot recipe's output root (containing `v851-main`, `v851-fel`, `v851-staging`, `v851-staging-proper`), and the FIT from the **separate** FIT recipe's private deploy directory:

```sh
python3 .ci/boot/check-v851se-generated.py \
  --build-root /private/u-boot-recipe-build-root \
  --fit /private/fitimage-deploy/fitImage \
  --dtb /private/deploy/devicetree/v851se-yunlian.dtb \
  --readelf /path/to/arm-target-readelf \
  --libfdt /path/to/native/libfdt.so.1
```

The caller must bind the paths to **the same reviewed source/build revision**, retain FIT/EROFS/UBI/radio binaries within its private build workspace, and publish **only the JSON verification summary**, not input binaries or sensitive paths. A PASS proves consistency of supplied offline files, **not** whether the FIT actually originated from BitBake, whether the board selects its default config at runtime, or whether compressed kernel execution fits true RAM/CMA allocations.

**Actual offline execution:** 60-patch locally GCC-compiled U-Boot/SPL variants and the newer disposable six-stream **32,367-byte compiled Yunlian DTB** were available on DawnHA. Because no *production* FIT bytes were available, built an explicitly **non-bootable, open-source-component-only** CRC32 FIT using the actual compiled U-Boot proper (`212,192 B`) and board DTB. Pinned-source `mkimage` generated four test variants: embedded data (**245,670 B FIT/FDT header**), external data (**984 B FDT header**), gzip-compressed FDT embedded (**218,450 B header**) and gzip FDT external (**984 B header**). The generated FITs are in a private scratch directory **outside Git**; they are **not production images and cannot substitute for the missing production FIT**. All four passed the complete gate: two hashes, matching default compiled board FDT (including gzip expanded to **32,367 B**), known load/entry addresses `0x42000000` for U-Boot and `0x43000000` for FDT, 64 MiB modeled DRAM, three main/FEL/staging eGON checksum/SRAM passes and all five ARM ELF checks. A hypothetical top-16 MiB CMA overlap is flagged at the FDT address, **not** a proven runtime collision.

The expanded suite **149/149 passed with the explicitly supplied local integration fixtures**. The new tests reject a missing FIT, missing SPL build variant, corrupted real U-Boot FIT payload, a mismatch between valid standalone DTB and FIT FDT, and a valid hashed FIT with no default board FDT. Where optional compiled `mkimage`, native libfdt or the integration fixtures are not present, test modules skip; never claim those optional tests executed. No binary, image, stock dump or proprietary blob is committed.

**Unavailable locally, therefore not verified:** The earlier full-image CI text manifest records a `fitImage` of **3,733,855 B** and a 1,671-byte `.its`, but supplies neither production FIT bytes nor kernel raw `Image`/`System.map`, so **real FIT internal hashes/decompressed kernel+initrd placement and dynamic CMA remain unknown**. DawnHA's working copy has **empty BitBake/OE-Core submodules** and no `bitbake` or container runtime; the WSL execution connection was unavailable. Thus a new full **Yocto/BitBake** build on the latest branch was **not possible in this working environment**. The existing local GCC-12 five-component compilation is real but is **not** the Yocto compile. Integration must run the new gate against its own private production FIT/Yocto outputs once it has that environment; this boot stream cannot claim a full image has been rebuilt.

**Still hardware-gated:** NAND chip identity, physical page/OOB/bad-block/ECC and BootROM scan behavior, guaranteed FEL fallback, a restorable stock backup and any live SRAM/DDR/USB/device functionality. None can be certified from these offline binaries alone. No hardware access or flashing was attempted.

### Native C SPI-NAND reader validation without hardware (2026-11-20)

The **actual pinned U-Boot implementation** `drivers/mtd/nand/spi/spl.c` and **actual** `include/linux/mtd/spinand_spl.h` now compile and execute on the DawnHA host, using only `.ci/boot/spinand-harness-shims/` for native C host types/timers and `.ci/boot/test_spinand_spl_host.c` for a fake NAND SPI-command transport. This is **not** a Python reimplementation, not a vendor driver implementation, not a flash writer, and does not open a USB, NAND, MTD, sysfs, ADB or hardware path. The source is from the exact pinned U-Boot checkout `3cb2cbbc75aa7fe2391f662607d6b2f46c1292a7` with all 60 current quilt patches applied. The opt-in Python test requires `V851SE_UBOOT_TREE` and `V851SE_HOST_CC`, checks the pinned base revision and expected source markers, and creates/removes its executable in a disposable temp directory:

```sh
V851SE_UBOOT_TREE=/path/to/pinned-60-patch-u-boot \
V851SE_HOST_CC=/path/to/native-gcc \
V851SE_SANITIZERS=1 \
python3 -m unittest discover -s .ci/boot -p test_spinand_native.py -v
```

**Measured native execution: 14 C cases PASS**, covering first-page raw OOB bad-block marker scanning, logical-to-physical mapping around bad blocks (including unaligned partial page reads), on-die ECC error propagation (`-EBADMSG`), no reads beyond the nominal/available physical region (`-ERANGE`, `-ENOSPC`), transport faults, ECC configuration restoration whether initially on or off, zero-length reads, null buffer, out-of-addressable geometry, and optional benchmark counters. Mock transfer checks all OOB markers are read with ECC disabled, all data with ECC enabled. **GCC 12.2 `-O2` warned `maybe-uninitialized` on two optional benchmark-only timers** despite common conditional `nand->bench` guards; the host compiler command exempts only that warning from fatal `-Werror`. It is not evidence of a target compiler failure: the separate real ARM SPL compile already passed. The **same 14 native cases** ran again under **AddressSanitizer + UndefinedBehaviorSanitizer** with no reports. Both native test executions were wired as optional tests; with all optional FIT/open-component/sanitizer environment variables, the full `.ci/boot/` suite is **161/161 PASS**. Optional native-C/sanitizer tests correctly skip if their explicitly required tools are unavailable, and must not be counted as executions in that environment.

**Limits:** the fake chip uses a tiny synthetic 32-byte/page, 2-page/block geometry to stress mapping logic, not the 2 KiB/64 B/128 KiB FORESEE **candidate** and not the stock driver's apparently simulated 4 KiB/128 B logical geometry. The mock confirms **software control flow under supplied geometry**, not whether the actual Yunlian NAND ID, ECC status encoding, OOB marker rules, CS timing, bad-block convention or BootROM Boot0 scan match the new loader; no new physical NAND operation, device access, FEL entry, restore or flash is authorised. Changing the mock's geometry cannot prove actual silicon identity or recovery safety. Integration can reuse this test independently of any kernel/Image/production-FIT dependency, but the **hardware restoration gate remains closed**.

### Offline rootfs bootargs consistency and redacted FIT load map (2026-11-19 21:13 AEDT)

**Confirmed source/old-artifact risk, not a boot observation:** `meta-carplay/conf/system/include/c2a/machine-boot/fit-erofs-light.conf` (selected for V851SE) inherits `fit-erofs.conf`'s `C2A_APPEND = "root=/dev/initrd rootfstype=erofs rw quiet"` but sets `INITRAMFS_IMAGE = ""`, i.e. deliberately builds a light FIT **without** its own initramfs. The **genuine older Yocto** board DTB exported by #44428782779 includes `/chosen/bootargs = "root=/dev/initrd rootfstype=erofs rw quiet"`. The **newest standalone host-compiled** 32,367-byte board DTB has **no** `/chosen` node. Consequently the old build's declared root argument and expected light-FIT contents are inconsistent unless the loader overrides bootargs, another initramfs is supplied, or the final build differs. These escape conditions remain unverified; do not assert a real boot failure or invent `root=/dev/mtdblockX` without confirmed physical partition mapping.

The new `check-v851se-generated.py` subcheck **requires** that a default FIT configuration with a compiled `root=/dev/initrd` DTB actually references a FIT `ramdisk` image. It rejects duplicate `root=` arguments; for missing `/chosen`, absent root targets and non-initrd roots it records **unknown/unverified** rather than claiming correct storage. The JSON reports only root-device classification and whether the FIT declares a ramdisk, **never raw boot arguments or private device identifiers**. A FIT with a `ramdisk` reference is structurally plausible, not proven to contain a bootable/initrd-compatible rootfs.

**Independently reproduced on real prior artifacts:** built a deliberately nonbootable, open-source-component-only host FIT containing the **real older Yocto 32,323-byte DTB**, the current compiled U-Boot proper and **no** FIT ramdisk. GNU `mkimage` CRC32 payload hashes, FIT structure, 64 MiB load bounds and the ordinary FIT validator all passed. The **complete** generated boot-chain checker correctly returned exit 1 and text-only `DTB root=/dev/initrd but default FIT has no ramdisk`. A second reconstruction with the newer 32,367-byte compiled board DTB passes file-consistency checks but reports **no bootargs** and therefore unknown rootfs readiness. The **real production FIT was withheld**: this experiment does not prove its exact ramdisk composition or runtime arguments.

**Additional memory evidence:** FIT-only JSON now includes `memory.explicit_load_placements` with categorised image role (`kernel`, `firmware`, `flat_dt`, `ramdisk` or `other`), start/end address, **expanded load bytes**, stored bytes and compression type. It deliberately omits FIT image names, payload bytes, firmware identifiers, digests and embedded bootargs. This allows the kernel owner to cross-check **measured, not guessed** FIT load/expansion ranges against uncompressed `Image`/`System.map`, `/memreserve/`, dynamic CMA and phase-specific SPL/U-Boot allocations. The checker continues to warn that a source-level overlap with a hypothetical top-16 MiB CMA is **not** a measured Linux CMA allocation.

**Integration decision gate:** On the next reviewed disposable Yocto build, record effective `C2A_APPEND`/`C2A_BOOTARGS`, generated FIT `ramdisk` selection, the compiled/deployed DTB `/chosen/bootargs`, and the actual externally provisioned EROFS root device/partition evidence. Either supply a proven matching rootfs policy or keep the bootability gate **CLOSED**. Altering the light profile to bundle EROFS may consume substantial RAM on the 64 MiB target; do **not** fix this by importing a reference board NAND offset or guessed `root=/dev/mtdblockX` number. With all local optional integration fixtures, the full `.ci/boot` suite is now **159/159 PASS**. No device access, flashing, private images or staging modifications.

### Integration's exact compile-only handoff

Follow the existing `meta-sunxi/recipes-bsp/u-boot/u-boot_%.bbappend` on `work/v851se-boot` rather than inventing a new U-Boot build. Use the pinned `u-boot/u-boot@3cb2cbbc75aa7fe2391f662607d6b2f46c1292a7` source and `MACHINE=v851se-yunlian`; preserve other stream files in a **disposable integration test merge**, not on the boot branch. The recipe already asserts a number of `.config` settings and compiles `v851-main`, `v851-fel`, and staging variants. Require its **actual** `virtual/bootloader` task to finish, not an existing static workflow or a separate reference-board build.

Before BitBake (source-contract check):

```sh
python3 .ci/boot/check-v851se-boot.py --json
python3 -m unittest discover -s .ci/boot -p 'test_*.py' -v
python3 .ci/check-v851se-config.py
```

After the real `v851-main` configuration is generated (only on the complete CI build workspace), locate the main build directory's `v851-main/.config` and run:

```sh
python3 .ci/boot/check-v851se-boot.py --resolved-config /actual/bitbake/build/v851-main/.config --json
```

Replace the example path with the actual `${B}/v851-main/.config`; **do not pass the source defconfig, nor the FEL/staging variants**. The checker requires that path shape and confirms the *resolved* FIT/hashes and fail-closed flags, board name, SoC, configured NAND parameters, SRAM address and eGON maximum. It refuses a mismatch, but still reports `flashable=false`. Do not treat the code's presence or the pre-BitBake checker as a successful C compile. Keep the exact generated `sunxi-spl.bin`, U-Boot binary, final FIT format/size/linker bounds, complete compiler and patch-application logs in the **non-public** build report until provenance and redistribution are reviewed. A future `sunxi-fw@2e2aaf4` check can inspect approved public eGON/FIT binaries without introducing another format parser.

## FEL and recovery boundary

The V851S/V851SE datasheet documents ROM USB FEL and an FEL-select pin. CatPlay `0035-sunxi-arm-fel-api-poc.patch` declares `SUNXI_FEL_ENTRY_ADDR=0x20` **only** for the eGON/SPL configuration. `0036-v851s-fel-recovery-flow.patch` sets/checks an RTC flag and implements reset/early-stage handoff. This is a **bootloader-to-bootloader contract**: there is no evidence BootROM reads CatPlay's RTC magic. If NAND Boot0 is corrupted and never executes, its hooks cannot restore it. The SoC's supported FEL capability alone does not prove accessible FEL pins, correct DRAM loading, or an independent restore method on this board.

Pinned `xboot/xfel@445e8ae` provides useful chip identity/USB prior art, but its SPI-NAND identify path can write the NAND protection register via `SET_FEATURE` after reset. It is **not** evidence of a completely read-only identification command sequence. Pinned `YuzukiHD/SyterKit@61ac087` contains RAM-resident sunxi USB/FEL work, but it is not proven compatible with Yunlian board DRAM or SPI-NAND. Neither is a validated recovery mechanism here.

## Prior art and exact revisions

- [CatPlay fork loader source](../meta-sunxi/recipes-bsp/u-boot/files/v851s3/spl/0039-sunxi-spinand-spl-loader.patch), [non-DM SPI-NAND reader](../meta-sunxi/recipes-bsp/u-boot/files/shared/nand/0038-spinand-spl-nodm-poc.patch), [FEL integration](../meta-sunxi/recipes-bsp/u-boot/files/v851s3/fel/0036-v851s-fel-recovery-flow.patch).
- [`apritzel/sunxi-fw@2e2aaf4`](https://github.com/apritzel/sunxi-fw/tree/2e2aaf484efe2fc0218561d2c4f231f7fd76fb34): already parses eGON `boot0`, FIT, legacy, TOC0, PhoenixSuite, but does **not** list `sunxi-package` as a format. Use it for authorised local/public offline image inspection; **do not create a duplicate generic image parser**. The existing [synthetic stock slot verifier](../tools/carlinkit-diag/verify-sunxi-boot-copies.py) is deliberately narrower.
- [`u-boot/u-boot@3cb2cbbc` common/spl/spl.c](https://github.com/u-boot/u-boot/blob/3cb2cbbc75aa7fe2391f662607d6b2f46c1292a7/common/spl/spl.c) contains the conditional raw-image fallback.
- [`YuzukiHD/TinyVision@356b949` multi-plane NAND Kconfig](https://github.com/YuzukiHD/TinyVision/blob/356b94946a4887b721423f41711c7bc94fe74a18/kernel/linux-4.9/drivers/mtd/awnand/spinand/Kconfig), [`physic/id.c`](https://github.com/YuzukiHD/TinyVision/blob/356b94946a4887b721423f41711c7bc94fe74a18/kernel/linux-4.9/drivers/mtd/awnand/spinand/physic/id.c), [`sunxi-core.c`](https://github.com/YuzukiHD/TinyVision/blob/356b94946a4887b721423f41711c7bc94fe74a18/kernel/linux-4.9/drivers/mtd/awnand/spinand/sunxi-core.c).
- [Recorded read-only stock backup evidence](V851SE-BACKUP-RECOVERY.md), [offline comparison](V851SE-OFFLINE-RESEARCH-2026-11-19.md), [reference lock](V851SE-REFERENCE-LOCK.md).

## Gates, ordered by ability to invalidate earlier work

1. **Now / offline:** compile the modified SPL patch against pinned U-Boot `3cb2cbbc`; run static source tests in CI, capture the exact built SPL/FIT artifact's format and linker/memory bounds. This is a **build gate only**. Keep experimental artifacts `NOT FLASHABLE`.
2. **Offline research:** identify BootROM SPI-NAND scan, ECC and eGON/OOB placement from a reliable, **V851SE-specific** primary source. Public Brandy confirms a candidate physical block-8 package start and TOC1 handoff but does **not** publish the ROM or its NAND loader source; do not overstate this evidence. Decide whether to preserve stock Boot0 for diagnostics or use an independent open-source eGON SPL for eventual open firmware.
3. **Target evidence (separate later authorisation):** physical chip/manufacturer/revision and NAND ECC/OOB layout, actual bad-block mapping and BootROM read semantics; the exact MTD→physical translation, and SPL geometry + 3-byte ID handling if required. No hardware operations requested by this checkpoint.
4. **Independent restoration proof:** recovery-grade physical backup including OOB/spare/bad-block metadata, verified externally accessible **ROM** FEL/RAM-only route and ability to load a controlled recovery environment without NAND writes; only then design/test restoration separately. No flashing or FEL entry is authorised here.

**Decision:** do not claim the existing backups are flashable/restorable; do not change guessed physical NAND IDs to match another board; do not make a flash image or describe a destructive ROM-entry shortcut.
