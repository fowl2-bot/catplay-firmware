# CatPlay V851SE FORESEE F35SQA001G boot chain (offline build)

This directory builds and offline-verifies the real-boot artifacts for the
V851SE (sun8iw21p1, 64 MiB DDR2) board with the soldered FORESEE
`F35SQA001G` SPI-NAND, confirmed live as JEDEC `0xcd 0x71 0x71`. No dongle,
live USB, `xfel`, `jLap`, or hardware command was used; nothing here has
been flash-tested yet.

## Artifacts (`out/`)

| File | Role |
| --- | --- |
| `sunxi-spl-f35sqa001g-5sfel.bin` (+ `.elf`) | eGON SPL, 6-second timed ROM FEL window + F35SQA001G NAND boot |
| `sunxi-spl-f35sqa001g-gp2only.bin` (+ `.elf`) | eGON SPL, explicit GP2-only FEL fallback (no timed window, no automatic GP2 arming) |
| `u-boot-f35sqa001g.bin` | U-Boot proper (control DTB appended at `_end`, `OF_SEPARATE`) |
| `uboot-proper-fit.itb` | SPL-loadable U-Boot proper firmware FIT: one `firmware` image, load/entry `0x42000000`, `crc32` hash, config `conf-1`, 301,926 bytes (well under the 3 MiB slot) |
| `SHA256SUMS` | Covers all six artifacts; `sha256sum -c` passes |

Rebuild with `./build-offline.sh` (toolchain:
`/data/workspace/v851se-boot-local-toolchain`, `arm-linux-gnueabihf-`).

## Verified chip facts baked into the build

`page_size=2048`, `oob_size=64`, `pages_per_block=64` (128 KiB block),
`page_count=65536` (1024 blocks = 128 MiB), JEDEC `0xcd 0x71`. On-die ECC
status in feature `0xc0` bits 4-5: `0x00` clean, `0x10` corrected, `0x20`
and `0x30` uncorrectable.

The SPL reader tests `(status & nand->ecc_mask) == nand->ecc_uncorrectable`
(`drivers/mtd/nand/spi/spl.c`). With `ECC_MASK=0x20`,
`ECC_UNCORRECTABLE=0x20` this rejects both `0x20` and `0x30` while
accepting `0x00` and `0x10`; no `spl.c` change is needed, and the unit
tests exercise all four status words. The pair also satisfies every
`spinand_spl_read()` validation rule (`value & ~mask == 0`).

Stock Boot0 keeps blocks `0..7`; the SPL loads the firmware FIT from the
3 MiB `uboot` slot at `0x100000` (block 8, `FIRST_BLOCK=8`,
`BLOCK_COUNT=24`, `IMAGE_OFFSET=0`). Bad blocks inside the slot are
skipped by both the reader and the flash writer.

## SPL behavior

### 6-second timed window (`sunxi-spl-f35sqa001g-5sfel.bin`)

Patches 0038 (timed FEL window, unchanged from
`spl-fel-window/0038-v851s-spl-5s-fel-boot-window.patch`) plus the
incremental
[`patches/0039-f35sqa001g-spl-wdt-ddr-and-nand-boot.patch`](patches/0039-f35sqa001g-spl-wdt-ddr-and-nand-boot.patch)
configure the real chip and close the DDR2-training watchdog gap.

| State on entry | Action |
| --- | --- |
| RTC GP2 `0x07090108` equals `0x5aa5a55a` | Clear GP2 and GP3 with readback checks, stop the window WDT, jump to ROM `0x20` for an untimed FEL session. |
| No GP2 request and GP3 `0x0709010c` differs from `0x43504635` | Set GP3 with readback, start the six-second WDT (`0x16aa0061`), jump to ROM. |
| No GP2 request and GP3 equals `0x43504635` | Clear GP3 with readback, stop the window WDT (`0x16aa0000` to MODE), arm the 16-second boot WDT (`0x16aa00b1`), continue through DDR2 training and SPI-NAND boot. |

### DDR2-training watchdog gap (closed by 0039)

