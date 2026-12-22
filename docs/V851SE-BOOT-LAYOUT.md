# V851SE NAND boot layout candidate (#1066)

**Status: build-only candidate. NOT bootable, NOT flash-safe, no hardware or NAND
write was used to produce this document.** It defines the offline layout that the
Yocto metadata, the kernel device tree and the SPL read window now share, and it
records which values are observed, chosen or still unproven.

## Evidence grades

| Grade | Values |
|---|---|
| **Observed** (private stock MTD/UBI backups, 2026-11-17) | MTD-visible geometry 4096 B page / 128 B OOB / 256 KiB erase, 128 MiB total; stock partitions `boot0` 1 MiB, `uboot` 3 MiB, `secure_storage` 1 MiB, `sys` 123 MiB; stock `sys` UBI uses 492 erase units of 256 KiB; stock SquashFS rootfs 12,976,128 B |
| **Hypothesis, not proven** | Physical chip geometry 2048 B page / 64 B OOB / 128 KiB erase (multi-plane simulation explains the doubled MTD view); actual JEDEC ID; ECC/OOB layout; bad-block map; BootROM scan rules |
| **Chosen for this candidate** | Partition offsets and sizes below, SPL read window, root device index, UBI geometry arguments, size budgets |
| **Unproven** | Anything boots; anything can be restored; the EROFS/FIT images fit their budgets |

## Partition map

Defined once in [`meta-sunxi/recipes-kernel/v851s3-dtb/files/v851se-yunlian.dts`](../meta-sunxi/recipes-kernel/v851s3-dtb/files/v851se-yunlian.dts)
and cross-checked against the machine and SPL sources by
[`.ci/v851se-root-medium-proof.py`](../.ci/v851se-root-medium-proof.py).

| MTD | Label | Offset | Size | End | Content |
|---:|---|---:|---:|---:|---|
| 0 | `boot0` | 0x0000000 | 1 MiB | 0x0100000 | BootROM/Boot0 slots (8 x 128 KiB), stock-compatible |
| 1 | `uboot` | 0x0100000 | 8 MiB | 0x0900000 | FIT: U-Boot proper + kernel + board DTB |
| 2 | `rootfs` | 0x0900000 | 16 MiB | 0x1900000 | Immutable EROFS system, mounted read-only |
| 3 | `persist` | 0x1900000 | 32 MiB | 0x3900000 | UBI, volume 0 `persist` (UBIFS), mounted at `/persist` |
| - | unassigned | 0x3900000 | 71 MiB | 0x8000000 | Not referenced; no OTA layout is defined |

The map is CatPlay's own. It deliberately does not import the reference
V851S3 offsets (`v851s3-aic8800d80` uses boot0/kernel/rootfs/persist at
1/8/16/16 MiB) or the stock `sys` UBI layout.

## Boot chain and root policy

1. BootROM loads the CatPlay eGON SPL from MTD0.
2. The SPL's raw SPI-NAND reader reads the FIT from MTD1 and boots it directly
   (`CONFIG_SPL_OS_BOOT`); U-Boot proper is not required in the OS path.
3. The FIT contains kernel + DTB only (`fit-erofs-light`: `INITRAMFS_IMAGE = ""`).
4. `C2A_APPEND = "console=ttyS0,115200 root=/dev/mtdblock_bbt_ro2
   rootfstype=erofs ro"`: `console=ttyS0` is UART0 (the `serial0` alias on
   PH9/PH10, enabled in the kernel DTS exactly as the Yunlian U-Boot board DT
   uses it), so 8250 console output cannot attach to the Bluetooth UART2
   (the next 8250 index, `ttyS1` in the source model; serdev binds UART2, so
   Linux registers no tty for it at all). The kernel mounts MTD2 through the
   read-only bad-block-aware block device, then `c2a-overlay-init` pivots to a
   tmpfs overlay.
