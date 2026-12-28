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
# Prove the built write set against the SPL FIT/fitImage/UBI requirements.
cargo run --offline --manifest-path tools/v851se-nand-preflight/Cargo.toml \
  --bin v851se-write-set -- verify --spl <egon> --spl-config <uboot .config> \
  --u-boot <raw proper> --uboot-fit <uboot-proper-fit.itb> --fit <fitImage> \
  --ubi <persist.ubi> --json

# Generate a guarded, bad-block-aware, secure_storage-excluding write plan.
cargo run --offline --manifest-path tools/v851se-nand-preflight/Cargo.toml \
  --bin v851se-write-set -- plan --layout yocto --json \
  --inventory <read-only list-mtd.json> \
  --write uboot=<uboot-proper-fit.itb> --write fit_a=<fitImage> \
  --write fit_b=<fitImage> --write persist=<persist.ubi>
```

`verify` checks the SPL eGON checksum/config/mandatory-hash/no-raw-fallback
contract, parses the U-Boot FIT and verifies the exact raw U-Boot payload and
non-ignored CRC32 hash, verifies all Linux FIT images, and checks the UBI
PEB/header basics. `plan` rejects `secure_storage`/mtd2 and overlapping spans,
skips bad blocks in stream partitions (fixed for boot0), checks capacity, and
prints target `v851se_mtd_ubi_tool` dry-run/write commands. Neither command
touches a device.