`board_init_f()` now calls `sunxi_fel_boot_watchdog()` right before
`sunxi_board_init()` (DDR2 training), after the FEL window logic consumed
GP3 and stopped the window watchdog. It arms the sun20i WDT at its
longest direct 4-bit encoding, `wdt_timeout_map[16] == 0xb` (16 seconds),
so a DDR2-training hang resets the board instead of hanging forever; on
the timed-window build the reset reopens the ROM FEL window. Verified in
the disassembly: `board_init_f` at `0x247ac`–`0x24802`
(CFG `0xb4`, MODE `0xb8` with `movs r2, #177 @ 0xb1`, CTRL `0xb0`
`0x14af`, `dsb`), reached directly from the GP3-consume path
(`0x25008: b.w 0x247ac`) and from every no-request path.

### Explicit GP2 fallback (`sunxi-spl-f35sqa001g-gp2only.bin`)

`CONFIG_SUNXI_FEL_BOOT_WINDOW=n`, `CONFIG_SUNXI_FEL_EXPLICIT_ONLY=y`
(added by 0039): SPL and U-Boot proper never arm GP2 automatically.
SPL probes GP2 (`ldr [r?, #0x108]`, compare `0x5aa5a55a`); an explicit
request clears GP2 and jumps to ROM FEL untimed, otherwise boot
continues straight into the 16-second DDR2 WDT arm. The
`SUNXI_FEL_RECOVERY` panic/boot-failure hooks still deliberately
request FEL. Verified: no GP2 magic *store* anywhere inside
`board_init_f`; no GP3/window constants at all in this build.

## U-Boot proper

`TEXT_BASE=0x42000000`, Hush parser enabled. Control DT
(`arch/arm/dts/sun8i-v851s-yunlian.dts`) fixed partitions under
`flash@0` (verified by decompiling the built DTB):

| Partition | Offset | Size | Flags |
| --- | --- | --- | --- |
| `boot0@0` | `0x00000000` | `0x00100000` | `read-only;` |
| `uboot@100000` | `0x00100000` | `0x00300000` | `read-only;` |
| `secure_storage@400000` | `0x00400000` | `0x00100000` | `read-only;` |
| `fit_a@500000` | `0x00500000` | `0x01000000` | rw |
| `fit_b@1500000` | `0x01500000` | `0x01000000` | rw |
| `ubi@2500000` | `0x02500000` | `0x05b00000` | rw |

The six partitions are contiguous and cover exactly 128 MiB.
`allwinner,sample-mode = <1>`, `allwinner,sample-delay = <27>` and the
safe `spi-max-frequency = <5000000>` are kept.

### Boot command

```
wdt stop; setenv bootargs rdinit=/init console=ttyGS0,115200; setenv bootm_low 40000000; setenv bootm_size 02000000; setenv bootm_mapsize 02000000; setenv initrd_high 41000000; setenv fdt_high 41000000; setenv verify yes; if mtd read fit_a 41000000; then wdt start 0 16000; bootm 41000000#conf-1; elif mtd read fit_b 41000000; then wdt start 0 16000; bootm 41000000#conf-1; else mw.l 0x07090108 0x5aa5a55a; reset; fi; mw.l 0x07090108 0x5aa5a55a; reset
```

- Both slots are read whole into `[0x41000000, 0x42000000)`, exactly the
  bootm arena (`bootm_low`/`bootm_size`/`bootm_mapsize`), ending flush
  against U-Boot proper's text at `0x42000000`.
- The sun20i WDT tops out at 16 s, and a full 16 MiB read at the safe
  5 MHz DT clock takes ~30 s, so the command stops the DM watchdog
  around the reads and re-arms it (`wdt start 0 16000`) right before
  each `bootm`. A successful `bootm` never returns; the Stage-N1 app
  (`rdinit=/init`, `bootm 41000000#conf-1`) must service or stop the
  watchdog after handoff.
- Any failed read or failed `bootm` falls through to writing the GP2
  FEL request `0x5aa5a55a` to `0x07090108` and `reset`: the next SPL
  entry (either variant) honors it as an explicit, untimed FEL session.