5. `carlinkit-init` runs `carlinkit_otalib ultraboot`, which mounts `/persist`
   from the `persist` MTD partition (UBI volume 0) before loading board state.

**Why not a FIT ramdisk:** `fit-erofs.conf` embeds the whole EROFS image in the
FIT and pins it in RAM permanently (its own comment says so). This board has
64 MiB RAM with a 16 MiB CMA request; the page-cache `mtdblock` root is the
safer candidate. The ramdisk path remains a documented alternative only.

## SPL read window

`CONFIG_SPL_SUNXI_SPI_NAND_FIRST_BLOCK=4`, `BLOCK_COUNT=32` in
[`v851se_yunlian_defconfig`](../meta-sunxi/recipes-bsp/u-boot/files/v851s3/v851se_yunlian_defconfig):
32 good 256 KiB blocks from 1 MiB = the whole 8 MiB MTD1 partition.

- Prior observed FIT size: 3,733,855 B (3.56 MiB), from the earlier full-image
  CI text manifest. Headroom in the 8 MiB window: ~4.4 MiB.
- The reader counts only **good** blocks, so bad blocks reduce usable capacity.
  A FIT writer must skip bad blocks with the same convention; no writer is
  validated here.
- The FIT staging window in RAM is `0x41000000..0x42000000` (16 MiB), so an
  8 MiB NAND window stays inside the SPL's own staging ceiling.

## Persist UBI geometry

MTD3 is 32 MiB of 256 KiB PEBs = 128 PEBs, with 4096 B pages:

| Value | Formula | Result |
|---|---:|---:|
| LEB size | PEB - 2 header pages = 262144 - 8192 | 253,952 B |
| Bad-block reserve | 128 x 20 / 1024 (kernel `get_bad_peb_limit` truncates), `MTD_UBI_BEB_LIMIT=20` | 2 PEBs |
| Layout volume | two copies | 2 PEBs |
| Usable PEBs | 128 - 2 - 2 | 124 (~30.0 MiB) |
| `UBINIZE_ARGS` | page / PEB / sub-page | `-m 4096 -p 262144 -s 4096` |
| `MKUBIFS_ARGS` | page / LEB / max LEBs | `-m 4096 -e 253952 -c 128 -x zlib` |

