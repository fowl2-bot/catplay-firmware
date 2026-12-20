# AX1800 NAND fallback-track inventory and compile-only probe shortlist

Orch #1058. Offline inventory of the two preserved AX1800 vendor updates, an
explicit AX1800-versus-AX1800M determination, and a smallest-first
compile-only feasibility probe shortlist.

Reviewed 2026-12-21 against `catplay-firmware` base
`27b786e53d21d9b3e43638384393e9a8da82b022` and private reference
`/data/workspace/catplay-reference` at
`ae51f5cadbfcb7f4478ca3662aea966de2eda254`.

This is not a device report, flash instruction or recovery procedure. No
AX1800 device was accessed, no vendor image was flashed or executed, and no
vendor binary is copied into this repository. V851SE remains the priority
firmware track (#991).

## Inputs and provenance

Private reference repository: `/data/workspace/catplay-reference`, HEAD
`ae51f5c` ("Preserve three exact original stock firmware packages",
2026-12-02). `sha256sum -c SHA256SUMS` passes for every entry.

| Reference path | Original inventory name | Bytes | SHA-256 | MD5 | Internal version |
| --- | --- | ---: | --- | --- | --- |
| `vendor/firmware/ax1800/ax_202510270944.swu` | `ax_carplay_only.swu` | 15,274,048 | `300a6b2048270c0bd8ffd9ff58d7f125407f117188ef4125151433ceff4fb89f` | `1e0912e1725ddfad65ddca0b68a92e60` | `202510270944C` |
| `vendor/firmware/ax1800/ax_202603120932.swu` | `ax_combined.swu` | 15,593,536 | `ecf63d9e6d878a020fb7e204d9407c213d379eebee661816ae09de2ae9eac22e` | `b872265edc21af5fe47489cd17058648` | `202603120932CA` |

Provenance chain: user-supplied files recovered 2026-12-02 ->
`vendor/firmware/README.md` filename mapping -> `SHA256SUMS` ->
`vendor/metadata/firmware-inventory.json`. The internal
`/etc/config.ini` version strings match the two filenames, and both say
`platform=AX1800`. Filenames alone are not provenance; the hashes and the
internal version strings are.

## Package structure

Both files are the same AX vendor OTA container: a 131,072-byte ASCII header
followed by two payload sections. The header declares `img_type`, `img_name`,
`img_size`, `img_md5`, `img_crc`, `check_img=1`, `bs_size=131072` and
`ota_img_packet_md5`. The payload MD5s were re-computed independently and all
match the header, and the payload consumes the file exactly.

| Component | Offset | Size | SHA-256 | Notes |
| --- | ---: | ---: | --- | --- |
| A `xImage` | 131,072 | 3,088,448 | `96ddd0a56d4329db936e1414b082f2d81f818384f5eddf59b861c1f2e28b4e8c` | U-Boot legacy uImage, MIPS, `Linux-4.4.94`, load/entry `0x80f00000` |
| A `rootfs.squashfs` | 3,219,520 | 12,054,528 | `3aeb5cbc65fcdc32766bf9e970ca337fd1abaa294a42bbabec002108e8586934` | SquashFS 4.0, LZO, 131,072-byte blocks, 710 inodes |
| B `xImage` | 131,072 | 3,088,448 | `29260efdd6b45421650fa1eab4d099513920c199b456717df125004ed32d1315` | Same uImage header fields; different payload |
| B `rootfs.squashfs` | 3,219,520 | 12,374,016 | `240e15e32eb87d74cef4d5a0038d4e727432d16cc29e1217ae2eb2622efb6ffd` | SquashFS 4.0, LZO, 131,072-byte blocks, 702 inodes |

Kernel payloads decompress to 6,743,296 bytes each:

| Image | Decompressed kernel SHA-256 | Embedded DTB |
| --- | --- | --- |
| A | `ed9f58bc9e5b5fe0b4e4c1834c537391e4d2157a6ac3b5c787382686bec88a49` | 16,023 bytes, `582b8b982f098724a393ade00819b8e0012c464a181fc2c84bb438f95bea3b9c` |
| B | `b29670c3a78579cb464c5278bddf9d0aacde7a6c73514059158d84bdc42f8bef` | Identical to A |

The embedded DTB is the generic `ingenic,x1600_halley6_module_base` module
tree, not a product DTS. It contains no root `model` string and no partition
table. The two kernels carry different `Linux version 4.4.94` build strings:

- A: `#647 PREEMPT Mon Oct 27 09:55:47 CST 2025` (wangrf).
- B: `#197 PREEMPT Thu Mar 12 09:40:43 CST 2026` (tongw).

## Variant determination: older NAND AX1800, not AX1800M

**Determination (package- and source-level, not device-verified):** both
updates target the older NAND AX1800 board, an Ingenic X1600-family MIPS SoC
with SPI NAND, raw MTD kernel/rootfs and UBI-backed userdata. They are not
AX1800M NOR images.

| Observation | Class | Evidence |
| --- | --- | --- |
| Vendor platform string is `AX1800`, not `AX1800M`. | Package-level | `etc/config.ini` line 2 in both root filesystems. |
| Kernel is MIPS Linux 4.4.94 and prints `MIPS: machine is Ax1800`; the vendor toolchain is `gcc 5.2.0 Ax1800 r3.2.1-gcc520`. | Package-level | Decompressed `xImage` from both files. |
| Kernel contains the Ingenic SPI-NAND driver and UBI/UBIFS/SquashFS support (`ingenic_sfc_nand_read`, `spi nand read oob`, `don't support this nand manufactory`). | Package-level | Same kernel strings. |
| Root filesystem ships `nandwrite`, `nanddump`, `nandtest`, `flash_erase`, `mtdinfo` and the full UBI toolset. | Package-level | `usr/sbin/` in both images. |
| OTA writes kernel and rootfs to `/dev/mtdN` with `nandwrite` after `flash_erase`. | Package-level | `etc/ota_bin/ota_update_kernel.sh:38`, `etc/ota_bin/ota_update_rootfs_squashfs.sh:38`, `etc/ota_bin/ota_utils.sh:239,259`. |
| `userdata` is attached and mounted as UBIFS on an MTD partition. | Package-level | `etc/init.d/S21mount_ubifs:6`, `usr/bin/mount_ubifs.sh` (ubiattach/ubimkvol/mount -t ubifs). |
| OTA helpers refer to `kernel`, `kernel2`, `rootfs`, `rootfs2` and read an `ota` MTD partition. | Package-level | `etc/ota_bin/ota_local_method.sh` (`mtd_read_str ota`, `mtd_name_to_dev`). |
| Neither kernel nor extracted rootfs contains `AX1800M` or `X1600EN`. | Package-level | Full-string search of both kernels and both extracted root filesystems. |
| AX1800M is a separate revision: X1600EN, AIC8800, 16 MiB NOR; CatPlay's NOR machine uses `flash-nor.conf`, an EROFS base and `ax1800_spi_nor*` U-Boot targets, and the NOR package is documented as not supporting the older NAND board. | Source-level | `docs/Carlinkit Mini Ultra.md`, `docs/AX1800-X1600-BSP-CONNECTIVITY-GAPS.md`, `meta-carlinkit-mini/conf/machine/clk-mini-ultra-nor.conf`. |

The NAND inference does not rest on the product name. It rests on the
package's own update implementation (`nandwrite`/`flash_erase` to MTD,
UBIFS userdata), the kernel's SPI-NAND driver, and the absence of the NOR
product configuration. In the source tree,
`meta-carlinkit-mini/conf/machine/include/clk-mini-ultra/flash-nand.conf`
exists but is empty, while the NOR include is populated; the committed
AX1800 machines are the NOR `clk-mini-ultra-nor` and `clk-mini-ultra-nor-recov`
targets. The exact NAND part, capacity, ECC/OOB layout and MTD
offsets remain unknown: they are runtime facts resolved from `/proc/mtd`, and
the package does not embed them. The `kernel2`/`rootfs2` names show that the
vendor OTA expects redundant kernel/rootfs partitions, but they do not
establish an A/B selector, boot-health state machine or fallback rule.

