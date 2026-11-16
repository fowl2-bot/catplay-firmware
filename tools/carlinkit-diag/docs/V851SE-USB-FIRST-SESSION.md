# V851SE first USB-A session (2026-11-16)

Source: user-supplied Windows PnP snapshot, WSL USB sysfs report, and `sudo lsusb -v -d 05ac:12a8`.
USB descriptors were read while the dongle was attached from Windows to WSL using usbipd-win.
These observations are **live device USB evidence**, unlike the offline firmware reports.

## Confirmed

- Device identifies itself as `05ac:12a8`, manufacturer `Apple Inc.`, product `iPhone`, at USB 2.0 high speed (480 Mbit/s).
- Device firmware revision field: `bcdDevice = 10.01`. Four USB configurations advertised.
- Configuration 1 active: PTP imaging `06/01/01`; bulk OUT 0x02, bulk IN 0x81, interrupt IN 0x83. No kernel driver bound to the PTP interface in WSL.
- Configuration 2: AudioControl + AudioStreaming + HID. Audio streams 2-channel 16-bit PCM with 8–48 kHz rates; HID report length is 208 bytes but unavailable because the configuration is inactive.
- Configuration 3: PTP + vendor-specific Apple USB Multiplexor `ff/fe/02`, bulk endpoints 0x04 OUT and 0x85 IN.
- Configuration 4: PTP + Apple USB Multiplexor + vendor-specific `ff/fd/01` interface with two alternate settings exposing bulk endpoints 0x86 IN / 0x05 OUT.
- A serial identifier was captured in the private local report, **deliberately omitted from this public repository**.
- No standard ADB interface, USB CDC serial console or USB storage interface in the reported descriptors.

## Interpretation and limitations

