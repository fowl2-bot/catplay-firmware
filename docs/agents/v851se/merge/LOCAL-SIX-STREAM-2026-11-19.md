# V851SE six-stream local integration — 2026-11-19

**Status: reviewed source/host validation and genuine local GCC boot-component compilation; NOT a BitBake build, firmware release or permission to flash.**

## Provenance and reconciliation

Source of truth: `dawnha:/data/workspace/git-remotes/catplay-firmware.git`. The separate disposable worktree `/data/workspace/v851se-six-stream-local-20261119` was based on staging `91144d1eafdb70e400215a948aafbe598ce5f4b0` and merged **all six named worker histories**, not squashes or resets:

| Workstream | Reviewed DawnHA revision | Integration handling |
|---|---|---|
| Boot | `c9452051bf9b` | New 60-patch contract, FIT gzip/heap/all-config checks, built variant ELF checks |
| Kernel | `5fff3296a248` | Real DTB/reserved-memory and kernel/gadget ABI contracts retained |
| Wireless | `0ed49b7ac68f` | Radio ELF/pkgdata/rootfs checks and 64 MiB BSP allocation correction retained |
| Runtime | `3e28142e6dd0` | AP IP/link startup error handling and subprocess environment fixes retained |
| Integration baseline | `dc29b07a8bd5` | Older integration source and provenance history merged; five older file conflicts resolved in favour of newer staging FIT/public licensing and CI gates |
| Stock USB (offline) | `a801f348273a` | Read-only capture, descriptor/gadget rollback research and synthetic test additions retained; **worker-authored coordinator outbox edit deliberately excluded** to preserve coordinator ownership |

Only integration owns staging; coordinator `port/v851se-i2c` and all worker branches were untouched. No GitHub Actions, repository rewrite, device access or stock firmware use. Source snapshots are pinned; workers can continue without being reset.

A combined wireless/runtime fixture initially failed because wireless looked for literal `"wlan0", "up"` inside `setup_wlan()`. Runtime now invokes `setup_ap_addresses()` for idempotent IPv4/IPv6 changes followed by `ip link set ... up`, propagating failures on Yunlian. Integration updated the *source-only test* to assert the actual helper call, strict address error ordering and link-up before DHCP. This is a test-interface repair, not a hardware AP association result; wireless should forward-port the test to its stream independently.

## Independent real local build evidence

Reused the **existing boot stream's externally staged GNU ARM cross-toolchain** (GCC 12.2.0, native GNU Make, DTC 1.7.2, GNU readelf, pinned `mkimage` and real `libfdt.so.1`) from `/data/workspace/v851se-boot-local-toolchain`. Made an isolated copy of boot's already-60-patch-applied U-Boot source pinned at upstream `u-boot@3cb2cbbc75aa7fe2391f662607d6b2f46c1292a7`. The boot worker separately verified **60/60 GNU quilt patch applications at fuzz=0**; this integration pass did **not independently reapply those patches**, but independently ran the real ARM compiler against its copied source. Neither boot's source/build directories nor system packages were modified.

Private scratch path: `/data/workspace/v851se-six-stream-local-artifacts-20261119` (outside Git; no binary/image upload).

| Output from actual GCC / generated Kconfig | Bytes | Checked |
|---|---:|---|
| main `u-boot.bin` | 212,152 | linked ELF, 64 MiB DDR bounds, current main `.config` |
| main eGON `spl/sunxi-spl.bin` | 57,344 | eGON checksum, linked ELF/SRAM, DDR BSS and main Kconfig |
| FEL SPL eGON | 57,344 | its **own** compiled `.config`, ELF and eGON bounds |
| staging SPL eGON | 57,344 | its **own** compiled `.config`, ELF and eGON bounds |
| staging-proper `u-boot.bin` | 212,192 | its own compiled `.config`, linked ELF DDR limits |
| independently CPP/DTC-built V851SE DTB | 32,367 | actual pinned public Linux headers and recipe-style `-R 8 -b 0 -p 0x3000 -@` flags, compiled FDT memory contract |

Main compiled SPL has **65,536 bytes** eGON SRAM headroom; FEL/staging each have **40,960 bytes**. Linked main SPL entry is `0x20060`, real SRAM ELF load extends to `0x2c868`, and linked DDR BSS is **36,864 bytes** at `0x43e00000..0x43e09000`. Main U-Boot ELF entry is `0x42000000`, highest loaded address `0x42044c78`. All reported limits are *build-time/source-modelled*, not hardware-proven memory or runtime relocation.

