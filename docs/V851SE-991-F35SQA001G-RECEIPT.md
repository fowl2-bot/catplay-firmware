# V851SE #991 F35SQA001G + `catplay` `c81b0c84` Full Offline Image Receipt (PR #941 rev/3 on PR #940 rev/5)

**Status: PR #941 rev/3 restacks the V851SE Yunlian USB hardware-name admission changes (`main_udc = "musb-hdrc.2.auto"`, `main_rs_name = "4100000.usb"`, `main_role_switch = "4100000.usb"`; all admission gates remain CLOSED) onto PR #940 rev/5 (`943028a9543cd0439144d8bc618a25570cfdaf32`, approved in review #1515, code only). PR #940 rev/5 addressed review #1512: (1) keeps Stage-N1 MTD5 `"ubi"` distinct from Yocto MTD5 `"persist"` across `nand_init.c`, `verify_nand_layout.py`, `v851se_mtd_ubi_tool.c`, and parameterized `phase3-flasher --layout stage-n1|yocto`; (2) lowers `CONFIG_STACK_SIZE` from U-Boot's 16 MiB default (`0x1000000`) to `0x100000` (1 MiB, >250× max static LTO frame of 4,128 B) in `v851se_yunlian_defconfig` and models `lib/lmb.c:lmb_reserve_uboot_region()` in `tools/v851se-nand-preflight/src/boot_mem.rs` (real floor `0x43c84000`, proving old 16 MiB default fails with 4 `OVERLAP` violations at `0x42d84000`); (3) adds LMB `used_mem` save/restore around `boot_fit()` in patch `0065` so a post-`BOOTM_STATE_LOADOS` failure on `fit_a` does not leak reservations and fail `fit_b` with `-EEXIST` (reproduced and verified in `tools/v851se-ab-boot-test` 14/14). BitBake `virtual/bootloader` rebuild remains pending in deploy dir; standalone offline U-Boot rev/5 rebuilt cleanly on `jlap-build` (all 3 SPLs byte-identical to rev/2 BitBake). NOT flashed, NOT boot-tested, NOT hardware-verified.**

Machine-readable manifest: [V851SE-991-F35SQA001G-RECEIPT.json](V851SE-991-F35SQA001G-RECEIPT.json).

