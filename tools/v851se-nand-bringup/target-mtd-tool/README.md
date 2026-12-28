# target-mtd-tool — V851SE MTD writer + UBI volume initializer

Freestanding **static ARMv7** (Linux 7.2.13-c2a, EABI) tool that writes raw
images to the V851SE's FORESEE F35SQA001G SPI-NAND partitions
(`writesize=2048`, `erasesize=131072`, `oobsize=64`), verifies them
byte-for-byte, and initializes the Stage-N1 `ubi` MTD partition as a UBI device with the
`rootfs` and `persist` dynamic volumes. (Note: Yocto images label mtd5 `persist`
and use `--write-mtd --expect-name persist` rather than Stage-N1 `--ubi-init`.)
No libc: raw `svc #0` syscalls,
`_start` entry, `-nostdlib -nostartfiles -static`.

```
mtd0 boot0           0x00000000 .. 0x00100000   1 MiB   (--mode fixed)
mtd1 uboot           0x00100000 .. 0x00400000   3 MiB   (--mode stream)
mtd2 secure_storage  0x00400000 .. 0x00500000   SACRED — NEVER TOUCHED
mtd3 fit_a           0x00500000 .. 0x01500000  16 MiB   (--mode stream)
mtd4 fit_b           0x01500000 .. 0x02500000  16 MiB   (--mode stream)
mtd5 ubi             0x02500000 .. 0x08000000  95420416 B = 728 PEBs
                                                       LEB 126976, 713 usable
```

## IRONCLAD secure_storage guard

Enforced **before any `O_RDWR` open or `MEMERASE`** on every write/erase
command:

1. `/dev/mtd2` is always refused, regardless of labels.
2. Any partition whose `/sys/class/mtd/mtdN/name` normalizes
   (case-insensitive, non-alphanumerics stripped) to `securestorage` is
   refused — forged labels like `Secure_Storage` are caught.
3. Any partition whose sysfs `offset`/`size` range overlaps
   `[0x00400000, 0x00500000)` is refused.
4. A partition the kernel reports without `MTD_WRITEABLE` is refused.
5. `--expect-name`/`--expect-size` are mandatory and must match the device
   exactly (sysfs name + `MEMGETINFO` size) before a single block is erased;
   geometry must be exactly `writesize=2048`/`erasesize=131072`.

The unit tests additionally assert that the guard fires with **zero erases,
zero writes and zero `O_RDWR` opens** for every refusal vector, and the mock
flash layer independently rejects (and flags) any attempt to touch the
sacred region.

## Usage

```
v851se_mtd_ubi_tool --list-mtd

v851se_mtd_ubi_tool --write-mtd --dev /dev/mtdN --expect-name NAME \
    --expect-size BYTES --input PATH|- [--mode stream|fixed|preserve] \
    [--input-offset BYTES] [--input-size BYTES] [--dry-run]

v851se_mtd_ubi_tool --preflight --target DEV NAME SIZE MODE INPUT \
    [OFFSET SIZE] [--target ...]

v851se_mtd_ubi_tool --ubi-init --dev /dev/mtdN --expect-name ubi \
    --expect-size 95420416 --rootfs-mib R --persist-mib P [--dry-run]
```

* `--list-mtd` — read-only JSON inventory of mtd0..15: index, name, size,
  erasesize, writesize, oobsize, offset and a full `MEMGETBADBLOCK` scan
  (`bad_blocks[]`, partition-local block indices).
* `--write-mtd --mode stream` (uboot / fit_a / fit_b / raw ubi) — erases the
  good blocks the image needs, skips bad blocks (`MEMGETBADBLOCK`, data
  shifts forward into the next good block), writes page-aligned data
  (trailing partial page padded with `0xFF`), **erases every remaining
  trailing good block in the partition** (removes stale Stage-N1 UBI PEBs),
  then reads back **every written good block** and fails loudly (exit 4) on
  any byte mismatch.
* `--write-mtd --mode fixed` (1 MiB packed boot0) — input block *i* goes to
  physical block *i*; a bad slot is skipped **without shifting** later
  copies (what the BROM expects), then verified byte-for-byte.
* `--write-mtd --mode preserve` (full-partition or slice/streaming raw
  restore, e.g. 91 MiB mtd5 backup) — input block *k* stays at physical
  block *k* (or `(input_offset / erasesize) + k` for a slice) and a known
  factory bad block is skipped without shifting later blocks. Without
  `--input-offset`/`--input-size`, the input must equal the full partition
  size. With `--mode preserve --input-offset BYTES --input-size BYTES`, the
  input is a block-aligned slice; `--input - --input-size BYTES` streams
  the slice from stdin without any local copy. Input is consumed in order,
  each good block is erased/written/read back immediately, and bytes for a
  bad block are consumed and discarded (so a 64 MiB dongle can restore the
  95,420,416 B mtd5 raw backup in 16 MiB slices or streamed slices).
