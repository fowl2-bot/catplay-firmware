# Phase-3 F35SQA001G flasher toolkit

Offline tooling to pack the Boot0 window, plan/flash the fixed NAND
partition layout, and restore a factory image from a verified raw backup.
Everything here is strictly offline: no USB, `jLap`, `xfel` or other live
hardware commands are ever issued by these tools, and no private backups
are read.

Device profile: soldered FORESEE **F35SQA001G** SPI-NAND — 2048 B main +
64 B spare pages, 64 pages per 128 KiB erase block, 1024 blocks (128 MiB,
1 plane). Raw full-device image size: **138,412,032** bytes.

## Files

| File | Purpose |
| --- | --- |
| `nand_lib.py` | Shared geometry, IRONCLAD guards, plan model, device simulators, executor, target-script emitter |
| `pack_boot0_nand.py` | Packs a validated `eGON.BT0` SPL into the Boot0 window (blocks 0..7) |
| `plan_and_flash_nand.py` | Bad-block-aware MTD write planner (dry-run by default) |
| `restore_factory_nand.py` | Factory restore from a verified dual-pass raw backup |
| `test_phase3_flasher.py` | 46 offline unit tests incl. synthetic 128 MiB raw NAND simulator |

## Partition layout (fixed)

| MTD | Label | Range | Blocks |
| --- | --- | --- | --- |
| 0 | boot0 | `0x00000000..0x00100000` | 0..7 |
| 1 | uboot | `0x00100000..0x00400000` | 8..31 |
| 2 | **secure_storage** | `0x00400000..0x00500000` | 32..39 — **SACRED, NEVER TOUCHED** |
| 3 | fit_a | `0x00500000..0x01500000` | 40..167 |
| 4 | fit_b | `0x01500000..0x02500000` | 168..295 |
| 5 | `ubi` (`stage-n1`, default) / `persist` (`yocto`) | `0x02500000..0x08000000` | 296..1023 |

## Safety model

`secure_storage` (`mtd2`, blocks 32..39, `0x00400000..0x00500000`) is
protected by four independent layers:

1. **Plan build** — every label is normalised and checked against
   `secure_storage`/`mtd2`; every region (including custom partitions,
   raw writes and unaligned byte ranges like `0x3F0000..0x410000`) is
   checked for overlap *before* geometry validation.
2. **Step span guard** — re-asserted over the true assigned-block span,
   including bad-block shift.
3. **Executor** — `assert_block_writable` per block and a label re-check
   per step; a hand-forged plan cannot pass.
4. **Device backends** — `erase_block`/`write_page` refuse blocks 32..39.

Additionally the restore pipeline has *no code path* that extracts,
emits or writes the secure region, and after any restore execution a
before/after snapshot comparison re-asserts that it stayed untouched.

## Boot0 stride (empirical)

The stock Boot0 on our unit (45,056 bytes across all 8 copies) was
measured live (read-only) to use the **`full_page`** (2048 B/page)
stride; `brom_1024_per_page` failed its checksum. `pack_boot0_nand.py`
therefore defaults to `--stride full_page` and still supports
`--stride brom_1024_per_page` explicitly. Every packed image is
round-trip validated by wrapping it into synthetic 2048+64 raw blocks and
running `verify_boot0_raw_layout()` from
`../spinand-reader/verify_boot0_raw_layout.py` — the exact checker used
on the live dump.

## Usage

```sh
# Pack the 5s-FEL-window SPL into the 1 MiB Boot0 window (default full_page).
python3 pack_boot0_nand.py \
    --spl ../spl-fel-window/out/sunxi-spl-nand-5sfel.bin \
    --output boot0_packed.bin

# Plan a flash (DRY RUN by default: validates files, boot0 layout, guards,
# capacities and block assignments, prints the JSON plan).
python3 plan_and_flash_nand.py \
    --boot0-file boot0_packed.bin --uboot-file uboot.bin \
    --fit-a-file stage-n1-nand-mtd.fit --bad-blocks "12" \
    --out-script-dir out-scripts          # emits flash_plan.sh / flash_plan.ps1

# Real writes are hard-gated (ALL flags required, plus an MTD partition
# table pre-check before any erase). This offline tool has no live USB
# backend; --simulate-device runs a full file-backed rehearsal.
python3 plan_and_flash_nand.py \
    --boot0-file boot0_packed.bin --uboot-file uboot.bin \
    --fit-a-file stage-n1-nand-mtd.fit \
    --apply --backup-sha256 <64hex> --boot0-stride full_page \
    --spl-mode 5sfel --i-acknowledge-nand-write \
    --simulate-device rehearsal.bin

# Restore a factory image from a verified dual-pass raw backup.
python3 restore_factory_nand.py --backup factory_raw_backup.bin \
    --backup-sha256 <64hex> --bad-blocks "0,5" \
    [--apply --i-acknowledge-nand-write --simulate-device rehearsal.bin]
```

Restore extracts clean ECC-stripped main images for `boot0`,
`uboot` and the post-secure region (`0x00500000..0x08000000`), always
skipping `0x00400000..0x00500000`, validates the extracted Boot0 window
with the live-dump checker, then builds and (with `--apply`) executes a
read-back-verified restore plan over `mtd0`, `mtd1`, `mtd3`, `mtd4`,
`mtd5` — never `mtd2`.

Write semantics: `boot0` uses **fixed** block placement (copies at exact
blocks, bad blocks skipped); data partitions use **stream** placement
(data flows into the partition's good blocks, shifting past bad blocks,
matching `nandwrite`/`nanddump --omitbad` compaction). Full-partition raw
restore (factory `restore_factory_nand.py` uboot/post_secure slices) uses
**preserve** placement: block *i* stays at physical block *i* and a known
factory bad block is skipped without shifting later blocks, so a 728-block
mtd5 raw backup fits the 727 good blocks (e.g. skip local 676 / global 972).
Every step is verified by a per-block read-back comparison plus a compacted
SHA-256 check, and execution halts loudly on the first mismatch. Generic
target-script emission refuses preserve steps; use the target
`v851se_mtd_ubi_tool --mode preserve` commands for those.

## Tests

```sh
python3 -m unittest discover -s /data/workspace/catplay-nand-bringup/phase3-flasher -v
```

46 tests, fully offline. They cover: pack round-trips with the synthetic
SPL *and* the real `sunxi-spl-nand-5sfel.bin` through
`verify_boot0_raw_layout()`; every `secure_storage` bypass vector
(labels `secure_storage`/`mtd2`, blocks 32..39, raw writes at/over
`0x400000`, `0x3F0000..0x410000`, `0x4E0000..0x500000`, label spoofs,
forged plan objects) failing loudly before any write at both planner and
executor level; bad-block skipping and stream shift; read-back mismatch
detection halting the plan; dry-run/apply gating; partition-table
pre-checks; target script emission (never referencing the sacred
partition); and a full factory backup → extraction → restore → verify
round-trip on the synthetic 128 MiB raw NAND simulator, including a
byte-for-byte proof that `secure_storage` stays untouched.
