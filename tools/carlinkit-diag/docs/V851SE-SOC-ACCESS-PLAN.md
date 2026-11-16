# V851SE SoC-level access plan (research, 2026-11-17)

## Why not emulate a CarPlay head unit first?

CarPlay/iAP2 and the emulated iPhone USB gadget are well understood by CatPlay. The immediate project need is **read-only OS and hardware access** to identify flash, RAM, G2D and codec interfaces. Prioritise native boot/debug routes, not building another protocol implementation.

## Device identity caveat (important)

The shared vendor string `v851se-yunlian-cp` is **not reliable silicon identification**. Reports using that string describe [Anyka AK3918](https://github.com/catplay-labs/catplay-firmware/issues/2), and another [AX1800](https://github.com/f-io/LIVI/issues/368) variant. USB `05ac:12a8` is an emulated iPhone identity, also **not a SoC fingerprint**.

This user's supplied `firmware.swu` is stronger **but still indirect** evidence for Allwinner:
- `sw-description`: `Firmware update for Tina Project`, staged `recovery`/`boot`/`rootfs` updates
- U-Boot recovery image header name: `ARM OpenWrt Linux-4.9.191`
- Android-style kernel image container board name: `v851se-perf1`

Hardware inspection, live system identity or FEL chip ID are required to confirm the actual SoC before applying family-specific operations.

## Recommended investigation order

1. **Passive cold-boot USB enumeration**: on a related Allwinner V851S dongle, [gxcreator/aa-smartbox-re](https://github.com/gxcreator/aa-smartbox-re) documents ADB exposed only briefly during boot. Reconnect the user's dongle while recording USB events to test whether this firmware does the same; no ADB writes or persistent shell modifications. Capture Windows enumeration as well because USB/IP forwarding might not follow PID changes.
2. **FEL entry path (after board-specific identification)**: for Allwinner, BootROM FEL appears as `1f3a:efe8`. [XFEL](https://github.com/xboot/xfel) supports V851/V853 family ID `0x00188600`. Some *other* V851S3 board revisions have internal `KEY` pads and UART pads, but locations and electrical behaviour must not be assumed for this unit. Look for a documented recovery button first, then request board photographs before attempting pad shorting. No flash erase, write, code execution, or unreviewed vendor USB commands.
3. **If FEL is confirmed**: begin with read-only `xfel version`/chip identification. Investigate exact flash type and **size** before a full read-only flash backup; safeguard original bytes and private identity/MFi credentials. Do not upload the backup publicly.
4. **UART console**: if opening the unit is acceptable, identify PCB test pads and 3.3 V logic level by measurement, use USB-to-TTL serial (never RS-232), connect GND and RX first without powering the unit from the adapter, and capture boot logs.
5. **Wi-Fi debug route**: CatPlay's [V851S guide](https://github.com/catplay-labs/catplay-firmware/blob/master/docs/V851S.md) documents a vendor CGI command-injection workaround to launch ADB on some Wooboobox variants; this is not validated on this device. Prefer noninvasive verification, and be mindful of losing Internet when connected to the dongle Wi-Fi.
6. **iAP2 head-unit emulation**: useful for functional protocol experiments, but lower priority for Linux/flash access.

## What we have already observed

WSL sees `05ac:12a8` at 480 Mbps with 4 advertised iPhone-like USB configurations. Standard USB controls work. PTP command timed out. Configuration 2 exposes a full 208-byte iAP2-style HID report descriptor; two passive interrupt IN reads timed out. Configuration 1 was restored successfully. None of those observations verifies FEL, UART, ADB, or native SoC identity.

**Safety gate**: do not apply 16 MiB SPI-NOR read/write offsets or another device's FEL pad locations to this board without independent hardware confirmation. All boot ROM actions beyond passive identification need a separately reviewed recovery plan.

## 2026-11-17: Windows cold-boot USB reconnection capture

A temporary Windows PowerShell device watcher was launched from the WSL host using `Get-PnpDevice -PresentOnly` (approx. 0.4–0.5 s loop) plus `Win32_DeviceChangeEvent`. The USB dongle was disconnected and reconnected while it was actively running. The capture log was stored **locally** (not committed; raw IDs include serial numbers).

- +38.26 s: device-change event; +38.57 s: two existing `05ac:12a8` Apple device and MTP nodes disappeared.
- +54.39 s: device-change events; +54.69–54.70 s: those same two nodes reappeared (`05ac:12a8` and PTP/MTP interface).
- No new VID/PID, USB ADB interface or FEL `1f3a:efe8` was observed in the PnP polling.
- Queried Windows Kernel-PnP Configuration event log for the reconnect window; no supplementary events were returned.
- `usbipd list` afterwards reported the device present with state `Shared`, no longer attached to WSL (normal after USB disconnect).

**Limitations:** 0.4–0.5 s polling plus Windows PnP setup latency can miss a very brief boot-ROM/ADB enumeration; absence is **not proof** of no temporary interface. This reconnection occurred with Windows as the direct USB host, so it is not limited by WSL's USB/IP forwarding. Nothing altered the dongle's firmware, flash or boot state.

**Recommendation:** do not spend much more time on routine iAP2 enumeration. Next useful avenue is board-specific FEL entry documentation and PCB/boot pad identification, with no speculative pin-shorting, or safe, independent exploration of the existing Wi-Fi management interface.

## 2026-11-17: Windows USB ETW trace (second cold boot)

Used [`windows-usb-etw.ps1`](../windows-usb-etw.ps1) in elevated Windows PowerShell, tracing built-in `Microsoft-Windows-USB-USBHUB3`, `Microsoft-Windows-USB-UCX`, and `Microsoft-Windows-USB-USBXHCI` providers. The ETL contains **3,580 events** (USBHUB3 1,066; UCX 2,365; USBXHCI 148; one metadata event). The trace was retained locally; raw identifiers and serials have intentionally not been committed.

- USBHUB3 reported **one** new USB device enumeration in the captured window.
- **09:03:23.879 local**: enumeration started (event 60).
- **09:03:23.987 local**: enumeration completed (event 61; successful completion reported).
- **09:03:24.065 local**: new device information (event 43) identified `USB\\VID_05AC&PID_12A8`, Apple Mobile Device USB Composite Device, and the expected PTP configuration descriptor.
- No separate ADB or Allwinner FEL `1f3a:efe8` enumeration appeared.
- One USBHUB3 port-change failure (event 123) at 09:03:10 preceded the new-device event; it should not be diagnosed as a SoC malfunction without decoding the port context. It may reflect the unplug/replug.
- Windows ETW runs below PnP polling, so its enumeration results are stronger evidence than the previous scan. It still **does not establish** whether FEL is available via deliberate boot-mode entry, nor exclude mode transitions too brief or too early for that capture.

**Next steps:** stop routine polling; investigate board-specific FEL entry, UART console pads, and any already-enabled Wi-Fi access. No generic driver replacement is needed merely to observe enumeration.

## 2026-11-17: USB-C reversed-orientation ETW captures

The user performed two subsequent normal-startup captures, one for each USB-C plug orientation. Both raw traces remain on the laptop only, under the `carlinkit-usb-etw-*` TEMP directories.

| USB-C test | ETW records | USBHUB3 | UCX | USBXHCI | Enumeration started | Completed | New device event |
|---|---:|---:|---:|---:|---|---|---|
| First orientation | 2,747 | 891 | 1,730 | 125 | 09:09:48.842 | 09:09:48.954 | 09:09:49.069 |
| Reversed orientation | 2,824 | 567 | 2,158 | 98 | 09:14:51.530 | 09:14:51.642 | 09:14:51.764 |

Both new-device events identified the **same** `05ac:12a8` Apple Mobile Device USB Composite Device, with the same private serial as earlier observations. Neither trace recorded another USBHUB3 new-device enumeration, including ADB or FEL `1f3a:efe8`. Normal enumeration took about 112 ms in both cases. Windows `usbipd list` after the tests showed the USB-C connection as BUSID `1-9`, `Shared`, rather than the earlier USB-A BUSID `1-1`.

This **does not rule out** a deliberate FEL entry procedure: it only covers the device's ordinary startup with these two USB-C plug orientations. The absence of new-device events in ETW is more convincing than PnP polling but cannot categorically exclude modes that never enumerate successfully.

**Next:** board-specific recovery/boot test pad identification or UART console, not generic Windows driver replacement.
