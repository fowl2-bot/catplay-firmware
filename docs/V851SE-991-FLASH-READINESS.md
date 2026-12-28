# V851SE #991 flash-readiness resolution (offline, case closed)

**Status: offline implementation/specification only. No dongle, USB, FEL, xfel,
daemon, flash, erase, NAND write or release was performed for this document.
The case stays closed (no UART0). This is not a flash approval.**

Base: `catplay-firmware` `port/v851se-i2c` @
`b571e5214c5aea013348b6b3d11306636b62f446`, with the recipe/write-set fix in
this PR. Artifact receipts are kept outside Git on `jlap-build` under
`/home/fowl/v851se-991-build/artifacts/`; only source/tooling/docs are in Git.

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
`v851se-yunlian-uboot-proper-fit.itb`; the SPL is FIT-only and rejects the raw
binary (`spl/0039-sunxi-spinand-spl-loader.patch:551-571`, with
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
- installs/deploys `${MACHINE}-u-boot-proper-fit.itb` in `do_install:v851s` and
  `do_deploy:v851s`.

### Host parse proof (SPL requirements met)

Tool: `tools/v851se-nand-preflight` (`v851se-write-set verify`, Rust, offline,
`--offline` tests/clippy clean). Run on the actual built files:

```text
cargo run --offline --manifest-path tools/v851se-nand-preflight/Cargo.toml \
  --bin v851se-write-set -- verify \
  --spl <deploy>/v851se-yunlian-u-boot-spl.egon.bin \
  --spl-config <build>/tmp/work/.../v851-main/.config \
  --u-boot <deploy>/v851se-yunlian-u-boot-proper.bin \
  --uboot-fit <deploy>/v851se-yunlian-u-boot-proper-fit.itb \
  --fit <deploy>/fitImage \
  --ubi <deploy>/c2a-system-image-v851se-yunlian.rootfs-*.ubi --json
```

What it proves by parsing, not by trusting filenames:

- **SPL eGON**: ARM branch, `eGON.BT0` magic, declared length == file size and
  512-byte aligned, additive checksum with stamp `0x5f0a6c39` valid.
- **SPL resolved config**: requires all of `CONFIG_SPL_LOAD_FIT=y`,
  `CONFIG_SPL_FIT_HASH_VERIFY=y`, `CONFIG_SPL_FIT_REQUIRE_IMAGE_HASHES=y`,
  `CONFIG_SPL_CRC32=y`; raw/legacy fallback explicitly unset; F35SQA001G
  geometry/JEDEC/ECC values; `FIRST_BLOCK=8`, `BLOCK_COUNT=24`,
  `IMAGE_OFFSET=0x0`, `CONFIG_SUNXI_AB_FIT_BOOT=y`,
  `CONFIG_SUNXI_FEL_RECOVERY=y`, `CONFIG_WATCHDOG_AUTOSTART=y`
  (`v851se_yunlian_defconfig:35-37,43-65,80-104`).
- **SPL binary identity**: SHA-256 `db89445a…dab7` is the exact binary
  independently disassembled in #991 comment 5873, where the
  FIT-magic check (`0xd00dfeed`) was found at `0x235fc..0x23612` and
  `spl/0061`/`0039` semantics were confirmed. The host parser also validates
  the eGON checksum/config; it does not require string literals in the SPL
  (SPL serial/console is disabled and LTO may drop `puts` strings).
- **U-Boot FIT**: valid FDT, exact file size, `/configurations` has a
  `description`, default config resolves to `firmware = "uboot"`; that image
  has `type=firmware`, `os=u-boot`, `arch=arm`, `compression=none`,
  `load=entry=0x42000000`, inline `data` (no external data), payload
  **byte-identical to the built raw U-Boot proper**, at least one non-ignored
  `hash*` node, all hash nodes are `crc32` and their big-endian values equal
  the payload CRC32. This matches `fit_find_config_node()` (description/
  default), `load_simple_fit()` (`load`/inline data), `0061` (no ignore / no
  missing hash), and `fit_image_verify_with_data()` (CRC32 verification).
- **Linux FIT** (`fitImage`): valid FDT, default
  `conf-v851se-yunlian.dtb`, `kernel-1` (`kernel`, load `0x40008000`),
  `fdt-v851se-yunlian.dtb` (`flat_dt`, load `0x43000000`), `ramdisk-1`
  (`ramdisk`), all inline and crc32-verified. Size 12,419,515 B is under the
  16 MiB `fit_a`/`fit_b` slot and fits the `[0x42000000,0x43000000)` arena with
  4,357,701 B headroom (from the b571e521 deploy receipts).
- **persist UBI**: 2,097,152 B = 16 × 128 KiB PEBs, every PEB has `UBI#`
  EC magic with `vid_hdr_offset=2048`, `data_offset=4096` (EC/VID/VTBL CRC
  details were independently verified in #991 comment 5873). SHA-256 is
  recorded in the artifact manifest.

### Write set (recommended: keep Boot0; do not write mtd0/mtd2)

| MTD | Label | Offset | Length / slot | File written | File bytes | SHA-256 |
|---:|---|---:|---:|---|---:|---|
| 0 | `boot0` (ro) | `0x00000000` | 1,048,576 | **not written** — installed Stage-N1 gp2only Boot0 (1 MiB `full_page` packed window) | 1,048,576 | `2042dd93ae5e0be37d05902d010cf2f0cb51b50ea5632e914cbe27bdb2381819` |
| 1 | `uboot` (ro) | `0x00100000` | 3,145,728 | `v851se-yunlian-uboot-proper-fit.itb` (wraps raw U-Boot proper `4c8b1c9aa77f1b80dd409419cdc36290e1b5a4e8d4f09c4ab50f3722c48f08a8`, 221,448 B) | 222,206 | `12d75f8539d5b0222f874fdbf9640fcb3603e565c23d290e6365dd469ab297cc` |
| 2 | `secure_storage` (ro) | `0x00400000` | 1,048,576 | **never written, erased, overlapped or dumped**; live hash `f5fb04aa5b882706b9309e885f19477261336ef76a150c3b4d3489dfac3953ec` | 1,048,576 | unchanged |
| 3 | `fit_a` | `0x00500000` | 16,777,216 | `fitImage` (kernel + DTB + EROFS ramdisk) | 12,419,515 | `23f540f135dd27f308ef9502e76a697fe07e1c0beabcc642d9df4f6877025c3f` |
| 4 | `fit_b` | `0x01500000` | 16,777,216 | mirror `fitImage` | 12,419,515 | `23f540f135dd27f308ef9502e76a697fe07e1c0beabcc642d9df4f6877025c3f` |
| 5 | `persist` | `0x02500000` | 95,420,416 | `c2a-system-image-v851se-yunlian.rootfs-*.ubi` | 2,097,152 | `bd257f4350f61ff189dafe3db7c52e6099323c031c9af3c6496279554744c9c4` |

Not in the recommended write set: `v851se-yunlian-u-boot-spl.egon.bin`
(57,344 B, SHA-256 `db89445ad0613c401192cda16b68450ff04018d5d2f8319e02cd4668101bdab7`)
is built and host-proven but **not written** when keeping Boot0. The old
`MANIFEST.txt` claim "boot0 ... preserved stock; SPL 57344 B" was wrong:
mtd0 is not stock; it is the known Stage-N1 gp2only image (comment 5873 and
`phase3-flasher/out/evidence/gp2-boot0-live.txt`). A new manifest in the new
artifact directory states the live Boot0 hash and that the new SPL is not
written; the old `991-b571e521/MANIFEST.txt` (SHA-256
`6d73f2196e3cf4a440ab71c25eee4d33cac209ba06b437b7408046317b1127e3`)
and its `SHA256SUMS` are kept untouched, with a corrected new manifest
in the new artifact directory (and a non-destructive
`MANIFEST-corrected.txt` note in the old directory).

### Build verification receipt (exact source layer tree)

Filled from the real BitBake run on `jlap-build` for the exact source layer
tree of this PR (base `b571e521` + recipe fix; companion docs/tool commits do
not alter any `meta-*` layer file, and the final cached BitBake re-run plus
exact PR head are recorded in the artifact manifest):

- exact command: `source /home/fowl/v851se-991-build/config/env.sh && cd
  /home/fowl/v851se-991-build/build-940 && bitbake c2a-system-bundle
  virtual/bootloader virtual/dtb` (`BB_NO_NETWORK=1`,
  `BB_FETCH_PREMIRRORONLY=1`, `C2A_CARGO_OFFLINE=1`, `--offline --locked`);
- AppArmor userns: `kernel.apparmor_restrict_unprivileged_userns` set `1 -> 0`
  only for BitBake and restored to `1` with live readback;
- source layer verification: 663 files under the 5 meta layers = 661
  tracked files from the exact commit + 2 reviewed gitignored bundles
  (`catplay.tar.gz` `f01e03b6…`, `catplay-g-iphone.tar.gz` `01972933…`);
  pre-build deploy snapshot
  `artifacts/deploy-pre-flashready-45c18502-20261228T165453Z/`
  (`SHA256SUMS` `a02844e4…c9001`);
- result: rc=0, 3670 attempted / 3620 not rerun, all succeeded, 44 warnings /
  0 errors; log
  `/home/fowl/v851se-991-build/logs/build-flashready-45c18502-20261228T165459Z.log`
  SHA-256 `cb7a6b5dc7288f06cd082873f7b12357a4917d5d5dabc3481af5ce53962d297f`;
  exact new U-Boot proper FIT: 222,206 B SHA-256
  `12d75f8539d5b0222f874fdbf9640fcb3603e565c23d290e6365dd469ab297cc`;
  deployed `v851se-yunlian-u-boot-main.config` SHA-256
  `ce0bfa32a22262869d18ec23857a8b020afa5299f2042a151f40c6662ad70a7b`;
- `v851se-write-set verify` report: `ok=true`; SPL 57,344 B `db89445a…`;
  raw proper 221,448 B `4c8b1c9a…`; U-Boot FIT 222,206 B `12d75f85…`
  (`uboot` image 221,448 B `4c8b1c9a…`, hash-1 crc32 verified); `fitImage`
  12,419,515 B `23f540f1…` (3 images crc32 verified); UBI 2,097,152 B
  `bd257f43…` 16 PEBs;
- userns: SET `2026-12-28T16:54:59Z`, RESTORE `2026-12-28T17:00:21Z`
  rc=0, live sysctl verified `1`; manifest/receipt directory:
  `/home/fowl/v851se-991-build/artifacts/991-<final-head>/` (new corrected
  manifest; old `991-b571e521` untouched).

## 2. Boot0 choice and closed-case failure recovery

### Facts and code

- Installed mtd0: Stage-N1 **gp2only** Boot0, live readback SHA-256
  `2042dd93…1819` (`HANDOFF-LIVE.md`, `gp2-boot0-live.txt`,
  `phase3-flasher/out/evidence/btfix-nand-flash-and-boot.txt`). Its variant
  uses `CONFIG_SUNXI_FEL_BOOT_WINDOW=n` and `CONFIG_SUNXI_FEL_EXPLICIT_ONLY=y`
  (`0064-f35sqa001g-spl-wdt-ddr-and-explicit-gp2.patch:42-52,106-114`):
  SPL never arms GP2 automatically; it only enters FEL when software writes
  `GP2 = 0x5aa5a55a` (untimed), or on handled SPL/U-Boot recovery hooks.
- New built SPL `db89445a…dab7` uses the **timed window** variant:
  `CONFIG_SUNXI_FEL_BOOT_WINDOW=y`, timeout 6 s
  (`v851se_yunlian_defconfig:35-37`; `0063-v851s-spl-5s-fel-boot-window.patch`).
  On a new NAND boot (GP2 clear, GP3 != `0x43504635`) it writes GP3 magic,
  arms a 6 s watchdog, and jumps to ROM FEL; if the watchdog expires it
  resets, and the next SPL run sees GP3 magic, clears it, stops the window
  WDT, and continues to DDR/SPI-NAND
  (`0063:192-218`). Every explicit GP2 request is still untimed because GP2
  is checked first (`0063:195-200`).
- The timed window is **not hardware-proven**. Historical probe
  `phase3-flasher/out/evidence/installed-fel-diagnostics.log` recorded
  GP2=`0x00000001`, GP3=`0x43504635`, `WDT_CFG=1`, `WDT_MODE=0`; the earlier
  timed-Boot0 trial's second warm reboot entered FEL and did not resume
  (`HANDOFF-LIVE.md`). `0063` assumes the ROM leaves the watchdog running and
  a WDT reset preserves GP3. The new SPL also uses 24 MHz SPI0 sampling
  disabled and has not had a cold boot on hardware.
- Both Boot0 variants share:
  - SPL `hang()`/`panic()` → `arch_hang()` → `sunxi_fel_recover()`
    (`0036-v851s-fel-recovery-flow.patch:60-65`, `0063:165-172`): sets GP2
    magic, requests shortest sun20i WDT reset, waits `wfi`; next Boot0 run
    sees GP2 and enters untimed ROM FEL.
  - `board_init_f()` arms a 16 s boot WDT before DDR training
    (`0064:64-74`, `0064:87-101`), covering DDR2/SPL deadlock; if the SPL reset occurs without GP2, only the timed Boot0 reopens a FEL window.
  - U-Boot proper `board_init` does not auto-arm GP2 in either variant;
    `arch_hang()`/`board_boot_failure()` still call `sunxi_fel_recover()`
    (`0036:60-65,95-100,114-117`); `catplay_ab_boot` stops the WDT at entry
    and has `CONFIG_SUNXI_AB_BOOT_REARM_WDT` unset
    (`v851se_yunlian_defconfig:101-104`, `0065:116-117,262-280`), tries
    `fit_a` then `fit_b`, and calls `sunxi_fel_recover()` after both fail or
    on any invalid header/read/bootm (`0065:147-192,313-344`).
  - Kernel watchdog config: `CONFIG_WATCHDOG_NOWAYOUT=y`,
    `CONFIG_WATCHDOG_HANDLE_BOOT_ENABLED=y`,
    `CONFIG_WATCHDOG_OPEN_TIMEOUT=0`, `CONFIG_SUNXI_WATCHDOG=y`,
    `CONFIG_PANIC_ON_OOPS=y`, `CONFIG_PANIC_TIMEOUT=2`
    (`linux-sunxi/files/v851s_defconfig:1718-1741,3535-3538`). Linux does not
    inherit a running WDT if U-Boot stopped it; `catplay_ab_boot` leaves it
    stopped across handoff.
  - Userspace supervisor opens `/dev/watchdog0` at startup
    (`boot_ultra.rs:315-317,912-928`; `watchdog.rs:133-169`), defines health
    as verified recovery USB or `catplay_c2a` + `hostapd` alive
    (`boot_ultra.rs:891-910`), gives 120 s boot/transition grace, one bounded
    recovery attempt, then stops feeding without magic close
    (`watchdog.rs:5-18,71-123`; `boot_ultra.rs:1010-1082`).
  - Recovery USB: every boot-flow failure/denial explicitly starts the
    recovery/diagnostic gadget (`boot_flow.rs:115-234`), runtime vendor
    request `0x99` launches `carlinkit_otalib gadget` (`main.rs:454-466`),
    admission only requires the probed UDC/role switch (`boot_platform.rs:
    480-528`), and `RecoveryGadget` creates/binds NCM + DHCP + Dropbear SSH
    (`recovery_gadget.rs:138-260`). This is proven RAM/chroot-only in #991
    comment 5857 (and earlier 5837/5836), not yet a cold NAND boot.
  - Explicit software FEL from a working Linux userspace:
    `carlinkit_otalib usboot` issues `LINUX_REBOOT_CMD_RESTART2 "usb"`
    (`main.rs:432-452`) and the DT `syscon-reboot-mode` maps `mode-usb =
    <0x5aa5a55a>` to GP2 (`sun8i-v853.dtsi:762-769`). Next Boot0 (either
    variant) sees GP2 and enters untimed FEL. Stage-N1 additionally exposes
    `REBOOT_FEL` (`nand-image/nand_init.c:1412,1550-1564`).
  - U-Boot proper and SPL have no USB stack (`# CONFIG_USB is not set`,
    `v851se_yunlian_defconfig:164`), and no UART0 console is accessible
    with the case closed; observation of a cold boot is via the product USB
    gadget or host USB/network, otherwise absence of USB is the only signal.

### Failure-point matrix (case closed, no UART0)

| Failure point | Keep installed gp2only mtd0 | Write new timed-window mtd0 (`db89445a`) | Recovery USB? |
|---|---|---|---|
| **Bad mtd1 / SPL cannot read or hash U-Boot FIT** | SPL read/FIT error returns to SPL `hang()` → `arch_hang()` → `sunxi_fel_recover()` sets GP2 + WDT reset → Boot0 sees GP2 → **untimed ROM FEL**. If SPL deadlocks before `arch_hang`, 16 s WDT resets; no GP2 is set, so gp2only retries the same bad mtd1 indefinitely (no FEL). | Same handled-error path → **untimed FEL**. If SPL deadlocks, reset reopens the 6 s timed window on next SPL entry (GP3 cleared earlier; requires unproven GP3/WDT retention). | No — U-Boot/USB not reached. |
| **Hanging U-Boot proper (before/aligned with `catplay_ab_boot`)** | Panic/`board_boot_failure` → `sunxi_fel_recover()` → GP2 + reset → **FEL**. A silent infinite hang after `catplay_ab_boot` stops the WDT has no reset; physical power cycle, since no timed window and no GP2, boots the same hung path; **no FEL and no recovery USB** in that state. | Handled panic/boot-failure → GP2 + reset → **FEL** (GP2 still checked first). Silent hang after WDT stop likewise has no reset until power cycle; power cycle opens 6 s FEL window (needs host present within 6 s; unproven). | No — U-Boot has no USB gadget; recovery USB requires kernel/userspace. |
| **Bad FIT (`fit_a`/`fit_b`: bad header, CRC/hash failure, bootm error)** | `catplay_ab_boot` tries `fit_a`, restores LMB, tries `fit_b`, then `sunxi_fel_recover()` → GP2 + WDT reset → next Boot0 checks GP2 first → **untimed ROM FEL**. Same if SPL rejects the U-Boot FIT itself (handled SPL error). | Same `sunxi_fel_recover()` → GP2 + WDT reset → **untimed ROM FEL** (GP2 path bypasses timed window). | No. |
| **Hanging kernel / early boot before `/dev/watchdog0` is opened** | `catplay_ab_boot` left the WDT stopped; no timer reset. Silent hang → no reset, no FEL; physical power cycle repeats the same image (no timed window, no GP2) — **no FEL**. Kernel panic (`PANIC_TIMEOUT=2`) resets via kernel restart without GP2 → boots same image again; **no FEL**. | Silent hang likewise has no reset (WDT stopped), so power cycle is required; each cold start opens the 6 s FEL window before the same boot (unproven but a path to USB FEL if host catches it). Kernel panic resets → GP3 was cleared, so reboot opens the 6 s window again; host can catch FEL during the window. | No — kernel/PID1 not yet running recovery gadget. |
| **Broken rootfs / EROFS or init failure** | Kernel panic/reboot loops without GP2; gp2only has no timed window → **no FEL**; physical power cycle repeats. No recovery USB. | Kernel panic/reset loop reopens 6 s FEL window each start (unproven); host can enter FEL during window. No recovery USB if userspace never reaches `carlinkit_otalib`. | No if init never reaches it. |
| **Broken userspace after `carlinkit_otalib` starts (CatPlay/radio/config/persist failure)** | Boot flow starts recovery USB on every non-CarPlay path (`boot_flow.rs:125-234`); supervisor retries one bounded recovery, then stops feeding WDT (`boot_ultra.rs:966-1082`, `watchdog.rs:71-123`) → hardware reset. gp2only does not set GP2 for that reset, so it reboots the same broken userspace; prior recovery USB is the route. If recovery gadget itself fails before verification, reset loops with **no FEL**. | Same automatic recovery USB first. After failed recovery/stop-feed reset, Boot0 reopens 6 s FEL window (unproven) in addition to recovery USB; host can use FEL if it misses/before the gadget. | **Yes**, whenever recovery gadget reaches Verified: NCM `0525:a4a1`, DHCP, Dropbear SSH (`recovery_gadget.rs:192-260`; runtime `0x99` in `main.rs:454-466`). |
| **Running userspace / shell available (incl. recovery SSH)** | `carlinkit_otalib usboot` → syscall restart2 `"usb"` → DT `mode-usb` writes GP2 magic → reset → Boot0 sees GP2 → **untimed FEL** (`main.rs:432-452`, `sun8i-v853.dtsi:762-769`). Stage-N1 `REBOOT_FEL` does the same. | Same explicit GP2 path → **untimed FEL**. | **Yes** (recovery gadget already proven in RAM/chroot comment 5857); Windows/WSL `xfel` sees `1f3a:efe8`. |

**Recommendation: keep the installed gp2only Boot0 (`mtd0` untouched) for
this first flash; do not write Boot0.** The only closed-case advantage of the
new timed Boot0 is automatic 6 s FEL on cold reset when no GP2 request is
pending, but that behavior depends on unverified ROM/WDT/GP3 assumptions and
has already shown anomalous warm-boot behavior. Keeping mtd0 preserves a
proven explicit `REBOOT_FEL`/`usboot` route and removes the highest-risk
Bootloader-write failure from the first-flash change set. It still leaves the
known gp2only limitation (silent hang with WDT stopped has no FEL); that is
mitigated by the RAM-only test (section 4), the read-only backup (section 5),
the bounded first write set, and recovery USB for userspace failures. Any
future timed-Boot0 write is a separate L4 gate requiring hardware proof of the
6 s window, GP3 retention across WDT reset, cold/warm cycles, and a verified
restore.

## 3. Flash write plan, tool, bad-block handling and restore

### Tool and commands

Target writer: existing static ARM
`tools/v851se-nand-bringup/target-mtd-tool/v851se_mtd_ubi_tool.c`
(no new shell scripts; binary `out/v851se_mtd_ubi_tool` is excluded from Git
and must be built/staged from a reviewed source build; only `out/SHA256SUMS`
is tracked). It refuses `secure_storage`/`mtd2` by name/range/mode at four
layers, requires exact `--expect-name`/`--expect-size`, checks
`writesize=2048`/`erasesize=131072`, accepts `--list-mtd` (read-only JSON
including per-partition-local `bad_blocks`), and in `--mode stream` skips bad
blocks, writes pages, then reads back every written block and fails loudly on
mismatch. `--mode fixed` exists only for a packed Boot0 window (not used by
the recommended plan).

Host-side plan/guard tool added in Git (Rust, no new shell scripts):
`v851se-write-set plan` in `tools/v851se-nand-preflight`. Example after the
fresh read-only inventory/backup exists:

```text
cargo run --offline --manifest-path tools/v851se-nand-preflight/Cargo.toml \
  --bin v851se-write-set -- plan --layout yocto --json \
  --inventory <private-current-list-mtd.json> \
  --write uboot=<deploy>/v851se-yunlian-uboot-proper-fit.itb \
  --write fit_a=<deploy>/fitImage \
  --write fit_b=<deploy>/fitImage \
  --write persist=<deploy>/c2a-system-image-v851se-yunlian.rootfs-*.ubi \
  > flash-plan.json
```

It validates every write against the fixed 6-partition table, refuses any
`secure_storage`/`mtd2` label or range overlap, checks capacity after bad
blocks, maps partition-local `--list-mtd` bad blocks to device-global block
numbers, computes exact block assignments and expected read-back SHA-256 per
step, and emits the exact `v851se_mtd_ubi_tool` dry-run/write commands.

Recommended plan (4 writes, no Boot0):

```text
# Per partition, run the emitted dry-run first, inspect JSON, then the write
# only after separate explicit flash approval:
v851se_mtd_ubi_tool --list-mtd
v851se_mtd_ubi_tool --write-mtd --dev /dev/mtd1 --expect-name uboot \
  --expect-size 3145728 --input /tmp/v851se-yunlian-uboot-proper-fit.itb \
  --mode stream --dry-run
v851se_mtd_ubi_tool --write-mtd --dev /dev/mtd1 --expect-name uboot \
  --expect-size 3145728 --input /tmp/v851se-yunlian-uboot-proper-fit.itb \
  --mode stream
v851se_mtd_ubi_tool --write-mtd --dev /dev/mtd3 --expect-name fit_a \
  --expect-size 16777216 --input /tmp/fitImage --mode stream --dry-run
v851se_mtd_ubi_tool --write-mtd --dev /dev/mtd3 --expect-name fit_a \
  --expect-size 16777216 --input /tmp/fitImage --mode stream
v851se_mtd_ubi_tool --write-mtd --dev /dev/mtd4 --expect-name fit_b \
  --expect-size 16777216 --input /tmp/fitImage --mode stream --dry-run
v851se_mtd_ubi_tool --write-mtd --dev /dev/mtd4 --expect-name fit_b \
  --expect-size 16777216 --input /tmp/fitImage --mode stream
v851se_mtd_ubi_tool --write-mtd --dev /dev/mtd5 --expect-name persist \
  --expect-size 95420416 --input /tmp/persist.ubi --mode stream --dry-run
v851se_mtd_ubi_tool --write-mtd --dev /dev/mtd5 --expect-name persist \
  --expect-size 95420416 --input /tmp/persist.ubi --mode stream
```

- Bad blocks: the live `--list-mtd` scan is authoritative; the historical
  note "bad block 676 in mtd5" (`btfix-nand-flash-and-boot.txt:24`) does not
  state partition-local vs global, so do not assume it; the fresh read-only
  backup/inventory must record the live map. For stream partitions the writer
  shifts data forward over bad blocks and verifies readback; capacity check
  subtracts bad blocks. UBI attaches by scanning PEBs; `persist` has
  `autoresize=1` and expands over the remaining good PEBs. If bad-block
  capacity is insufficient, the tool refuses before erase.
- `mtd2 secure_storage` is not in the plan and is never opened for write;
  assert its live hash `f5fb04aa…53ec` before and after. `mtd0 boot0` is not
  in the plan; assert its live hash `2042dd93…1819` before and after.
- This plan is a specification; do not run it without the fresh backup and
  the separate flash approval.

### Missing host tools / staging gaps

- `xfel` is not installed on `jlap-build`; FEL evidence runs it in WSL Ubuntu
  on the Windows jLap host (pinned `xfel` hash `bfd0b9ba…bd12` in
  `tools/v851se-bench/src/pins.rs:147-152`). A live run needs that host path.
- `tools/v851se-nand-bringup/target-mtd-tool/out/v851se_mtd_ubi_tool` (and
  `phase3-flasher` Python tools) are source-only/absent on `jlap-build`; the
  target C binary is excluded from Git (only `out/SHA256SUMS` is tracked) and
  must be rebuilt/staged from reviewed source. The NAND-flasher tool is C
  (pre-existing), not new shell tooling; the new host planner/verifier is
  Rust as required.
- The old `phase3-flasher` had no live USB/NAND backend (`--simulate-device`
  only) and the legacy `sunxi-flasher/files/flash.py` is not a V851SE tool;
  the live target writer above is the missing executable piece to stage on
  the RAM flasher.
- A RAM-flasher FIT containing that writer (existing
  `nand-image/out-flasher/stage-n1-ram-flasher.fit` build is excluded from
  Git) must be rebuilt/verified from the tracked builder before a real run.

### Restore plan

1. **Precondition (not yet captured):** fresh read-only full raw NAND backup
   of current mtd0..mtd5 + bad-block map (section 5). The 2026-11-26 factory
   raw backup `138,412,032` B SHA-256
   `add074a867be3a3e5ae19bcc6103fa287538673fedbf88505c4e2b97c69e2344`
   (`backup-verification.json`) is **not on `jlap-build`** and is believed to
   be on the user's unreachable `devLaptop`; factory-level restore is
   therefore **not currently available**. Do not claim it is staged.
2. **Restore current Stage-N1 pre-flash state** (if any write fails or
   misbehaves): boot the verified RAM-only Linux flasher with SPI0 accessed
   only by the writer tool (no NAND rootfs mounted; nonexistent UBI auto-mount
   avoided by the flasher build), stage the verified backup partition images
   and run the Rust planner for the old layout:

   ```text
   v851se-write-set plan --layout stage-n1 --json \
     --inventory <backup-list-mtd.json> \
     --write uboot=<backup-mtd1.bin> \
     --write fit_a=<backup-mtd3.bin> \
     --write fit_b=<backup-mtd4.bin> \
     --write ubi=<backup-mtd5.bin> > restore-plan.json
   ```

   Then run the emitted `v851se_mtd_ubi_tool --mode stream` dry-run and write
   commands for mtd1, mtd3, mtd4, mtd5 in that order, read-back-verifying each.
   Do **not** include `mtd2`; `mtd0` was not written and is not restored. If a
   future plan does write Boot0, restore mtd0 only with the backed-up packed
   1 MiB `full_page` window in `--mode fixed` and validate it with the live
   Boot0 checker; the recommended plan avoids that.
3. Verify restored Stage-N1: mtd0 hash unchanged, mtd2 hash unchanged,
   mtd1/mtd3/mtd4/mtd5 readback hashes equal the backup, boot Stage-N1 cold
   and confirm COM4/NCM `ncm=1 zero_nand=0`, `/proc/mtd` label `mtd5 "ubi"`,
   and rootfs/persist mount. Because the current backup is not yet taken, this
   restore is specified but not runnable until section 5 completes. Factory
   restore remains blocked on recovering `add074a8…` and its dual-pass
   manifest; the existing `restore_factory_nand.py` (offline) consumes that
   exact 138,412,032 B raw format and explicitly skips secure_storage, but it
   is not usable until the file is reachable.

## 4. RAM-only xfel chain-load test specification (DO NOT RUN YET)

Purpose: prove the exact new `v851se-yunlian-u-boot-proper.bin` (payload of
the verified `uboot-proper-fit.itb`) can run from DRAM and boot the exact new
`fitImage` from DRAM, with **zero NAND writes** and case closed (no UART0).
This test is specified only; it requires separate hardware/lease approval.

Why a synthetic SRAM FEL header is needed: production U-Boot proper is built
with `CONFIG_ENV_IS_NOWHERE=y` and `bootcmd=catplay_ab_boot`, which reads NAND.
When entered via FEL, its `dram_init()` reads `get_spl_header(0x20000)` for
`dram_size`, and `misc_init_r()` only calls `parse_spl_header()` when
`sunxi_get_boot_source()` classifies the FEL mode as `BOOT_DEVICE_BOARD`
(invalid eGON/TOC0 magic at `0x20000`). Pinned U-Boot source
(`3cb2cbbc…`, `board/sunxi/board.c:252-295,742-762,847-857`) then imports a
`uEnv.txt` from `fel_script_address`/`fel_uEnv_length`; that volatile uEnv
overrides `bootcmd` to `bootm` the DRAM-preloaded FIT. No flash byte changes.

Pinned inputs and readback checks:

- FEL helper SPL: `7555b3b7a1204218d4146ae15a4ee400ebf4adabfc488360e0e431110f7cae0d`
  (49,152 B, existing proven RAM helper that initializes 64 MiB DDR, leaves
  `CPRAMv01` at `0x40f00000`, and returns to ROM FEL).
- Exact U-Boot proper raw payload extracted from the new
  `uboot-proper-fit.itb`: expected SHA-256 `4c8b1c9aa77f1b80dd409419cdc36290e1b5a4e8d4f09c4ab50f3722c48f08a8`,
  221,448 B. Loaded at `0x42000000` (its link address); spans
  `0x42000000..0x42036108`.
- Exact new `fitImage`: 12,419,515 B, SHA-256
  `23f540f135dd27f308ef9502e76a697fe07e1c0beabcc642d9df4f6877025c3f`.
  Load at **`0x42400000`** (not `0x41000000`): spans
  `0x42400000..0x42fd81bb`, above the initial U-Boot copy
  (`0x42000000..0x42036108`), below FDT staging `0x43000000`, and clear of
  kernel (`0x40008000..0x40856b14`), zImage relocation model
  (`0x40856c00..0x40bf05f8`), and relocated initrd/FDT below `0x42000000`.
- Volatile `uEnv.txt` at `0x40e00000` (below `0x40f00000` handoff and above
  `0x40bf05f8`), content (single line, exact length used in header):
  `bootcmd=setenv bootargs console=ttyS0,115200 root=/dev/initrd rootfstype=erofs ro c2a_no_ovl; setenv bootdelay 0; setenv bootm_low 40000000; setenv bootm_size 02000000; setenv bootm_mapsize 02000000; setenv initrd_high 42000000; setenv fdt_high 42000000; setenv verify yes; bootm 42400000`
  The `c2a_no_ovl` argument forces tmpfs `/persist` and prevents NAND writes by
  `carlinkit_otalib` (`boot_persist.rs:415-440`, `c2a-overlay-init.c:301-320`);
  expect `PersistBacking::TemporaryTmpfs`, receiver admission denied, and the
  product's recovery USB gadget path to start.
- Synthetic 96-byte FEL header written to volatile SRAM `0x20000` (not flash):
  magic at offset `0x04` = zeros (neither `eGON.BT0` nor `TOC0.GLH`, so
  `sunxi_get_boot_source` returns invalid → `BOOT_DEVICE_BOARD`), offset
  `0x14` = bytes `53 50 4c 03` (`SPL\x03`, >= v0.3), offset `0x18` =
  little-endian `0x40e00000`, offset `0x1c` = little-endian length of the
  uEnv string, offset `0x20` = 0, offset `0x24` = little-endian `64` (MiB),
  offset `0x28` = 0, rest zero. Read back `0x20000 0x60` and verify.

Procedure (do not execute):

1. Preflight offline hash checks of helper SPL, raw U-Boot proper, fitImage,
   uEnv bytes, synthetic header bytes; record hashes. Confirm Stage-N1 is
   running (`STATUS ... ncm=1 zero_nand=0`) and no concurrent operator; take
   host/device leases in the real run. The read-only backup (section 5) should
   already exist; this test writes no NAND.
2. From Stage-N1 COM4 send `REBOOT_FEL`; wait for `1f3a:efe8`; verify
   `xfel version` is `AWUSBFEX ID=0x00188600(V851/V853)`.
3. Upload helper SPL to `0x28000`, read back `0xc000` bytes and compare
   SHA-256 `7555b3b7…ae0d`; `xfel exec 0x28000`; wait ~1 s; re-check `xfel
   version`; read `0x40f00000 0x60` and verify the CPRAMv01 64 MiB handoff
   record (`0x41525043` at +4, `0x3130764d` at +8, `0x034c5053` at +20,
   `0x40` at +36, zeros elsewhere; same as existing runner).
4. Upload and hash-read-back on the host:
   - `xfel write 0x40e00000 uEnv.txt` → read back exact length, compare SHA-256;
   - `xfel write 0x20000 fel-header.bin` → read back `0x60`, compare;
   - `xfel write 0x42400000 fitImage` → read back 12,419,515 B, compare
     SHA-256 `23f540f1…5c3f`;
   - `xfel write 0x42000000 uboot-proper.bin` → read back 221,448 B, compare
     SHA-256 `4c8b1c9a…08a8`.
5. `xfel exec 0x42000000` once; do not retry automatically.
6. Observe with bounded timeout (no UART0): host polls USB for the product
   recovery NCM gadget (`0525:a4a1`, `enx020000000001` / ifindex); if present,
   verify DHCP (`192.168.51.100/24` from `.2`), TCP `192.168.51.2:19996`
   (`PRODUCTION_RECOVERY_OK`), or Dropbear SSH login; record
   `dmesg`/`/proc/cmdline` via recovery SSH if available. Success = USB
   recovery appears and reports kernel `7.2.13-c2a`, `c2a_no_ovl`, and the
   expected U-Boot/FIT boot. Absence of USB at timeout is a FAIL (no serial
   console exists).
7. Recovery/cleanup: because NAND was never written, a physical power cycle
   (or the previously proven host RTC S3/wake path) returns installed gp2only
   Boot0 → Stage-N1. Verify COM4/NCM Stage-N1 `ncm=1 zero_nand=0`, verify
   mtd0/mtd2 hashes and all backup partition hashes unchanged. If any USB/lease
   cleanup is needed, follow the existing safe runner cleanup; no retries.

## 5. Read-only NAND backup of current mtd0..mtd5 + bad-block map (DO NOT RUN YET)

Specification only; no NAND/USB operation was performed. This backup is a
prerequisite to any flash, for the restore plan, and for proving the RAM test
changed nothing.

- **Method:** boot the already-audited RAM-only preview/flasher Linux (its DT
  disables SPI0, so the MTD driver does not own the controller; `zero_nand=1`
  path, pins in `tools/v851se-bench/src/pins.rs`/phase2c evidence) via the
  existing FEL helper flow. Stage the reviewed static ARM
  `tools/v851se-nand-bringup/spinand-reader/v851se_spinand_ro_dump.c` binary
  (build source in Git; `out/` binary is not committed; expected build hash
  `8a3f71d5…49e9` in `out/SHA256SUMS`). It maps SPI0/CCU/PIO via `/dev/mem`
  read-only, uses only opcodes `9f/0f/13/03` (never reset/feature-set/write/
  erase), and streams main+spare raw pages with per-page `0xc0` ECC status.
- **Run two independent passes** of:
  `v851se_spinand_ro_dump --dump-range --start-page 0 --page-count 65536 --page-size 2048 --spare-size 64 --pages-per-block 64 --meta-file <private>/passN.status > <private>/passN.raw`
  Each raw file must be exactly **138,412,032 bytes** (1024 blocks × 64 pages
  × 2112 B) and each status file exactly **65,536 bytes**. Verify both pass
  hashes and both status hashes match each other; verify the per-page manifest
  with the existing offline `fel_spinand_raw_reader.py verify-dump-passes`
  (checks page bytes/status, no uncorrectable pages, dual-pass equality).
  Do not publish any raw/private bytes.
- **Partition coverage / hashes:** the raw image spans mtd0..mtd5 at the fixed
  byte ranges (`0x0/1MiB`, `0x100000/3MiB`, `0x400000/1MiB`,
  `0x500000/16MiB`, `0x1500000/16MiB`, `0x2500000/91MiB`); compute private
  per-partition SHA-256s and sizes without printing secure_storage contents.
  `mtd2 secure_storage` is captured only for private rollback integrity; it is
  never written, printed, committed or uploaded. Known checks to compare:
  mtd0 gp2only `2042dd93…1819`, mtd2 `f5fb04aa…53ec`; historical mtd1 old FIT
  `0a20eacf…` (if still present) and mtd3 Stage-N1 `e1364b40…` (from prior
  evidence) are informative only, the fresh dump is authoritative.
- **Bad-block map:** derive factory bad-block markers from the raw OOB bytes
  of pages 0/1 in each block (0x00 marker; `verify_boot0_raw_layout.py` uses
  first spare byte), cross-check against a read-only
  `v851se_mtd_ubi_tool --list-mtd` run in the current Stage-N1/RAM Linux
  (partition-local `bad_blocks[]`), reconcile to device-global block numbers
  (mtd partition first block + local index), and record both forms plus
  non-0xff marker bytes. Do not trust the old "676" note alone: it lacks
  global/local context.
- **Storage:** keep raw image, status files, manifest and logical partition
  extracts only in private storage outside Git (not printed/committed);
  stage only hash/size receipts on `jlap-build` if approved. The older
  2026-11-26 factory backup (`add074a8…2344`, status `de2f2560…cc31`) is not
  reachable here; do not substitute it with this fresh Stage-N1 backup.

### Missing/required tools for these specs (not created here)

- `xfel` on the live Windows/WSL host (not `jlap-build`); helper/proper/FIT
  artifacts and the `v851se_spinand_ro_dump` ARM binary must be built/staged
  from tracked source and hash-verified before use.
- A reviewed host transfer/runner for the two-pass raw dump over the RAM
  preview USB gadget (existing phase2c scripts are not in Git/not on
  `jlap-build`); only specification is provided here. No new shell scripts
  were added; new host tooling added in this PR is Rust
  (`v851se-write-set`).