## Root filesystem inventory

Both root filesystems are small Buildroot-style vendor trees (2020.02.1
string), extracted offline into scratch space as regular files only:

| Image | Regular files | Symlinks | Uncompressed bytes | Manifest SHA-256 |
| --- | ---: | ---: | ---: | --- |
| A (`...0944`) | 345 | 315 | 27,573,072 | `e5fbdef3c0b3d513b9a7a43a32c3366f1d6e210cbe366a1ec8d019ccf65d6be6` |
| B (`...0932`) | 339 | 313 | 28,242,053 | `35fdb2a525d0cf5d4219512665e1129bde3034a26fe784e215664d71477f5d7c` |

The counts are internally consistent with the SquashFS superblocks: 50
directories plus regular files plus symlinks gives 710 inodes for A and 702
for B.

Manifest format: one globally sorted `relative/path<TAB>size<TAB>sha256` line
per regular file, SHA-256 over the whole manifest text. The local extraction
receipt (`.manifest`, listing symlink targets and special files) is excluded.

Top-level layout in both: `bin dev etc lib media mnt module_driver opt proc root
run sbin sys tmp usr var` (the local `.manifest` receipt is not vendor
content).

### A versus B file-level differences

51 paths differ: 12 only in A, 6 only in B and 33 present in both with
different contents.

- **Only in A:** `usr/lib/{libAirPlay,libAirPlaySupport,libAudioConverter,
  libAudioStream,libCaptureScreen,libCoreUtils,libScreenStream,libSdAutoWrapper,
  libSdBridge,libSdCarplay,libSdProperty}.so`,
  `usr/lib/libprotobuf-lite.so.16.0.0`.
