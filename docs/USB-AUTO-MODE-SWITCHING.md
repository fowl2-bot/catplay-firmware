# Automatic USB gadget mode switching (V851SE)

**Status:** design + pure offline policy prototype. **Default off.** This change
performs no configfs/sysfs/USB writes, does not change `props.tsv`, `catplay.sh`,
or any live gadget.

Base: `port/v851se-i2c` @ `ec2553ce383db4bd23a7216470b01969458c5470`.
Prototype: [`tools/v851se-usb-modes/usb_mode_switch.py`](../tools/v851se-usb-modes/usb_mode_switch.py)
and [`test_usb_mode_switch.py`](../tools/v851se-usb-modes/test_usb_mode_switch.py).

## Modes

| Mode | Gadget composition | Intended host/use |
| --- | --- | --- |
| **CarPlayBridge** (`carplay`) | Existing `g_iphone` Apple composite (iAP2 + NCM + HID/UAC1 stub, Apple VID/PID) | Car head unit / wireless CarPlay bridge. **Boot default and safe fallback.** |
| **LaptopSource** (`laptop_source`) | USB `ncm.usb0` (RNDIS fallback for older Windows), DHCP + WebUI | Windows/macOS/Linux laptop: browser `getDisplayMedia` + WebCodecs H.264 captured screen → wireless CarPlay to a car head unit (or second dongle). |
| **BenchCapture** (`bench_capture`) | USB UVC H.264/MJPEG webcam gadget | Bench PC OBS/VLC/Windows Camera/Linux `uvcvideo`/macOS preview **only when not attached to a car**. |
| **Service** (`service`, a.k.a. UsbNetAdmin/Recovery) | NCM (and currently ACM) admin gadget; existing recovery gadget | USB Ethernet admin/SSH/diagnostics/OTA. Never presents as an iPhone. Explicit override or existing recovery paths (recovery boot target, corrupt config, CarPlay disabled, `g_iphone` failure, vendor request `0x99`). |

## Available signals (Linux USB gadget)

| Signal | Source | Meaning / limits |
| --- | --- | --- |
| VBUS/attach | role state / host attach indicator | Necessary but insufficient: a charger also supplies VBUS. |
| UDC state | `/sys/class/udc/<udc>/state` (`not attached`, `attached`, `powered`, `default`, `addressed`, `configured`, `suspended`, matching `drivers/usb/common/common.c`) | Confirms a host enumerated and configured a gadget. Start the iAP2 timeout only while continuously `configured`. Blank/`unknown` readings are unreadable samples: never treat them as a confirmed detach or clear the iAP2 latch. |
| Role | `/sys/class/usb_role/<rs>-role-switch/role` | Device mode expected; not a car identifier. |
| Gadget binding | `/sys/kernel/config/usb_gadget/<name>/UDC`, `functions/*`, `/sys/class/iphone/{default,remove}` | Current bound mode/ownership and existing safe release path (`/sys/class/iphone/remove`). |
| iAP2 handshake | CarPlayBridge/iAP2 USB runtime sees link-control START/identification from host | **The car signal.** Latch sticky for the attachment. |
| Active session | CarPlayBridge runtime session active | Strongest car signal; auto switching is forbidden mid-session. |
| Explicit override | WebUI runtime / persisted prop `usb_mode` (`auto`, `carplay`, `laptop_source`, `bench_capture`, `service`) | Human intent; highest precedence. |

Do **not** classify by Apple descriptors alone: a laptop enumerating the
CarPlayBridge iPhone gadget sees the same descriptors and may attempt PTP/camera
drivers without ever speaking iAP2. USB speed, charge current, VID/PID, or OS
descriptors are not reliable car discriminators. UVC "request" is not visible
before a UVC gadget is bound, and NCM DHCP/HTTP only exists after LaptopSource is
bound, so neither can be a pre-switch car detector.

## Detection ladder and precedence

1. **Resolved override** (WebUI runtime > persisted prop > boot config > default):
   - `carplay` (default = **feature off**), `laptop_source`, `bench_capture`,
     `service`: switch to that mode. Missing/malformed values fail safe to
     `carplay`, never `auto`.
   - `auto`: arm detection. **Safe default still starts CarPlayBridge.**
2. **Boot / every new attach:** bind CarPlayBridge first (unless an explicit
   non-auto override says otherwise). This guarantees a car is never locked out
   by a previous laptop/bench session.
3. **With `auto` armed:** once the host is continuously `configured` on
   CarPlayBridge, start a bounded timeout (prototype: 12 s).
   - Any iAP2 handshake or active session **latches CarPlayBridge** for the
     whole attachment, even if the transient flag later drops.
   - If the timeout expires with no iAP2 and no latch, and cooldown/retry budget
     allow, fall back to **LaptopSource**.
   - BenchCapture is selected only explicitly (never inferred from an ambiguous
     host); Service is explicit or existing recovery logic.
4. **Non-car auto session:** once LaptopSource is active, no automatic
   re-evaluation until detach — zero mid-session switches.
5. **Detach:** only a confirmed physical detach outside an in-flight switch
   clears the iAP2 latch. With `auto`, if an auto-selected non-car mode is
   active, restore CarPlayBridge immediately (bypassing cooldown on the first
   attempt) so the next plug into a car starts with the Apple gadget.

## Hysteresis / no flapping

