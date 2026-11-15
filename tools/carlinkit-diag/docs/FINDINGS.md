# Offline firmware inventory results (2026-11-15)

These findings were **reproduced from the three supplied firmware files** by `carlinkit_diag.py inspect`. They establish the file layout, **not** the physical dongle's live memory, flash, USB configuration or recovery behaviour.

## V851SE: `firmware.swu`

- 22,881,280 bytes; SHA-256 `f85bf6c8630376fe52619d6de5dc9a31c7b1a046dd8873bb60c6837e3b085c60`.
- CPIO `070702` (CRC variant), five file entries. **Every entry checksum verified**.
- `sw-description` at offset **128**; 2,860 bytes.
- `recovery` at offset **3,108**; 7,122,148 bytes; U-Boot legacy image magic.
- `kernel` at offset **7,125,376**; 2,779,136 bytes; **Android boot image magic `ANDROID!`**. This is a container-type observation, not evidence the device runs Android.
- `rootfs` at offset **9,904,632**; 12,976,128 bytes; SquashFS 4.0, **gzip**, 616 inodes.
- `cpio_item_md5` at offset **22,880,884**; 174 bytes.

## AX1800: `ax_carplay_only.swu`

- 15,274,048 bytes; SHA-256 `300a6b2048270c0bd8ffd9ff58d7f125407f117188ef4125151433ceff4fb89f`.
- Vendor OTA header padded to **131,072 bytes**.
- `xImage` at offset **131,072**; 3,088,448 bytes; U-Boot legacy image magic.
- `rootfs.squashfs` at offset **3,219,520**; 12,054,528 bytes; SquashFS 4.0, **LZO**, 710 inodes.
- Individual `img_md5` hashes and the overall `ota_img_packet_md5` **all match**.

## AX1800: `ax_combined.swu`

- 15,593,536 bytes; SHA-256 `ecf63d9e6d878a020fb7e204d9407c213d379eebee661816ae09de2ae9eac22e`.
- Same **131,072-byte** header and payload offsets.
- `xImage` at offset **131,072**; 3,088,448 bytes; U-Boot legacy image magic.
- `rootfs.squashfs` at offset **3,219,520**; 12,374,016 bytes; SquashFS 4.0, **LZO**, 702 inodes.
- Individual and overall MD5 hashes **all match**.

## AX1800 comparison

- `xImage` size is identical but **contents differ** (different SHA-256).
- The combined root filesystem payload is **319,488 bytes larger** (compressed); **contents differ**.
- This component-level comparison cannot establish which binaries/packages are responsible. We should unpack root filesystems *offline* for a file-by-file diff in the next increment.

## Critical open questions

1. V851SE G2D driver and video engine *actual availability* and usable DMA buffers.
2. Actual RAM and NAND chip / partition layout on either live device.
3. USB/ADB access and safe recovery that requires **no flash**.
4. CatPlay V851S (128 MB target) compatibility with this exact V851SE board.
5. Touch reports in the CarPlay clock region, which could make local dashboard swapping relatively easy.

Full machine-readable evidence: `firmware-inventory.json` and `ax-firmware-diff.json`.

**No proprietary binary images are distributed in this package.**

## Additional static evidence and preparation (v0.3)

Offline `firmware_evidence.py` additionally validated **U-Boot legacy header CRC32 and payload CRC32** for V851SE `recovery` and both AX1800 `xImage` sections: **all passed**. The V851SE `kernel` Android boot container header reports `board_name=v851se-perf1`, `page_size=2048`, and an approximately 2.77 MB kernel blob. Android boot magic is only a container format, **not an Android operating system**.

Crucially, the V851SE manufacturer update flow **replaces recovery first**, then installs the kernel and rootfs in a later stage. This must not be treated as a safe development OTA mechanism. The document `BOARD-BUILD-HYPOTHESES.md` explains why no speculative flashable image is included.

Upstream CatPlay has a separate **AX1800M NOR** board port (16 MiB NOR); the repo's own documentation explicitly states that the **older AX1800 NAND** is unsupported by that flash package. Our AX1800 OTA layout is demonstrably different. Vendor model strings are not sufficient to select a firmware target.

Windows + WSL preparation now includes **full USB PnP InstanceIds and candidate serials** (Windows) and USB sysfs `serial`/bound drivers (Linux), plus guided before/after snapshots and optional authenticated shell-only readbacks. No live USB result has been observed yet.
