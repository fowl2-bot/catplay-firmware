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

## 2026-11-17: expanded inventory from unattended Wi-Fi cycle

The first detached Windows orchestration cycle ran at **13:08–13:09 Melbourne time**, taking **39 seconds** end-to-end. Windows associated with the saved dongle WLAN profile, received its 192.168.50.x address, started temporary ADB using the previously approved CGI method, collected all diagnostic fields, stopped ADB, and restored the original WLAN profile. A separately launched 210-second Windows watchdog was armed as a fallback. No case opening, flash writes, USB driver changes, or boot-mode changes.

Private raw report: `reports/v851se/adb/v851se-adb-20261117T020838Z.json` (Git-ignored). **Do not commit or share the raw report.**

New runtime evidence:

- `cat /proc/self/status` showed `Uid: 0 0 0 0`, `Gid: 0 0 0 0`; the ADB shell is effectively **root**.
- `/proc/modules` listed only `aic8800_fdrv` and `aic8800_bsp` (wireless). G2D and Cedar do **not** appear as loadable modules in that snapshot; they are likely built into the kernel, but verify against kernel config/source.
- `/proc/interrupts`: IRQ **292** labelled `cedar_dev` and IRQ **298** labelled `5410000.g2d`, both **zero** at capture time. This only shows no recorded interrupts since boot; it neither proves inactivity during a real CarPlay session nor proves the engines are broken.
- `/dev/ion` exists (character device 10:63). No `/dev/dma_heap` was present. This suggests the legacy Android/Linux ION allocator route is available, but its API and buffer-export capabilities remain untested.
- `/dev/fb0` exists (29:0); the sysfs graphics class resolves to **`devices/platform/vfb.0/graphics/fb0`**, a virtual framebuffer. `/dev/disp` was absent. This dongle has no confirmed physical display scanout path.
- `/dev/g2d` remains present, and `/sys/class/g2d/g2d` resolves to a virtual G2D class device.
- The root filesystem is read-only SquashFS with a writable **UBIFS overlay** (`/dev/by-name/rootfs_data`); the diagnostic performed **no writes** to either. `/mnt/UDISK` is UBIFS.

**Implications:** design a small, separately authorised RAM-only G2D blit/fill test using the exact kernel/userspace ABI, then validate the output. Do not plan on overlaying the `vfb.0` framebuffer as if it were a visible car screen. The actual CarPlay frame path must still be located (decode/compose/re-encode or USB transport) before choosing an overlay architecture.

### Repeatability

- Source: `windows-wifi-launch.ps1` starts `windows-wifi-cycle.ps1` as a detached Windows process.
- The cycle uses Windows `netsh wlan` to join the saved dongle profile, executes `windows-wifi-adb-test.ps1 -StartAdb -NoPrompt`, and restores the prior WLAN in a `finally` block.
- A second detached watchdog attempts to restore the prior WLAN if the main process fails.
- Private JSON reports can be copied to the Git-ignored WSL `reports/v851se/adb/` directory **after** reconnecting; `-ReportDirectory` automates that copy.
- Captures can be read and sanitised through the `carplay` tmux session after connectivity returns.

### End-to-end automated report delivery verified

A subsequent run at **13:18:47–13:19:15** (28 seconds) used the standalone `windows-wifi-launch.ps1` with no manual Wi-Fi interaction. Windows changed WLAN, ran 23 ADB report sections, cleaned up the temporary daemon (TCP 5555 timed out again), restored the original WLAN, and **automatically copied the new raw JSON report into the Git-ignored WSL workspace** via the verified local WSL UNC share. The report-copy routine's initial missing-timestamp bug was fixed before this run. No raw identifiers or dumps were committed to GitHub.

This proves the workflow can be triggered through the `carplay` tmux MCP, survive temporary remote disconnection, and hand results back to the same local checkout. The main process and separate watchdog are Windows-side; no persistent background service is installed.
