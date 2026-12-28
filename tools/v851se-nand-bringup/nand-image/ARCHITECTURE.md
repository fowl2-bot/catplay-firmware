# Stage-N1 offline NAND bring-up

`build_nand_stage1_fit.py` builds the static ARM PID 1, both DTBs, a shared gzip
newc initramfs and two unsigned external-data FITs with `mkimage -E`. The FITs
carry CRC32 checks for each of the three payloads. Build, verify and run the
offline tests from this directory.

```sh
python3 build_nand_stage1_fit.py
python3 verify_nand_layout.py
python3 -m unittest discover -s /data/workspace/catplay-nand-bringup/nand-image -v
(cd out && sha256sum -c SHA256SUMS)
```

## NAND and DTBs

The generator uses the diagnostic build's `board-ram-only-l3b.dtb` as the base.
It checks `/chosen/bootargs = "rdinit=/init"`, the 64 MiB bank at
`/memory@40000000`, and the peripheral-mode USB controller at
`/soc/usb@4100000`. The RAM-preview DTB explicitly disables
`/soc/spi@4025000`. The NAND-MTD DTB enables that controller, preserves its
pinmux and sampling settings, and puts this map under `spi-nand@0/partitions`.
Both DTBs are decompiled and checked after compilation.

| Partition | Start | End exclusive | Linux MTD access |
| --- | ---: | ---: | --- |
| boot0 | `0x00000000` | `0x00100000` | Read-only |
| uboot | `0x00100000` | `0x00400000` | Read-only |
| secure_storage | `0x00400000` | `0x00500000` | Read-only |
| fit_a | `0x00500000` | `0x01500000` | Writable |
| fit_b | `0x01500000` | `0x02500000` | Writable |
| ubi | `0x02500000` | `0x08000000` | Writable |

The boundaries align to 128 KiB and 256 KiB erase blocks. The pinned SPL
configuration uses 4,096-byte pages and 64 pages per block. Its
`FIRST_BLOCK=4` and `BLOCK_COUNT=12` therefore cover the 1–4 MiB U-Boot
partition. FIT A starts at block 20 on that geometry and block 40 on the
128 KiB geometry. The proposed UBI partition has 91 MiB of physical space
before bad blocks, UBI metadata and reserve. The actual NAND ID, page and
erase geometry, ECC and BootROM SPL replication still require board validation.

## Boot chain

The recommended chain is **BootROM → SPL → U-Boot proper → Stage-N1 FIT →
Linux**. SPL reads a CRC32-checked **firmware FIT** carrying U-Boot proper
from the existing 1–4 MiB loader window. The pinned SPL has
`CONFIG_SPL_OS_BOOT=y`, but its NAND window selects the firmware FIT and
its raw image fallback is disabled. U-Boot proper reads the **Linux FIT**
from the `fit_a` MTD partition and then runs `bootm`. Direct SPL-to-Linux
would require a different NAND window and a separate initrd and FDT
handoff proof. FIT B reserves space for a future slot. The current chain
has no A/B selection or automatic retry.

The reference proper build has `CONFIG_CMD_MTD=y` and
`CONFIG_BOOTCOMMAND="bootm 0x41000000"`. Its control DT lacks
`fit_a` and its default command assumes a preloaded FIT. For the NAND
chain, proper needs the same fixed partition layout in its **control DT**
and boot logic equivalent to the following. The read length is specific
to the current NAND-MTD FIT and is rounded up to a 4 KiB page. The named
partition constrains reads to that slot even when skipping bad blocks.

```text
setenv bootargs rdinit=/init
setenv bootm_low 40000000
setenv bootm_size 02000000
setenv bootm_mapsize 02000000
setenv initrd_high 41000000
setenv fdt_high 41000000
setenv verify yes
if mtd read fit_a 41000000 0 836000; then bootm 41000000#conf-1; fi
```

