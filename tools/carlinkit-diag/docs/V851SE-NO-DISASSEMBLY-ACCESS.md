# V851SE: non-invasive access options (2026-11-17)

Goal: inspect actual SoC, RAM, MTD and hardware video/G2D interfaces **without opening the case, flashing, or modifying persistent firmware**.

## Evidence quality

**Observed on this unit**
- Stock firmware upload `firmware.swu` includes Tina-style `sw-description`, U-Boot recovery image (Linux 4.9.191), and an Android-style kernel container naming `v851se-perf1`: strong indirect evidence of Allwinner V851SE.
- Windows USB ETW captures from USB-A and both USB-C orientations enumerate only `05ac:12a8` (emulated iPhone). Readable USB configuration 2 exposes an iAP2-style HID descriptor; no ADB/FEL has appeared on normal cold boots.
- This model's vendor GUI includes `getversion.cgi`, `submition.cgi`, `downfile.cgi`, `setprop.cgi`, etc., from previous inspection.

**Prior art, NOT demonstrated on this stock build**
1. CatPlay's [V851S guide](https://github.com/catplay-labs/catplay-firmware/blob/master/docs/V851S.md) documents `submition.cgi` parameter injection to start `adbd` on Wooboobox firmware at `192.168.1.101`, then connecting to TCP 5555; after obtaining a shell, writes Allwinner's `sunxi_dump` marker and reboots into FEL. **Do not assume the same injection or sysfs path works on this V851SE build.** ADB over Wi-Fi is not guaranteed to require Android; `adbd` may be shipped as a Linux userspace daemon.
2. An [Anyka variant with the identical vendor model string](https://github.com/catplay-labs/catplay-firmware/issues/2) confirms command execution through `submition.cgi` using the `filename` field and HTTP `Accept` header. This establishes a *possible* path, not a verified exploit on this Allwinner firmware. The report warns about concurrent CGI requests and corrupted large dumps.
3. Another [V851S device reverse-engineering project](https://github.com/gxcreator/aa-smartbox-re) captured **brief boot-time ADB** on a different board; neither our Windows PnP polling nor ETW saw any such enumeration on this V851SE.
4. Allwinner [U-Boot documentation](https://docs.u-boot.org/en/v2024.07/board/allwinner/sunxi.html) describes FEL `1f3a:efe8` entered by a physical button, failed boot media, an SD card magic image, or software/bootloader instruction. No board-specific external FEL button or software FEL pathway has been confirmed on this unit.
5. CatPlay's custom [`g_iphone` implementation](https://github.com/catplay-labs/catplay/blob/master/usb/catplay_iap2_usb_host/g_iphone/gadget/f_iphone.c) includes USB vendor commands to launch **its own** recovery/gadget userspace helpers. They are NOT verified on vendor stock firmware; sending arbitrary vendor commands might unexpectedly switch roles or reboot. Do not send them during discovery.

**Identity caveat:** different SoCs report `v851se-yunlian-cp` ([Anyka](https://github.com/catplay-labs/catplay-firmware/issues/2), [Ingenic](https://github.com/f-io/LIVI/issues/368)); trust live `/proc/cpuinfo`, device tree and flash layout if a shell is obtained, not marketing/model string.

## Practical recommended order (no case opening)

1. **Offline Wi-Fi read-only reconnaissance** using [`windows-wifi-readonly.ps1`](../windows-wifi-readonly.ps1): read the known `getversion.cgi` endpoint and check whether ports 22 (SSH), 23 (Telnet), or 5555 (ADB) already accept connections. No command injection, settings updates or port scanning of arbitrary hosts.
2. Once back online, inspect the saved report. If `adbd` is absent but this looks like the Wooboobox web interface, separately evaluate a **single, minimal, non-persistent CGI test**. Do not start a persistent root service without explicit user approval and a plan to stop it. Test only on the user's own dongle.
3. If a read-only shell works, run `uname -a`, `cat /proc/cpuinfo`, `cat /proc/meminfo`, `cat /proc/mtd`, `ls /dev/g2d /dev/cedar_dev /dev/video* /dev/disp* 2>/dev/null`, and inspect `/sys/class/sunxi_dump` existence without writing to it. Record boot environment and flash manufacturer before considering a **verified full backup**. Store secrets/private partitions privately.
4. **Only after a verified shell** consider a deliberately opt-in software reboot to FEL, matching the **actual** SoC/driver interface. No firmware writes. FEL `version`/ID first, then carefully size-matched read-only backup.
5. If Wi-Fi is unavailable or shell blocked, evaluate any *external* pinhole reset/FEL control only with model-specific documentation, or remain with offline firmware analysis. Avoid arbitrary vendor USB commands, mismatched recovery images, and shorting unidentified pads.

## Offline-access constraint

The Windows laptop has one active physical network adapter (`WiFi`) and a Tailscale virtual adapter that depends on it. Switching the laptop to the dongle hotspot can temporarily disconnect the remote development shell. The prepared PowerShell script runs **locally**, so reconnect to normal Wi-Fi afterward; then the remote shell can read the saved report. Alternatively use Ethernet/USB tethering if available. A phone on cellular can keep the ChatGPT conversation available independently.

## 2026-11-17: first **live Wi-Fi** inventory (confirmed)

Captured locally with `windows-wifi-readonly.ps1` while Windows Wi-Fi was joined to the dongle AP, then retrieved after reconnecting to normal Internet. The private report contains the device UUID; **do not upload it publicly**.

- Laptop Wi-Fi IPv4: `192.168.50.101` (no default gateway was reported).
- Dongle HTTP management: `http://192.168.50.100/cgi-bin/getversion.cgi` returned HTTP 200.
- Version fields: `system_version:202507291728CA`, `protocol_version:20250410143955`, `product_Model:v851se-yunlian-cp`, `platform:v851se`, `custom:yunlian`.
- TCP 80 open. TCP 22 (SSH), 23 (Telnet), and 5555 (ADB) **timed out**. This does **not** prove the services are absent; filtering or binding differences are possible.
- `192.168.1.101` was **unreachable** in this network; it is the address used by CatPlay's Wooboobox guide, not this unit's observed IP.
- No CGI submission, injection attempt, settings change, service start, authentication attempt or firmware write was performed.

**Next candidate:** validate whether the vendor `submition.cgi` endpoint accepts the documented temporary adbd start command. This is **state-changing** (launches a process), and works on some related devices only; request explicit approval and prepare a one-shot reversible test rather than assuming the firmware is identical. If enabled, use read-only shell inventory first; postpone the sysfs FEL marker and reboot.
