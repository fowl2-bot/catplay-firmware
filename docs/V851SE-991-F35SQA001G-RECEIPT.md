# V851SE #991 F35SQA001G + `catplay` `c81b0c84` Integration Receipt

**Status: offline ARM boot-chain link/build, DTB compile, PR #938 NAND preflight, and C A/B slot fallback unit tests PASSED. Full Yocto `c2a-system-bundle` / EROFS / UBI / runtime ARM image build is NOT produced locally because BitBake build host (`host:jlap-build`) and Yocto ARM musl sysroot are absent offline. NOT flashed, NOT boot-tested, NOT hardware-verified.**

Machine-readable manifest: [V851SE-991-F35SQA001G-RECEIPT.json](V851SE-991-F35SQA001G-RECEIPT.json).

Historical `5842ffbb` build receipt (`docs/V851SE-991-BUILD-RECEIPT.md` / `.json` / `docs/V851SE-991-BUILD-INPUTS.json`) is left untouched for provenance. Flash NO-GO (#5719) remains in effect for `5842ffbb` and PR #937 remains draft.

## Scope & Preserved Holds

- Issue: `#991` (`catplay-firmware`), workspace `ws-3113-apct7s`, checkout `chk-3080-mv82pt`.
- Base: `port/v851se-i2c` @ `884583a1bd12132d649140e1443fd3198c37d09b`.
- PR #938 (`orch/ws-3111-hkhb4j` @ `65d8acc02cbb95549abb5ee9af12f608c0caaa05`): `tools/v851se-nand-preflight` executed read-only against our compiled merged U-Boot control DTB.
- Runtime pin bumped to `catplay` `c81b0c8437974296455fc01c9faa937aa799bbe6`.
- Preserved holds untouched: `#5`, `#332/#333`, `#434/#435/#439`, `#449/#453`, `#511`, `#889`.
- Offline only: no device, no flash, no NAND dump/write, no GitHub Actions, no paid services.

## Verified FORESEE F35SQA001G Geometry & 6-Partition Map

JEDEC `cd:71:71`, `2048 B` page, `64 B` OOB, `64` pages / `128 KiB` eraseblock, `65536` pages (`1024` blocks = `128 MiB`), on-die ECC status in feature `0xc0` (`ECC_MASK=0x20`, `ECC_UNCORRECTABLE=0x20` rejecting `0x20` and `0x30`, accepting `0x00` and `0x10`).

| MTD | Label | Offset | Size | End | Blocks | Flags |
|---:|---|---:|---:|---:|---:|---|
| 0 | `boot0` | `0x00000000` | `0x00100000` (1 MiB) | `0x00100000` | 0..=7 | `read-only` (protected) |
| 1 | `uboot` | `0x00100000` | `0x00300000` (3 MiB) | `0x00400000` | 8..=31 | `read-only` (protected) |
| 2 | `secure_storage` | `0x00400000` | `0x00100000` (1 MiB) | `0x00500000` | 32..=39 | `read-only` (protected) |
| 3 | `fit_a` | `0x00500000` | `0x01000000` (16 MiB) | `0x01500000` | 40..=167 | rw |
| 4 | `fit_b` | `0x01500000` | `0x01000000` (16 MiB) | `0x02500000` | 168..=295 | rw |
| 5 | `ubi` | `0x02500000` | `0x05b00000` (91 MiB) | `0x08000000` | 296..=1023 | rw |

- `MKUBIFS_ARGS = "-m 2048 -e 126976 -c 728 -x zlib"` (`131072 - 2 * 2048 = 126976`; `91 MiB / 128 KiB = 728` PEBs).
- `UBINIZE_ARGS = "-m 2048 -p 131072 -s 2048"`.
- `C2A_APPEND = "console=ttyS0,115200 root=/dev/initrd rootfstype=erofs ro"` (UART0 console kept separate from BT UART2; never points `root=` at `mtd2`, which is protected `secure_storage`).

## U-Boot Patch Stack Ported (clean `git apply` on `b6e84228`)

1. `meta-sunxi/recipes-bsp/u-boot/files/v851s3/fel/0063-v851s-spl-5s-fel-boot-window.patch` — 6 s timed ROM FEL window via RTC GP3 (`0x0709010c`, magic `0x43504635`) and sun20i WDT.
2. `meta-sunxi/recipes-bsp/u-boot/files/v851s3/fel/0064-f35sqa001g-spl-wdt-ddr-and-explicit-gp2.patch` — 16 s DDR2-training WDT (`sunxi_fel_boot_watchdog()`, encoding `0xb`) and `CONFIG_SUNXI_FEL_EXPLICIT_ONLY` for GP2-only fallback SPL.
3. `meta-sunxi/recipes-bsp/u-boot/files/v851s3/board/0065-sunxi-ab-fit-slot-fallback.patch` — C helper `sunxi_ab_boot_run()` + `U_BOOT_CMD(catplay_ab_boot)` in `board/sunxi/board.c`. Replaces the broken Hush `if/elif` pattern so BOTH `mtd read` failure and `bootm` failure on `fit_a` fall through to `fit_b`, then call `sunxi_fel_recover()`. Stops DM/HW WDT around every slot read (including re-stopping before `fit_b` if `CONFIG_SUNXI_AB_BOOT_REARM_WDT=y`).

## Compiled ARM Artifacts (outside git; SHA-256 & sizes)

Built with `/data/workspace/v851se-boot-local-toolchain` (`arm-linux-gnueabihf-gcc-12`, `ld.bfd`, LTO, `SOURCE_DATE_EPOCH=1795651200`):

| Artifact | Bytes | SHA-256 | Verification |
|---|---:|---|---|
| `sunxi-spl-f35sqa001g-5sfel.bin` | 57,344 | `c128594319bcff8a0652d4ebc9fe6243b08a462b68df731991a7512d10152f58` | eGON PASS (`branch=0xea000016`, `csum=0x76fa6717`); objdump `0xcd`, `0x71`, `#177` (16 s WDT), `#97` (6 s FEL window) |
| `sunxi-spl-f35sqa001g-5sfel.elf` | 833,952 | `1cfb7fd1626198c5d762df7771cae66ad48d8de0e43beb5b06509b71e1f5d54e` | ARM ELF |
| `sunxi-spl-f35sqa001g-gp2only.bin` | 57,344 | `daab83f93c6480b59271eb4b8ccb4d7611c03a82320890d5559a5e2d1c23ebda` | eGON PASS (`branch=0xea000016`, `csum=0xb81afc73`); objdump `0xcd`, `0x71`, `#177`, **no** `#97` |
| `sunxi-spl-f35sqa001g-gp2only.elf` | 829,280 | `94d67572e7b0b8aaa6be7b3d16da00862f28ed451c8166c21e7818f351a64abd` | ARM ELF |
| `u-boot-f35sqa001g.bin` | 305,768 | `deb9a0d55cbd83f3b122deca0a96f8c9d1e58e7e1ade7a9e2481e6f7eee5bcb6` | Contains `bootcmd=catplay_ab_boot`, `fit_a`/`fit_b`, error strings |
| `u-boot-f35sqa001g.elf` | 3,327,948 | `0f0e2a476abe793c70e2c252145d85c0beee3a7bbcdebaee489c77c617d8ae80` | Symbol `42000700 t do_catplay_ab_boot` |
| `uboot-proper-fit.itb` | 306,526 | `dab687701d9530415160282e305fbe2e206f407861b4ebe8239676d9173e7406` | 9.74% of 3 MiB `uboot` slot; `load`/`entry` `0x42000000`, `conf-1`, `crc32=0xeda8b514` matches host `zlib.crc32` |
| `sun8i-v851s-yunlian.dtb` | 6,760 | `3c8518546aa1bf38ff40289658cc91404bfe91bbb5f9a0a30fc1736837faf1b6` | **PR #938 `v851se-nand-preflight`: PASS (`ok: true`, `violations: []`, `devid2_verified: false`)** |
| `v851se-yunlian-linux.dtb` | 16,176 | `0967bd1ea786ff88c5ed4158712034d0924cec4e9e897c0e2ac6b55fb2d6ef7a` | **PR #938 `v851se-nand-preflight`: PASS (`ok: true`, `violations: []`, `devid2_verified: false`)**; non-fatal `avoid_unnecessary_addr_size` warning on `flash@0` |

## Runtime Pin (`catplay` `c81b0c84`)

Updated `meta-catplay/recipes-apps/reviewed-source-pin.json` and `meta-catplay/recipes-apps/files/0001-mfi-slot-stable-atomic.patch`:

- Commit: `c81b0c8437974296455fc01c9faa937aa799bbe6` (115 commits ahead of `0a5c94ff`).
- `catplay.tar.gz`: `8,498,430 B`, SHA-256 `bbea144fe57053a29c540eae6a87879d93994249cfbdf664caed2a9407cf4b6e`.
- `catplay-g-iphone.tar.gz`: `67,507 B`, SHA-256 `3f10bb473718ded6e2a63a622ff0f9cd42c4a682a25fd62c6b3a06675aca866c`.
- Rebased MFI patch: SHA-256 `c2645bc2f3ee0662e2dae6209c5eeb495308b5f1c2833283817da36c8edcfeaf` (20/20 `catplay_mfi --features local --lib` tests recorded in #991 comment 5718).

## Feature Switches (risky/experimental OFF by default)

| Feature | Switch | Default | Wiring Status |
|---|---|---|---|
| A/B boot WDT re-arm before `bootm` | `CONFIG_SUNXI_AB_BOOT_REARM_WDT` / `CATPLAY_FEATURE_SUNXI_AB_BOOT_REARM_WDT` | `n` / `"0"` | Wired in U-Boot Kconfig & `board/sunxi/board.c` |
| SPL quad-output cache read (`0x6b`) | `CONFIG_SPL_SUNXI_SPI_NAND_QUAD` / `CATPLAY_FEATURE_SPL_QUAD_READ` | `n` / `"0"` | Wired in U-Boot Kconfig & defconfig |
| SPL SPI0 sampling delay override | `CONFIG_SPL_SUNXI_SPI_NAND_SAMPLING` / `CATPLAY_FEATURE_SPL_SAMPLING` | `n` / `"0"` | Wired in U-Boot Kconfig & defconfig |
| `catplay_c2a` UI renderer | `CATPLAY_FEATURE_UI` | `"1"` | Wired in `catplay_git.bbappend` (`CARGO_BUILD_FLAGS`) |
| `catplay_fb` private snapshot export | `CATPLAY_FEATURE_FB_EXPORT` (`catplay_fb/export`) | `"0"` | Policy switch; needs `catplay_c2a/Cargo.toml` forwarding |
| `catplay_decoder` OpenH264 backend | `CATPLAY_FEATURE_DECODER_OPENH264` (`catplay_decoder/openh264`) | `"0"` | Policy switch; needs `catplay_c2a/Cargo.toml` forwarding |
| Cedrus V4L2 H.264 encoder backend | `CATPLAY_FEATURE_CEDRUS_V4L2` | `"0"` | Policy switch; pending hardware validation |
| Native dashboard | `CATPLAY_FEATURE_NATIVE_DASHBOARD` | `"0"` | Policy switch; pending target validation |
| Experimental view areas | `CATPLAY_FEATURE_EXPERIMENTAL_VIEW_AREAS` | `"0"` | Policy switch; pending target validation |
| Fused ChaCha20-Poly1305 ASM | `CATPLAY_FEATURE_CHACHA_FUSED` (`catplay_hap/chacha_fused`) | `"0"` | Policy switch; needs `catplay_c2a/Cargo.toml` forwarding |
| C Opus fallback backend | `CATPLAY_FEATURE_CODEC_C_FALLBACK_OPUS` (`catplay_audio/opus_enc,opus_dec`) | `"0"` | Policy switch; needs `catplay_c2a/Cargo.toml` + `catplay.conf` wiring |
| C AAC fallback backend | `CATPLAY_FEATURE_CODEC_C_FALLBACK_AAC` (`catplay_audio/aac_enc,aac_dec`) | `"0"` | Policy switch; needs `catplay_c2a/Cargo.toml` + `catplay.conf` wiring |
| Pure-Rust audio codecs | `CATPLAY_FEATURE_RUST_AUDIO_CODECS` (`catplay_audio/prefer_rust_*`) | `"1"` | Crate default in `c81b0c84` (note: stereo Opus requires C fallback) |
| AF_ALG AES-CTR preference | `CATPLAY_FEATURE_AF_ALG_AES` (`catplay_hap/prefers_af_alg`) | `"1"` | Crate default in `c81b0c84` |
| HAP pair-setup cache | `CATPLAY_FEATURE_PAIR_SETUP_CACHE` (`catplay_hap/carplay_pair_setup_cache`) | `"1"` | Crate default in `c81b0c84` |
| Plist codec stack | `CATPLAY_FEATURE_PLIST_CODEC` (`catplay_plist/codec`) | `"1"` | Crate default in `c81b0c84` |

## Verification Results

- `python3 tools/v851se-ab-boot-test/run_test.py` -> **8/8 cases PASS** (GCC `-Wall -Wextra -Werror` on exact C helper extracted from patch `0065`).
- `cargo run --offline --manifest-path <PR938>/tools/v851se-nand-preflight/Cargo.toml -- sun8i-v851s-yunlian.dtb --config meta-sunxi/recipes-bsp/u-boot/files/v851s3/v851se_yunlian_defconfig --json` -> **PASS (`ok: true`, `violations: []`, `devid2_verified: false`)**.
- `cargo run --offline --manifest-path <PR938>/tools/v851se-nand-preflight/Cargo.toml -- v851se-yunlian-linux.dtb --config meta-sunxi/recipes-bsp/u-boot/files/v851s3/v851se_yunlian_defconfig --json` -> **PASS (`ok: true`, `violations: []`, `devid2_verified: false`)**.
- `python3 .ci/check-v851se-config.py` -> **PASS**.
- `python3 .ci/v851se-root-medium-proof.py --report /tmp/991-root-medium.json` -> **PASS**.
- `python3 .ci/v851se_boot_failure_recovery_contract.py` -> **PASS**.
- `python3 -m unittest discover -s .ci/tests -p 'test_v851se_rootfs_boot_policy.py'` -> **3/3 PASS**.
- `python3 -m unittest discover -s .ci/tests -p 'test_v851se_root_medium_proof.py'` -> **5/5 PASS**.
- `python3 -m unittest discover -s .ci/tests -p 'test_v851se_reviewed_source_provenance.py'` -> **22/22 PASS**.
- `python3 -m unittest discover -s .ci/tests -p 'test_v851se_boot_failure_recovery_contract.py'` -> **6/6 PASS**.
- `python3 -m unittest discover -s .ci/tests -p 'test_v851se_bt_nand_parity.py'` -> **6/6 PASS**.
- Expected historical divergence: `test_v851se_991_reproducibility.py::test_every_recorded_input_matches_committed_file` fails on `catplay_git.bbappend` size because `docs/V851SE-991-BUILD-INPUTS.json` snapshots the prior `5842ffbb` build.

## Exact Missing Inputs (offline)

1. **Yocto/BitBake build host (`host:jlap-build`) and ARM musl sysroot** — needed to run `bitbake c2a-system-bundle virtual/bootloader virtual/dtb` and link `catplay_c2a` (`c81b0c84`) against `libopus`, `libfdk-aac`, `libsdl2`, `libdbus-1`, `openssl-slim`, `alsa-lib`, `x264`, `libyuv`, `pixman`, `libjpeg-turbo`, plus `mkfs.erofs`, `mkfs.ubifs`, `ubinize`, and Clang 22.1.3 kernel build output. (Rust 1.100.0 `armv7-unknown-linux-musleabihf` stdlib is present locally at `/data/workspace/nv12-bench-879/rust-std-1.100.0-armv7-unknown-linux-musleabihf`.)
2. **`CONFIG_SPL_SUNXI_SPI_NAND_DEVID2` / `--devid2 0x71`** — standard U-Boot Kconfig does not carry the 3rd JEDEC byte (`devid2_verified: false` in preflight JSON).
3. **Stereo Opus runtime fallback** — `c81b0c84` defaults to pure-Rust audio codecs; stereo Opus requires compiling/wiring the C fallback (`catplay_audio/opus_enc,opus_dec`) with a persisted config selector in `catplay_c2a`.
4. **Hardware qualification (out of scope offline)** — NAND readback/ECC/timing at 24 MHz, ROM FEL window WDT reset preserving RTC GP3, Stage-N1/product restore verification, and joint leases/approvals before any flash.

## Repeatable Offline Build Command

```sh
# From a clean clone of U-Boot baseline b6e8422840dfd37f01f688cd75b4a4c769eb7338
git apply meta-sunxi/recipes-bsp/u-boot/files/v851s3/fel/0063-v851s-spl-5s-fel-boot-window.patch
git apply meta-sunxi/recipes-bsp/u-boot/files/v851s3/fel/0064-f35sqa001g-spl-wdt-ddr-and-explicit-gp2.patch
git apply meta-sunxi/recipes-bsp/u-boot/files/v851s3/board/0065-sunxi-ab-fit-slot-fallback.patch
cp meta-sunxi/recipes-bsp/u-boot/files/v851s3/v851se_yunlian_defconfig "$UBOOT/configs/"
cp meta-sunxi/recipes-bsp/u-boot/files/v851s3/board/sun8i-v851s-yunlian.dts "$UBOOT/arch/arm/dts/"

export ARCH=arm CROSS_COMPILE=arm-linux-gnueabihf- HOSTCC=gcc LC_ALL=C TZ=UTC SOURCE_DATE_EPOCH=1795651200
make -C "$UBOOT" O="$BUILD5" v851se_yunlian_defconfig olddefconfig
make -C "$UBOOT" O="$BUILD5" KCFLAGS=-O3 NPROC=8 LTO_FINAL_LDFLAGS='-fuse-linker-plugin -flto=2 -no-pie' -j4 u-boot.bin spl/sunxi-spl.bin
"$BUILD5/tools/mkimage" -f uboot-proper-f35sqa001g.its uboot-proper-fit.itb

make -C "$UBOOT" O="$BUILD2" v851se_yunlian_defconfig
"$UBOOT/scripts/config" --file "$BUILD2/.config" -d SUNXI_FEL_BOOT_WINDOW -e SUNXI_FEL_EXPLICIT_ONLY
make -C "$UBOOT" O="$BUILD2" olddefconfig
make -C "$UBOOT" O="$BUILD2" KCFLAGS=-O3 NPROC=8 LTO_FINAL_LDFLAGS='-fuse-linker-plugin -flto=2 -no-pie' -j4 spl/sunxi-spl.bin
```