For the RAM-preview chain, the FIT is preloaded at `0x41000000` and proper
uses the same `bootm` settings. This build produces the Linux FITs. A
NAND-installable SPL and proper firmware container with the new control DT
and boot command are separate bring-up prerequisites.

## Stage-N1 runtime

PID 1 retains the L3b USB gadget and serial protocol over `/dev/ttyGS0`
(COM4 on the reference host). It supports `PING`, `STATUS`, `MEM`, `BUS`,
`DMESG`, `SH <cmd>`, `WDT` and `REBOOT_FEL`. Presence probes use
`O_PATH`, so reporting `/dev/watchdog*` does not start a watchdog.
`WDT` reports kernel boot-watchdog policy and per-device boot status and state
when sysfs exposes them. The pinned kernel has boot watchdog handling enabled
and `CONFIG_WATCHDOG_SYSFS` disabled, so per-device boot status and state can
report `unknown`. The Linux DT retains the RTC `mode-usb` reboot mode.
`STATUS` reports `zero_nand=1` only for an absent `/dev/mtd0`, `0` when the
node exists, or `unknown` on other probe errors.

A child finds the uniquely named `ubi` MTD partition at the expected offset
and size. If it is unattached, the child checks CRCs on an existing UBI
erase-counter and layout-volume header using the read-only MTD node before
requesting attach. Blank NAND does not enter the auto-initializing UBI attach
path. Attaching an existing UBI device and mounting persistence can perform
normal UBI/UBIFS recovery and writes within the UBI partition.

- `rootfs` mounts read-only at `/mnt/rootfs` as UBIFS. It can contain a
  `rootfs.erofs` regular file, which mounts there using the pinned kernel's
  file-backed EROFS support. A raw `rootfs` EROFS UBI volume uses a
  read-only `/dev/ubiblock*` device and requires `CONFIG_MTD_UBI_BLOCK=y`.
  The supplied Image has that option disabled.
- The optional UBIFS `persist` volume mounts at `/mnt/persist`.
  OverlayFS uses its `upper` and `work` directories with the read-only
  lower mounted at `/mnt/rootfs`, exposing the merged view at
  `/mnt/runtime`. If persistence or overlay setup fails, the lower remains
  usable directly.
- The launch script configures NCM at `10.42.0.2/24`. It tries `/opt/catplay`
  in initramfs, then in the mounted runtime and lower root. The runtime
  contract is an executable `catplay_c2a` in the staging directory or its
  `bin/` subdirectory. Optional `start-bt.sh` and `start-wifi.sh` hooks run
  first and must return after setup. The hooks and application inherit
  `CATPLAY_STAGE`, `CATPLAY_ROOTFS` and `CATPLAY_PERSIST` and should
  preserve the diagnostic gadget.
- If the NAND runtime is unavailable or exits, `/etc/l3b-start.sh` uses the
  L3b TCP 9001 receiver bound to the NCM address. The archive size cap is
  8,192 BusyBox 512-byte blocks (4 MiB). The receiver compares the exact
  `sha256sum` output before extraction. Only the receiver and expected hash
  are embedded, with no stage-2 archive or runtime assets in either FIT.

## 64 MiB DRAM verification

The verifier uses the actual `Image` and matching kernel `System.map`,
each external-data FIT, each DTB, the initramfs, and the pinned 212,192-byte
`u-boot.bin` and linked ELF. A native host fixture runs the extracted
U-Boot `boot_ramdisk_high`, `boot_relocate_fdt`, `fdt_initrd` and the original
LMB address-selection function over the modeled bank and reservations. It
checks copied initrd bytes, the FDT `/chosen` properties and the initrd
reservation. The `bootm` FIT kernel is an uncompressed ARM Image, so there
is no bootloader kernel decompression buffer in this path.

