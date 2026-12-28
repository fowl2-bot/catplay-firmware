# v851se-nand-preflight

Read-only offline validator for V851SE `FORESEE F35SQA001G` (`cd:71:71`,
2048+64 byte pages, 128 KiB eraseblocks, 1024 blocks = 128 MiB) candidate
layouts and SPL SPI-NAND geometry.

Threat model: this tool guards against honest mistakes in our own build inputs
(stale DTS, forgotten overlays, disabled SPI-NAND ancestors, `mtdparts=`
overrides, wrong NAND geometry, or non-canonical Kconfig edits), not hostile
adversarial files.

## Compile DTS to a merged DTB first

Raw DTS text is intentionally rejected because preprocessor directives
(`#include`, `#define`, `#if`), `/include/`, `/delete-property/`,
`/delete-node/`, and `&label` / `&{/path}` overlays must be resolved by `dtc`
before inspection:

```sh
dtc -I dts -O dtb -o /tmp/candidate.dtb candidate.dts
```

If the DTS uses C preprocessor directives, run `cpp -nostdinc -undef -x assembler-with-cpp`
with the kernel include paths before `dtc`.

## Usage

```sh
cargo run --offline --manifest-path tools/v851se-nand-preflight/Cargo.toml -- \
  /tmp/candidate.dtb [--config path/to/defconfig] [--devid2 0x71] [--json]
```

Exit codes:
- `0`: layout and supplied geometry match `FIXED_PARTITIONS` and F35SQA001G.
- `1`: layout or geometry violation(s) reported.
- `2`: usage, I/O, or strict DTB/Kconfig parse error (including raw DTS input,
  trailing bytes past `totalsize`, duplicate properties, multiple `partitions*`
  or `fixed-partitions` nodes, disabled ancestors, or `export KEY=` config lines).

When `--config` is passed, all 8 core geometry keys (`MFR`, `DEVID`,
`PAGE_SIZE`, `OOB_SIZE`, `PAGES_PER_BLOCK`, `PAGE_COUNT`, `FIRST_BLOCK`,
`BLOCK_COUNT`) are required. Standard U-Boot Kconfig does not carry `DEVID2`,
so output explicitly reports `devid2_verified: false` unless
`CONFIG_SPL_SUNXI_SPI_NAND_DEVID2` or `--devid2` is supplied.


## Write-set verifier and guarded write plan (`v851se-write-set`)

The same crate now builds `v851se-write-set` (Rust, offline, no hardware or
shell tooling):

```sh
# Prove the built write set and installed Boot0 against SPL/FIT/UBI rules.
cargo run --offline --manifest-path tools/v851se-nand-preflight/Cargo.toml \
  --bin v851se-write-set -- verify --spl <built egon> --spl-config <uboot .config> \
  --u-boot <raw proper> --uboot-fit <uboot-proper-fit.itb> --fit <fitImage> \
  --ubi <persist.ubi> --boot0-packed <installed mtd0 1MiB backup> \
  [--live-uboot <raw mtd1 backup>] --json

# Generate a guarded write plan (chip-global bad block 972 = mtd5-local 676).
cargo run --offline --manifest-path tools/v851se-nand-preflight/Cargo.toml \
  --bin v851se-write-set -- plan --layout yocto --bad-blocks 972 --json \
  --write fit_a=<fitImage> --write fit_b=<fitImage> \
  --write persist=<persist.ubi> --write uboot=<uboot-proper-fit.itb>

# Restore Stage-N1 full-partition raw backups in the persist-labelled RAM
# flasher environment using preserve (identity) block mapping.
cargo run --offline --manifest-path tools/v851se-nand-preflight/Cargo.toml \
  --bin v851se-write-set -- plan --layout stage-n1 --device-mtd5-name persist \
  --write-mode uboot=preserve --write-mode fit_a=preserve \
  --write-mode fit_b=preserve --write-mode ubi=preserve --json \
  --write uboot=<mtd1-backup> --write fit_a=<mtd3-backup> \
  --write fit_b=<mtd4-backup> --write ubi=<mtd5-backup>
```

`verify` checks the built SPL eGON checksum/config/mandatory-hash contract
and reports it as not written, verifies the installed 1 MiB Boot0 window
(8 identical full-page slots; records `daab83f9…`), optionally parses live
mtd1 FIT (`0a20eacf…`), verifies the U-Boot FIT exact raw payload and
non-ignored CRC32 hash, checks all Linux FIT image properties/config hash/
compatible/load/entry/arch/os and 16 MiB arena headroom, and verifies UBI EC/
VID/VTBL CRCs, layout copies, persist volume name/autoresize/flags/image_seq.
`plan` rejects `secure_storage`/mtd2, duplicate labels, basename collisions,
overlapping spans and bad Boot0 sizes; maps local inventory bad blocks
robustly; supports stream/fixed/preserve modes; emits one read-only
`v851se_mtd_ubi_tool --preflight` command for all targets plus per-step
dry-run/write commands. Plan steps and preflight targets are ordered payloads
first (`mtd3 fit_a -> mtd4 fit_b -> mtd5 persist -> mtd1 uboot`, with any
explicit `mtd0 boot0` after), keeping the live bootloader intact until payload
writes succeed. Neither command touches a device.
