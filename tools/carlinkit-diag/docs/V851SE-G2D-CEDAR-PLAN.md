# V851SE graphics and video investigation — 2026-11-17

## Confirmed on this user's device

The stock firmware accepted a temporary Wi-Fi ADB shell via `submition.cgi`. Captured **locally, privately**: `sun8iw21` / `sun8iw21p1`, ARM Cortex-A7, 64 MiB DRAM, Linux `4.9.191`, 128 MiB NAND/UBI. Linux exposes both:

- `/dev/g2d`: character device major/minor `253:0`, owned root, permissions `0600`.
- `/dev/cedar_dev`: character device `150:0`, owned root, permissions `0600`.

The presence of a device node is **not evidence that its acceleration features work**, that its ABI matches public source, or that a video buffer from CarPlay can be passed through zero-copy.

## Relevant public source (not an ABI match yet)

- [YuzukiHD/TinyVision: Linux 4.9 G2D kernel driver](https://github.com/YuzukiHD/TinyVision/blob/master/kernel/linux-4.9/drivers/char/sunxi_g2d/g2d_driver.c)
- [YuzukiHD/TinyVision: Linux 4.9 G2D userspace header](https://github.com/YuzukiHD/TinyVision/blob/master/kernel/linux-4.9/include/linux/g2d_driver.h)
- [YuzukiHD/TinyVision: Linux 4.9 Cedar VE driver](https://github.com/YuzukiHD/TinyVision/blob/master/kernel/linux-4.9/drivers/media/cedar-ve/cedar_ve.c)
- [V851SE TinyVision sample kernel config](https://github.com/DongshanPI/TinyVision-v851se_TinaSDK/blob/master/device/config/chips/v851se/configs/tinyvision/linux/config-4.9)

The public Linux 4.9 G2D header defines classic blit and fill operations plus newer G2D V2X blend/mask operations (`G2D_CMD_BITBLT_H` `0x55`, `G2D_CMD_BLD_H` `0x57`). Their availability depends on which vendor driver and feature macros are compiled. The reference driver's `g2d_open` increments a user count and enables a hardware clock on first open — therefore **even opening a node is an active operation**, not part of the passive first test.

Cedar source exposes a driver-specific ioctl interface for VE allocation/configuration. Do not treat this as standard V4L2; `/dev/video0` was not present on the device.

The public TinyVision **sample board config has `CONFIG_SUNXI_G2D` disabled**, whereas this device has a G2D character node. This is a **material difference**; these references are for implementation discovery, **not proven exact vendor binaries**.

## Next experiment stages

1. **Passive runtime map** (prepared in `windows-wifi-adb-test.ps1`, no firmware changes): after temporary ADB access, read `/proc/modules`, `/proc/interrupts`, `/proc/mounts`, `/proc/partitions`, process effective UID via `/proc/self/status`, and list nodes/classes under `/dev` and `/sys`. Read-only metadata only. Preserve raw output locally in Git-ignored `reports/`; publish sanitised conclusions.
2. **Determine precise ABI:** map which G2D/Cedar driver is loaded/built-in, its kernel-version-specific code, exported sysfs attributes and any existing firmware multimedia libraries using evidence from the original firmware `firmware.swu`. Avoid arbitrary ioctl numbers and vendor USB commands.
3. **Controlled RAM-only test** (new explicit approval and a reproducible watchdog/cleanup plan): use known matching userspace ioctl structs to open G2D and composite two *test* images in allocated memory; verify output bytes and latency, never write flash/UBI nor modify the live CarPlay stream. The test may wake accelerator clocks. Separate Cedar decoder and encoder tests to avoid assuming one implies the other.
4. **Overlay prototype** only if hardware/CPU throughput suffices. Decide whether to intercept a decoded video framebuffer, modify frames in RAM, and re-encode, or alter the CarPlay display pipeline in another supported location. Access to an accelerator alone does not identify where the CarPlay frames are processed.
5. **Recovery and backups:** before firmware modifications, persistent patches, alternate kernels or FEL recovery boot experiments, obtain and verify a complete private flash backup. Avoid exporting `secure_storage`, pairing or MFi material to GitHub.

## Constraints

- No case opening requested.
- The laptop has one active Wi-Fi interface; the offline Windows PowerShell 7 capture must complete before reconnecting home Wi-Fi and resuming the tmux MCP connection.
- No changes to vendor boot mode, flash, user configuration or persistent services during passive diagnostics.
