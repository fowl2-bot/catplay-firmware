# FORESEE F35SQA001G UBI rootfs + persist image builder and verifier

Offline tooling to build and verify a Stage-N1 UBI container image for the
FORESEE `F35SQA001G` SPI-NAND on the V851SE `ubi` MTD partition
(`0x02500000..0x08000000`, 91 MiB). The image carries:

| Volume | vol_id | Type | Contents |
| --- | ---: | --- | --- |
| `rootfs` | 0 | UBIFS (`dynamic` by default, `static` supported) | runtime `/opt/catplay` payload + generated Stage-N1 hooks (`start-bt.sh`, `start-wifi.sh`) |
| `persist` | 1 | UBIFS, `dynamic` | pre-populated OverlayFS `upper/` + `work/` and `catplay/hostapd.conf.example` (placeholders only) |

`nand_init.c` mounts volume `rootfs` read-only at `/mnt/rootfs` as UBIFS
(the pinned kernel has `CONFIG_MTD_UBI=y`, `CONFIG_UBIFS_FS=y` and
`CONFIG_MTD_UBI_BLOCK` disabled) and the optional `persist` volume at
`/mnt/persist` for the OverlayFS upper/work directories, exposing the
merged view at `/mnt/runtime`.

Everything here is offline: no USB, `jLap`, `xfel` or other hardware
commands, and no private data. Tests use strictly synthetic fixtures.

## Host tool availability (checked 2026-11-26)

* `mkfs.ubifs` — **not found** on the host PATH.
* `ubinize` — **not found** on the host PATH.
* A read-only scan of
  `/data/workspace/v851se-integration-20261121-reviewed/` (depth-unlimited,
  executable-name match) found **no** `mkfs.ubifs`, `ubinize` or
  `ubiformat` binaries.

Consequence: on this host the real-UBIFS build path cannot run. The
builder therefore also implements a **pure-Python UBI container packer**
that is layout-compatible with mtd-utils `ubinize` (verified against
`libubigen.c`/`ubinize.c` semantics: data volumes from PEB 2, volume
table copies at PEB 0/1, 0xFF padding, identical header field placement)
and clearly fails closed when a real payload build is requested without
the host tools.

## Hardware geometry and budget

| Parameter | Value |
| --- | ---: |
| Page / OOB | 2048 + 64 bytes |
| Pages per block | 64 → **128 KiB PEB** (`peb_size=131072`) |
| `min_io_size` / `sub_page_size` | 2048 / 2048 |
| `vid_hdr_offset` | 2048 (libubigen default: `round_up(64, sub_page)`) |
| `data_offset` (`leb_start`) | 4096 (`round_up(2048+64, 2048)`) |
| `leb_size` | **126976** = `peb_size − 2×min_io` |
| `ubi` partition | `0x02500000..0x08000000` = `0x05B00000` = **728 PEBs** |
| Bad-block reserve | `ceil(728 × 20/1024)` = **15 PEBs** (kernel `CONFIG_MTD_UBI_BEB_LIMIT` default 20/1024, rounded up conservatively) |
| Usable for volumes | 728 − 15 = **713 PEBs**, of which 2 are the layout volume |

The builder enforces `2 + rootfs_pebs + persist_pebs ≤ 713` and the
verifier rejects any declared or written PEB budget that overruns it.

## UBI on-media format notes

* EC header: 64 bytes at PEB offset 0, magic `UBI#` (`0x55424923`),
  CRC32 over bytes 0..59 stored big-endian at offset 60.
* VID header: 64 bytes at `vid_hdr_offset` (2048), magic `UBI!`
  (`0x55424921`), same CRC scheme. `nand_init.c` reads the layout volume
  `vol_id` (`0x7FFFEFFF`) from VID offset 8.
* Layout volume: internal `vol_id = 0x7FFFEFFF` (`UBI_LAYOUT_VOLUME_ID` =
  `INT_MAX − 4096`), `compat = 5` (`UBI_COMPAT_REJECT`), two LEBs with
  the volume table duplicated at `lnum 0` (PEB 0) and `lnum 1` (PEB 1).
* Volume table: 128 × 172-byte records (`sizeof(struct
  ubi_vtbl_record)`), CRC over the first 168 bytes of each record.
  Unused records are 168 zero bytes plus their CRC (canonical empty
  record CRC `0xF116C36B`). On-flash `vol_type` is 1 (dynamic) / 2
  (static) — the 3/4 values from the `UBI_IOCMKVOL` ioctl ABI are never
  written on flash.
* **CRC convention:** UBI stores `crc32(UBI_CRC32_INIT=0xFFFFFFFF,
  data)` — kernel `crc32_le` with *no* pre/post inversion, mtd-utils
  `mtd_crc32`, and the bitwise loop in `nand_init.c`'s
  `valid_ubi_header()`. In Python: `zlib.crc32(data) ^ 0xFFFFFFFF`
  (e.g. `"123456789"` → stored `0x340BC6D9`, the complement of the
  standard `0xCBF43926`). All three implementations are cross-checked
  in the unit tests.

## Usage