* `--preflight --target ... [OFFSET SIZE]` — validates every target's guard,
  input size, optional preserve slice offset/size, mode, bad-block map and
  capacity with read-only opens only; all targets must pass before any write
  is attempted.
* `--ubi-init` — checks `name=="ubi"` (Stage-N1 live NAND layout), `size==95420416` and that R+P fits
  within 713 usable 126,976-byte LEBs (≤ 86 MiB); erases all good PEBs;
  attaches via `/dev/ubi_ctrl` `UBI_IOCATT` (`mtd_num=N`,
  `vid_hdr_offset=2048`, `disable_fm=1`); creates dynamic volume 0
  `rootfs` (R MiB) and volume 1 `persist` (P MiB) via `UBI_IOCMKVOL` on
  `/dev/ubi0`; prints a JSON summary. The kernel auto-formats an empty UBI
  volume on the first `mount -t ubifs`.

Exit codes: `0` ok · `1` io error · `2` usage · `3` REFUSED (guard) ·
`4` read-back verification mismatch. All state reports are single-line JSON
on stdout; refusals also print `REFUSED: ...` on stderr.

## Kernel ABI (verified)

`_Static_assert`ed at compile time against the target kernel's
`include/uapi/mtd/mtd-abi.h` and `include/uapi/mtd/ubi-user.h`
(7.2.13-c2a):

| constant       | value      | struct (size)                       |
|----------------|------------|-------------------------------------|
| `MEMGETINFO`   | 0x80204d01 | `struct mtd_info_user` (32)         |
| `MEMERASE`     | 0x40084d02 | `struct erase_info_user` (8)        |
| `MEMGETBADBLOCK` | 0x40084d0b | `__kernel_loff_t` (8)             |
| `UBI_IOCATT`   | 0x40186f40 | `struct ubi_attach_req` (24, `disable_fm` at offset 14) |
| `UBI_IOCDET`   | 0x40046f41 | `__s32`                             |
| `UBI_IOCMKVOL` | 0x40986f00 | `struct ubi_mkvol_req` (packed, 152) |

## Build & verify (offline)

```
./build.sh
```

1. Builds and runs the host unit tests (`-DHOST_TEST`, 1,021 checks): a mock
   `/sys/class/mtd` tree, mocked `MEMGETINFO`/`MEMERASE`/`MEMGETBADBLOCK`/
   `UBI_IOCATT`/`UBI_IOCMKVOL` ioctls and a synthetic 128 MiB backing flash
   with kernel-accurate semantics (MEMERASE needs an O_RDWR fd, refuses bad
   blocks, only programs erased cells). Covers `--list-mtd`, stream + fixed
   writes with bad-block skipping, read-back mismatch failure, `--ubi-init`
   (vid_hdr_offset 2048, disable_fm 1, volume ids/names/sizes) and every
   secure_storage refusal vector, including zero-erase `--dry-run` proofs.
   Preserve tests cover slice offsets, stdin streaming, mtd5 local bad block
   676 / global 972, and a full 95,420,416 B mtd5 identity restore whose 727
   good blocks match the input byte-for-byte while the bad block stays
   untouched.
2. Cross-compiles `out/v851se_mtd_ubi_tool` with the freestanding ARMv7
   flags (`-Os -nostdlib -nostartfiles -static -no-pie -Wl,-e,_start`).
3. Verifies the ELF with the toolchain readelf/objdump: ELF32, ARM,
   `ET_EXEC`, no `PT_INTERP`, no `.dynamic`, `svc #0` syscalls, and the
   MTD/UBI ioctl constants present in the code (`out/readelf.txt`,
   `out/objdump.txt`).
4. Writes and verifies `out/SHA256SUMS` (`sha256sum -c`).

## Files

* `v851se_mtd_ubi_tool.c` — the tool (ARMv7 target + HOST_TEST mock hooks)
* `test_v851se_mtd_ubi_tool.c` — host unit tests with the mock flash layer
* `build.sh` — offline build, test, verify, checksum
* `out/v851se_mtd_ubi_tool` — the deliverable static ARMv7 binary
* `out/SHA256SUMS` — checksums of the binary and its source

## Scope

This directory only produces the binary and offline evidence. It performs no
live-hardware access (no `xfel`, no `jLap`, no USB) and never touches
`orch`, private backups, other `catplay-nand-bringup` directories or any
`/data/workspace/v851se-*` worktree except the read-only toolchain and the
kernel UAPI headers used for verification.