Independent main `spl/sunxi-spl.bin` matches boot worker's previously compiled binary **byte-for-byte**. Main `u-boot.bin` differs in size and hash from its counterpart (212,152 vs 212,192 B) because the isolated source copy excludes `.git` metadata, removing `-g3cb2cbbc75aa-dirty` from the U-Boot build banner and changing linked contents; timestamps also vary. **Do not claim reproducible U-Boot proper binary identity**. Each fresh U-Boot/SPL compile succeeded. Main SPL build reported **zero warnings**; the fresh host-tool build phases emitted 81 warnings, all originating in the externally extracted host `usr/include` headers (`-Wpedantic`, etc.), none attributed to target U-Boot source. Investigate if requiring warning-free host builds; do not suppress compiler warnings to manufacture a pass.

**FIT memory evidence:** Real compiled main `v851-main/.config` passed `check-v851se-boot.py --resolved-config`. Boot's 140-host-test suite passed against real pinned-source `mkimage` and `libfdt`, including every FIT configuration, CRC32, inflated gzip size limits and SPL heap/header fallback. A separate *deliberately non-bootable synthetic external-data* FIT generated by real `mkimage` was checked with the **actual generated main `.config`**: 1 configuration, 1 valid CRC32 payload, 640-byte FDT header, 2,816-byte gzip expanded payload, explicit valid load/entry, header within the 1 MiB SPL malloc budget. The configured malloc arena is **`0x43b00000..0x43c00000`**, with modeled fallback header buffer at `0x42000000` and FIT staging `0x41000000..0x42000000`.

The **actual production FIT is unavailable** to this local session. Its compressed/decompressed payloads, exact selected configuration, whether FIT data is embedded/external, signed/authenticated status, 16 MiB CMA runtime placement and collision risk against FDT load `0x43000000` remain unverified. Do not infer that the historical 3.73 MB FIT size proves header safety. The generated DTB declares `0x40000000..0x44000000` (64 MiB) with no fixed reserved-memory node; that does not locate Linux's dynamic CMA. Physical NAND, BootROM, FEL recovery and MFi remain unknown.

## Exact offline test matrix

All tests run against the **disposable combined tree**, without accessing hardware:

| Suite | Tests | Result |
|---|---:|---|
| Integration `.ci/tests/test_v851se_*.py` | 37 | 36 passed, 1 skipped (OE-Core absent) |
| Boot `unittest .ci/boot` with external real `mkimage`, `libfdt`, DTC | 140 | Passed |
| Kernel compiled-Image/map/FDT *fixture* checks | 38 | Passed |
| Kernel config | 6 | Passed |
| Kernel USB gadget ELF ABI synthetic tests | 18 | Passed |
| Wireless pinned Radxa-source tests | 90 | Passed, including corrected cross-stream AP helper assertion |
| Runtime host fixture | 1 | Passed |
| Stock USB/carlinkit diagnostics | 66 | Passed |
| DTC-compiled kernel DTS and negative hardware/bootargs fixtures | 7 | Passed |
| **Total** | **403** | **402 passed, one skipped** |

Additionally `.ci/check-v851se-config.py` and `.ci/check-v851se-kernel-config.py` PASS. `.ci/check-v851se-rust-tune.py` gives metadata PASS with pinned OE-Core source check unavailable. Linked boot ELF/eGON validator commands for all five real binaries PASS. No target kernel, wireless driver, CatPlay USB gadget or Rust engine compiler pass is implied by fixture tests.

## Target-build blockers and release gates

- DawnHA shell has no Docker/Podman/BitBake or installed pinned Yocto submodules. Borrowed toolchain enables **real GNU GCC ARM U-Boot and native DTC** only; the full Linux 7.2 source tree, Yocto Clang/sysroot, Rust/Cargo, target kernel build outputs and AIC/gadget module build dependencies are unavailable here. Boot's local 60-patch GCC result is **not** Yocto `virtual/bootloader` or a full image compile.
- Cannot inspect **same-SHA production** `fitImage` payload hash/decompression/load-map, actual uncompressed kernel `Image`/`System.map`/resolved `.config` with dynamic CMA, three AIC or five CatPlay gadget `.ko` from the reviewed combination, generated target `pkgdata`, EROFS/UBI package manifest or binary provenance. Old GitHub builds belong to older source snapshots and are historical only; GitHub is not an authority during suspension.
- Original CatPlay engine pin `121702b6` is present in the separate runtime-engine Git checkout but the current local bare `catplay.git` holds a shallow latest runtime branch; a future local Yocto build needs explicit source/commit provisioning, not an implicit substitution.
- No opaque radio/MFi firmware publication, stock image distribution, NAND/OOB/FEL/recovery/device activity, CarPlay pairing or flashing. Build-only verdict **NOT FLASHABLE**. No staging → coordinator port promotion without coordinator review and target evidence.