```sh
cd /data/workspace/catplay-nand-bringup/ubi-rootfs

# real build (requires host mkfs.ubifs + ubinize, e.g. mtd-utils):
python3 build_ubi_rootfs.py --stage-dir /path/to/opt-catplay-payload \
    --output-dir out

# wrap pre-built UBIFS payloads produced elsewhere:
python3 build_ubi_rootfs.py --stage-dir /path/to/payload --output-dir out \
    --rootfs-image prebuilt/rootfs.ubifs --persist-image prebuilt/persist.ubifs

# no host tools and no prebuilt payloads: emits ubinize-ready staging trees
# + ubinize.cfg and FAILS with exit 2 and a clear explanation.

# offline synthetic test image (never flash to hardware):
python3 build_ubi_rootfs.py --stage-dir fixture-dir --output-dir out --synthetic

# verify any raw UBI image for this target (fails closed):
python3 verify_ubi_image.py out/ubi.img

# run the full offline test suite:
python3 -m unittest discover -s /data/workspace/catplay-nand-bringup/ubi-rootfs -v
```

Stage payload requirements: a directory (or tar/tar.gz via `--stage-tar`)
containing an executable `catplay_c2a` at its root or in `bin/`, optional
`modules/*.ko` (the hooks search `$STAGE/modules`, then
`$CATPLAY_ROOTFS/lib/modules/7.2.13-c2a`, then `/lib/modules/7.2.13-c2a`).
Payloads that already ship `start-bt.sh`/`start-wifi.sh` are rejected unless
`--force-hooks` is given, so proven hooks are never silently overwritten.

### Generated hooks

`l3b-start.sh` runs `start-bt.sh` then `start-wifi.sh` before launching the
application. To keep the global proven 6-module AIC8800 load order from
`WIFI-BT-FIX-EVIDENCE.md` intact across the two hooks:

* `start-bt.sh` loads modules 1–2 (`aic8800_bsp`, `aic8800_fdrv`) —
  `aic8800_bsp` runs `aicbt_init()` during the `aic8800_fdrv` power-on
  handshake;
* `start-wifi.sh` loads modules 3–6 (`crc_ccitt`, `btrtl`, `hci_uart`,
  `aic8800_btlpm`), waits for `wlan0`, brings it up, and only then starts
  `hostapd` reading `$CATPLAY_PERSIST/catplay/hostapd.conf`
  (`/mnt/persist/catplay/hostapd.conf`) **at runtime**. No credentials are
  ever embedded in the image or hooks; hostapd is refused while the shipped
  `CHANGE_ME_` placeholders remain, and the config file itself is never
  part of the rootfs image.

Both hooks preserve the USB ACM+NCM diagnostic gadget (no gadget sysfs
writes, no UDC bind/unbind), always return after setup and always
`exit 0` so the staged application still launches.

## Verifier (`verify_ubi_image.py`)

An independent parser that re-derives everything from the raw image
without trusting the builder, and fails closed (exit 1) on the first of:

* EC/VID magic, version or CRC32 mismatch on any PEB;
* inconsistent `vid_hdr_offset`/`data_offset`/`image_seq` across PEBs;
* missing, duplicated or non-dynamic layout volume copies; differing
  volume-table copies; any of the 128 record CRCs failing; non-canonical
  unused records; bad `vol_type`/`alignment`/`data_pad`/`upd_marker`;
* `rootfs`/`persist` records missing, misnamed or with zero reservations;
* non-contiguous LEB mappings, duplicate `(vol_id, lnum)`, PEBs mapped to
  non-existent volume records, static `data_size`/`used_ebs`/`data_crc`
  mismatches, nonzero `data_size` on dynamic volumes;
* declared or written PEB budget overrunning 728 minus the 15-PEB
  bad-block reserve;
* incompatibility with `nand_init.c`'s read-only attach gate
  (`ubi_layout_vid_offset()`): the first PEB with a valid EC header and a
  layout-volume VID header must present `vid_hdr_offset = 2048`;
* image size not a PEB multiple, zero, or larger than the 91 MiB
  partition.

## Files

| File | Purpose |
| --- | --- |
| `build_ubi_rootfs.py` | builder: staging assembly, hooks, `ubinize.cfg`, host-tool pipeline, pure-Python UBI packer, budget checks, auto-verification |
| `verify_ubi_image.py` | independent raw UBI verifier (fails closed) |
| `test_ubi_rootfs.py` | 53 offline unit tests, synthetic fixtures only |

## Test results

```text
$ python3 -m unittest discover -s /data/workspace/catplay-nand-bringup/ubi-rootfs -v
...
Ran 53 tests in ~7s

OK
```

Coverage: CRC convention cross-implementation vectors; F35 geometry and
budget relations; synthetic build + CLI verify (dynamic and static
rootfs); corruption/overflow rejection (EC/VID/vtbl CRC flips, magic
flips, volume rename, budget overrun, image-seq mismatch, duplicate
lnum, LEB gaps, truncation, partition overrun, layout loss, orphan
volume, static data corruption, empty image); hook content (module order,
runtime AP config path, no hardcoded credentials, gadget preservation,
always-exit-0); `ubinize.cfg` structure; prebuilt-payload wrapping;
emit-only failure message; tar extraction (happy path + path-traversal
rejection); missing `catplay_c2a`; hook-overwrite protection; builder
budget rejection.
