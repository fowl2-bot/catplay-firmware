# V851SE #991 flash-readiness resolution (case closed)

**Status: offline implementation/specification plus authorized recoverable,
RAM-only hardware validation on the sealed dongle (case closed, no UART0). No
flash, erase, NAND/UBI write command or release was performed by the test
tooling. This is not a flash approval.**

Base: `catplay-firmware` `port/v851se-i2c` @
`f7dbb40fdab3f06998d1a56705a6d3e257d0116e` (includes PR #947 NEON and merged
PR #948 #991 bring-up work), plus the PR #949 rev/4 changes: rev/3
flash-audit 5899 closure, U-Boot/flasher hardening, kernel/USB role switch
and IPv6 fixes, AIC8800 BT UART/identity/BlueZ fixes, test-only PHRAM
validation tooling; and rev/4 fixes from the independent rev/3 review:
U-Boot `0067` clears `ret` after accepting `-EUCLEAN` and zeroes `retlen`
before each read (with expanded host tests), BlueZ
`prepare_bluez_adapter` unlinks `settings` before rewrite, catplay
car-ready/perf patch `0005` is folded into `meta-catplay` after `0003`/`0004`,
`EXCLUDED-MANIFEST.tsv` hashes match `out-flasher/SHA256SUMS`, and the PHRAM
test FIT is relocated to `0x42100000` below the U-Boot pre-console alias at
`0x43000000` (tool guard rejects alias-spanning FITs).
Artifact receipts are kept outside Git on `jlap-build` under
`/home/fowl/v851se-991-build/artifacts/`; only source/tooling/docs are in Git.
The final code/tool head is `f570421ec25fd968bd78e110e10161b15d15b5d6` (the
final docs-only commit follows on the same branch and does not alter any
`meta-*` layer). Exact code-build artifacts/receipts and the staged write set
are under
`/home/fowl/v851se-991-build/artifacts/991-f570421ec25fd968bd78e110e10161b15d15b5d6/`;
the recorded build receipt and proof summaries are in
`.../991-f570421ec25fd968bd78e110e10161b15d15b5d6/MANIFEST.txt`.
Sections 4–8 retain historical receipts for earlier code heads
(`e31427d5`/`5f20cd76` and `0b6e7cdd` run6); the current rev/4 final build,
write set and hardware validation are in §0, §1, §3 and §9.

## 0. Rev/4 final summary and flash-audit 5899 closure (2026-12-29 UTC)

- **Final production build (off by default):** real BitBake on the exact
  rev/4 code/tool tree returned rc=0: log
  `/home/fowl/v851se-991-bench/out-phram-test/build-production-rev4-final-20261228T233004Z.log`
  SHA-256 `27173b341f96b2fdbd0f52e7251623a9618f98e05b1b565c063f4b476dc9676a`,
  3,670 attempted / 3,566 not rerun, 42 warnings, 0 errors; AppArmor userns
  `1->0` at 2026-12-28T23:30:04Z and restored/verified `1` at
  23:45:24Z. Production kernel config has `# CONFIG_MTD_PHRAM is not set`
  (`KERNEL_CFG_PHRAM_SET=0`, `KERNEL_CFG_PHRAM_UNSET=1`). Final write set:
  `fitImage` `21dd09c6ddbc4077a5394c8d7f9b3bc55375a748c17d47a1411e4fbd6fee71fc` (12,636,659 B), `persist.ubi`
  `69af1a9186dd47c38b3206d34a83189aee2881a62eae406c451e8a2a78096986`
  (2,097,152 B), U-Boot FIT
  `cb3dc95359401ce6333e6098af69f2cd80f57a4e65eaa29eb155aa24166db461`
  (222,190 B) and raw proper
  `7cde14ea4d130cc5d16669bd3d9feae473710665121c8a6c188f064cdc7263f1`
  (221,432 B), initrd EROFS
  `22b24b394e5f5259e3aff44a5b7fc6af7bf699ab23a9070af716401749f1b283`
  (8,896,512 B, includes folded catplay patch `0005`). See §1 for exact
  hashes, `proof/write-set-verify.json` and `flash-plan.json`.
- **Rev/4 review fixes:** U-Boot `0067` zeroes `io_op.retlen` before each
  `mtd_read_oob` and resets `ret=0` after accepting `-EUCLEAN`, fixing final
  page/single-page FIT header reads; `tools/v851se-ab-boot-test/run_test.py`
  passes 13/13 read-slot and 14/14 boot tests (covers `-EUCLEAN` only/final
  page, `-EBADMSG`, short `retlen`, `mtd_block_isbad<0`). BlueZ
  `prepare_bluez_adapter` unlinks `settings_path` before `write_file` so
  shorter config cannot leave stale trailing bytes. Catplay patch `0005`
  (`carready`/perf) is applied through `catplay_git.bbappend` after
  `0003`/`0004` with `Upstream-Status: Pending`; `EXCLUDED-MANIFEST.tsv`
  hashes now match `out-flasher/SHA256SUMS`. Tests: `carlinkit_otalib`
  boot_radio 9 pass + `cargo check --bins`; `v851se-usb-ram-test` cargo
  test 3 pass; release binary rebuilt as `621eebe0…365a` (756,224 B).
- **Live read-only RAM-flasher validation: PASS.** Evidence
  `/home/fowl/v851se-991-bench/out-flashaudit-rev4-final-20261229T000630Z`
  captures the pinned Stage-N1 RAM flasher with the rebuilt U-Boot proper
  `7cde14ea…63f1`; all four uploads matched their staged SHA-256, live
  `--list-mtd` reported mtd5 `persist` with bad block 676, `--preflight`
  passed for `fit_a`/`fit_b`/`persist`/`uboot`, and all four `--dry-run`
  commands returned `status:"ok"`, `dry_run:true`; no NAND write/erase/flash
  occurred and clean Stage-N1 was restored (mtd0..mtd4 hashes match). See §9.
- **Item 6 rev/4 PHRAM hardware validation: PASS (test-only variant; no
  NAND writes).** On the sealed dongle with SPI0 disabled and only a RAM
  `persist` MTD, the final code/tool tree booted the normal CarPlay path with
  the production DTB and production ramdisk (including folded patch `0005`):
  first-boot identity enrolled at dmesg line 189 before first
  `INIT START dbus-1` at line 203, `hci0` up with controller/host 115200 baud
  and no HCI Reset failure, BlueZ preconfigured with discoverable/pairable
  `CatDongle`, host fresh scan discovered `00:02:5B:44:DB:00 CatDongle`,
  AP+BT coexisted, SSH/web worked, watchdog hang recovery returned to clean
  Stage-N1, MemAvailable 15,856 kB, and no shared identity or NAND write
  occurred. The rev/4 test FIT at `0x42100000..0x42d0d4f3` stays below
  U-Boot's `CONFIG_PRE_CON_BUF_ADDR=0x4f000000` alias at `0x43000000`
  (embedded test FIT FDT at `0x43200000`; tool rejects crossing the alias).
  Evidence
  `/home/fowl/v851se-991-bench/out-phram-test/rev4-final-run-20261229T013717Z`.
  Detailed inputs/results and exact iPhone pairing notes are in §9.
- **Factory-stock backup is absent on `jlap-build`:** the 2026-11-26 factory
  raw backup `138,412,032` B SHA-256
  `add074a867be3a3e5ae19bcc6103fa287538673fedbf88505c4e2b97c69e2344` is **not
  present on `jlap-build`**, and `devLaptop` remains unreachable. Approval
  must not claim factory-level restore is available; currently available
  rollback is the fresh read-only Stage-N1 backup plus the earlier Stage-N1
  backup (raw+OOB) under `/archive/991-jlap/`.
- **Still never run on hardware (write/approval gates):** cold NAND boot of
  the rebuilt `uboot-proper-fit.itb`; `catplay_ab_boot` chunked NAND read +
  `bootm` from `fit_a`/`fit_b`; Linux `spi-nand` probe on the real DTB with
  SPI0 enabled, `UBI_IOCATT` on `mtd5`, `autoresize=1` across good PEBs with
  bad block local 676/global 972, and read-write UBIFS mount; normal-mode
  `fitImage` NAND boot on the exact production image (normal-path behavior
  was exercised with the test-only PHRAM kernel/RAM MTD in §9); and
  `v851se_mtd_ubi_tool` real write/erase paths. All writes remain gated on
  separate explicit flash approval.
- **Historical baseline sections:** §4–§8 document the earlier baseline
  `e0ed1bd6…fe03`/`19cda7aa…ae95` artifacts and run6 PHRAM results for code
  heads `0b6e7cdd`/`e31427d5`/`5f20cd76`; they are retained as history and
  are superseded by the rev/4 final hashes and §9 results above.

## 1. Complete hash-verified write set and why the build lacked the U-Boot FIT

### Root cause (recipe defect)

The tree already had
`meta-sunxi/recipes-bsp/u-boot/files/v851s3/its/uboot-proper-f35sqa001g.its`
(a single `firmware` image, `load`/`entry` `0x42000000`, `hash-1` = `crc32`,
default `conf-1` with `description` and `firmware = "uboot"`), but
`meta-sunxi/recipes-bsp/u-boot/u-boot_%.bbappend`:

- did not put the ITS in `C2A_UBOOT_V851_FILES` / `SRC_URI`,
- did not depend on `u-boot-tools-native` / invoke `mkimage`,
- deployed only the raw `v851se-yunlian-u-boot-proper.bin`.

That is why `tmp/deploy/images/v851se-yunlian/` had no
`v851se-yunlian-u-boot-proper-fit.itb`; the SPL is FIT-only and rejects the
raw binary (`spl/0039-sunxi-spinand-spl-loader.patch:551-571`, with
`CONFIG_SPL_LOAD_FIT=y`, `# CONFIG_SPL_RAW_IMAGE_SUPPORT is not set`,
`# CONFIG_SPL_LEGACY_IMAGE_FORMAT is not set` in
`v851s3/v851se_yunlian_defconfig:80-90`).

The fix in this PR:

- adds `file://its/uboot-proper-f35sqa001g.its` to `C2A_UBOOT_V851_FILES` and
  `DEPENDS:append:v851s = " u-boot-tools-native"`,
- in `do_compile:v851s` for `MACHINE=v851se-yunlian`, stages the exact freshly
  linked `${B}/v851-main/u-boot.bin` as `u-boot-f35sqa001g.bin`, runs
  `mkimage -f uboot-proper-f35sqa001g.its ${B}/${MACHINE}-u-boot-proper-fit.itb`,
  and rejects a non-`0xd00dfeed` header,
- installs/deploys `${MACHINE}-u-boot-proper-fit.itb` and
  `${MACHINE}-u-boot-main.config` in `do_install:v851s` and `do_deploy:v851s`.

The filename emitted by the recipe is
`v851se-yunlian-u-boot-proper-fit.itb` (hyphen in `u-boot`), matching the
deployed proof file and the corrected references throughout this document.

### Host parse proof

Tool: `tools/v851se-nand-preflight` (`v851se-write-set verify`, Rust, offline,
`--offline` tests/clippy clean). It is given both the built recipe artifacts
and the verified installed-state backup files:

```text
cargo run --offline --manifest-path tools/v851se-nand-preflight/Cargo.toml \
  --bin v851se-write-set -- verify \
  --spl <deploy>/v851se-yunlian-u-boot-spl.egon.bin \
  --spl-config <deploy>/v851se-yunlian-u-boot-main.config \
  --u-boot <deploy>/v851se-yunlian-u-boot-proper.bin \
  --uboot-fit <deploy>/v851se-yunlian-u-boot-proper-fit.itb \
  --fit <deploy>/fitImage \
  --ubi <deploy>/c2a-system-image-v851se-yunlian.rootfs-*.ubi \
  --boot0-packed /archive/991-jlap/nand-backup-20261229/raw/mtd0.boot0.pass1.bin \
  --live-uboot /archive/991-jlap/nand-backup-20261229/raw/mtd1.uboot.pass1.bin \
  --json
```

What it proves by parsing, not by trusting filenames:

- **Built recipe SPL (`--spl`, not written):** ARM branch, `eGON.BT0` magic,
  declared length == file size and 512-byte aligned, additive checksum with
  stamp `0x5f0a6c39` valid. The resolved config requires all of
  `CONFIG_SPL_LOAD_FIT=y`, `CONFIG_SPL_FIT_HASH_VERIFY=y`,
  `CONFIG_SPL_FIT_REQUIRE_IMAGE_HASHES=y`, `CONFIG_SPL_CRC32=y`; raw/legacy
  fallback explicitly unset; F35SQA001G geometry/JEDEC/ECC values;
  `FIRST_BLOCK=8`, `BLOCK_COUNT=24`, `IMAGE_OFFSET=0x0`,
  `CONFIG_SUNXI_AB_FIT_BOOT=y`, `CONFIG_SUNXI_AB_BOOT_FEL_GUARD=y`,
  `CONFIG_SUNXI_FEL_RECOVERY=y`, `CONFIG_WATCHDOG_AUTOSTART=y`
  (`v851se_yunlian_defconfig:35-37,43-65,80-105`). This built SPL is the
  timed-window variant `db89445a…dab7`; it is **not** in the recommended write
  set.
- **Installed Boot0 (`--boot0-packed`, preserved):** the 1 MiB packed window
  from the verified read-only backup has 8/8 full-page slots, each a valid
  eGON image of 57,344 B, identical `daab83f93c6480b59271eb4b8ccb4d7611c03a82320890d5559a5e2d1c23ebda`,
  with all bytes after each declared length `0xFF`; window SHA-256 is
  `2042dd93ae5e0be37d05902d010cf2f0cb51b50ea5632e914cbe27bdb2381819`
  (`tools/v851se-nand-bringup/f35sqa001g-boot/out/SHA256SUMS`,
  `/archive/991-jlap/nand-backup-20261229/raw/mtd0.boot0.pass1.bin`). This
  installed `gp2only` SPL lacks the `DEVID2` check added by patch `0066` to
  the newer built SPL; it is preserved, not replaced.
- **Live mtd1 U-Boot FIT (`--live-uboot`, preserved pre-flash):** raw mtd1
  backup parses as FDT totalsize 302,150 B, SHA-256
  `0a20eacf88bea68be0bdadb717fa90fba6c59c7f616c6561867eb02cb083112d`,
  wrapping raw proper `2e451b6c…` (301,392 B) with `hash-1` crc32; built from
  the identical ITS (`tools/v851se-nand-bringup/f35sqa001g-boot/out/btfix-uboot-report.json`).
- **U-Boot FIT (`--uboot-fit`):** valid FDT, exact file size, `/configurations`
  has a `description`, default config resolves to `firmware = "uboot"`; that
  image has `type=firmware`, `os=u-boot`, `arch=arm`, `compression=none`,
  `load=entry=0x42000000`, inline `data` (no external data), payload
  **byte-identical to the built raw U-Boot proper** (`7cde14ea4d130cc5d16669bd3d9feae473710665121c8a6c188f064cdc7263f1`,
  221,432 B), and non-ignored `hash-1` crc32 verified. (This is the final
  rev/4 U-Boot proper with the hardened `0067` ECC/short-read/isbad/WDT logic
  plus rev/4 `-EUCLEAN` final-page `ret`/`retlen` fixes; earlier historical
  receipts retain their own hashes.)
- **Linux FIT (`fitImage`):** valid FDT, default
  `conf-v851se-yunlian.dtb`, config has `description`,
  `compatible = "catplay,v851se-yunlian", "allwinner,v851se", "allwinner,sun8i-v853"`
  and non-ignored `hash-1` crc32; `kernel-1` (`kernel`, `arch=arm`,
  `os=linux`, `compression=none`, `load=entry=0x40008000`),
  `fdt-v851se-yunlian.dtb` (`flat_dt`, `arch=arm`, `compression=none`,
  `load=0x43000000`), `ramdisk-1` (`ramdisk`, `arch=arm`, `os=linux`,
  `compression=none`), all inline with CRC32 verified. Size 12,636,659 B is
  under the 16 MiB `fit_a`/`fit_b` slot and the
  `[0x42000000,0x43000000)` U-Boot FIT read arena with 4,140,557 B
  headroom; `entry`/`load` and FDT load placement are checked. The rev/4
  initrd grew from rev/3 `8,663,040` B to `8,896,512` B because folded catplay
  patch `0005` is included.
- **persist UBI:** 2,097,152 B = 16 × 128 KiB PEBs. Every PEB has valid
  EC magic/version/CRC (`vid_hdr_offset=2048`, `data_offset=4096`), a valid
  VID header/CRC, and consistent nonzero `image_seq=1209790941`; layout
  volume copies lnum 0/1 are dynamic/`compat=5`, byte-identical, and all 128
  VTBL record CRCs pass. Record vol_id 0 is the only volume: name `persist`,
  `autoresize=1` (flags `0x01`), `data_pad=0`, `reserved_pebs=14`, with 14
  dynamic data PEBs at contiguous lnums 0..13.
- The verifier calls `verify_ubi` once and checks all of the above; the host
  parser report is `/home/fowl/v851se-991-build/artifacts/991-f570421ec25fd968bd78e110e10161b15d15b5d6/proof/write-set-verify.json` (SHA-256
  `ff5122a3fc6f397156b1f379179a300a86f69cf987ddc8b4a384a3c9c4e0e406`, `ok=true`).

### Write set (recommended: keep Boot0; do not write mtd0/mtd2)

| MTD | Device label | Offset | Length / slot | File written | File bytes | SHA-256 |
|---:|---|---:|---:|---|---:|---|
| 0 | `boot0` (ro) | `0x00000000` | 1,048,576 | **not written** — installed Stage-N1 gp2only Boot0 (1 MiB `full_page` packed window, 8 identical `daab83f9…` SPL slots); staged identical recovery copy `recovery/boot0-gp2only.window.bin` | 1,048,576 | `2042dd93ae5e0be37d05902d010cf2f0cb51b50ea5632e914cbe27bdb2381819` |
| 1 | `uboot` (ro) | `0x00100000` | 3,145,728 | `v851se-yunlian-u-boot-proper-fit.itb` (wraps raw U-Boot proper `7cde14ea4d130cc5d16669bd3d9feae473710665121c8a6c188f064cdc7263f1`, 221,432 B) | 222,190 | `cb3dc95359401ce6333e6098af69f2cd80f57a4e65eaa29eb155aa24166db461` |
| 2 | `secure_storage` (ro) | `0x00400000` | 1,048,576 | **never written, erased, overlapped or dumped**; live hash `f5fb04aa5b882706b9309e885f19477261336ef76a150c3b4d3489dfac3953ec` | 1,048,576 | unchanged |
| 3 | `fit_a` | `0x00500000` | 16,777,216 | `fitImage` (kernel + DTB + EROFS ramdisk) | 12,636,659 | `21dd09c6ddbc4077a5394c8d7f9b3bc55375a748c17d47a1411e4fbd6fee71fc` |
| 4 | `fit_b` | `0x01500000` | 16,777,216 | mirror `fitImage` | 12,636,659 | `21dd09c6ddbc4077a5394c8d7f9b3bc55375a748c17d47a1411e4fbd6fee71fc` |
| 5 | `persist` (or flasher label `persist`; Stage-N1 boot DTB `ubi`) | `0x02500000` | 95,420,416 | `c2a-system-image-v851se-yunlian.rootfs-*.ubi` | 2,097,152 | `69af1a9186dd47c38b3206d34a83189aee2881a62eae406c451e8a2a78096986` |

Not in the recommended write set: `v851se-yunlian-u-boot-spl.egon.bin`
(57,344 B, SHA-256 `db89445a…dab7`) is built and host-proven but **not
written** when keeping Boot0. Live mtd0 is not stock; it is the Stage-N1
gp2only image proved above (backup and `phase3-flasher/out/evidence/gp2-boot0-live.txt`).
A new manifest in the new artifact directory records the live Boot0 proof,
the live mtd1 FIT proof, and that the new SPL is not written; the old
`991-b571e521/MANIFEST.txt` (SHA-256
`6d73f2196e3cf4a440ab71c25eee4d33cac209ba06b437b7408046317b1127e3`)
and its `SHA256SUMS` remain untouched, with a corrected new manifest in the
new artifact directory (and a non-destructive `MANIFEST-corrected.txt` note
in the old directory).

### Build verification receipt (exact source layer tree)

Filled from the final rev/4 real BitBake run on `jlap-build` for the exact
code/tool tree (base plus the recipe/U-Boot/kernel/identity/BlueZ/tooling and
folded catplay patch `0005` changes; the final docs-only commit does not alter
any `meta-*` layer file):

- code/tool head: `f570421ec25fd968bd78e110e10161b15d15b5d6`; artifact dir
  `/home/fowl/v851se-991-build/artifacts/991-f570421ec25fd968bd78e110e10161b15d15b5d6/`;
- exact command: `source /home/fowl/v851se-991-build/config/env.sh && cd
  /home/fowl/v851se-991-build/build-940 && bitbake c2a-system-bundle
  virtual/bootloader virtual/dtb` (`BB_NO_NETWORK=1`,
  `BB_FETCH_PREMIRRORONLY=1`, `C2A_CARGO_OFFLINE=1`, `--offline --locked`);
  production `CATPLAY_TEST_PHRAM` unset/0;
- AppArmor userns: `kernel.apparmor_restrict_unprivileged_userns` set `1 -> 0`
  only for BitBake at 2026-12-28T23:30:04Z and restored/verified `1` by
  END_UTC 23:45:24Z (receipt `POST_USERN=1`; entries in
  `/home/fowl/v851se-991-build/logs/userns-restore.log`);
- result: rc=0, 3,670 attempted / 3,566 not rerun, all succeeded
  (42 warnings, 0 errors); log
  `/home/fowl/v851se-991-bench/out-phram-test/build-production-rev4-final-20261228T233004Z.log`
  SHA-256 `27173b341f96b2fdbd0f52e7251623a9618f98e05b1b565c063f4b476dc9676a`;
  receipt `...-receipt.txt`;
- production kernel config: `# CONFIG_MTD_PHRAM is not set`
  (`KERNEL_CFG_PHRAM_SET=0`, `KERNEL_CFG_PHRAM_UNSET=1`);
- final deployed write set (identical to staged files):
  - raw U-Boot proper 221,432 B
    `7cde14ea4d130cc5d16669bd3d9feae473710665121c8a6c188f064cdc7263f1`;
    U-Boot FIT 222,190 B
    `cb3dc95359401ce6333e6098af69f2cd80f57a4e65eaa29eb155aa24166db461`;
    `v851se-yunlian-u-boot-main.config` SHA-256
    `79568ac0ae808d53c5dd0e33d8ca4e717eabd6cc39b0f2b0f5c34e6fa8df2e09`;
  - `fitImage` 12,636,659 B
    `21dd09c6ddbc4077a5394c8d7f9b3bc55375a748c17d47a1411e4fbd6fee71fc`
    (arena headroom 4,140,557 B; embedded kernel 3,705,328 B
    `e347f9b1…4359`, DTB 33,120 B
    `4cd7c2471fffb360694bc9ed1dd6a4fed7fda0461ad3c40a5df19fdfdf3c704c`,
    ramdisk 8,896,512 B
    `22b24b394e5f5259e3aff44a5b7fc6af7bf699ab23a9070af716401749f1b283`);
  - `persist.ubi` 2,097,152 B
    `69af1a9186dd47c38b3206d34a83189aee2881a62eae406c451e8a2a78096986`
    (16 PEBs, persist vol 0, 14 reserved, autoresize=1,
    `image_seq=1209790941`);
- `write-set/SHA256SUMS` SHA-256
  `5cb577d3fcc5085451f2333ce94f12ff3c8d6625357755d7ea68fad3f2b322ff`;
  `proof/write-set-verify.json` `ok=true` SHA-256
  `ff5122a3fc6f397156b1f379179a300a86f69cf987ddc8b4a384a3c9c4e0e406`;
- `flash-plan.json` (this artifact dir) SHA-256
  `a20b9fcea0bec7a3f858b64bd7b87352bc1b2c44395eb8f75242271180054d81`,
  `ok=true`, step order `fit_a(mtd3) -> fit_b(mtd4) -> persist(mtd5) ->
  uboot(mtd1)`;
- manifest/receipt directory:
  `/home/fowl/v851se-991-build/artifacts/991-f570421ec25fd968bd78e110e10161b15d15b5d6/`
  (`MANIFEST.txt` records the final production and hardware receipts; old
  `991-b571e521`, `991-f88ea12e` and baseline artifacts remain untouched).

## 2. Boot0 choice and closed-case recovery (watchdog + volatile GP2 guard)

### Installed Boot0 facts and hardware proof boundary

- Installed mtd0 is the Stage-N1 **gp2only** Boot0 packed 1 MiB `full_page`
  window, live readback SHA-256 `2042dd93…1819` (`HANDOFF-LIVE.md`,
  `gp2-boot0-live.txt`, `phase3-flasher/out/evidence/btfix-nand-flash-and-boot.txt`,
  and fresh read-only backup `raw/mtd0.boot0.pass1.bin`). All 8 blocks contain
  the identical 57,344 B `sunxi-spl-f35sqa001g-gp2only.bin`
  (`daab83f9…23ebda`), with remaining block bytes `0xFF`.
- Installed mtd1 is the live FIT `0a20eacf…112d` (302,150 B, raw proper
  `2e451b6c…`), built from the same `uboot-proper-f35sqa001g.its` ITS; so a
  future mtd1 rewrite with the new raw proper is a compatible FIT shape.
- Installed gp2only source/disassembly semantics
  (`tools/v851se-nand-bringup/f35sqa001g-boot/README.md`,
  `patches/0039-…patch`, `build-gp2only/sunxi-spl-f35sqa001g-gp2only.objdump`):
  `CONFIG_SUNXI_FEL_BOOT_WINDOW=n`, `CONFIG_SUNXI_FEL_EXPLICIT_ONLY=y`. SPL
  **probes RTC GP2 (`0x07090108`) for `0x5aa5a55a`** before DDR/SPI-NAND; if
  present it clears GP2 (readback-checked) and jumps to ROM `0x20` for an
  untimed USB FEL session. It does not arm GP2 automatically and has no
  timed window/GP3 logic. It also lacks the `DEVID2` check added by `0066`
  to the newer built timed-window SPL `db89445a…`; that newer SPL is
  hardware-unproven (historical diagnostics showed GP3 already `0x43504635`
  with `WDT_MODE=0`, and the earlier timed-Boot0 second warm boot entered
  FEL and did not resume) and is **not written**.
- Because Boot0 only inspects GP2, a GP2 request survives any SoC/watchdog
  reset (the SPL consumes it on the next Boot0 run) and is a **volatile RTC
  register**, not NAND state. Full 5 V removal is expected to clear the RTC
  domain (no backup battery assumed/verified), so a power cycle starts from
  normal Boot0; that cold-power retention is hardware-unverified and is not
  relied on for correctness. No persistent NAND env/bootcount/slot state is
  added (`CONFIG_ENV_IS_NOWHERE=y`, no `SAVEENV`, no `BOOTCOUNT*`).

### Implemented closed-case silent-hang guard (watchdog + RTC GP2)

Previously `catplay_ab_boot` stopped the watchdog, the kernel watchdog core
auto-fed any running watchdog indefinitely (`CONFIG_WATCHDOG_HANDLE_BOOT_ENABLED=y`,
`OPEN_TIMEOUT=0`), and nothing cleared GP2 on a healthy boot. This PR adds a
three-part source-implemented guard:

1. **U-Boot** (patch `0067-sunxi-ab-boot-fel-guard.patch`,
   `CONFIG_SUNXI_AB_BOOT_FEL_GUARD=y`): `board_init()` calls
   `sunxi_fel_set()` (RTC GP2 = `0x5aa5a55a`, readback-checked) and
   `sunxi_fel_boot_watchdog()` (sun20i WDT 16 s maximum hardware encoding).
   With the guard enabled `catplay_ab_boot` does **not** stop the WDT for fit
   slot reads; it re-arms the 16 s WDT before each slot attempt, before each
   bounded 128 KiB (`0x20000`) MTD read chunk, and before `bootm`, so neither
   the ~12.4 MiB FIT read nor a hang anywhere in U-Boot proper after
   `board_init()` can silently starve the 16 s window. If the GP2 write fails
   in `board_init()`, the guard fails closed through `sunxi_fel_recover()`
   rather than continuing unprotected. `board_init()` records the arming
   timestamp just before `sunxi_fel_boot_watchdog()`; `board_prep_linux()`
   writes the elapsed microseconds to the `/chosen` DT property
   `c2a,wdt-arm-to-prep-us` (readable at
   `/sys/firmware/devicetree/base/chosen/c2a,wdt-arm-to-prep-us`), giving
   low-cost arm-to-handoff timing evidence in both NAND and RAM-only boots.
   The userspace supervisor logs `[watchdog] First feed sent` to `/dev/kmsg`
   immediately after the first successful feed (kernel-timestamped alongside
   the existing `sunxi-wdt` probe `Watchdog enabled` and `[fel] cleared`
   messages), so arm->probe, probe->first-feed, and arm->GP2-clear can be
   measured without UART0.
   `catplay_ab_boot` also treats an empty `bootargs` env entry as unset and
   populates `console=ttyS0,115200 root=/dev/initrd rootfstype=erofs ro`
   (`u-boot-main.config` has `CONFIG_BOOTARGS=""`).
   **cmd/mtd.c verification (audit 5899 item 5):** U-Boot `cmd/mtd.c` skips
   bad blocks by advancing physical `off` by `erasesize` and compacts later
   good data into the same destination buffer, but `mtd read` reports only
   success and not the physical offset consumed. A shell chunked loop
   advancing its requested offset by chunk size therefore duplicates or
   shifts data whenever a bad block lies inside a chunk (and re-reads a bad
   block at a chunk boundary). Patch `0067` now reads directly through
   `mtd_probe_devices`/`get_mtd_device_nm`/`mtd_block_isbad`/`mtd_read_oob`
   with true physical offsets, compacted destination addresses, and WDT
   re-arm per bounded chunk. Host tests `tools/v851se-ab-boot-test` cover
   both the A/B helper (14/14) and the new bad-block/compaction read loop
   (8/8, including bad block inside a chunk, leading bad blocks, insufficient
   good blocks, WDT counts and cleanup).
2. **Linux** (`v851s_defconfig`): `# CONFIG_WATCHDOG_HANDLE_BOOT_ENABLED is
   not set`. The sunxi WDT driver sees the running U-Boot watchdog at probe
   (`WDOG_HW_RUNNING`), pings once, and the watchdog core no longer
   auto-feeds the inherited 16 s hardware watchdog before userspace opens
   `/dev/watchdog0`. A silent hang or panic in early kernel/PID1/rootfs
   before the supervisor owns/fed the device therefore resets after at most
   the 16 s hardware timeout.
3. **Healthy userspace clear** (`src/boot/fel_guard.rs`, wired into the
   existing singleton watchdog supervisor in `boot_ultra.rs`): after **5
   consecutive 1 s healthy supervisor samples** (`FEL_CLEAR_STABLE_TICKS=5`,
   existing single health definition: verified recovery USB or CatPlay+
   hostapd), the supervisor maps only the fixed RTC page via `/dev/mem`
   (`CONFIG_DEVMEM=y`, `CONFIG_STRICT_DEVMEM` unset), reads offset `0x108`,
   and only if it equals exactly `0x5aa5a55a` writes `0` and verifies readback
   `0` (otherwise no write; failures are logged/retried). It never writes any
   other RTC address/value and stores nothing in NAND.

**Resulting failure flow (case closed, no UART0):** if U-Boot, kernel or
early init/PID1 hangs (or kernel panics) before the healthy clear, the 16 s
WDT resets the SoC with GP2 still set. The installed gp2only Boot0 consumes
GP2 and enters untimed ROM USB FEL (`1f3a:efe8`; hardware-verified on the
sealed unit in test (a) below). Once userspace is sustained healthy, it clears
GP2, so an orderly reboot or a later clean reset does not trap in FEL. If a
later post-health hang resets after GP2 was cleared, normal boot retry occurs;
the next boot still re-arms the guard in U-Boot.

**What survives a power cycle:** a warm/watchdog reset preserving RTC GP2 and
entering installed gp2only Boot0 FEL `1f3a:efe8` is hardware-verified (test
(a)); a full 5 V power cycle is still expected, not yet measured, to reset
RTC GP2 to 0 (no backup domain power assumed). Every new U-Boot proper boot
sets GP2 again before Linux. No NAND/flash bytes are used for boot-attempt
state.

### Failure-point matrix (case closed, no UART0)

| Failure point | Keep installed gp2only mtd0 + guard | Recovery USB? |
|---|---|---|
| **Bad mtd1 / SPL cannot read or hash U-Boot FIT** | SPL handled error `sunxi_fel_recover()` sets GP2 + WDT reset → Boot0 -> untimed FEL. Hard SPL deadlock before U-Boot: 16 s SPL WDT resets, then SPL retries same bad mtd1 (no GP2; no FEL); SPL memory/slot programming is out of scope of the Linux guard once U-Boot proper is reachable. | No — U-Boot/USB not reached. |
| **Hanging U-Boot proper (after board_init)** | Guard already set GP2 and kept/arms 16 s WDT; reset -> Boot0 sees GP2 -> untimed FEL. Handled panic/boot failure also calls `sunxi_fel_recover()`. | No — U-Boot has no USB gadget. |
| **Bad FIT (`fit_a`/`fit_b` hash/header/bootm error)** | `catplay_ab_boot` tries `fit_a`, restores LMB, tries `fit_b`, then `sunxi_fel_recover()` -> GP2 + reset -> FEL; any silent hang around reads/bootm also resets via WDT -> GP2 -> FEL. | No. |
| **Hanging kernel / early init before `/dev/watchdog0` opens** | U-Boot left 16 s WDT running and GP2 set; kernel watchdog core does not auto-feed (`HANDLE_BOOT_ENABLED` unset). Reset -> Boot0 GP2 -> FEL. A kernel panic (`PANIC_TIMEOUT=2`) restarts with GP2 still set -> FEL. | No — recovery gadget not yet running. |
| **Broken rootfs / init before healthy supervisor** | Same inherited 16 s WDT or PID1 panic reboot; GP2 remains set -> next Boot0 enters FEL. If supervisor runs during grace, it feeds only for the bounded 120 s grace/recovery; failed recovery stops feeding -> 16 s WDT reset with GP2 set -> FEL. | Recovery USB only if gadget reaches verified state (which counts as healthy and clears GP2 after 5 s). |
| **Broken userspace after healthy clear** | Supervisor health definition starts recovery USB on every non-CarPlay path; one bounded attempt then stop feeding -> 16 s reset (GP2 already cleared, so normal boot retry; next boot re-arms guard). Prior/verified recovery USB remains the recovery route. | Yes when recovery gadget reaches Verified (NCM `0525:a4a1`, DHCP, Dropbear SSH); runtime `0x99`. If the recovery gadget never verifies, watchdog reset retries normal boot (guard re-armed). |
| **Running userspace / shell available** | `carlinkit_otalib usboot` / Stage-N1 `REBOOT_FEL` writes GP2 `0x5aa5a55a` via syscon/reboot-mode/direct; reset -> installed Boot0 sees GP2 -> untimed FEL. | Yes; `xfel` on Windows/WSL jLap sees `1f3a:efe8`. |

**Recommendation remains: keep installed gp2only mtd0 (`mtd0` untouched);
do not write timed Boot0.** The guard closes the silent-hang gap without
changing Boot0 or adding NAND boot state. The RAM-only hardware tests below
verified GP2 retention/consumption across a watchdog reset into installed
gp2only Boot0 FEL and measured the 16 s windows with wide margin; a future
timed-Boot0 write and any persistent flash remain separate gates.

## 3. Flash write plan, tool, bad-block handling and restore

### Tool fixes (review 1535 blocking findings)

Target writer `tools/v851se-nand-bringup/target-mtd-tool/v851se_mtd_ubi_tool.c`
(static ARMv7 rebuilt from Git-tracked source; no new shell scripts):

- **Validate every target before the first write:** new
  `--preflight --target DEV NAME SIZE MODE INPUT [OFFSET SIZE] ...` mode runs
  all guard, geometry, input-size, mode, slice-offset/streaming-size,
  bad-block and capacity checks with read-only opens only and returns JSON
  for every target; any mismatch aborts before any erase/write. The Rust plan embeds one `preflight_command` for all
  steps and docs require running it before any `write_command`.
- **mtd5 label fix:** RAM flasher DTB (`out-flasher/board-ram-flasher.dts`)
  now labels mtd5 `persist` (not `ubi`), matching the Yocto install target;
  Stage-N1's own boot DTB (`out/board-nand-mtd.dts` in its FIT) keeps `ubi`.
  The planner uses the live/system inventory name when provided and supports
  `--device-mtd5-name` (e.g. `persist` when restoring under the RAM flasher);
  emitted `--expect-name` is explicit in `flash-plan.json`.
- **Stream mode full tail erase:** `--mode stream` now erases every remaining
  good block in the partition after writing the image (e.g. mtd5 blocks
  16..727 except bad block 676/global 972), removing stale Stage-N1 `UBI#`
  EC/VID PEBs that would otherwise conflict with the new `image_seq`; bad
  blocks are never erased and the report lists `trailing_erased`.
- **Bad-block-safe slice/streaming preserve restore:** `--mode preserve`
  maps chunk `k` to physical block `k` (or `input_offset/erasesize + k` for a
  slice), skips a factory bad block without shifting later blocks, and
  consumes/discards the input bytes belonging to a bad block. The legacy
  full-partition form still requires input size == partition size; new
  `--input-offset BYTES --input-size BYTES` accepts a block-aligned slice and
  `--input - --input-size BYTES` streams a slice from stdin without any local
  copy. Input is consumed sequentially, each written block is read back and
  verified immediately, and no seek on the input is required. This makes the
  95,420,416 B mtd5 raw backup (728 blocks) restorable on the 64 MiB dongle
  whose live flasher `/tmp` tmpfs was only 19,844 KiB total (5,140 KiB free
  even with the 14.6 MiB write-set inputs staged), in slices or streamed
  slices, skipping local block 676 (chip-global 972). Offline host tests now
  pass 1,021 checks including a full 95,420,416 B mtd5 identity restore with
  bad block 676 skipped and all 727 good blocks byte-identical, plus slice
  offset, stdin streaming, preflight-slice and refusal cases.
  `--mode fixed` remains 1 MiB packed Boot0 only (and the planner enforces
  the exact 1,048,576 B Boot0 size, duplicate `--write` label rejection,
  basename-collision checking, shell-safe quoting).
- **Robust inventory parsing:** the Rust planner parses `--list-mtd` JSON
  properly (object/array JSON parser), requires all six partitions and their
  `bad_blocks` arrays, handles reordered keys, validates names/sizes/indices,
  and maps partition-local bad blocks to device-global blocks
  (mtd5 local 676 -> global 296+676 = 972).

### Staged tools and recovery write

Built from Git-tracked source on the clean PR tree and staged in
`/home/fowl/v851se-991-build/artifacts/991-f570421ec25fd968bd78e110e10161b15d15b5d6/` with hashes:

- `tools/v851se_mtd_ubi_tool` — static ARMv7, 19,480 B SHA-256
  `a9fb1f4ba83032eab1a86540f694eedb63123d8d391ee029914494365f35854c` (host unit
  tests 1,021 checks passed; ELF32 ARM ET_EXEC, no PT_INTERP/.dynamic,
  svc #0, MTD/UBI ioctl constants verified).
- `flasher/stage-n1-ram-flasher.fit` — rebuilt Stage-N1 RAM flasher FIT
  (mtd5 label `persist`; flasher PID1 feeds `/dev/watchdog0` while healthy
  and leaves GP2 armed; RAM-flasher `SH` timeout raised to 300 s with 400 ms
  WDT feeding), 8,607,148 B SHA-256
  `944b31efe954a2490fd6115d14210ca33d40a95c1fb0bcbec178bb46fe92def4`;
  `flasher/board-ram-flasher.dtb` 20,542 B SHA-256
  `a08ac1c7270f8baa63c548bd4e31367def7e97485ce313a35644dbabd30014b5`;
  `flasher/helper-spl.bin` 49,152 B SHA-256
  `7555b3b7a1204218d4146ae15a4ee400ebf4adabfc488360e0e431110f7cae0d`;
  `flasher/SHA256SUMS`.
- `tools/v851se-usb-ram-test` — pinned Rust RAM-flasher launcher
  (`flasher-boot`, `phram-*`) 756,224 B SHA-256
  `621eebe096ffc7b7e7088368b914d28c67c84699b15abe37a7e99df1d1c3365a`; it verifies
  xfel `bfd0b9ba…bd12`, helper `7555b3b7…ae0d`, proper `7cde14ea…63f1` and
  flasher FIT `944b31ef…def4`, generates hash-checked volatile uEnv/header,
  uploads and verifies readbacks, checks CPRAMv01, then boots proper once.
  `phram-boot` places the test FIT at `0x42100000` (below the U-Boot
  `CONFIG_PRE_CON_BUF_ADDR=0x4f000000` alias at `0x43000000`) and rejects any
  FIT layout crossing `0x43000000`.
- `proof/u-boot-proper.bin` 221,432 B SHA-256
  `7cde14ea4d130cc5d16669bd3d9feae473710665121c8a6c188f064cdc7263f1`;
  `write-set/uboot-proper-fit.itb` 222,190 B SHA-256
  `cb3dc95359401ce6333e6098af69f2cd80f57a4e65eaa29eb155aa24166db461`.
- `recovery/boot0-gp2only.window.bin` — exact verified 1 MiB installed Boot0
  packed window copied from the read-only backup, SHA-256
  `2042dd93ae5e0be37d05902d010cf2f0cb51b50ea5632e914cbe27bdb2381819`
  (source of truth for mtd0 restore if it is ever corrupted; not written by
  the recommended plan).
- Host helper reproducible binary `tools/v851se-write-set` (724,456 B,
  SHA-256 `6ea039a5af5c5bb00e0b3bf15299d4b29a95f97b0db5a5002dc6f6368774ba98`)
  is also staged with its hash in `SHA256SUMS`.

Pinned `xfel` v1.4.0 exists on `jlap-build` at
`/home/fowl/cedrus-835-compile/xfel-pinned/xfel` (source commit
`445e8aefe6914c85817cc9bd1d201629364b0ec6`, SHA-256
`bfd0b9ba29dff879695223dd38a19afec0cb5ad0c051d67efc5f9db23669bd12`); it was
used for the authorized RAM-only hardware validation in section 6.
`phase3-flasher` still has no live NAND-write backend; writes are not approved.

### Fresh backup and write plan

The earlier read-only raw+OOB backup remains at
`/archive/991-jlap/nand-backup-20261229/` (section 5). The fresh
flasher-captured read-only raw backup is
`/archive/991-jlap/nand-backup-20261228T1925Z-flasher/` (0700; dual-pass
pass1==pass2 for all six partitions; raw main area only, no OOB; validated
`SHA256SUMS`; §7). Both establish the live bad-block map: mtd0..mtd4 have no
bad blocks; mtd5 has one bad block at **mtd5-local 676 = chip-global 972**
(byte offset 0x5480000 within mtd5 / 0x7980000 chip-global); live `--list-mtd`
in the flasher reports `"bad_blocks":[676]` and mtd5 label `persist`.

`flash-plan.json` is regenerated with the live flasher inventory JSON and
valid staged source paths under
`/home/fowl/v851se-991-build/artifacts/991-f570421ec25fd968bd78e110e10161b15d15b5d6/write-set/`:

```text
v851se-write-set plan --layout yocto --inventory 04-live-list-mtd.json --json \
  --write fit_a=/home/fowl/v851se-991-build/artifacts/991-f570421ec25fd968bd78e110e10161b15d15b5d6/write-set/fitImage \
  --write fit_b=/home/fowl/v851se-991-build/artifacts/991-f570421ec25fd968bd78e110e10161b15d15b5d6/write-set/fitImage \
  --write persist=/home/fowl/v851se-991-build/artifacts/991-f570421ec25fd968bd78e110e10161b15d15b5d6/write-set/persist.ubi \
  --write uboot=/home/fowl/v851se-991-build/artifacts/991-f570421ec25fd968bd78e110e10161b15d15b5d6/write-set/uboot-proper-fit.itb \
  > flash-plan.json
```

`flash-plan.json` (`/home/fowl/v851se-991-build/artifacts/991-f570421ec25fd968bd78e110e10161b15d15b5d6/flash-plan.json`, SHA-256
`a20b9fcea0bec7a3f858b64bd7b87352bc1b2c44395eb8f75242271180054d81`)
records `bad_blocks: [972]`, the 4 step plan in payload-first order:
mtd3/mtd4 `fit_a`/`fit_b` stream 97 blocks each @0x500000/@0x1500000;
mtd5 `persist` stream 16 blocks @0x2500000, trailing good blocks erased
(`bad_skipped=1`, 711 trailing erase blocks); then mtd1 `uboot` stream 2
blocks @0x100000; mtd0 not written; mtd2 secure_storage excluded and
guarded. It records exact device names (`--expect-name persist`), valid
source paths under this artifact's `write-set/`, source/readback SHA-256,
one read-only `preflight_command`, and per-step dry-run/write commands. The
live rev/4 read-only preflight and four dry-runs all passed (§9). Before any
write: run the single preflight command (all targets must pass
`status: ok`), then each dry-run, then each write only under separate
explicit flash approval after the fresh backup is verified. Never run writes
while an unexpected inventory/label appears; preflight catches it before
step 1.

### Restore plan (bad-block-safe and runnable from verified backup)

All restore actions remain **specified, not run**; the fresh backup is
available offline on `jlap-build` (private, not committed).

1. **Restore current Stage-N1 pre-flash state** (mtd1/mtd3/mtd4/mtd5, never
   mtd0/mtd2) from the fresh backup
   `/archive/991-jlap/nand-backup-20261228T1925Z-flasher/raw/` using the RAM
   flasher (mtd5 device label `persist`) and `v851se_mtd_ubi_tool --mode
   preserve`. Restore payload slots before the live bootloader:
   `mtd3 fit_a -> mtd4 fit_b -> mtd5 persist -> mtd1 uboot` (matching the
   generated plan order) so `mtd1` remains intact until payload writes
   succeed. mtd1 (3 MiB), mtd3/mtd4 (16 MiB each) can be restored directly or
   in slices. **mtd5 is 95,420,416 B = 728 blocks of 131,072 B; the flasher
   `/tmp` tmpfs is only 19,844 KiB total (5,140 KiB free with the three
   write-set inputs staged), so first clear the staged write-set files from
   `/tmp` and never place the full 91 MiB file there.** At the target shell:

   ```text
   rm -f /tmp/fitImage /tmp/persist.ubi /tmp/uboot-proper-fit.itb
   ```

   Keep `/tmp/v851se_mtd_ubi_tool` (needed for both restore writes and
   preflight/dry-runs). Then restore mtd5 in explicit 4–8 MiB block-aligned
   slices, uploaded one at a time and deleted, or stream each slice directly
   to the tool with `busybox nc ... | v851se_mtd_ubi_tool ... --input -`
   (no local copy at all). Exact slice map for 8 MiB = 8,388,608 B (64
   blocks): offsets `OFF = k * 8,388,608` for `k = 0..10` with
   `LEN = 8,388,608`, then final slice `OFF = 92,274,688`, `LEN = 3,145,728`
   (24 blocks; sum = 95,420,416). For 4 MiB = 4,194,304 B (32 blocks): offsets
   `OFF = k * 4,194,304` for `k = 0..21` with `LEN = 4,194,304`, then the
   same final 24-block slice. Both `OFF` and `LEN` must be multiples of
   131,072 and the slices must cover `[0, 95,420,416)` exactly once in order.
   For a slice at byte offset `OFF` and length `LEN`:

   ```text
   # read-only preflight of one slice (repeat/collect for every slice)
   v851se_mtd_ubi_tool --preflight \
     --target /dev/mtd5 persist 95420416 preserve /tmp/mtd5.slice.bin OFF LEN
   # dry-run, then (only under separate flash approval) write this slice:
   v851se_mtd_ubi_tool --write-mtd --dev /dev/mtd5 --expect-name persist \
     --expect-size 95420416 --mode preserve \
     --input /tmp/mtd5.slice.bin --input-offset OFF --input-size LEN --dry-run
   v851se_mtd_ubi_tool --write-mtd --dev /dev/mtd5 --expect-name persist \
     --expect-size 95420416 --mode preserve \
     --input /tmp/mtd5.slice.bin --input-offset OFF --input-size LEN
   # or stream the same slice without storing it on the dongle. On the target
   # console (runs until EOF; the 300 s RAM-flasher SH limit is ample):
   busybox nc -l -s 10.42.0.2 -p 9100 | \
     /tmp/v851se_mtd_ubi_tool --write-mtd --dev /dev/mtd5 \
       --expect-name persist --expect-size 95420416 --mode preserve \
       --input - --input-offset OFF --input-size LEN
   # and on the host (NCM address 10.42.0.1/24, dongle 10.42.0.2):
   dd if=/archive/991-jlap/nand-backup-20261228T1925Z-flasher/raw/mtd5.persist.pass1.bin \
     bs=131072 skip=$((OFF/131072)) count=$((LEN/131072)) | nc 10.42.0.2 9100
   ```

   For the slice containing local block 676 (global 972), the tool consumes
   and discards that block's 131,072 input bytes, never erases/writes the
   bad block, and writes subsequent blocks at their exact physical indices
   (no shift). Offline host tests prove this both on a 3-block slice around
   676 and on the complete 95,420,416 B image (all 727 good blocks match
   byte-for-byte; block 676 untouched). Preflight/dry-run only read metadata;
   writes do not run until explicit separate user approval. The Rust planner
   still supports full-partition `preserve` files for host-side planning;
   the target writer's slice/streaming options are the runnable 64 MiB
   on-device path. `restore_factory_nand.py` also uses preserve for its
   full-partition uboot/post_secure steps in the offline simulator; its
   generated generic shell scripts refuse preserve steps (use the target
   tool commands above; no new shell scripts were added).
2. **mtd0 corruption recovery:** the exact installed 1 MiB Boot0 window is
   staged as `/home/fowl/v851se-991-build/artifacts/991-f570421ec25fd968bd78e110e10161b15d15b5d6/recovery/boot0-gp2only.window.bin` (hash
   `2042dd93…1819`). Restore it only via `v851se_mtd_ubi_tool --write-mtd
   --mode fixed` after its own preflight/readback, with separate explicit
   approval; never touch mtd2. `mtd0` was not written by the recommended
   plan, so this is a recovery asset only.
3. **Return to factory stock remains blocked:** the 2026-11-26 factory raw
   backup `138,412,032` B SHA-256
   `add074a867be3a3e5ae19bcc6103fa287538673fedbf88505c4e2b97c69e2344`
   is still not present on `jlap-build` and `devLaptop` remains unreachable;
   `restore_factory_nand.py` is fixed and ready for it if recovered, but
   factory-level restore is not currently available. Stage-N1 rollback via
   the fresh backup is the viable offline restore path.
4. Verify restored Stage-N1: mtd0/mtd2 hashes unchanged, mtd1/mtd3/mtd4/mtd5
   match the backup partition hashes, cold boot Stage-N1 and confirm
   COM4/NCM `ncm=1 zero_nand=0`, `/proc/mtd` mtd5 label `ubi`, rootfs/persist
   mount. Fresh mtd5 raw backup is 95,420,416 B
   (`96fd60a8eabff1583041c3032d04f46567790d1be796cf260cb83e5e2d13abfa`);
   the earlier 20261229 backup was `799522cd…0387` with OOB
   `f68a45f2…73cd`. Because Stage-N1 mounts UBI/UBIFS rw on boot, take the
   fresh backup in the RAM flasher (no UBI mount) immediately before any
   approved write; do not rely on the earlier rw-captured mtd5.

## 4. RAM-only xfel chain-load test (historical baseline, executed 2026-12-29; PASS)

Purpose: prove the exact new `v851se-yunlian-u-boot-proper.bin` (payload of
the verified `uboot-proper-fit.itb`) and exact new `fitImage` can run from
DRAM with **zero NAND I/O/writes** and case closed (no UART0). Executed under
the authorized recoverable RAM-only hardware window; measured results are in
section 6 and the evidence directory on `jlap-build`.

**Why a synthetic SRAM FEL header is needed:** production U-Boot proper is
built with `CONFIG_ENV_IS_NOWHERE=y` and `bootcmd=catplay_ab_boot`, which
reads NAND. In FEL mode `dram_init()` reads `get_spl_header(0x20000)` for
DRAM size, and `misc_init_r()` imports `uEnv.txt` from
`fel_script_address`/`fel_uEnv_length` when `sunxi_get_boot_source()`
classifies FEL as `BOARD` (invalid eGON/TOC0 magic at `0x20000`). The volatile
uEnv overrides `bootcmd`; no flash bytes change.

**Zero-NAND-I/O correction (review 1535):** `c2a_no_ovl` does **not** stop
NAND access by itself. `boot_persist.rs::mount_persist_with_fallback()` calls
`mount_persist()` first, which finds the `persist` MTD, attaches UBI via
`/dev/ubi_ctrl` and attempts RW UBIFS before falling back to tmpfs; only the
fallback is gated by `c2a_no_ovl`. Therefore the RAM test must boot the kernel
with a **test DTB whose SPI0 controller (`spi@4025000`) has
`status = "disabled"`** (derived from `fitImage`'s
`fdt-v851se-yunlian.dtb`: decompile with dtc, set that property, recompile),
so the kernel has no `spi-nand@0`, no `/dev/mtd*` (`/proc/mtd` has no
partitions), and `find_persist_mtd()` fails before any NAND controller or UBI
attach access. (`/dev/ubi_ctrl` is still created as a misc device by built-in
UBI even with no MTD partition; the hardware test verified no MTD/UBI attach.)
 The exact
unmodified `fitImage` bytes are still used as the FIT source for kernel and
ramdisk via U-Boot `bootm` FIT sub-image syntax:

```text
bootcmd=setenv bootargs c2a_no_ovl console=ttyS0,115200 root=/dev/initrd rootfstype=erofs ro; setenv bootdelay 0; setenv bootm_low 40000000; setenv bootm_size 02000000; setenv bootm_mapsize 02000000; setenv initrd_high 42000000; setenv fdt_high 42000000; setenv verify yes; bootm 0x42400000:kernel-1 0x42400000:ramdisk-1 0x40d00000
```

(`bootm <fit>:<kernel> <fit>:<ramdisk> <raw fdt addr>` is documented U-Boot
syntax; it verifies/loads exact `kernel-1`/`ramdisk-1` from the 12,403,115 B
`fitImage` with CRC32, and passes the test DTB at 0x40d00000. `[0x40d00000,
0x40d08120)` sits above zImage relocation end ~0x40bf05f8 and below uEnv at
0x40e00000. `bootargs` in this synthetic uEnv is explicit and non-empty, so
`catplay_ab_boot`'s empty-bootargs fallback is not involved; verify in the
running test that `/proc/cmdline` contains `c2a_no_ovl console=ttyS0,115200
root=/dev/initrd rootfstype=erofs ro` and that the DTB `/chosen/bootargs` did
not overwrite it. Also confirm source behavior: product `u-boot-main.config`
has `CONFIG_BOOTARGS=""`; `catplay_ab_boot` now treats NULL or empty `bootargs`
as unset and populates its default before bootm.)

Expected evidence of zero NAND I/O: kernel has no `/dev/mtd0..5` and
`/proc/mtd` has no partitions; no `spi-nand`/`sunxi-spi` probe for the NAND;
no `UBI_IOCATT`/UBIFS mount attempt; `boot_persist` reports mount failure/no
persist MTD then `c2a_no_ovl` tmpfs fallback (`PersistBacking::TemporaryTmpfs`);
recovery USB starts because admission requires verified flash. The test DTB itself is
generated offline and its hash/size is recorded in the test receipt; exact
`fitImage` (`e0ed1bd661e7414b649f001a48eb40d6599a3ef84ffd57072624c670f949fe03`) is read back from DRAM and its FIT CRC verified by
U-Boot. Note the new U-Boot proper `board_init()` guard will also set volatile
RTC GP2 and arm the 16 s WDT in this RAM test; account for it (the healthy
supervisor clears GP2 after 5 healthy samples; if testing hangs, WDT reset
enters installed Boot0 FEL path; verify GP2 state/readback during cleanup;
never write NAND).

Pinned inputs and readback checks:

- FEL helper SPL: `7555b3b7a1204218d4146ae15a4ee400ebf4adabfc488360e0e431110f7cae0d`
  (49,152 B, existing proven RAM helper initializes 64 MiB DDR, leaves
  `CPRAMv01` at `0x40f00000`, returns to ROM FEL).
- Exact U-Boot proper raw payload extracted from
  `uboot-proper-fit.itb`: SHA-256 `93b0b6d974fcd3c9cb870a62cf6666522538b9ea7b9a3ad07b129d32377e58ce`, 221,472
  B, load at `0x42000000` (`0x42000000..`), verified against the built FIT.
- Exact new `fitImage`: 12,403,115 B, SHA-256 `e0ed1bd661e7414b649f001a48eb40d6599a3ef84ffd57072624c670f949fe03`, load at
  **`0x42400000`** (spans `0x42400000..0x42fd41ab`, above U-Boot copy
  `0x42000000..0x42036108`, below FDT load 0x43000000; clear of kernel
  `0x40008000..0x40856b14`, zImage relocation `0x40856c00..0x40bf05f8`,
  relocated initrd/FDT below 0x42000000).
- Volatile `uEnv.txt` at `0x40e00000` (below 0x40f00000 handoff, above
  zImage relocation): content as above, exact length used in header.
- Test DTB (`board-v851se-yunlian-test-nonand.dtb`) at `0x40d00000`: derived
  from the FIT DTB with `/soc/spi@4025000` `status = "disabled"`; readback
  hash recorded; no other product DTB changes.
- Synthetic 96-byte FEL header written to volatile SRAM `0x20000` (not flash):
  magic at 0x04 = zeros (neither eGON.BT0 nor TOC0.GLH), offset 0x14 =
  `53 50 4c 03` (`SPL\x03`), 0x18 = le32(0x40e00000), 0x1c = le32(uEnv len),
  0x20=0, 0x24=le32(64) MiB, 0x28=0, rest zero; read back 0x20000 0x60.

Procedure (executed 2026-12-29):

1. Preflight offline hashes of helper SPL, raw proper, fitImage, test DTB,
   uEnv, synthetic header; record hashes. Confirm Stage-N1 running
   (`STATUS ... ncm=1 zero_nand=0`), take host/device leases in the real run,
   confirm read-only backup exists; this test writes no NAND.
2. From Stage-N1 COM4 send `REBOOT_FEL`; wait for `1f3a:efe8`; verify
   `xfel version` is `AWUSBFEX ID=0x00188600(V851/V853)`.
3. Upload helper SPL to `0x28000`, read back `0xc000` bytes and compare
   SHA-256 `7555b3b7…ae0d`; `xfel exec 0x28000`; wait ~1 s; re-check `xfel
   version`; read `0x40f00000 0x60` and verify CPRAMv01 64 MiB handoff
   record (`0x41525043` at +4, `0x3130764d` at +8, `0x034c5053` at +20,
   `0x40` at +36, zeros elsewhere).
4. Upload and hash-read-back:
   - `xfel write 0x40e00000 uEnv.txt` → read back exact length/hash;
   - `xfel write 0x40d00000 test.dtb` → read back size/hash;
   - `xfel write 0x20000 fel-header.bin` → read back `0x60`, compare;
   - `xfel write 0x42400000 fitImage` → read back all 12,403,115 B, compare
     SHA-256 `e0ed1bd661e7414b649f001a48eb40d6599a3ef84ffd57072624c670f949fe03`;
   - `xfel write 0x42000000 uboot-proper.bin` → read back
     221,472 B, compare SHA-256 `93b0b6d974fcd3c9cb870a62cf6666522538b9ea7b9a3ad07b129d32377e58ce`.
5. `xfel exec 0x42000000` once; do not retry automatically.
6. Observe with bounded timeout (no UART0): host polls USB for product
   recovery NCM gadget `0525:a4a1`; if present verify DHCP
   `192.168.51.100/24` from `.2`, TCP `192.168.51.2:19996`
   (`PRODUCTION_RECOVERY_OK`), or Dropbear SSH; record `/proc/cmdline`
   (must include `c2a_no_ovl` + expected bootargs), `dmesg`/`/proc/mtd`
   (must show NO `/dev/mtd*`/spi-nand/UBI attach), persisted-backing log
   (`TemporaryTmpfs`), kernel `7.2.13-c2a`, expected U-Boot/FIT boot.
   Absence of USB at timeout is FAIL (no serial console exists). Also verify
   exact fitImage readback hash and helper/proper hashes.
7. Recovery/cleanup: NAND was never written, so a physical power cycle (or
   prior S7/wake path) returns installed gp2only Boot0 -> Stage-N1. Verify
   COM4/NCM Stage-N1 `ncm=1 zero_nand=0`, mtd0/mtd2 hashes and all backup
   partition hashes unchanged (plus GP2 RTC state/readback as above). If any
   USB/lease cleanup needed, follow existing runner cleanup; no retries.

## 5. Read-only NAND backup status (captured 2026-12-29 UTC; DO NOT WRITE)

The current Stage-N1 read-only backup is **complete and verified** (capture
performed over USB NCM with only read-only `/dev/mtdXro` + read-only ioctls;
no write/erase/markbad/mount/UBI attach/module load/reboot; reported in #991
comment 5874):

- Location: `/archive/991-jlap/nand-backup-20261229/` on `jlap-build` (0700,
  37 files, private, outside Git; no raw/secure_storage bytes posted or
  committed). `MANIFEST.txt` SHA-256
  `7a64fe6b50ba08cb2a130387421557cc39aec0312a705c2bafaf30ad8834e637`;
  `SHA256SUMS` SHA-256
  `b359e3fad0de8ff7339daf89af8d2e56e5cb8846b5ab14fedf65522e0c1446b9`;
  `sha256sum -c` 37/37 OK.
- Raw main-area (each read twice, pass1==pass2, 138,412,032 B total across
  the six partitions): mtd0 `2042dd93…1819` (matches installed gp2only
  Boot0; 8 slots `daab83f9…23ebda`), mtd1 `32bf5d3b…83c8` (live FIT
  `0a20eacf…112d`), mtd2 `f5fb04aa…53ec` (matches historical hash; sensitive,
  never printed/copied off `jlap-build`), mtd3 `e0cf9ab7…ee6`, mtd4
  `1e5810ab…d339`, mtd5 `799522cd…0387` (95,420,416 B = 728 blocks).
- OOB (all 65,536 pages, 64 B/page, two passes identical; 8,388,608 B total):
  mtd0/mtd2 `2d864c0b…76bc`, mtd1 `1bffa7ef…16b0`, mtd3/mtd4
  `043e238a…589f`, mtd5 `f68a45f2…73cd`.
- Bad-block map: full per-partition maps in
  `metadata/badblock-map-mtd{0..5}.txt`, cross-checked against OOB first-page
  markers. mtd0..mtd4 have 0 bad blocks; mtd5 has exactly one bad block:
  **local block 676 (0-based of 728), byte offset 0x5480000 within mtd5 =
  chip-global block 972 of 0..1023, chip byte offset 0x7980000**, OOB marker
  `00 00`. (Historical “bad block 676” note is chip-global for another
  event; the live map above is authoritative.)
- ECC status: before all partitions corrected_bits=0/ecc_failures=0; after
  reads mtd4 corrected_bits=1 (single-bit corrected; both passes identical),
  all others 0, ecc_failures=0 everywhere; bad-block count unchanged.
- Contents/limits: main data + 64 B/page OOB + bad-block map captured; hidden
  on-die ECC parity/syndrome bytes and raw-ECC-bypass mode were not exposed;
  UBI attach/volume extraction/restore test were not performed. The captured
  raw+OOB+map is sufficient to restore current logical content of all six
  partitions on the same chip/geometry (ECC regenerated on write), not a
  bit-for-bit physical ECC replica. Secure_storage raw dump stays only in the
  0700 directory.
- Restore status: offline restore plan/modes are in section 3; **no restore
  was executed** on hardware (the authorized tests were RAM-only; Stage-N1
  was restored by reboot). The older 2026-11-26 factory backup
  `add074a8…2344` remains absent/unreachable (section 3 item 3). Current
  post-test mtd5 raw drift vs this earlier backup is noted in section 6.

### Missing/required tools for live execution

- `xfel` is present on `jlap-build` at
  `/home/fowl/cedrus-835-compile/xfel-pinned/xfel` (v1.4.0, source commit
  `445e8ae…`, SHA-256 `bfd0b9ba…bd12`), and was used for the RAM-only hardware
  validation; helper/proper/FIT/test DTB artifacts were built/staged and
  hash-verified in `/home/fowl/v851se-991-bench/out-review1536/`.
- The static ARMv7 `v851se_mtd_ubi_tool` and rebuilt
  `stage-n1-ram-flasher.fit` are now built and staged in
  `/home/fowl/v851se-991-build/artifacts/991-f570421ec25fd968bd78e110e10161b15d15b5d6/` (section 3) with hashes; `flasher/board-ram-flasher.dtb`
  labels mtd5 `persist`.
- A reviewed host transfer/runner for the live hardware flow is still outside
  Git; only specification/offline harnesses are provided. No new shell
  scripts were added; new host tooling is Rust (`v851se-write-set`), and the
  existing target C writer was extended and rebuilt.


## 6. Hardware validation receipts (historical baseline, 2026-12-29 UTC, sealed dongle, case closed)

Authorized recoverable RAM-only tests were executed on `jlap-build` against
the exact 50373220 build (device `:v851se-stock-usb`, host `:jlap-build`; no
`usb:*` resource exists in Orch, device lease is the dongle/USB lease). No
flash/erase/NAND/UBI write command, release, upstream post or GitHub Actions
was performed; no keys or private firmware were printed/committed. No UART0.

Evidence directory:
`/home/fowl/v851se-991-bench/out-review1536/` (0700; logs and hashes; also
`SHA256SUMS`-style evidence summary). Pinned `xfel` software exit verified
(`xfel version` `AWUSBFEX ID=0x00188600(V851/V853)`, `xfel reset` rc=0).
Test inputs: helper SPL `7555b3b7…ae0d` (49,152 B), U-Boot proper
`93b0b6d9…58ce` (221,472 B), U-Boot proper FIT `f8f96c74…d8ab` (222,230 B),
`fitImage` `e0ed1bd6…fe03` (12,403,115 B, end `0x42fd41ab`), test DTB
`19892632…65a0` (20,644 B, `/soc/spi@4025000` `status="disabled"`), uEnv
`b96e2a08…6e4f` (332 B), synthetic 96 B FEL header `52cae5e7…206d`.
Every xfel write was read back and SHA-256 matched before `xfel exec`.

### (a) GP2 marker + watchdog expiry -> installed gp2only Boot0 FEL: PASS

A static helper set `RTC GP2 (0x07090108)=0x5aa5a55a` from Stage-N1 (readback
`0x5aa5a55a`; prior value `0x00000001`), opened `/dev/watchdog0`, sent no
feeds, and slept. Serial disconnected at **T+16.012 s**; host observed USB
`1f3a:efe8` **17.9397 s** after helper start. `xfel reset` (rc=0) exited FEL
back to Stage-N1 (`1d6b:0104`, PING/STATUS `ncm=1 zero_nand=0`). This proves
the installed `gp2only` Boot0 consumes RTC GP2 after a raw sun20i WDT reset
and comes up as `1f3a:efe8`. No physical replug was needed.

### (b) RAM-only chain-load with exact new U-Boot proper + fitImage: PASS

- `REBOOT_FEL` entered `1f3a:efe8`; helper SPL upload/readback, `exec`, and
  `CPRAMv01` record at `0x40f00000` verified; uEnv/test DTB/header/fitImage/
  proper uploads and full readbacks matched all hashes above; `xfel exec
  0x42000000` once.
- Host observed recovery gadget `0525:a4a1` **4.000 s** after `xfel exec`
  (FEL disappeared at +2.513 s); DHCP gave `192.168.51.100/24` on
  `enx020000000001` from device `.2`; SSH root uid=0 worked; kernel
  `7.2.13-c2a`; `/proc/cmdline` exactly
  `c2a_no_ovl console=ttyS0,115200 root=/dev/initrd rootfstype=erofs ro`.
- DTB `/chosen/bootargs` matched; `/sys/firmware/devicetree/base/soc/spi@4025000/status`
  = `disabled`; `/proc/mtd` had no partition entries; `/dev/mtd*` absent;
  no `spi-nand`/`sunxi-spi` probe; no UBI attach; `/persist` mounted as
  tmpfs and dmesg showed `persist MTD partition not found`, `TemporaryTmpfs`,
  and `Boot flow ended ... recovery: Verified`; `Unused` `/dev/ubi_ctrl`
  misc node existed but no MTD device existed to attach. GP2 read back
  `0x00000000` after the supervisor clear.
- Measured timing (exact dmesg/property values):
  - U-Boot `/chosen/c2a,wdt-arm-to-prep-us` = `0001211000` = **1,211,000 us**
    (arming to `board_prep_linux`);
  - kernel `sunxi-wdt ... Watchdog enabled` at **0.059355 s**;
  - kernel `[watchdog] First feed sent` at **1.273622 s**;
  - kernel `[fel] cleared RTC GP2 FEL guard after 5 healthy supervisor samples`
    at **7.327547 s**.
  - Derived (sum of U-Boot property + kernel timestamp; handoff tail not
    separately timestamped; host total residual 0.382 s bounds that tail):
    arm->probe **1.270355 s** (conservative <= **1.652 s**);
    probe->first-feed **1.214267 s**;
    arm->first-feed **2.484622 s** (conservative <= **2.867 s**, margin
    **>13.1 s** against 16 s; direct margin 13.515 s);
    arm->GP2 clear **8.538547 s**. All 16 s watchdog windows have wide margin.
- 12.4 MiB NAND read-only measurement on Stage-N1 (`/dev/mtd3ro`, no writes):
  95×128 KiB (12,451,840 B) in **5.48 s** (~2.17 MiB/s); 3033×4 KiB
  (12,423,168 B) in **5.13 s** (~2.31 MiB/s). For 128 KiB chunks armed/kicked
  per chunk in patch 0067 that is ~54–58 ms/chunk (~250× margin per chunk).

### (c) Restore clean Stage-N1 and verification: PASS (with raw-mtd5 note)

After SSH reboot from the RAM-loaded product image, installed NAND Stage-N1
came back: USB `1d6b:0104`, serial PING/STATUS `ncm=1 zero_nand=0`,
`/proc/cmdline = rdinit=/init console=ttyGS0,115200`, UDC configured, usb0
`10.42.0.2/24`, wlan0 `192.168.50.1/24`, `/tmp` empty, no test processes.
Read-only hashes after tests: mtd0 `2042dd93…1819`, mtd1 `32bf5d3b…83c8`,
mtd2 `f5fb04aa…53ec`, mtd3 `e0cf9ab7…ee6`, mtd4 `1e5810ab…d339` all exactly
match `/archive/991-jlap/nand-backup-20261229/`. Current raw mtd5 differed
from that earlier backup: the saved chunk hashes in
`out-review1536/mtd5_device_chunks.txt` vs `mtd5_expected_chunks.txt` show
all three chunks (`0..240`, `240..480`, `480..728`) differ. The earlier
unsupported bisect wording (a claimed start PEB plus matching earlier
bytes/chunks) had no saved receipt and is withdrawn. No mtd5/UBI write command or
flash/erase operation was issued by this task's tests or tools. Stage-N1
itself mounts UBI/UBIFS rw (`/mnt/persist`) on every boot, and PR #947
booted Stage-N1 after the backup was captured, so this drift may predate
this task; no pre-test mtd5 raw hash was captured. The fresh flasher-captured
dual-pass backup in §7 is now the authoritative pre-flash mtd5 reference.
Per the no-write constraint, no restore write was attempted.

## 7. Flash-audit 5899 closure implementation and exact-head receipts (historical baseline, 2026-12-29 UTC)

Historical receipts below are for code head `0b6e7cdd` (baseline
`fitImage` `e0ed1bd6…fe03`). The final rev/4 replacement build, write set and
hardware validation are in §0, §1, §3 and §9.

This section closes the blocking findings in issue #991 comment 5899 on the
new branch/PR from `f7dbb40f` (code commit `0b6e7cdd`, final docs/tool head
recorded in the artifact manifest). No flash/erase/NAND/UBI write command,
release, upstream post, GitHub Actions or self-merge was performed. No keys
or private firmware were printed/committed; `mtd2` raw data stays only in the
0700 archive on `jlap-build`.

### Exact-head build and artifacts

- Source layer: 665 tracked `meta-*` files from code commit `0b6e7cdd`
  (base `f7dbb40f` plus the `0067` U-Boot patch change) + the two reviewed
  gitignored app bundles = 667 layer files (plus 4 pycache). The later
  `a479c3ed`/docs commits touch only `tools/`/docs, not `meta-*`.
- Real BitBake command (same as §1; `BB_NO_NETWORK=1`,
  `BB_FETCH_PREMIRRORONLY=1`, `C2A_CARGO_OFFLINE=1`, `C2A_CARGO_JOBS=2`):
  `bitbake c2a-system-bundle virtual/bootloader virtual/dtb` in
  `/home/fowl/v851se-991-build/build-940`.
- Code commit `0b6e7cdd` full build: log
  `/home/fowl/v851se-991-build/logs/build-0b6e7cdd-full-20261228T191521Z.log`,
  SHA-256 `034a74f81f85424ea8bb82ce9b5a9f27e94f8637e07c13818f211cf0ed1277e3`,
  rc=0, 3,670 attempted / 3,632 not rerun, all succeeded, 2 warnings, 0
  errors. AppArmor userns `1 -> 0` at 2026-12-28T19:15:21Z, restored and
  verified `1` at 19:19:51Z (entries in `logs/userns-restore.log`; live
  readback `1`). Final docs/tool head cached BitBake receipt is recorded in
  `/home/fowl/v851se-991-build/artifacts/991-f570421ec25fd968bd78e110e10161b15d15b5d6/MANIFEST.txt`.
- Exact code build artifact dir:
  `/home/fowl/v851se-991-build/artifacts/991-0b6e7cdd/`.
  - `write-set/uboot-proper-fit.itb` 222,190 B
    `3ba0c63177d6558a912ec5104fab3ec17d21d20702473d00822c0a7166262a77`
    (wraps `proof/u-boot-proper.bin` 221,432 B
    `fec9914aa7ff9cdb9614fa6f51540932f3662bbe5a31b432766293822f629cbd`).
  - `write-set/fitImage` 12,403,115 B
    `e0ed1bd6…fe03`; `write-set/persist.ubi` 2,097,152 B `19cda7aa…ae95`;
    built SPL `db89445a…dab7` still not written; installed Boot0 recovery
    copy `2042dd93…1819`.
  - `proof/write-set-verify.json` regenerated by `v851se-write-set verify`
    with the new proper/FIT, `ok=true`.
  - `flasher/stage-n1-ram-flasher.fit` 8,607,156 B
    `4b28ee9d5f7f6262cb5c1a26e2f0ee8a494b2cf47d9a64ecf641bec916e0d7c6`,
    `flasher/board-ram-flasher.dtb` 20,542 B `a08ac1c7…14b5`,
    `flasher/helper-spl.bin` 49,152 B `7555b3b7…ae0d`.
  - `tools/v851se_mtd_ubi_tool` 19,480 B
    `a9fb1f4ba83032eab1a86540f694eedb63123d8d391ee029914494365f35854c`;
    `tools/v851se-usb-ram-test` `b766f929…bd1dd` (pinned launcher);
    `tools/v851se-write-set` `85345b3d…89ac1c`.

### Item 1 — runnable mtd5 restore on 64 MiB dongle: PASS (offline)

- `v851se_mtd_ubi_tool` adds `--input-offset`, `--input-size`, stdin `--input -`
  and `--preflight ... [OFFSET SIZE]`; preserve mode processes sequential
  chunks, skips bad blocks at exact physical indices, discards bad-block input
  bytes, and verifies each written block immediately.
- Offline host unit tests (`target-mtd-tool/build.sh`): **1,021 checks
  pass**, including `test_write_preserve_slice_mtd5_bad676`,
  `test_write_preserve_slice_stdin`, `test_write_preserve_slice_preflight`,
  refusal vector tests, and `test_write_preserve_mtd5_full_bad676` (full
  95,420,416 B synthetic raw mtd5 restore: 727 good blocks written/verified
  byte-identical to input, local 676 / global 972 untouched, 727 erases, 0
  shifts). Host simulator enforces kernel-like MEMGOOD/BAD and readback.
- Live flasher evidence for the 64 MiB constraint: `/tmp` rootfs tmpfs is
  19,844 KiB (`03-flasher-live-env.txt`), 5,140 KiB free with the staged
  write-set inputs, proving the 91 MiB full file cannot be placed there; the
  slice/streaming writer path resolves this. Restore remains specified, not
  executed on hardware (no NAND writes authorized in this task).

### Item 2 — pinned jlap-build RAM-flasher launch + read-only live tests + fresh backup: PASS

- Pinned launch procedure: Rust `v851se-usb-ram-test flasher-boot` in
  `tools/v851se-usb-ram-test/src/main.rs` (verified xfel
  `bfd0b9ba…bd12`, helper `7555b3b7…ae0d`, proper `fec9914a…9cbd`, flasher
  FIT `4b28ee9d…d7c6`; generates uEnv `4aa2dc93…f807` 234 B and FEL header
  `fac565a3…458d` 96 B; verifies every upload readback and CPRAMv01).
  Existing WSL/PS1 scripts updated to the actual proper `u-boot-proper.bin`
  hash `fec9914a…9cbd` and flasher FIT `4b28ee9d…d7c6` (no stale
  `c96ff38f`/`61e52760` pin remains in the ram-flasher runners).
- Executed on the sealed dongle, RAM-only, under leases `L-4337-xz7r2g`
  (device) and `L-4338-x93290` (host), both released after verified stopped:
  flasher boot log `/home/fowl/v851se-991-bench/out-flashaudit-a479c3ed/01-flasher-boot.log`
  (sha256 `8439210e…b9e9`), `FLASHER_ARTIFACTS_OK`, all readbacks OK,
  `FLASHER_BOOT_DISPATCHED`. Flasher PID1 kept `/dev/watchdog0` fed while
  healthy (uptime 127–250 s observed across the session; WDT active), and
  `/proc/mounts` had no UBI/UBIFS or `/mnt/persist` mount (`mtd5` label
  `persist`), with `/dev/ubi_ctrl` unused.
- Live read-only commands run against the inventory (exact outputs in
  `out-flashaudit-a479c3ed/04-live-list-mtd.json`,
  `05-preflight-sh.txt`, `05-dryrun-mtd{1,3,4,5}.txt`):
  - `--list-mtd`: all six partitions, mtd5 `persist` size 95,420,416,
    `bad_blocks:[676]` (global 972), RC=0.
  - `--preflight` for all four write-plan targets: `status:"ok"`, RC=0;
    mtd5 `bad_skipped:1`, `trailing_erase_blocks:711`.
  - `--dry-run` for mtd1, mtd3, mtd4, mtd5: each `status:"ok"`,
    `dry_run:true`, RC=0, zero writes/erases/opens for write (tool read-only
    preflight/dry-run design).
- Fresh read-only backup: `/archive/991-jlap/nand-backup-20261228T1925Z-flasher/`
  (0700, dual-pass pass1==pass2, raw main area only, no OOB; `MANIFEST.txt`
  `SHA256SUMS` verified 25/25 OK; metadata includes status/WDT/env/mounts/
  mtd/list-mtd/preflight/dry-runs). Hashes: mtd0 `2042dd93…1819`, mtd1
  `32bf5d3b…83c8`, mtd2 `f5fb04aa…53ec`, mtd3 `e0cf9ab7…ee6`, mtd4
  `1e5810ab…d339`, mtd5 `96fd60a8eabff1583041c3032d04f46567790d1be796cf260cb83e5e2d13abfa`
  (95,420,416 B; earlier 20261229 backup was `799522cd…0387` captured with
  UBI rw; both are preserved). No NAND write/erase/flash occurred.
- Cleanup: `REBOOT_FEL` -> `1f3a:efe8`, xfel reset rc=0, installed Stage-N1
  restored: PING `PONG ... ncm=1`, STATUS `ncm=1 zero_nand=0`, UDC configured,
  usb0 `10.42.0.2/24`, wlan0 `192.168.50.1/24`, `/tmp` empty, processes
  clean, mtd0..mtd4 read-only hashes match backup; host temporary `10.42.0.1/24`
  removed, default route via eno1, ModemManager restarted, AppArmor userns 1.

### Item 3 — regenerated flash-plan with valid paths/live inventory: PASS

See §3: `flash-plan.json` SHA-256 `b819c4a0…7c2fbc` (991-0b6e7cdd), source
paths all exist under `artifacts/991-0b6e7cdd/write-set/`, bad blocks `[972]`
from live inventory (mtd5 local 676), mtd5 device name `persist`, preflight
and dry-runs passed live. The unsupported PEB-128 statement in §6(c) is
withdrawn (all three saved chunk hashes show drift; no bisect receipt).

### Item 4 — docs state factory-stock backup absent and list never-run hardware: PASS

See §0 and §3 item 3: factory-stock backup `add074a8…2344` is explicitly
absent on `jlap-build` (`devLaptop` unreachable); §0 lists what has never run
on hardware. This does not claim factory-level restore is available.

### Item 5 — U-Boot `cmd/mtd.c` bad-block offset verification/fix: PASS

`cmd/mtd.c:do_mtd_io` advances `off` past bad blocks and compacts good data
into the destination buffer but returns no physical offset. The previous
`0067` shell chunk loop (`off += chunk`) was therefore wrong for bad blocks
inside/boundary chunks. Fixed to direct MTD API (`mtd_probe_devices`,
`get_mtd_device_nm`, `mtd_block_isbad`, `mtd_read_oob`, `map_sysmem`) with
true physical offsets, compacted destination, chunked WDT re-arm, bounds and
cleanup. Host `tools/v851se-ab-boot-test/run_test.py` passes 14/14 A/B
helper cases and 8/8 new read-loop cases. Exact-head U-Boot proper/FIT built
and host-verified (`fec9914a…9cbd`/`3ba0c631…2a77`); cold NAND boot still
not hardware-run.

### Item 6 — normal CarPlay path with RAM-backed MTD `persist`: PASS (test-only PHRAM variant; production unchanged)

Initially recorded as FAIL/blocked because the exact production kernel has
`CONFIG_MTD_MTDRAM`, `CONFIG_MTD_PHRAM`, `CONFIG_MTD_SLRAM` and
`CONFIG_MTD_BLOCK2MTD` unset and no RAM-backed MTD module. Closed on the
sealed dongle with a **test-only** PHRAM kernel/FIT variant and RAM-only boot,
without weakening NAND guards or changing the production image. See §8 for
the full build, layout, hardware evidence and per-item results. The exact
production `fitImage` remains `e0ed1bd6…fe03` and the write set unchanged,
confirmed by a real off-by-default BitBake rebuild (§8.1).

## 8. Item 6 closure — historical run6 test-only PHRAM validation (2026-12-29 UTC; superseded by §9)

Historical run6 evidence below used code head `e31427d5`/`5f20cd76`, test
kernel `f3883937…4f8e`, test FIT `ce26b83d…a296` and baseline product
`fitImage` `e0ed1bd6…fe03`. It is retained for history only; rev/4 final test
inputs and results are in §9.

Test-only kernel/FIT variant and RAM-only boot on the sealed dongle; no NAND
write, erase or flash was performed. Production `fitImage`, U-Boot and write
set are unchanged and byte-identical to the baseline artifacts. Code/tool
commit: `e31427d534cc22db96a089b03c076991d0dc1583` (includes
`meta-sunxi/recipes-kernel/linux-sunxi/linux-sunxi_git.bb`, the
`test-phram/` fragment/patch, and Rust `v851se-usb-ram-test` changes).
Evidence directory (0700 on `jlap-build`):
`/home/fowl/v851se-991-bench/out-phram-test/` (logs, launch6 readbacks,
device captures, receipts). No private keys/MFi secrets were copied or
printed.

### 8.1 Off-by-default production invariance (real BitBake)

- The kernel recipe keeps the exact baseline `FILESEXTRAPATHS` and `SRC_URI`
  variable values in production (`CATPLAY_TEST_PHRAM ??= "0"`); all test-only
  metadata mutation is inside a `python __anonymous()` function gated on
  `CATPLAY_TEST_PHRAM=1`, so production task hashes are unchanged (verified
  by diffsig/rebuild; an earlier inline-`${@}` version changed the production
  task hash despite identical expanded values and was replaced before final
  receipts).
- Real off-by-default production BitBake: `source config/env.sh; cd
  build-940; unset CATPLAY_TEST_PHRAM; bitbake c2a-system-bundle
  virtual/bootloader virtual/dtb`, log
  `/home/fowl/v851se-991-bench/out-phram-test/build-production-final2-20261228T213529Z.log`
  (SHA-256 `2c0297da…5fdf`), rc=0, 3,670 attempted / 3,636 did not rerun
  (34 reran), 50 warnings, 0 errors. Logged SET/RESTORE in
  `/home/fowl/v851se-991-build/logs/userns-restore.log` at
  `2026-12-28T21:35:29Z`→`21:36:22Z`; live readback
  `kernel.apparmor_restrict_unprivileged_userns=1`. Receipt:
  `out-phram-test/build-production-final2-receipt.txt` (SHA-256
  `6a807de3…227a`).
  - Deployed `fitImage` and artifact `write-set/fitImage` both exactly
    `e0ed1bd661e7414b649f001a48eb40d6599a3ef84ffd57072624c670f949fe03`
    (12,403,115 B).
  - `write-set/persist.ubi` unchanged `19cda7aa…ae95`;
    artifact `SHA256SUMS` unchanged `707f3c80…d9d8`.
  - Production kernel `.config` has `# CONFIG_MTD_PHRAM is not set`
    (`KERNEL_CFG_PHRAM=0`); the test patch/fragment are not applied or
    shipped.
- Real test-variant BitBake build: log
  `out-phram-test/build-test-phram2.log` (SHA-256 `3e8caaf5…61c8`) built
  test kernel `test-phram-kernel.bin` (SHA-256 `f3883937…4f8e`) with
  `CONFIG_MTD_PHRAM=y` plus `test-phram-geometry.patch`
  (`writesize=writebufsize=2048`). After moving the gate into anonymous
  Python, `out-phram-test/test-enable-parse-check.txt` confirms the committed
  recipe with `CATPLAY_TEST_PHRAM=1` still adds `test-phram` to
  `FILESEXTRAPATHS`, `file://test-phram-geometry.patch` to `SRC_URI`, and
  `CONFIG_MTD_PHRAM=y` to `C2A_KERNEL_EXTRA_CONFIG` (production parse has
  none of these).
- Rust tool: `phram-dtb`, `phram-fit`, `phram-boot` in
  `tools/v851se-usb-ram-test/src/main.rs`; `cargo test --offline` and
  `cargo clippy --offline --bin v851se-usb-ram-test` pass. No shell helper
  was added.

### 8.2 Test FIT/DTB and RAM layout

- Test FIT `test-phram2-fitImage` `ce26b83d…a296` (12,403,891 B) was
  assembled by `phram-fit` from the test kernel, unmodified product DTB
  `f3cf76e0…afa6`, and the production EROFS ramdisk (extracted
  `production-ramdisk.erofs`).
- Test DTB `test-phram4.dtb` `25fa2dba…f72b` (20,831 B) from `phram-dtb`:
  `/soc/spi@4025000` `status="disabled"`, `reserved-memory` `no-map`
  `0x40c40000..0x41800000`, bootargs
  `console=ttyS0,115200 root=/dev/initrd rootfstype=erofs ro
  phram.phram=persist,0x40c40000,0xbc0000,0x20000` (no `c2a_no_ovl`).
- PHRAM region `0x40c40000..0x41800000` = 94 × 128 KiB PEBs (11.75 MiB,
  `0xbc0000`); padded `persist.ubi` = raw production `persist.ubi`
  `19cda7aa…ae95` + `0xFF` tail, SHA-256 `85013ce7…6597`, uploaded at
  `0x40c40000` with full readback.
- FIT uploaded at production-proven `0x42400000..0x42fd44b3`; test DTB at
  `0x41900000`, uEnv at `0x41a00000`, U-Boot proper at `0x42000000`.
  `initrd_high=fdt_high=0x43c00000` relocates initrd/FDT above the FIT just
  below the relocated-U-Boot LMB reserve (~`0x43c84000`). PHRAM starts above
  the ARM zImage decompression/self-relocation footprint
  (`~0x40008000..~0x40bf4000`); earlier attempts at FIT `0x42c00000` (FIT
  overlapped its FDT load address `0x43000000`) and PHRAM `0x40980000`
  (overlapped the relocated zImage workspace) were rejected by bootm/UBI
  testing and are not used in the final run.
- Launch `out-phram-test/09-phram-boot-run6.log` records all upload readback
  SHA-256 matches and `FEL_HANDOFF_OK CPRAMv01`; `launch6/` holds `rb-*`.

### 8.3 Hardware results — normal path (run6, RAM-only)

Host/target: sealed dongle `device:v851se-stock-usb`; host `jlap-build`;
host Wi-Fi `device:jlap-wlp2s0`; leases held and released after verified
stop.

- **NAND untouched / SPI0 disabled / only RAM MTD:** `/proc/mtd` has exactly
  `mtd0: 00bc0000 00020000 "persist"` (`type=ram`, `writesize=2048`,
  `size=12320768`); `/sys/bus/spi/devices` is empty; DTB
  `/proc/device-tree/soc/spi@4025000/status` = `disabled`; no SPI-NAND
  probe/driver in dmesg; no NAND write/erase/flash command was issued.
  Evidence `10-run6-state.txt`, `10-run6-dmesg.txt`, `12-run6-identity-mfi-wdt.txt`.
- **UBI attach + autoresize:** dmesg shows `ubi0: volume 0 ("persist")
  re-sized from 14 to 90 LEBs`, `attached mtd0 (name "persist", size 11
  MiB)`, PEB 131072 / LEB 126976, min./max. I/O 2048/2048, VID header offset
  2048, `good PEBs: 94, bad PEBs: 0, corrupted PEBs: 0`, `available PEBs: 0,
  total reserved PEBs: 94`. Capacity limit: the RAM MTD is only 94 PEBs
  (11.75 MiB) versus production NAND `mtd5` 95,420,416 B / 91 MiB (UBIFS
  max 728 LEBs); 94 PEBs is near the minimum that still fits the production
  8 MiB UBIFS journal (72 LEBs), leaving 79 main LEBs / 10,031,104 B FS size
  and no spare PEBs. This matches the production `persist.ubi` layout but
  represents a tight RAM capacity, not the full NAND partition capacity.
- **persist mount:** `/dev/ubi0_0 /persist ubifs rw,...` and
  `/dev/ubi0_0 /var/lib/bluetooth ubifs rw,...`; dmesg `UBIFS: mounted UBI
  device 0, volume 0, name "persist"`, `[boot] Finished persist mount
  ("ubifs")`, `[boot] /persist backing verified: expected flash volume`,
  `[boot] Bluetooth storage verified persistent ...`. `df`: 8.1M size,
  32K used.
- **g_iphone + catplay_c2a:** modules `g_iphone`, `iap2_scan`, `iap2_usb_bulk`,
  `iap2_hid`, `iap2_char` live; dmesg `iPhone: ... ready`,
  `iPhone: status -> enabled`; host `lsusb` enumerated Apple `05ac:12a8`
  (Apple Inc. iPhone, 4 configurations/PTP) `11-run6-usb-host.txt`;
  `catplay_c2a` PID 64 (`16464` VSZ) running from boot; `catplay.log`
  shows `Started`, `GadgetManager output configured`, `ReceivedEnable`
  (`11-run6-device-logs.txt`).
- **MFi on i2c0:0x10:** `/sys/bus/i2c/devices/i2c-0` = `i2c-gpio` adapter;
  `/dev/i2c-0` open as `/proc/64/fd/9`; `catplay.log`:
  `Performing MFi self-test`, `MFI booted cert size = 908`, `Starting MFI
  server on 127.0.0.1:9000`, `MFI server is now running in background`;
  no i2c/MFi error in dmesg (`12-run6-identity-mfi-wdt.txt`).
- **hostapd AP + AP-side SSH:** host `wlp2s0` associated to `C2A_AP`,
  5180 MHz (ch 36), -40 dBm, DHCP `192.168.50.100/24`; ping `192.168.50.2`
  0% loss; SSH root `uid=0` succeeded; `ps` shows hostapd PID 91 (`-B -K
  /etc/hostapd.conf`), udhcpd PID 83, wlan0 UP; `dmesg` `wlan0: AP started:
  ... channel=5180`, hostapd started 4.078 s. Evidence
  `11-run6-ap-ssh.txt`, `10-run6-dmesg.txt`.
- **Web UI :8080:** from AP side `GET /` → `200`, 39,750 B (Device
  Console HTML); `GET /props` → `200`,
  `[{"name":"ssh_enabled","value":"true","type":"bool"}]`;
  `GET /api/v1/status` → `503 {"error":"unavailable"}` (expected: no
  status-v1 snapshot producer in this image); `/api/v1/health` → 404.
  Evidence `11-run6-web.txt`.
- **Watchdog + fel_guard + hang recovery:** dmesg
  `sunxi-wdt ... Watchdog enabled (timeout=16 sec, nowayout=1)`,
  `[watchdog] Opened /dev/watchdog0; starting supervisor`,
  `[watchdog] First feed sent` (1.266 s), PID 43 fd 3 → `/dev/watchdog0`;
  `[fel] cleared RTC GP2 FEL guard after 5 healthy supervisor samples`
  (8.402 s, after five 1 s health samples). Cheap hang-recovery test:
  `kill -STOP 43` at `2026-12-28T21:37:09Z`; USB iPhone disappeared by
  `21:37:26Z` (~17 s WDT expiry); device returned as clean NAND Stage-N1
  `1d6b:0104` at `21:37:34Z` with no FEL trap (GP2 had been cleared).
  Stage-N1 `STATUS`: `udc=musb-hdrc.2.auto udc_state=configured ncm=1
  zero_nand=0`; `/proc/cmdline = rdinit=/init console=ttyGS0,115200`; all
  mtd0..mtd5 partitions present; `/tmp` empty; no test processes. Evidence
  `13-run6-hang-recovery.txt`, `14-stage-n1-restored.txt`.
- **Memory headroom:** `free` shows total 36036 kB, used 12444 kB, free
  12444 kB, available 16924 kB; `/proc/meminfo` MemFree 12368 kB,
  MemAvailable 16848 kB, CmaTotal 16384 kB, CmaFree 7392 kB; kernel boot
  `Memory: 18796K/65536K available ... 29740K reserved, 16384K
  cma-reserved`; PHRAM reserves 12032 KiB (`0x40c40000..0x417fffff`). No
  OOM; ~16.5 MiB available with all services up (tighter than NAND boot due
  to 11.75 MiB PHRAM reservation).
- **Boot timing:** kernel dmesg: phram persist registered 0.057 s; UBI
  attached 1.309 s; UBIFS persist mount finished 1.452 s; g_iphone gadget
  ready 1.750 s; hostapd started 4.078 s; Web UI listening 4.212 s; GP2
  clear 8.402 s; wlan0 AP started 9.688 s. Host FEL upload + readback
  verification (helper, FIT, persist, proper, etc.) took ~91 s
  (`launch6` uEnv/header mtime 08:15:33.876 +1100 → rb-proper 08:17:04.875
  +1100) before `xfel exec` dispatch.
- **Bluetooth on the pre-rev3 run6 image (historical limitation, fixed in
  rev/3):** `hci_uart`/`btrtl` modules loaded and `hci0` created under
  `serial0-0`, but `Bluetooth: hci0: Opcode 0x0c03 failed: -110` (controller
  default 1.5 Mbaud vs host 115200) and `bluetoothd` could not connect to
  D-Bus because `/etc/init.d/dbus-1` failed closed at
  `/usr/sbin/c2a-device-identity check-dbus` on the minimal factory
  `persist.ubi` with no enrolled identity. Rev/3 closes both blockers (DTS
  `c2a,uart_baud = <115200>`/`c2a,uart_flowctrl = <1>` and verified-fresh
  first-boot identity enrollment before early D-Bus); the exact rev/3/rev/4
  hardware validation is in §9. Run6 itself made no NAND write.

### 8.4 Cleanup and receipt status

- DUT left in clean NAND Stage-N1 (`1d6b:0104`, `zero_nand=0`, `/tmp`
  empty, no test processes); host `wlp2s0` down and temporary NM Wi-Fi
  profile deleted; no static NCM IP; default route via `eno1`; ModemManager
  active; AppArmor userns live value `1`; no build/xfel client processes;
  leases `device:v851se-stock-usb` (`L-4341-80j4g7`),
  `host:jlap-build` (`L-4342-rj1dd1`) and `device:jlap-wlp2s0`
  (`L-4346-wy464e`) released after verified stop.
- Historical baseline result: run6 did not change production `fitImage`/write
  set (`e0ed1bd6…fe03`/`19cda7aa…ae95`). Rev/3 final production hashes and
  its own PHRAM run are in §9; test artifacts live only under
  `out-phram-test/` and are not installed in the production image.

## 9. Rev/4 final production build and hardware validation (2026-12-29 UTC)

Code/tool head: `f570421ec25fd968bd78e110e10161b15d15b5d6` (final docs-only
commit follows on the same branch; it does not change `meta-*` or tools).
Artifact directory:
`/home/fowl/v851se-991-build/artifacts/991-f570421ec25fd968bd78e110e10161b15d15b5d6/`
with `MANIFEST.txt`, root `SHA256SUMS`, and proof summaries
`proof/item6-phram-evidence.txt` and `proof/rev4-preflight-evidence.txt`.
No NAND write/erase/flash was performed by any rev/4 validation.

### 9.1 Final production build (off by default)

- Real BitBake command (§1) on the exact code/tool tree returned rc=0:
  log `/home/fowl/v851se-991-bench/out-phram-test/build-production-rev4-final-20261228T233004Z.log`
  SHA-256 `27173b341f96b2fdbd0f52e7251623a9618f98e05b1b565c063f4b476dc9676a`,
  3,670 attempted / 3,566 not rerun, 42 warnings, 0 errors; receipt
  `.../build-production-rev4-final-20261228T233004Z-receipt.txt`.
- AppArmor userns `1->0` at 23:30:04Z, restored/verified `1` by 23:45:24Z
  (`POST_USERN=1`). Production kernel config:
  `# CONFIG_MTD_PHRAM is not set` (`KERNEL_CFG_PHRAM_SET=0`,
  `KERNEL_CFG_PHRAM_UNSET=1`).
- Final write set and proofs: `fitImage` 12,636,659 B
  `21dd09c6ddbc4077a5394c8d7f9b3bc55375a748c17d47a1411e4fbd6fee71fc`;
  `persist.ubi` 2,097,152 B
  `69af1a9186dd47c38b3206d34a83189aee2881a62eae406c451e8a2a78096986`;
  `uboot-proper-fit.itb` 222,190 B
  `cb3dc95359401ce6333e6098af69f2cd80f57a4e65eaa29eb155aa24166db461`
  (raw proper 221,432 B
  `7cde14ea4d130cc5d16669bd3d9feae473710665121c8a6c188f064cdc7263f1`);
  initrd 8,896,512 B
  `22b24b394e5f5259e3aff44a5b7fc6af7bf699ab23a9070af716401749f1b283`;
  `proof/write-set-verify.json` `ok=true` SHA-256
  `ff5122a3fc6f397156b1f379179a300a86f69cf987ddc8b4a384a3c9c4e0e406`;
  `flash-plan.json` `ok=true` SHA-256
  `a20b9fcea0bec7a3f858b64bd7b87352bc1b2c44395eb8f75242271180054d81`,
  steps `fit_a -> fit_b -> persist -> uboot`.
- Test-only PHRAM build inputs (not in production image): test log
  `out-phram-test/build-test-phram-rev4-20261228T234649Z.log` SHA-256
  `d34f6ad71cb33ba6c8d34013d920f6872c36caedb51f4f48331ac57a4415c6d2`
  (receipt `...-receipt.txt`; 3,516 attempted / 3,499 not rerun, 43 warnings);
  test kernel
  `b10fe3066644cc9737701a8ea459422452a4d8adf3a9bd8b5d33f9a652ae39bf`
  (3,706,096 B, `CONFIG_MTD_PHRAM=y`); test DTB
  `1e205f1ae2fb02b731f4a4b011605c8aa63f5a2a5cc5347203677a555c8c9744`
  (20,895 B, SPI0 disabled); test FIT
  `86829b6cde05cf9ac4c497be3171e1613909fcfa17e979ad89bc0e2d4382ec69`
  (12,637,427 B, built from test kernel + production DTB
  `4cd7c247…704c` + production ramdisk `22b24b39…b283`).
- Rev/4 fixes and host tests: U-Boot `0067` zeroes `io_op.retlen` before each
  `mtd_read_oob` and clears `ret=0` after accepting `-EUCLEAN`;
  `tools/v851se-ab-boot-test/run_test.py` reports 13/13 read-slot and 14/14
  boot tests passing (covering `-EUCLEAN` only/final page, `-EBADMSG`, short
  `retlen`, `mtd_block_isbad<0`). BlueZ `prepare_bluez_adapter` unlinks
  `settings_path` before `write_file`; `carlinkit_otalib` boot_radio tests
  9 pass and `cargo check --bins` passes. Catplay patch `0005` is folded via
  `meta-catplay/recipes-apps/files/0005-catplay-991-carready-and-perf.patch`
  and `catplay_git.bbappend` after `0003`/`0004` with
  `Upstream-Status: Pending`; `EXCLUDED-MANIFEST.tsv` hashes match
  `out-flasher/SHA256SUMS`.

### 9.2 PHRAM hardware validation (RAM-only, PASS)

Evidence directory (0700):
`/home/fowl/v851se-991-bench/out-phram-test/rev4-final-run-20261229T013717Z`
(`SHA256SUMS` SHA-256
`11644f134fe6a1a5777dd7285106d6509d6aeff9a13337c3c5b179de09811e6e`;
single clean run; all files verified). Launch reads
`PHRAM_ARTIFACTS_OK` for `fit=86829b6c…2ec69`, `dtb=1e205f1a…c9744`,
`persist_raw=69af1a91…96986`, `proper=7cde14ea…63f1`, verified readbacks and
`FEL_HANDOFF_OK CPRAMv01`; `PHRAM_LAYOUT` shows
`fit=0x42100000..0x42d0d4f3` (below the `0x43000000` pre-console alias),
`dtb=0x41900000`, `uenv=0x41a00000`, `proper=0x42000000..0x420360f8`; padded
PHRAM persist SHA-256 `ef35fb95…a642` (12,320,768 B). No NAND write/erase/flash
was issued.

- **RAM-only / SPI0 off:** `/proc/mtd` has only
  `mtd0: 00bc0000 00020000 "persist"` (type=ram, 94 PEBs); SPI0 devices empty
  and `/proc/device-tree/soc/spi@4025000/status = disabled`; no SPI-NAND probe.
- **UBI/UBIFS/g_iphone/MFi/web:** `ubi0: volume 0 ("persist") re-sized from 14
  to 90 LEBs`; persist mounted 1.405 s and backing verified 1.464 s; g_iphone
  bound with host Apple `05ac:12a8`; `catplay_c2a` running; MFi `/dev/i2c-0`
  and cert boot lines present; AP C2A_AP (5180 MHz), AP-side SSH root
  `uid=0`; web `GET /` 200 (39,750 B), `/props` 200, `/api/v1/status` 503
  expected, `/api/v1/health` 404.
- **First-boot persistent identity:** fresh factory `persist.ubi` first boot
  enrolled per-device identity at dmesg line 189, before first
  `INIT START dbus-1` at line 203 (and before early radio/D-Bus); no shared
  identity. `c2a-device-identity check-ssh` and `check-dbus` both rc=0;
  `/persist/c2a_identity_v1/enrolled`, machine-id (33 B, 0644), Dropbear RSA
  host key (805 B, 0600), `/etc/machine-id` and `/var/lib/dbus/machine-id`
  symlinks to `/persist/...`; `/persist/hello.txt` exact marker retained.
  Rerun `c2a-device-identity first-boot` logged `already enrolled` rc=0 with
  identical key/machine-id hashes (idempotent, no rewrite).
- **BT controller/UART/HCI:** dmesg `aicbt_patch_table_load bt
  uart_baud[3]:115200`, `uart_flowctrl[3]:1`; `hci_uart_aic serial0-0: AIC
  UART flow control: on`, `AIC UART speed: 115200`; no
  `0x0c03 failed`/Frame reassembly/`Bluetooth: hci0: Opcode` failure. `hci0`
  exists under `serial0-0`; AIC BD_ADDR `00:02:5B:44:DB:00`; `wlan0` MAC
  `4c:a3:8f:da:db:00`.
- **BlueZ D-Bus/adapter provisioning:** dmesg `[boot] Preconfigured BlueZ
  adapter 00:02:5B:44:DB:00 discoverable alias CatDongle`; `/etc/bluetooth/main.conf`
  contains `Name = CatDongle`, `AlwaysPairable = true`,
  `DiscoverableTimeout = 0`, `FastConnectable = true`,
  `JustWorksRepairing = always`, `[Policy] AutoEnable = true`; prewritten
  `/var/lib/bluetooth/00:02:5B:44:DB:00/settings` (0600) kept
  `Discoverable=true`, `Alias=CatDongle` (BlueZ 5.86 normalized the default
  `DiscoverableTimeout=0` out of settings while main.conf retains it; rev/4
  unlink-before-write prevents stale trailing bytes on rewrite).
  Primary `bluetoothd` (daemon 5.86, PID 146) initialized
  `Bluetooth management interface 1.23` and loaded the adapter storage path;
  the later rcS init-script second invocation (PID 216) raced and failed with
  D-Bus `Name already in use` while the primary daemon remained on D-Bus
  (`06-bluez-duplicate-init.txt`). Host fresh scan (cache removed first)
  discovered `[NEW] Device 00:02:5B:44:DB:00 CatDongle` and
  `bluetoothctl devices` listed `Device 00:02:5B:44:DB:00 CatDongle`.
- **AP+BT coexistence:** during the host BT scan, host `wlp2s0` stayed
  `Connected to 4c:a3:8f:da:db:00 (C2A_AP)` and target `wlan0` stayed up with
  `hostapd` and `bluetoothd` running; SSH/web remained reachable.
- **Watchdog/fel_guard/hang recovery:** `sunxi-wdt` timeout 16 s nowayout;
  watchdog supervisor PID 43 held `/dev/watchdog0`; GP2 FEL guard cleared at
  16.383 s. SIGSTOP of PID 43 at 01:40:37Z; iPhone USB disappeared by
  01:40:54Z (~17 s); clean Stage-N1 USB `1d6b:0104` returned by 01:41:02Z
  (~25 s).
- **Clean Stage-N1 restore:** STATUS `udc=... ncm=1 zero_nand=0`; mtd5 label
  `ubi`; usb0 `10.42.0.2/24`; `/tmp` empty; mtd0..mtd4 read-only hashes match
  backup (`2042dd93…1819`, `32bf5d3b…83c8`, `f5fb04aa…53ec`,
  `e0cf9ab7…ee6`, `1e5810ab…d339`). Memory: MemTotal 35,808 kB,
  MemFree 11,212 kB, MemAvailable 15,856 kB (CmaFree 6,936 kB); no OOM.

### 9.3 Live read-only RAM-flasher validation (PASS)

Evidence directory (0700):
`/home/fowl/v851se-991-bench/out-flashaudit-rev4-final-20261229T000630Z`
(`SHA256SUMS` SHA-256
`11127e3e1ba2c8869a48ddc186258c720e2dd48a7908ff1f2ca9bb80f41d2558`,
all files verified). Pinned `stage-n1-ram-flasher.fit` (`944b31ef…def4`,
SH timeout 300 s) booted with helper `7555b3b7…ae0d` and proper
`7cde14ea…63f1`; STATUS `zero_nand=0`, WDT/env captured, mtd5 label
`persist`. Uploaded target tool and all three write-set files matched staged
SHA-256; `--list-mtd` reported six partitions and mtd5 `persist` 95,420,416 B
with bad block local 676. Live read-only `--preflight` passed all four
targets (`fit_a`/`fit_b` 12,636,659 B, `persist` 2,097,152 B with
`bad_skipped=1`, trailing erase 711, `uboot` 222,190 B) and all four
`--dry-run` commands returned `status:"ok"`, `dry_run:true` (planned bytes
12,638,208 / 12,638,208 / 2,097,152 / 223,232). Transient target serial
`ERR invalid_line` retries in `run.log` recovered without changing results.
No NAND write/erase/flash occurred; `REBOOT_FEL` + xfel reset restored clean
Stage-N1 (mtd0..mtd4 hashes match, `/tmp` empty, NCM IP removed, userns 1).

### 9.4 Cleanup, leases and iPhone note

- DUT left clean Stage-N1; host `wlp2s0` down, temp NM profile
  `c2a-rev4-test` deleted, host BT cache entry removed after capture, no
  static NCM IP, ModemManager active, userns=1. Leases `L-4364-snwc9w`
  (`device:jlap-wlp2s0`), `L-4365-wqezyc` (`device:v851se-stock-usb`),
  `L-4366-rzefjp` (`host:jlap-build`) were released after verified stop.
- No physical iPhone was required for the discovery/pairability proof: BlueZ
  was started with `AlwaysPairable=true`, adapter `Discoverable=true` and
  alias `CatDongle`, and the host fresh scan found `00:02:5B:44:DB:00
  CatDongle`. For manual iPhone acceptance: open iPhone Settings → Bluetooth,
  enable Bluetooth, wait for `CatDongle` under Other Devices, tap it and
  accept the pairing prompt; then use the normal CarPlay/vehicle setup flow.
  If the iPhone does not show `CatDongle`, power-cycle the dongle and retry
  within 30 s; no additional dongle-side command is needed.