| Range | Phase and use |
| --- | --- |
| `0x41fff000..0x42000000` | SPL firmware FIT header probe page |
| `0x43a00000..0x43c00000` | SPL downward stack allowance and configured 1 MiB simple heap |
| `0x43c00000..0x43e80000` | SPL stack pointer through BSS ceiling. BSS starts at `0x43e00000`. |
| `0x42000000..0x42033ce0` | Measured proper binary span, including the linked BSS bound |
| `0x42000000..0x42100000` | U-Boot proper linked window |
| `0x42c00000..0x44000000` | Conservative proper relocation, stack, heap and metadata allowance after SPL exits |
| `0x40000000..0x40008000` | ARM kernel startup and page table allowance |
| `0x40008000..0x408063a4` | Actual kernel Image |
| `0x408063a4..0x40856b14` | Linked kernel tail through BSS |
| `0x41000000..0x41836000` | FIT input window for either file, including NAND read page rounding |
| `0x40c00000..0x40c04e46` / `0x40c00000..0x40c0504e` | FIT FDT load, RAM-preview / NAND-MTD |
| `0x40d00000..0x40d3222e` | FIT initrd load |
| `0x40fc5000..0x40fcce46` / `0x40fc4000..0x40fcc04e` | Host-observed FDT destination, including `0x3000` padding |
| `0x40fcd000..0x40fff22e` | Host-observed initrd destination and FDT reservation |
| `0x43000000..0x44000000` | Illustrative Linux 16 MiB CMA allocation after U-Boot exits |

The verifier checks exclusive endpoints against `[0x40000000, 0x44000000)`
and checks simultaneous use separately for each boot phase. Bootloader
reservations expire at Linux entry. The 296,348-byte unpacked newc archive
is unpacked by Linux into dynamically allocated rootfs pages. The verifier
does not assign those pages a fixed physical address. SPL stack depth,
proper's target relocation, Linux CMA placement, live boot and radio
runtime memory remain unmeasured. Both variants pass the offline checks
with zero overlaps in the checked phases. All 18 unit tests pass.

## Artifact sizes and SHA-256

Checksums for files under `out/` are also in `out/SHA256SUMS`.

| File | Bytes | SHA-256 |
| --- | ---: | --- |
| `out/Image` | 8,381,348 | `03c4c638a12b8cc629a5fdb6fb933e957816facd67fbc6f451437af6a2f99668` |
| `out/nand_init` | 18,828 | `6c3c37efd508e7aebd55e0bf621991665e00be9393416a79418ab654d920eab0` |
| `out/initramfs.cpio` | 296,348 | `af779e8148fd663dcdef673e31b487fda13ea2071dad47f2acfe24a07afc792c` |
| `out/initramfs.cpio.gz` | 205,358 | `d4f9d2bb0ea7f79243dbfa0e09e8fb2ff3ada75c436b7e2a5bb6e62dbac5e0cf` |
| `out/board-ram-preview.dtb` | 20,038 | `bded8c7442bfbad7e8c54ecf22518e3b448575eadc70a2b0e60fb276ca354e64` |
| `out/board-nand-mtd.dtb` | 20,558 | `e708d2d5d5b4edfb60f5906e1b6adf671f883cb9f787081d96c4f1f9b8f0d9a3` |
| `out/stage-n1-ram-preview.fit` | 8,607,984 | `7238ad31d782cce74dc886212b5b585b7cde63aac85b338f90f1b682da03ccb3` |
| `out/stage-n1-nand-mtd.fit` | 8,608,496 | `e1364b40116909018c6687fdf86505ba05c614eb690864cabd2fb4738067aebb` |
| `l3b-start.sh` (embedded as `/etc/l3b-start.sh`) | 2,819 | `8874fc852d5d337efcc4b493ef7b9fb5fdefc1bad3d365485400366ccc210e9a` |
| Diagnostic `busybox` input | 271,840 | `b5b26c9016e30f340b28acae4a28dba9dadeddf07bd10dca299fd25c7f1b782c` |
| Pinned `v851-main/u-boot.bin` input | 212,192 | `4bade3e2903f627c8715e77de1dd00d561ea9d7679e8957080a7dbf51d4a3920` |
