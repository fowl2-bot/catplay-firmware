# Stock V851SE — USB recovery and real power-cycle feasibility

Date: 2026-11-20 AEDT. Worker `work/v851se-stock-usb-debug`.

**Decision:** Manual physical unplug/replug is an acceptable last resort for a failed *volatile* gadget experiment, but must not be advertised as a guaranteed boot or NAND recovery. **No automated physical VBUS power switching has been demonstrated** on the current laptop path. This is a **read-only host investigation**, not permission to resume the halted gadget/daemon experiment.

## Read-only host topology actually observed

- Windows `usbipd-win` **5.3.0** lists stock VID:PID `05ac:12a8` at physical **BUSID 1-2**, **Attached** to WSL. Windows PnP reports a single `USB Root Hub (USB 3.0)` and target device `USBIP Shared Device`, state `OK`; location `Port_#0002.Hub_#0001`. This is a root-hub port, with no identified independently controllable external hub in the physical path.
- WSL `lsusb -t` sees `vhci_hcd` virtual USB/IP bus 001, port 001 and the attached device at 480 Mbit/s. **Do not use the WSL virtual hub number as the physical Windows USB port number**, nor conclude that WSL has power control over the real root hub. WSL has `usbreset`, which performs a USB reset, not a demonstrated power removal.
- No hub-based independent downstream USB VBUS switch or programmable USB power relay was identified. **Root-hub power-switching hardware capability has not been proven either way.** Read-only topology is not a test of VBUS-off support.
- The coordinator `port/v851se-i2c@0fb4c82` explicitly issued a **safety hold** on the old g1/FFS experiment after the exact stock `adbd` disassembly proved a possible autonomous `g1/UDC` bind attempt. No host USB reset, reconfiguration, port cycle or actual power-off was attempted in this review.

## Recovery options are different operations

| Technique | Can initiate programmatically? | What it actually establishes | Does it guarantee resetting the Linux dongle? |
| --- | --- | --- | --- |
| Stock TCP ADB or vendor Wi-Fi HTTP reboot endpoint | Only if dongle Wi-Fi and matching management service remain reachable; CGI reboot semantics not independently tested in this session | In-band request for target software reboot | **No** — a crashed daemon, disconnected Wi-Fi or failed CGI may prevent it |
| Windows `usbipd detach/attach`, PnP disable/enable, USB reset, Microsoft `IOCTL_USB_HUB_CYCLE_PORT` | Yes, with the relevant host permissions and device/port identification; `IOCTL_USB_HUB_CYCLE_PORT` is documented as a bus-driver device reset | Host disconnect/re-enumeration or USB bus reset | **No** — loss of data connection is not proof of VBUS loss |
| Genuine per-port VBUS off/on via compatible controllable external hub, USB power switch or relay | Yes **if** an appropriate device with switchable power is physically inserted and independently controlled, and verified on this exact port | Can remove 5 V dongle power, allowing hardware restart after reconnect | Usually reboots a bus-powered dongle, **still requires validation** of stock boot and descriptor restoration |
| User physically unplugs/replugs dongle USB power lead | Yes, manually, if accessible | Reliable removal and restoration of supplied USB power | Best currently available fallback for a volatile gadget wedge; not a guaranteed full recovery from hardware or firmware faults |

**Source distinction:** Microsoft's `IOCTL_USB_HUB_CYCLE_PORT` documentation says it *power-cycles the port* but explicitly describes the outcome as **bus-driver reset of the device**; do not infer a physical 5 V cut. USBIPD attach/detach may reset its USB connection without rebooting the Linux processor. Microsoft source: https://learn.microsoft.com/en-us/windows-hardware/drivers/ddi/usbioctl/ni-usbioctl-ioctl_usb_hub_cycle_port . Linux USB power management likewise distinguishes logical port power and physical VBUS: https://docs.kernel.org/driver-api/usb/power-management.html .

## Proposed future host-local recovery hierarchy — NOT EXECUTED

1. Run an **independent Windows PowerShell 7 host controller** (not in WSL/MCP) with immutable identity and port matching, timestamps, bounded deadlines and private logs. Its primary role is **observable timeout and restore**, not pretending a reset is a power cycle. Keep the original `sunxi` USB configuration as the default, with its 385-byte descriptor SHA-256 `fa93fc7eae44a864341b60927565204844a9489fab1d59e205cf29b1ed1319db` retained privately for byte-exact comparison. Avoid `cmp -s` stat shortcuts on WSL sysfs pseudo-files.
2. If TCP ADB survives a future experiment, issue only the *explicitly approved* in-target rollback steps to restore stock UDC ownership and verify descriptors; do not alter identity strings or boot settings.
3. If ADB fails but vendor Wi-Fi HTTP remains available, a separately reviewed stock **software reboot** might work through the existing management API. This action is **not yet verified for recovery** and must not be relied on as the sole fallback; it is not physical power removal. Windows Wi-Fi association can also drop the MCP tunnel temporarily, so any request must be locally supervised.
4. If all in-band control disappears, a **physical USB power interruption** is required. The current laptop root hub does not have demonstrated independent VBUS control. The safe option today is manual unplug/replug, or later adding and testing an **independently switchable USB data/power hub** (must not back-feed laptop 5 V). After re-enumeration, verify baseline descriptors and actual CarPlay function separately.
5. A host-side USB reset/cycle can be considered an optional best-effort intermediate step, **never** as guaranteed power recovery or a prerequisite for removing the user's ability to physically disconnect the dongle.

**Approval:** User asked whether programmatic power-cycling could be possible; this is **not** new approval to attempt a port cycle, software reboot, vendor CGI, daemon restart, configfs write, or USB rebind. The coordinator safety hold remains active. An explicitly revised procedure, user consent, and demonstrated independent recovery controls are required before the next gadget trial.