- **In-flight switch:** while a switch unbinds the old gadget, UDC can report
  `not attached` even though VBUS is still up. Detach detection is suppressed
  from the accepted switch request until `note_switch_complete()` or
  `note_switch_failed()`.
- **Cooldown:** minimum 15 s between mode switches; first switch is allowed
  immediately. First detach restoration is exempt because no host is attached
  and delaying it could lock out the next car; after a failed restore the
  shared cooldown applies (no per-tick retry).
- **Enumeration continuity:** any `configured` drop or unreadable UDC sample
  resets the iAP2 timer; a glitch never consumes timeout or triggers a switch.
- **Unreadable UDC state:** a blank or `unknown` sample never clears the car
  latch and never triggers fallback; only a confirmed physical detach does.
- **Latch:** iAP2 handshake/session is sticky per attachment and overrides all
  auto logic; only an explicit non-auto override may leave it. Active iAP2
  evidence always clears any pending restore-failure hold and restores/latches
  CarPlayBridge immediately.
- **Fresh probe timer:** entering or rolling back to CarPlayBridge resets the
  12 s iAP2 probe window so time spent on another gadget cannot cause an instant
  fallback.
- **One decision per attachment:** auto never flips back and forth while
  attached.
- **Per-boot retry bound:** prototype allows at most 2 automatic
  CarPlay→LaptopSource attempts per boot; failed attempts consume budget. After
  exhaustion the controller stays on CarPlayBridge. Safety restores to CarPlay
  do not consume the fallback budget.
- **Switch failure:** caller reports `note_switch_failed`; policy reverts to the
  previous mode, resets the CarPlay probe timer on rollback, and starts a new
  cooldown instead of rapidly retrying.

## Windows / macOS / Linux realities

- **Windows has no UVC *source* driver.** UVC is host-sink only: Windows Camera,
  OBS, etc. consume a webcam; Windows cannot emit its screen as a UVC source.
  Therefore **Laptop → car cannot use BenchCapture/UVC**. It uses USB
  `NCM`/`RNDIS` + browser `getDisplayMedia` + WebCodecs H.264.
  - Windows 10 1607+ has in-box CDC NCM; older Windows expects RNDIS. The
    current V851SE kernel has `CONFIG_USB_CONFIGFS_NCM=y` but
    `CONFIG_USB_CONFIGFS_RNDIS` is **not set** yet.
  - `getDisplayMedia` requires a **secure context** (HTTPS or localhost).
    The WebUI currently serves plain HTTP on `:8080` (see
    [V851SE-WEBUI-TLS.md](V851SE-WEBUI-TLS.md)); HTTPS serving and trusted
    certificate deployment are prerequisites for laptop-screen capture.
  - WebCodecs H.264 availability is strongest in Chromium-based browsers; do
    not assume every Safari/Firefox build supports the needed encoder path.
- **macOS/Linux laptops:** in-box CDC NCM, no driver install; same browser
  secure-context/WebCodecs caveats.
- **BenchCapture/UVC:** driverless host support exists on Linux (`uvcvideo`),
  macOS (AVFoundation) and Windows (USB Video Class host stack) once the gadget
  exposes UVC. The current kernel has `CONFIG_USB_CONFIGFS_F_UVC` **not set**,
  and the encode/streaming pipeline still needs implementation and live
  validation. BenchCapture is explicit-only.
- **Car head units:** expected to enumerate the Apple composite and initiate
  iAP2. A slow head unit can exceed the 12 s timeout; the latch only protects
  once handshake arrives, so tune/test the timeout on real hardware before
  enabling `auto` by default.

## Failure / fallback behavior

- Any malformed/missing override → `carplay` (auto off).
- configfs/gadget switch error → revert to previous mode, cooldown, bounded
  retry; after budget exhaustion stay on CarPlayBridge.
- No host/UDC enumeration → stay CarPlayBridge (do not switch on a charger or
  failed enumeration).
- Existing recovery/Service paths remain unchanged and fail closed.
- Inferred mode is **not persisted** into `usb_mode`; `auto` stays `auto`, so
  every boot re-probes with CarPlayBridge as the safe default.

## Future integration notes (not in this change)

- Suggested persisted prop (owned by the props task): `usb_mode` enum
  `auto,carplay,laptop_source,bench_capture,service`, default `carplay`.
- Live adapter must implement ordered teardown/bind (stage new configfs tree,
  release `g_iphone` via `/sys/class/iphone/remove` when needed, unbind old
  gadget, bind new one, verify, roll back on failure), reusing the ordering and
  fail-closed rules in `boot/recovery_gadget.rs`.
- Instrument the iAP2 runtime to expose handshake/session booleans to the
  controller; do not infer iAP2 from sysfs alone.
- Required future kernel/rootfs work: NCM/RNDIS host compatibility matrix, UVC
  gadget function + encoder, HTTPS secure context for WebUI capture.

## Prototype tests

```sh
python3 -m pytest -rs -q tools/v851se-usb-modes/test_usb_mode_switch.py
```

The pure state machine covers boot default/off, car handshake/session latch,
laptop fallback only when `auto` armed, explicit override precedence, cooldown
and enumeration-glitch no-flap, in-flight-switch detach suppression, unreadable
UDC state preserving the latch, failed-restore cooldown and iAP2 recovery,
probe-timer reset on rollback/re-entry, exact Linux UDC state names,
`None`/invalid override safety, per-boot retry bound, switch-failure rollback,
detach restore to CarPlay, and zero automatic mid-session switches.