Historical `5842ffbb` build receipt (`docs/V851SE-991-BUILD-RECEIPT.md` / `.json` / `docs/V851SE-991-BUILD-INPUTS.json`) is left untouched for provenance. Flash NO-GO (#5719) remains in effect for `5842ffbb` and PR #937 remains draft.

## Scope & Preserved Holds

- Issue: `#991` (`catplay-firmware`), workspace `ws-3116-6whsej`, checkout `chk-3083-0aqbjv`.
- Base: `port/v851se-i2c` @ `29b1b5b0` (includes PR #938 `tools/v851se-nand-preflight` and PR #939), merged with PR #940 rev/1 (`56fda065`).
- Build host: `jlap-build` (`/home/fowl/v851se-991-build/build-940`, layers in `fw-940/`, isolated per-recipe `C2A_CARGO_HOME:pn-*` symlinking shared `cargo-home-940/{registry,git}`).
- Runtime pin: `catplay` `c81b0c8437974296455fc01c9faa937aa799bbe6` with patches `0001-mfi-slot-stable-atomic.patch` and `0002-c2a-feature-forwarding-and-codec-selector.patch`.
- Offline only: `BB_NO_NETWORK=1`, `BB_FETCH_PREMIRRORONLY=1`, `C2A_CARGO_OFFLINE=1`, `--offline --locked`. No device, no flash, no NAND dump/write, no GitHub Actions, no paid services.
- Preserved holds untouched: `#5`, `#332/#333`, `#434/#435/#439`, `#449/#453`, `#511`, `#889`, `#937` (draft).
- Build host AppArmor note: `kernel.apparmor_restrict_unprivileged_userns` toggled `1 -> 0` only during BitBake runs via `trap ... EXIT` and verified restored to `1` after every run (`logs/userns-restore.log`).

## Review #1510, Gap Fixes & MFi Wiring

1. **MTD5 label kept as `"persist"`** (required by `boot_persist.rs:68,80` and `c2a-device-identity:25`) across `v851se-yunlian.dts`, `sun8i-v851s-yunlian.dts`, `tools/v851se-nand-preflight/src/lib.rs` (+ tests), `.ci/check-v851se-config.py`, `.ci/v851se-root-medium-proof.py`, and `.ci/tests/`.
2. **Patch `0065-sunxi-ab-fit-slot-fallback.patch`**:
   - Fixed `sunxi_ab_rearm_wdt()` from `wdt start 0 16000` to `wdt start 16000` (`argv[1]` is timeout ms).
   - Fixed full 16 MiB `mtd read` to header-first bounded read: reads page 0 (`writesize = 2048` B), checks `magic == 0xd00dfeed` and `40 <= totalsize <= max_size`, then reads `ALIGN(totalsize, writesize)` bounded by `max_size`.
   - Checked `run_command` return codes in `sunxi_ab_stop_wdt()` (and `rearm_wdt()`), logging warnings while still executing the direct HW WDT stop write.
   - Fixed `sunxi_ab_boot_fit()` from `bootm 0x%lx#conf-1` to `bootm 0x%lx` after discovering Yocto `linux-yocto-fitimage` names its default configuration `conf-v851se-yunlian.dtb` (now matches both `conf-v851se-yunlian.dtb` and `conf-1`).
   - Expanded `tools/v851se-ab-boot-test` to **14/14 PASS** (`-Wall -Wextra -Werror`) in rev/5 (up from 12/12 in rev/2), including bad block in unused tail, bad block inside FIT, corrupt magic, oversized/tiny FIT, `stop_wdt()` failure, `-EEXIST` LMB leak reproduction without fix, and clean fallback with `save_lmb`/`restore_lmb`.
3. **Patch `0064-f35sqa001g-spl-wdt-ddr-and-explicit-gp2.patch`**: guarded `sunxi_fel_boot_watchdog()` with `defined(CONFIG_SUNXI_FEL_RECOVERY) && !defined(CONFIG_SPL_SUNXI_FORCE_BOOT_DEVICE)` so RAM/FEL-forced SPL (`v851-fel`) is not reset every 16 s.
4. **Patch `0066-sunxi-spinand-spl-devid2.patch`**: added optional `CONFIG_SPL_SUNXI_SPI_NAND_DEVID2` (hex, default `0x0`), reading 3 JEDEC ID bytes (`9f 00`) and rejecting `id[2]` mismatches with `-ENODEV`; set `CONFIG_SPL_SUNXI_SPI_NAND_DEVID2=0x71` in `v851se_yunlian_defconfig`. Preflight now reports `devid2_verified: true`.
5. **Patch `0002-c2a-feature-forwarding-and-codec-selector.patch`**:
   - Forwards `fb_export`, `chacha_fused`, `codec_c_opus`, `codec_c_aac`, and `codec_c_fallback` from `catplay_c2a` through `catplay_carplay` to `catplay_audio`.
   - Adds validated persisted `[audio]` TOML section (`opus_backend`, `aac_backend` in `auto` / `rust` / `c`; default `auto`, falling back from Rust to C for stereo Opus when C backend is compiled in) applied in `Main::start()` before any stream starts.
   - `v851se-yunlian.conf` keeps only the 5 wired `CATPLAY_FEATURE_*` switches (`UI=1`, risky `FB_EXPORT=0`, `CHACHA_FUSED=0`, `CODEC_C_FALLBACK_OPUS=0`, `CODEC_C_FALLBACK_AAC=0`); removed unwired placeholder variables and documented real U-Boot Kconfig names and crate defaults.
   - Note: `catplay_decoder` is not a dependency of `catplay_c2a`.
6. **Hardware-verified MFi settings wired in `carlinkit-otalib`**:
   - Confirmed `MfiDeviceI2C::new(bus_offset, dev_addr)` opens `/dev/i2c-{bus_offset}` and `catplay_formatter.rs` writes `bus_offset = {mfi_bus}` directly.
   - `boot_params_v851se_yunlian()` now sets `mfi_bus = Some("0")` (`gpio_i2c0`) and `mfi_dev_addr = Some("0x10")` (`16`).
   - Added `CatplayConfig::mfi_selftest: bool`; `boot_ultra.rs` sets `true` for `BootPlatform::V851SeYunlian` (legacy boards stay `false`).
   - **USB hardware names & admission gates**: PR #940 kept `main_udc`, `main_rs_name`, and `main_role_switch` as `None`; PR #941 (restacked onto rev/5) populates them from read-only live sysfs capture while keeping all admission gates closed (`RecoveryEvidence::Unproven`, `PersistNotVerified`, `BoardNotAdmitted`, `verified_board = false`). See the PR #941 section below.
7. **Stale CI gates updated**: `.ci/tests/test_v851se_rootfs_components.py` (`UBINIZE_ARGS`), `.ci/v851se-bitbake-metadata-contract.py` (`EXPECTED_BOOTARGS` and `INITRAMFS_IMAGE = 'c2a-initrd-image'`), `.ci/tests/test_v851se_bitbake_metadata_contract.py`.
   - `test_v851se_991_reproducibility.py` still pins the historical `5842ffbb` manifest (`docs/V851SE-991-BUILD-INPUTS.json`) and was intentionally not overwritten.

## Full Offline Build Artifacts (`jlap-build`)

Deploy root: `/home/fowl/v851se-991-build/tmp/deploy/images/v851se-yunlian/`
Logs:
- Full build (3670/3670 tasks, `BITBAKE_RC=0`): `/home/fowl/v851se-991-build/logs/build-pr940-resume3-20261228T062933Z.log`
- U-Boot `bootm 0x%lx` rebuild (1564/1564 tasks, `BITBAKE_RC=0`): `/home/fowl/v851se-991-build/logs/build-pr940-uboot-fix2-20261228T065913Z.log`

| Artifact | Bytes | SHA-256 | Notes |
|---|---:|---|---|
| `fitImage` | 12,378,555 | `05fde00ef8c64930bbbfe8a01fd96b01c288c38276b2f3d332f48bc0f78f755e` | Kernel + DTB + EROFS; default `conf-v851se-yunlian.dtb` |
| `fit-image.its` | 2,253 | `4320b71b42ee2132bb987b3342b8745f3d1bb61d6a14b8be4f6e149a1dc327b1` | `kernel @ 0x40008000`, `fdt @ 0x43000000`, `crc32` |
| `c2a-initrd-image-v851se-yunlian-20261228063311.erofs-lz4hc` | 8,638,464 | `4b07363ea5158fb243f8eab5297184afffd8b1d63f9fdc6f66b2c6471c8e20c6` | Read-only EROFS rootfs (down from 11.24 MB) |
| `c2a-initrd-image-v851se-yunlian-20261228063311.tar.gz` | 6,687,015 | `b13c99850f59d86877f980cd8e9ad7812d01f55618e567e232cd4a2a24cada3a` | Contains `catplay_c2a`, `carlinkit_otalib`, `wpa_supplicant`, `g_iphone.ko` |
| `c2a-system-image-v851se-yunlian.rootfs-20261228063311.ubi` | 2,097,152 | `bd257f4350f61ff189dafe3db7c52e6099323c031c9af3c6496279554744c9c` | 128 KiB PEB, 2048 B page |
| `c2a-system-image-v851se-yunlian.rootfs-20261228063311.ubifs` | 1,777,664 | `ee575e09b3696c7854b613867792434af7c671af9f249de137fceba4015096b4` | `persist` volume |
| `devicetree/v851se-yunlian.dtb` | 33,056 | `f3cf76e01d0a1e71cb8ec22a08adffa8b909a69c9afe19d93199de792ee6afa6` | Preflight PASS (`devid2_verified: true`) |
| `zImage` / `linux.bin` | 3,705,336 | `7b65cac395db2a1aa74eda08a3182264beb125b367e94d83081169a499b87869` | Linux `7.2.13-c2a`, `CMA=16`, `I2C_GPIO=y`, `MMC_SUNXI=y` |
| `linux-defconfig-v851se-yunlian-7.2.13+git-r7.txt` | 92,133 | `10f39d0d1d1c16775042d23fab2960338ec3b7599bd9493498532d96c12baa10` | Kernel config |
| `v851se-yunlian-u-boot-spl.egon.bin` | 57,344 | `db89445ad0613c401192cda16b68450ff04018d5d2f8319e02cd4668101bdab7` | eGON PASS (`csum=0xe013c590`, `DEVID2=0x71`) |
| `v851se-yunlian-u-boot-fel.egon.bin` | 57,344 | `cd379411c416729c2cba237e58670e44c59b448c74c3e13a5979baf8ae6dd44b` | eGON PASS (`csum=0x93acf09b`, `0064` WDT skipped) |
| `v851se-yunlian-u-boot-staging.egon.bin` | 57,344 | `aef01fd06205a5a91b72306fcff69896e0acb5d55b6c088010854e0ae67ab703` | eGON PASS (`csum=0xfbf03a10`) |
| `v851se-yunlian-u-boot-proper.bin` | 221,280 | `61bd794512ea3f9674111e38a7ef3bd1140e382b9dbdc4029e00ae73b915e3f4` | `bootm 0x%lx`, embedded DTB preflight PASS (`devid2_verified: true`) |
| `v851se-yunlian-u-boot-staging-proper.bin` | 221,320 | `1bf6ddd3c184880765d2d4bacb78abefb463a356103f8e7c7c09b0f1c2ec040e` | Staging proper |

Inside `c2a-initrd-image-v851se-yunlian.tar.gz`:
- `/usr/bin/catplay_c2a`: **4,463,332 B**, ELF32 ARM PIE, `NEEDED`: `libdbus-1.so.3`, `libunwind.so.1`, `libc.so`. Contains `opus_backend`, `aac_backend`, `is not compiled into this binary`, `MFI booted cert size =`.
- `/usr/bin/carlinkit_otalib`: **516,016 B**, contains `selftest = `, `bus_offset = `, `127.0.0.1:9000`.
- `/usr/sbin/wpa_supplicant`: **1,168,988 B**.
- `/lib/modules/7.2.13-c2a/updates/g_iphone.ko`: **88,036 B**.

## Partition Fit (FORESEE F35SQA001G, 128 MiB)

| MTD | Label | Offset | Slot Size | Payload | Used | Headroom |
|---:|---|---:|---:|---:|---:|---:|
| 0 | `boot0` (ro) | `0x00000000` | 1 MiB | preserved stock Boot0 (ref SPL: 57,344 B) | 5.47% | 968 KiB |
| 1 | `uboot` (ro) | `0x00100000` | 3 MiB | `u-boot-proper.bin` (221,280 B) | 7.03% | 2.79 MiB |
| 2 | `secure_storage` (ro) | `0x00400000` | 1 MiB | preserved factory | — | untouched |
| 3 | `fit_a` (rw) | `0x00500000` | 16 MiB | `fitImage` (12,378,555 B / 11.81 MiB) | 73.78% | 4.19 MiB |
| 4 | `fit_b` (rw) | `0x01500000` | 16 MiB | mirror `fitImage` (11.81 MiB) | 73.78% | 4.19 MiB |
| 5 | `persist` (rw) | `0x02500000` | 91 MiB | `c2a-system-image.ubi` (2,097,152 B / 2.00 MiB) | 2.20% | 89.00 MiB |

## RAM Budget (64 MiB Physical DRAM)

| Consumer | Size | Notes |
|---|---:|---|
| Physical DRAM | 64.00 MiB | `[0x40000000, 0x44000000)` |
| CMA pool (`CONFIG_CMA_SIZE_MBYTES=16`) | 16.00 MiB | Reserved for DMA/VE (movable pages reclaimable) |
| Resident EROFS ramdisk | 8.24 MiB | `c2a-initrd-image-*.erofs-lz4hc` (8,638,464 B) |
| Kernel image (`linux.bin`) | 3.53 MiB | Loaded at `0x40008000` |
| `catplay_c2a` idle RSS (Phase A #5722) | 4.39 MiB | 4,492 KiB VmRSS/VmHWM on prior `5842ffbb` baseline |
| **Remaining before kernel slab/daemons/streaming** | **~31.84 MiB** | Active CarPlay/BT/Wi-Fi/BlueZ/hostapd RSS unmeasured |
| Boot-time FIT staging `[0x42000000, 0x43000000)` | 16.00 MiB | Transient; `fitImage` 11.81 MiB leaves 4.19 MiB headroom |

## rev/4–rev/5 Fix: `0x42000000` FIT Arena / `initrd_high` / `fdt_high` & Full 64 MiB Memory Map

Patch `0065-sunxi-ab-fit-slot-fallback.patch` moved `load_addr`, `initrd_high`, and `fdt_high` from `0x41000000` to `0x42000000` (with `bootm_low=40000000`, `bootm_size=02000000`, `bootm_mapsize=02000000`). U-Boot proper has already relocated near top of RAM before `catplay_ab_boot` runs.

| Region | Start | End (excl.) | Size | Notes |
|---|---:|---:|---:|---|
| `swapper_pg_dir` | `0x40004000` | `0x40008000` | 16 KiB | ARM startup page tables |
| `kernel_zimage_dest` | `0x40008000` | `0x403909f8` | 3.53 MiB | `linux.bin` (`zImage`) initial load |
| `kernel_image_bss` | `0x40008000` | `0x40856b14` | 8.31 MiB | Uncompressed `Image` (`_edata=0x408063a4`) + BSS (`_end=0x40856b14`) |
| `zimage_reloc` (conservative) | `0x40856c00` | `0x40bf05f8` | 3.60 MiB | `zImage` + 64 KiB malloc + 4 KiB stack + align |
| `relocated_ramdisk` (FDT-first) | `0x417b7000` | `0x41ff4000` | 8.24 MiB | `c2a-initrd-image-*.erofs-lz4hc` (8,638,464 B) |
| `relocated_fdt` (FDT-first) | `0x41ff4000` | `0x42000000` | 48 KiB | 33,056 B DTB + 12 KiB `CONFIG_SYS_FDT_PAD`, page-aligned |
| `fit_arena` (`catplay_ab_boot`) | `0x42000000` | `0x43000000` | 16.00 MiB | Active `fitImage` 12,378,555 B leaves 4,398,661 B (4.19 MiB) headroom |
| `fdt_load_staging` (FIT `load`) | `0x43000000` | `0x43008120` | 32.3 KiB | Transient before `boot_relocate_fdt()` moves it below `0x42000000` |
| `linux_cma_top` (Linux runtime) | `0x43000000` | `0x44000000` | 16.00 MiB | `CONFIG_CMA_SIZE_MBYTES=16`, placed top-down after memblock reserves |
| `uboot_relocated` (`CONFIG_STACK_SIZE=0x100000`) | `0x43c84000` | `0x44000000` | 3.48 MiB | `lib/lmb.c:lmb_reserve_uboot_region()` floor: TLB 64 KiB + `_end - _start = 0x49a18` (4 KiB-aligned `0x4a000`; strictly conservative vs actual ARM `setup_mon_len()` `__bss_end - _start = 0x42d70`) + `SYS_MALLOC_LEN=0x220000` + misc 8 KiB (`bd_info`+`gd_t`+FDT) + `CONFIG_STACK_SIZE=0x100000` |

Headroom (`v851se-boot-mem-check --uboot-mon-len 0x49a18 --json`, passing conservative `_end - _start = 0x49a18` rather than actual ARM `mon_len = 0x42d70`):
- `zimage_reloc` → `relocated_ramdisk`: **12,347,912 B (~11.78 MiB)**
- `fit_arena` → `fdt_load_staging`: **0 B** (adjacent half-open `[0x42000000, 0x43000000)` vs `[0x43000000, 0x43008120)`)
- `fdt_load_staging` → `uboot_relocated` (modeled LMB floor `0x43c84000`): **13,090,528 B (~12.48 MiB)**
- `relocated_fdt` → `linux_cma_top`: **16,777,216 B (16.00 MiB)**
- `fitImage` inside `fit_arena`: **4,398,661 B (~4.19 MiB)**
- Negative regression check (`--uboot-stack-size 0x1000000`, old U-Boot default): **FAIL (`RC=1`, `uboot_low=0x42d84000`, 4 `OVERLAP` violations against `fit_arena` and `fdt_load_staging`)**.

rev/5 standalone offline U-Boot rebuild (`/home/fowl/v851se-991-build/rev5-uboot-standalone/out`, Yocto GCC 15.3.0 + Binutils 2.46.1, pinned U-Boot `3cb2cbbc75aa7fe2391f662607d6b2f46c1292a7`):
- `v851-main/spl/sunxi-spl.bin`: 57,344 B, `db89445ad0613c401192cda16b68450ff04018d5d2f8319e02cd4668101bdab7` (matches rev/2 BitBake identically, `csum=0xe013c590`, `DEVID2=0x71`)
- `v851-fel/spl/sunxi-spl.bin`: 57,344 B, `cd379411c416729c2cba237e58670e44c59b448c74c3e13a5979baf8ae6dd44b` (matches rev/2 BitBake identically, `csum=0x93acf09b`)
- `v851-staging/spl/sunxi-spl.bin`: 57,344 B, `aef01fd06205a5a91b72306fcff69896e0acb5d55b6c088010854e0ae67ab703` (matches rev/2 BitBake identically, `csum=0xfbf03a10`)
- `v851-main/u-boot.bin`: 221,208 B, `39cdf51fb5b7af6f1d371defa990fbff5ba1e317841a5d8ead4c86a28bf88744` (`CONFIG_STACK_SIZE=0x100000`, `_end - _start = 0x49a18`, actual ARM `setup_mon_len()` `__bss_end - _start = 0x42d70`, `sunxi_ab_save_lmb`/`sunxi_ab_restore_lmb` linked; embedded DTB `77d4706758a214420ed3918a9e6c6baceaf2ce41154bb9508a1b7260944e6540`, preflight PASS `devid2_verified: true`; `strings` shows **2× `41000000`** (`kernel_addr_r=0x41000000`, `dfu_alt_info_ram=...` from `sunxi-common.h`, unused by `catplay_ab_boot`) and **2× `42000000`** (`42000000`, `loadaddr=0x42000000`))
- `v851-staging-proper/u-boot.bin`: 221,248 B, `423ffc8f9f3ad6ee8293323246035c4e664602f0b900e24b5d8cea9044ce2ef3`
- Prior rev/4 standalone outputs remain preserved at `/home/fowl/v851se-991-build/rev4-uboot-standalone/out`.
- Note: BitBake `virtual/bootloader` failed in `do_unpack` (`bb.utils.disable_network()` EPERM) because `kernel.apparmor_restrict_unprivileged_userns=1` (left unchanged per no-host-setting-changes rule; log `/home/fowl/v851se-991-build/logs/build-pr940-rev4-uboot-20261228T072549Z.log`). BitBake invalidation removed the rev/2 `u-boot` files from `tmp/deploy/images/v851se-yunlian/`. All other deploy artifacts (`fitImage`, `c2a-*`, `linux.bin`, `devicetree/v851se-yunlian.dtb`) remain intact.

## PR #941 USB Hardware Names & Admission Gates (Restacked on PR #940 rev/5)

- Base: PR #940 rev/5 @ `943028a9543cd0439144d8bc618a25570cfdaf32` (`refs/orch/prs/940/rev/5`, approved in Orch review #1515, code only).
- Populated in `boot_params_v851se_yunlian()` from read-only live sysfs capture on the real dongle (Stage-N1 RAM system, kernel `7.2.13-c2a`: `/sys/class/udc/ = musb-hdrc.2.auto` state `configured`, `/sys/class/usb_role/ = 4100000.usb-role-switch` role `device`, gadget functions `ncm.usb0`, `acm.usb0`; `/sys/class/typec` absent):
  - `main_udc = Some("musb-hdrc.2.auto")`
  - `main_rs_name = Some("4100000.usb")` (stem without `-role-switch`; `g_iphone` appends `-role-switch/role`)
  - `main_role_switch = Some("4100000.usb")` (stem without `-role-switch`; `RecoveryGadget::usb_role_path()` appends `-role-switch/role`)
  - Preserved: `mfi_bus = Some("0")`, `mfi_dev_addr = Some("0x10")`, `extra_udc = None`, `p2p_allow = false`, `spawn_legacy_debug_telnet() = false`.
- **All USB admission gates stay CLOSED**:
  - `BootUltra::runtime_recovery_evidence()` returns `RecoveryEvidence::Unproven`.
  - `decide_receiver_admission()` and `decide_recovery_admission()` deny unconditionally for `BootPlatform::V851SeYunlian` (advancing past `*IoIncomplete` to `RecoveryNotProven` → `PersistNotVerified` → `BoardNotAdmitted`).
  - `ActionPreconditions::for_platform(&BootPlatform::V851SeYunlian)` keeps `verified_board = false`.
- `.ci/v851se_boot_health_contract.py` (+ `.ci/tests/test_v851se_boot_health_contract.py` 16/16) updated to verify the production-only closed admission invariants (`runtime_recovery_evidence()` returns `Unproven`, both Yunlian match arms deny unconditionally with no `Allowed`).
- Open follow-ups outside PR #941: pinned `catplay` `c81b0c84` role-switch fixes (draft `catplay` PR #942; firmware pin not yet bumped), non-blocking review #1515 `sunxi_ab_restore_lmb()` hardening, and live on-device `g_iphone.ko` / `RecoveryGadget` bind/unbind verification before opening any admission gate.

## Verification Notes & Remaining Gates

- `tools/v851se-nand-preflight` (merged target): PASS on both `v851se-yunlian.dtb` and rebuilt `u-boot-proper.bin` embedded DTB (`ok: true`, `devid2_verified: true`, `violations: []`).
- `tools/v851se-ab-boot-test/run_test.py`: 14/14 PASS (`-Wall -Wextra -Werror`; includes `-EEXIST` LMB leak reproduction without fix and clean fallback with `save_lmb`/`restore_lmb`).
- `catplay_audio` `policy_tests`: 3/3 PASS on default and C fallback features (`opus_enc,opus_dec,aac_enc,aac_dec`).
- `carlinkit-otalib` `boot::` tests: 59/59 PASS; `web::tools::`: 18/18 PASS.
- `.ci/` contract tests: `check-v851se-config.py`, `v851se-root-medium-proof.py`, `v851se_boot_failure_recovery_contract.py`, `v851se_boot_health_contract.py`, `test_v851se_rootfs_components.py` (6/6), `test_v851se_rootfs_boot_policy.py` (3/3), `test_v851se_root_medium_proof.py` (5/5), `test_v851se_bitbake_metadata_contract.py` (7/7), `test_v851se_reviewed_source_provenance.py` (22/22), `test_v851se_boot_health_contract.py` (16/16), `test_v851se_boot_failure_recovery_contract.py` (6/6), `test_v851se_bt_nand_parity.py` (6/6).
- **Still pending before any flash / car-ready acceptance**:
  1. **RESOLVED in rev/4–rev/5 (standalone offline rebuild + verifier PASS; BitBake `virtual/bootloader` rebuild pending in deploy dir):**
     - rev/3 finding (`initrd_high=0x41000000` overlapping kernel `.data`/`.bss` and `zImage` self-relocation) is fixed in patch `0065` by moving `load_addr`, `initrd_high`, and `fdt_high` to `0x42000000`.
     - Verified with Rust `tools/v851se-nand-preflight` (`v851se-boot-mem-check` + compile-time `const` assertions), `u-boot_%.bbappend` grep assertions, `tools/v851se-ab-boot-test` (14/14 PASS), `.ci/boot/test_artifacts.py` (19/19), `.ci/boot/test_elf.py` (18/18), `check-v851se-artifacts.py`, and `check-v851se-elf.py`.
     - Re-run BitBake `virtual/bootloader` on `jlap-build` when temporary `kernel.apparmor_restrict_unprivileged_userns` toggle is authorized to repopulate `tmp/deploy/images/v851se-yunlian/v851se-yunlian-u-boot-*.bin`.
  2. Stage-N1 vs Yocto MTD5 label separation completed in rev/5: Stage-N1 live NAND (`phase3-nand-chain-host.log:78-80`) uses `mtd5 "ubi"` with `rootfs`/`persist` dynamic volumes, so `nand-image/nand_init.c`, `nand-image/verify_nand_layout.py`, and `target-mtd-tool/v851se_mtd_ubi_tool.c` (+ test 181/181 PASS + `README.md`) stay on `"ubi"`; `phase3-flasher` (`nand_lib.py`, `plan_and_flash_nand.py`, `restore_factory_nand.py`, 46/46 tests, 3 skipped) is explicitly parameterized via `--layout stage-n1|yocto` (`stage-n1` default -> `"ubi"`, `yocto` -> `"persist"`). Yocto image DTS/runtime (`v851se-yunlian.dts`, `sun8i-v851s-yunlian.dts`, `boot_persist.rs`, `c2a-device-identity`, `tools/v851se-nand-preflight`) stay on `"persist"`. Excluded prebuilt binaries (`target-mtd-tool/out/*`, `nand-image/out/nand_init`, `nand-image/out-flasher/nand_init`) remain stale relative to git sources.
  3. USB admission gates remain closed (`RecoveryEvidence::Unproven`, `PersistNotVerified`, `BoardNotAdmitted`, `verified_board = false`): `main_udc = "musb-hdrc.2.auto"`, `main_rs_name = "4100000.usb"`, and `main_role_switch = "4100000.usb"` are now populated from read-only live sysfs capture (PR #941), but live `g_iphone.ko` bind/unbind/role-switch and `RecoveryGadget` unbind/rebind remain unverified on hardware.
  4. Live ARM validation of `CATPLAY_FEATURE_CODEC_C_FALLBACK_OPUS=1` if stereo Opus is required (current image keeps it off by default; `[audio] opus_backend = "c"` fails closed when not compiled in).
  5. Note from BitBake build: sharing one `C2A_CARGO_HOME` across concurrent Rust recipes collides on `config.toml`; builds must use per-recipe `C2A_CARGO_HOME:pn-<recipe>` (or `c2a-rust-app.bbclass` can symlink caches into per-recipe `CARGO_HOME`).
  6. Note (pre-existing): `.ci/boot/check-v851se-boot.py:222` expects `# EXPERIMENTAL` and `NOT FLASHABLE` in `v851se_yunlian_defconfig` (removed in rev/1). Also note `CONFIG_BLK_DEV_RAM_SIZE=4096` in kernel config should be verified against `root=/dev/initrd rootfstype=erofs ro` with the 8.24 MiB EROFS ramdisk at boot-test time.
  7. Hardware qualification, NAND readback/ECC/timing at 24 MHz, ROM FEL window WDT reset preserving RTC GP3, Stage-N1/product restore verification, and explicit flash approval (#5719).