The four configuration labels match the emulated iPhone USB gadget layout in upstream
[CatPlay `g_iphone` configs.h](https://github.com/catplay-labs/catplay/blob/master/usb/catplay_iap2_usb_host/g_iphone/gadget/configs.h).
That is useful prior art for understanding the **dongle's USB role toward the head unit**,
but it does not establish that the vendor firmware is running the CatPlay driver.

The descriptor's `Apple USB Ethernet` configuration label alone **does not prove an operational Ethernet interface, a listening network stack, or a shell**. In the currently published CatPlay `f_iphone.c`, configurations are based on descriptors and only configuration 2 explicitly binds the audio/HID implementation. We should not infer availability of a useful network service just from the name.

This host-facing USB gadget is not a native debugging path; no RAM, NAND, kernel modules,
G2D or recovery functionality is exposed by these descriptors. USB configuration changes
are intentionally left out of the initial read-only test plan.

## Next investigations

1. When connected to the dongle's Wi-Fi AP, probe only **known/safe network services** and verify whether standard SSH or already enabled ADB is reachable. The known `getversion.cgi` endpoint has already been tested and should not be repeated without a reason.
2. Examine the alternate USB plug independently (only one dongle connector powered at a time) to determine whether it exposes a different USB role or controller.
3. Compare the firmware's USB gadget implementation and descriptor bytes with upstream CatPlay for better identification.
4. If an authenticated read-only shell is eventually available, gather `/proc/meminfo`, `/proc/mtd`, `/dev/g2d` and the device tree using `ondevice-readonly.sh`.
5. No vendor-control requests, USB reconfiguration, flashing, exploit endpoints or boot-ROM transitions without separate evaluation and consent.

## 2026-11-17: live, permission-enabled PTP probe

With the same dongle attached to WSL using `usbipd-win`, temporary `plugdev` permissions allowed unprivileged `libusb` requests:

- `libusb_open_device_with_vid_pid(05ac,12a8)`: success.
- `libusb_claim_interface(0)`: success; no kernel driver bound.
- Single standard PTP `GetDeviceInfo` command (12-byte PTP command packet, operation `0x1001`, transaction 0) to bulk OUT endpoint `0x02`: **LIBUSB_ERROR_TIMEOUT (-7)** after 1.2 s; **zero bytes transferred**. No read of bulk IN was attempted because no command payload was accepted.
- Standard USB `GET_CONFIGURATION`: succeeded; value `1`.
- Standard USB `GET_STATUS`: succeeded; bytes `01 00` (self-powered).
- Device remained enumerated at `05ac:12a8`; active configuration still `1`.

**Interpretation:** A timeout for a single PTP command is not proof that PTP is unsupported, but there is no evidence of a live PTP command handler in configuration 1. USB descriptors and standard device control requests work; application-specific endpoints may require a head-unit handshake or be stubs. Avoid retry loops and Apple vendor requests (some request codes are used for role switching or recovery in upstream `g_iphone`).

**Next USB diagnostic:** investigate configuration 2 (iPod audio/HID) only after acknowledging that changing the active USB configuration is a stateful, temporary operation which may interrupt/re-enumerate the device. Avoid vendor commands, recovery functions and firmware changes.

## 2026-11-17: configuration 2 HID descriptor probe

After explicit approval, we temporarily changed the active device configuration from `1` (PTP) to `2` (iPod audio/HID) using `libusb_set_configuration`; verified configuration `2`, and issued a standard HID class descriptor read: `GET_DESCRIPTOR`, report descriptor `0x22`, interface `2` (`bmRequestType=0x81`, `bRequest=0x06`, `wValue=0x2200`, `wIndex=2`). It returned the **full 208 bytes** advertised by the configuration.

- Vendor-defined HID usage page `0xff00`.
- Input report IDs `1..12` with payload sizes **5, 9, 13, 17, 25, 49, 95, 193, 257, 385, 513, 767 bytes**, respectively (report ID byte additional).
- Output report IDs `13..21` with payload sizes **5, 9, 13, 17, 25, 49, 95, 193, 255 bytes**, respectively.
- This is consistent with generic bidirectional iAP2-over-HID framing, **not evidence of a working iAP2 session**.
- A first attempt to restore configuration `1` returned `LIBUSB_ERROR_BUSY (-6)` because WSL automatically attached `snd-usb-audio` and `usbhid` to the newly active configuration.
- Detached those **host-side** kernel drivers on interfaces `2,1,0`; then `libusb_set_configuration(1)` succeeded. Verified using `libusb_get_configuration`, sysfs and `lsusb -t`: **configuration 1 restored; PTP only**.
- No HID input/output reports, Apple vendor-specific requests, device role-switch commands or firmware updates were sent.

Possible subsequent low-risk step: poll the HID interrupt IN endpoint after selecting configuration 2, but investigate expected driver behaviour and USB session framing first; always restore configuration 1, accounting for host auto-binding.

## 2026-11-17: passive HID endpoint test and existing protocol prior art

With the device initially in configuration `1`, switched to `2`, detached WSL's `snd-usb-audio` and `usbhid` kernel drivers, then successfully claimed interface `2` using libusb. Made exactly **two passive interrupt-IN reads** from endpoint `0x83`, each with a 1250 ms timeout; both returned `LIBUSB_ERROR_TIMEOUT (-7)`, zero bytes received. No HID output, iAP2, vendor-specific control requests, or other accessory-handshake messages were sent.

Released the HID interface and restored configuration `1`: libusb query, sysfs `bConfigurationValue` and `lsusb -t` all confirmed **PTP-only configuration 1**, no bound driver, with the dongle present.

This is an expected possibility for a transport awaiting the host to initiate an iAP2 session. Lack of unsolicited HID data cannot establish whether the transport is functional. For established protocol framing, use [CatPlay's existing `iap2_hid/hid_framing.c`](https://github.com/catplay-labs/catplay/blob/master/usb/catplay_iap2_usb_host/g_iphone/iap2_hid/hid_framing.c): report ID byte, fragment flags, and payload. [CatPlay's `gadget/iphone_hid.c`](https://github.com/catplay-labs/catplay/blob/master/usb/catplay_iap2_usb_host/g_iphone/gadget/iphone_hid.c) shows how reports connect to its iAP2 backend, and [`gadget/f_iphone.c`](https://github.com/catplay-labs/catplay/blob/master/usb/catplay_iap2_usb_host/g_iphone/gadget/f_iphone.c) contains Apple vendor control commands including device role switching and recovery. Avoid using those commands casually.

**Strategic interpretation:** Ordinary iPhone USB gadget descriptors are not surprising or proprietary findings. The useful project goal is comparing this specific vendor build with known CatPlay behaviour and finding safe routes to Linux internals (RAM, NAND layout, hardware codecs and G2D), not recreating iAP2 or CarPlay from scratch. A full host-side CarPlay exercise requires appropriate initiation/handshake and may transition USB roles, which is a separate, deliberate experiment.
