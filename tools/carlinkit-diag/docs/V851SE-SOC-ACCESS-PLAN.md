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