### Firmware FIT

`its/uboot-proper-f35sqa001g.its` wraps `u-boot-f35sqa001g.bin`
(includes the appended control DTB) as a single `firmware` image,
`load`/`entry` `0x42000000`, `hash-1 { algo = "crc32"; }`, default and
only configuration `conf-1`. This matches
`CONFIG_SPL_LOAD_FIT=y` + `CONFIG_SPL_FIT_HASH_VERIFY=y` +
`CONFIG_SPL_FIT_REQUIRE_IMAGE_HASHES=y` + `CONFIG_SPL_CRC32=y` in SPL.
The FIT payload ends with the control DTB, so U-Boot proper finds it at
`_end` (`OF_SEPARATE`) after the SPL loads the image to `0x42000000`.
`dumpimage -l` prints hash `0x91d0b4a6`, equal to the host
`zlib.crc32` of the payload.

## Offline verification

Run `python3 -m unittest discover -s /data/workspace/catplay-nand-bringup/f35sqa001g-boot -v`
(41 tests, all passing):

- eGON headers of both SPL images: ARM branch `0xea000016` entering at
  `0x20060`, `eGON.BT0` magic, `length=0xe000` ≤ `CONFIG_EGON_MAX_SIZE`
  (`0x1e000`), additive checksum with stamp `0x5F0A6C39` recomputes to
  the stored value for both images.
- Disassembly (`arm-linux-gnueabihf-objdump -d`, saved as
  `build-5sfel/sunxi-spl-f35sqa001g-5sfel.objdump` and
  `build-gp2only/sunxi-spl-f35sqa001g-gp2only.objdump`):
  - GP2 probe compare and `cmp r?, #205 @ 0xcd` / `cmp r?, #113 @ 0x71`
    JEDEC gate in `spl_sunxi_spinand_load_image` in both variants;
  - 5sfel only: GP3 magic `0x43504635`, 6-second window arm
    (`movs r2, #97 @ 0x61`), eGON `boot_media` byte `0x28 == 4` gate,
    WDT stop word `0x16aa0000` on the GP3-consume path;
  - both: 16-second DDR2 WDT arm (`movs r2, #177 @ 0xb1`),
    `sunxi_fel_recover` shortest-interval reset;
  - neither build writes the GP2 magic automatically inside
    `board_init_f`.
- Control DTB (decompiled in
  `build-5sfel/u-boot-control-dtb.dts` and parsed directly):
  `secure_storage@400000` carries `read-only;`, all six offsets/sizes
  exact, partitions contiguous and total 128 MiB.
- FIT: load/entry `0x42000000`, crc32 matches, `conf-1` default,
  payload identical to `u-boot-f35sqa001g.bin`, 301,926 bytes < 3 MiB.
- `out/SHA256SUMS` and `sha256sum -c` inside `out/`.

## Flash placement (for the writer, not done here)

- Blocks `0..7`: `sunxi-spl-*.bin` in the stock Boot0 full-page stride
  (2048 data bytes per page, OOB skipped), bad blocks skipped forward.
- Block `8` onward: `uboot-proper-fit.itb` at logical offset 0 of the
  slot (same bad-block skip rule as the SPL reader), padded within the
  3 MiB slot.
- `fit_a`/`fit_b`/`ubi` contents are written by the deployment
  tooling, not by this build.

## Open items for hardware qualification

- The SPL runs SPI0 at the inherited `CONFIG_SPL_SUNXI_SPI_NAND_CLOCK_HZ`
  (100 MHz) while U-Boot proper uses the conservative 5 MHz DT clock;
  both need on-target validation against the F35SQA001G timing.
- The timed window still assumes the ROM leaves the WDT running and the
  WDT reset preserves RTC GP3/GP2 (Phase 2 of `spl-fel-window`).
- `bootm 41000000#conf-1` expects a Stage-N1-style app FIT (the
  8,608,464-byte `stage-n1-nand-mtd.fit` shape) in `fit_a`/`fit_b` with
  a `conf-1` configuration; it must service or stop the watchdog within
  16 seconds of handoff.
