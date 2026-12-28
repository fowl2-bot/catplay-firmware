# v851se-diag-probe

Tiny zero-dependency Linux host sender for the V851SE runtime recovery entry.

While the dongle is running CarPlay, connect it over USB and run this tool on
the host (as root or with udev permission to `/dev/bus/usb/BBB/DDD`):

```sh
cargo run --release --offline --manifest-path tools/v851se-diag-probe/Cargo.toml -- \
  [--vendor 05ac] [--product 12a8] [--bus N] [--dev N] [--device /dev/bus/usb/BBB/DDD] \
  [--timeout-ms 1000]
```

The tool scans `/sys/bus/usb/devices` for USB device `05ac:12a8` (or uses
`--device`), opens `/dev/bus/usb/BBB/DDD`, and sends a USB control request:

- `bRequestType = 0x40` (vendor, host-to-device, device recipient)
- `bRequest = 0x99` (`IPHONE_REQ_GADGET`)
- `wValue = 0`, `wIndex = 0`, `wLength = 0`

`g_iphone` handles `0x99` via `req_match` (before interface selection) and
launches `/usr/bin/carlinkit_otalib gadget`, which stops CarPlay, releases
g_iphone via `/sys/class/iphone/remove`, and brings up the recovery NCM gadget
(`192.168.51.2`) with diagnostics SSH. There is no boot window, UDP magic
probe, or IPv6 link-local probe.