- **Only in B:** `etc/img/{05,11,12,13,14}.png`, `usr/bin/autoExtApp`.
- **Different in both:** `bin/busybox`, `etc/Client.crt`,
  `etc/Client.privatekey`, `etc/config.ini`, `etc/img/01.png` through `04.png`,
  `etc/init.d/S30custom_config`, six `module_driver/*.ko`
  (`aic8800_bsp`, `aic8800_fdrv`, `soc_gpio`, `soc_msc`, `soc_spi`,
  `utils`), `usr/bin/{MtpDaemon,adbd,lvgl_app,sdDongle,wifiManager}`,
  `usr/lib/{libSdAuto.so,libSdCommon.so,libSdUtils.so,libcrypto.so.1.1,
  libfdk-aac.so.2.0.1,libsdvenc.so}`, five `libnl-*` libraries,
  `usr/lib/os-release` and `usr/sbin/rfkill`.

The vendor inventory labels A "CarPlay only" and B "combined". The observed
payload differences are recorded above without mapping them to product
features; that mapping is not established by this inventory. `S30custom_config`
does show A selecting `box_type=cp` and B selecting `box_type=cp_aa`.

## Compile-only probe shortlist

Ordered smallest-first. "Compile-only" means no boot, flash, device access or
execution of vendor content.

| Rank | Probe | Build inputs | Expected cost | Risk notes |
| ---: | --- | --- | --- | --- |
| P1 | One-file freestanding MIPS32r2el ELF (`_start` + exit syscall, `-nostdlib -static`). | MIPS cross GCC + binutils. No libc. | Seconds, kilobytes. | Only proves the compiler/assembler/linker path. Toolchain provenance must be recorded. |
| P2 | Existing `tools/carlinkit-diag/mtd-ro-probe.c` as a static MIPS32r2el binary. | MIPS GCC plus a MIPS libc/sysroot. | Minutes, hundreds of kilobytes. | The tool hardcodes V851SE partition sizes and NAND geometry, so its AX1800 value is toolchain/sysroot coverage only. It cannot run without a device, and running it would be device access. |
| P3 | Rebuild one vendor kernel module (for example `soc_gpio.ko`). | Matching Ingenic 4.4.94 source, vendor config and MIPS toolchain. | Medium; source is absent. | Kernel/source provenance and config are unknown; a rebuild would not prove it matches the shipped module. |
| P4 | U-Boot `ax1800_spi_nand` target from the existing patch (board line is commented out). | U-Boot source, NAND config, MIPS toolchain. | Moderate build tree. | No verified NAND map or DRAM data; any artifact must be labelled NOT FLASHABLE. |
| P5 | Full NAND kernel plus rootfs image. | P1-P4 plus partition map, NAND geometry, bootloader and recovery evidence. | Heavy. | Not a fallback-track task; excluded. |

**Attempted: none.** No MIPS cross compiler, binutils emulation or target
sysroot exists in this offline workspace: host GCC is x86_64-only, `ld`
supports only x86 emulations, and a search under `/data/workspace` found no
MIPS toolchain. Obtaining one means either building a Yocto MIPS toolchain or
importing an external one. On this host (4 CPUs, 7 GiB RAM with about 3 GiB
available, and tens of GiB free disk) and against the V851SE priority track,
that is not "genuinely light" and would compete with the main build. P1 is
the first probe once a trusted toolchain exists.

## Limits and non-actions

- No AX1800 device was accessed; no observation here is device-verified.
- The NAND part, capacity, ECC/OOB layout, MTD offsets, bootloader provenance
  and recovery entry remain unknown.
- Vendor images are treated as untrusted data. Nothing extracted was executed.
- No flashing, NAND read/write, hardware change, network change, production
  promotion, secret use or GitHub Actions.
- No vendor binary, certificate, key or private image is committed.

## Reproduction

- Reference integrity: `cd /data/workspace/catplay-reference && sha256sum -c SHA256SUMS`.
- Package inventory:
  `python3 tools/carlinkit-diag/carlinkit_diag.py inspect <ax .swu>...
  --output <scratch>/inventory.json` and
  `python3 tools/carlinkit-diag/firmware_evidence.py <ax .swu>...
  --output <scratch>/board-evidence.json`.
- Rootfs contents, into scratch space only:
  `dd if=<ax .swu> of=<scratch>/rootfs.squashfs
  iflag=skip_bytes,count_bytes skip=3219520 count=<rootfs size>` then
  `unsquashfs -d <scratch>/root-a <scratch>/rootfs.squashfs` with an
  LZO-enabled squashfs-tools. This host lacked `unsquashfs` and liblzo, so the
  inventory used a local read-only SquashFS 4.0/LZO reader; the manifest
  SHA-256 values above are the comparison receipt.