The shared `conf/system/include/c2a/persist/ubifs.conf` keeps its 128 KiB-PEB
defaults for the other boards; `v851se-yunlian.conf` overrides them. `-c 128`
is the reference convention (the filesystem maximum may exceed the volume's
usable LEBs; UBIFS mounts against the volume's actual count).

## Runtime components invoked by the boot path

Asserted by [`.ci/tests/test_v851se_rootfs_components.py`](../.ci/tests/test_v851se_rootfs_components.py):

- `hostapd` and `wpa-supplicant` in `C2A_SYSTEM_PACKAGES`; `v851s3/shared.conf`
  removes `wpa-supplicant`, so this machine restores it through
  `RDEPENDS:packagegroup-core-c2a:append`. `hostapd_boot.rs` execs
  `/usr/sbin/wpa_supplicant` for `p2p0`.
- `catplay` and `catplay-g-iphone` installed by
  `meta-sunxi/recipes-system/c2a-initrd-image.bbappend`.
- `carlinkit-init` runs `carlinkit_otalib ultraboot`; `c2a-x-ro` creates
  `/persist`; `boot_persist.rs` finds the MTD partition named `persist` and
  mounts `/dev/ubiN_0` as UBIFS.

## Offline validation

```sh
python3 .ci/v851se-root-medium-proof.py --report /tmp/root-medium.json
python3 .ci/check-v851se-config.py
python3 -m unittest discover -s .ci/tests -p 'test_v851se_*.py' -q
python3 -m unittest discover -s .ci/boot -p 'test_*.py' -q
```

All pass. The proof rejects: a root device index that does not match the DTS
partition order, an initrd/UBI root with a ramdisk-less FIT, overlapping or
unaligned partitions, an SPL window that differs from the FIT partition, UBI
arguments that differ from the MTD geometry, a missing kernel EROFS/UBI/MTD
feature, and a partition map beyond 128 MiB. It still reports
`rootfs_bootability_verified: false` and `flashable: false`.

## Remaining gaps (exact)

1. **Build receipt (acceptance check 4) is not produced.** This environment has
   no Docker/BitBake toolchain, and the last full build tree is gone. A full
   `c2a-system-bundle` + `virtual/bootloader` + `virtual/dtb` build must run on
   a provisioned host after lease/capacity/conflict checks, then record the
   actual FIT size, EROFS size, partition occupancy and SHA-256 manifest.
2. **Physical NAND identity and recovery.** Chip ID, ECC/OOB, bad-block map,
   BootROM scan and a tested restore path remain unproven; no partition table
   can be trusted as physical until then.
3. **Console visibility is fixed in source, not on hardware.** `console=ttyS0`
   now targets UART0 on PH9/PH10 (see above); whether those pads are reachable
   on the PCB is unproven, and no USB `ttyGS0` console exists (userspace never
   instantiates an ACM function).
4. **Audio/display/input/gadget minimums.** See the audit table below: the
   headless dongle intentionally has no DRM/SOUND/INPUT stack, so only the USB
   gadget path and packaged services are "usable image" minimums. `g_iphone`,
   UDC/MFi wiring and the actual NCM/ACM function instantiation are not proven
   by config alone and need hardware evidence.
5. **CMA placement** under 64 MiB remains unmeasured. Offline only the request
   (`CONFIG_CMA_SIZE_MBYTES=16`) and the 64 MiB memory node are known; the base
   is assigned at boot. Measure with `dmesg | grep -i cma`,
   `/proc/meminfo` (`CmaTotal`/`CmaFree`) and the reserved-memory entries, then
   compare against the FIT staging (`0x41000000..0x42000000`), FDT load
   (`0x43000000`), SPL stack/malloc/BSS and the kernel Image range.
6. **No flashing or OTA bundle** is defined for these partitions; writing them
   would itself be a separate, hardware-authorized step.

## Usable-image minimums (offline audit)

"Usable" here means the headless CarPlay/Wi-Fi/BT dongle can reach its packaged
services, not that a display or speaker exists. Evidence is source-level only.

| Requirement | Evidence in this tree | Status |
|---|---|---|
| Debug console | `console=ttyS0,115200`; `&uart0` PH9/PH10 enabled; `serial0` alias | Source-consistent; PCB access unproven |
| BT transport | `&uart2` PE10-PE13 serdev with `aic,aic-bt`; next 8250 index is `ttyS1` in the source model (serdev binds it, so no tty is registered for UART2) | Source-consistent; radio needs hardware |
| USB device mode | `CONFIG_USB_MUSB_HDRC/SUNXI`, dual role, `USB_CONFIGFS`, `USB_CONFIGFS_ACM/NCM`, `g_iphone` module | Config-level; UDC/MFi wiring unproven |
| USB recovery gadget | `carlinkit-otalib` `recovery_gadget.rs` creates an NCM configfs gadget | Packaged-source evidence |
| Persist state | UBI on MTD3, volume `persist`, `/persist`, `boot_persist.rs` | Layout arithmetic only; mount needs hardware |
| Wi-Fi | AIC8800 SDIO host + firmware package (separate wireless suites) | Out of this document's scope |
| Display / audio / input | `CONFIG_DRM`, `CONFIG_SOUND`, `CONFIG_INPUT_*`, `CONFIG_HID_SUPPORT` are deliberately unset in the shared V851 defconfig | Exact gap if the product ever needs them: a kernel-config + DTS + packaged-source audit, then hardware proof |
| Rootfs boot source | EROFS on MTD2 via `mtdblock_bbt_ro2`; `MTD_BLOCK_BBT_RO=y` | Source-consistent; boot unproven |
