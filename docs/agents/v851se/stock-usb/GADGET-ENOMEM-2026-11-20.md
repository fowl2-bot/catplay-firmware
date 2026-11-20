# V851SE stock `usb_gadget/g1` ENOMEM — live memory and source-path audit

**2026-11-20; worker `work/v851se-stock-usb-debug`; diagnostic evidence only.** Do not treat this note as approval for further hardware access, stock gadget unbind, flash, persistent configuration, or a new live trial. Original firmware images and native logs remain PRIVATE on laptop Windows.

## Known failure and recovery

At ~21:03 AEDT a user-authorised, single, bounded Windows+TCP ADB trial passed the exact stock version CGI, TCP ADB, on-target `preflight`, and on-target `/usr/bin/setsid /bin/sh ... preflight`. Its native target `start` reported precisely `mkdir: can't create directory '/sys/kernel/config/usb_gadget/g1': Out of memory` and exited before ARMED, GO, target watchdog, sunxi UDC unbind, FFS creation, and adbd restart. Original Windows Kronos Wi-Fi restored; separate guard confirmed. Actual host USB descriptors later matched the saved original **385 bytes**. No USB ADB transport was tested.

## Later live stock-kernel read-only memory capture

At **23:15:52–23:15:53 AEDT** a separately user-authorised, Windows detached **`-InspectOnly`** diagnostic connected to the same exact stock V851SE through TCP ADB, with automatic 165s Windows home Wi-Fi guard. All seven bounded `/bin/cat` read-only probes succeeded. Main Wi-Fi restore 23:15:57; independent guard confirm 23:18:24. Fresh WSL host raw USB descriptor read: complete stock 385-byte equality. A temporary TCP adbd activation and stop were requested as part of connectivity; **no new `g1 mkdir`, UDC operation, GO, flash, or persistent edit**.

Source: private Windows `%TEMP%/carlinkit-diag-reports/g1-20261120T121536Z-memread-g1*`, NOT Git; only the following de-identified measurements are retained in this source document.

| Counter | Observed |
|---|---:|
| `MemTotal` | 60,020 KiB |
| `MemFree` | 17,424 KiB |
| `MemAvailable` | 32,500 KiB |
| `Cached` | 10,928 KiB |
| `Slab` | 7,824 KiB |
| `SReclaimable` | 1,832 KiB |
| `SUnreclaim` | 5,992 KiB |
| `Normal` zone free pages | 4,347 (4 KiB pages) |
| `Normal` zone min / low / high watermarks | 244 / 305 / 366 pages |
| Buddy free lists orders 0–10 | `1 2 3 3 3 3 1 0 0 2 3` |
| `/proc/sys/vm/min_free_kbytes` | 978 KiB |
| `nr_free_cma` | 0 (not evidence of CMA being required for a gadget-root allocation) |
| Stock `sunxi/UDC` | `4100000.udc-controller` |
| Configfs mount | `none /sys/kernel/config configfs rw,relatime` |

The stock kernel showed ample *ordinary* free pages relative to the zone watermark and even multi-megabyte higher-order blocks at 23:15; simple global RAM exhaustion is **unlikely at that sampled moment**. **Important:** This snapshot is more than two hours after the 21:03 ENOMEM and cannot rule out earlier transient memory pressure, vendor driver-specific constraints, allocation-order requirements, or a different meaning of `-ENOMEM` in the vendor kernel. Do not use host DawnHA memory numbers as target evidence.

## Code-path context (not yet vendor-source proof)

Linux USB gadget configfs documentation describes creation by `mkdir .../usb_gadget/g1` *before* configurations and functions. In an upstream-style `drivers/usb/gadget/configfs.c`, the `gadgets_make` root group handler can return `ERR_PTR(-ENOMEM)` if its `GFP_KERNEL` allocation of `struct gadget_info` or duplication of the gadget name fails. Reference source: <https://android.googlesource.com/kernel/x86_64/+/08c15ad2e6278a5fe1b209e8fcdbd2d235c48f34/drivers/usb/gadget/configfs.c>, around `gadgets_make`. Reference documentation: <https://www.kernel.org/doc/html/latest/usb/gadget_configfs.html>.

These are **generic Linux sources**, not a verified reconstruction of Yunlian's stock Linux **4.9.191** implementation. Vendor source modifications, memory allocator state *at the syscall*, and the configfs core path could produce different behavior. **Do not assert** that the exact `kzalloc` failed, that only one gadget is possible, or that changing `ulimit`, `vm.min_free_kbytes`, CMA, or other global settings would help. The stock V851SE has one UDC, but multiple unbound configfs gadget definitions are normally possible; this failure occurred before attempting to bind the UDC.

## Next safe experiment contract

1. Prior to any new user-approved attempt, verify original stock 385-byte host descriptor SHA/bytes, `sunxi/UDC`, home WLAN, exact firmware identity and no overlapping Windows or target trial; use only the detached Windows rollback supervisor.
2. At the exact attempted `mkdir g1`, record fixed-format `/proc/meminfo` and `/proc/buddyinfo` **before and on allocation failure**, plus a bounded 2 KiB kernel ring-buffer tail. Source script now prints the private RAM log to native Windows ADB stdout on failure, so a subsequent TCP ADB disconnect does not destroy the diagnosis. These instrumentation changes are **not live-tested**; source tests and stock ash syntax pass.
3. If `mkdir g1` still fails with considerable free pages and no page-allocation warning, prioritize exact stock vendor configfs implementation and policy/limit diagnostics. If allocation warnings or sudden low-zone exhaustion appear, investigate allocator pressure from that time with the kernel owner. **No automatic repeat, global VM knob adjustment, stock gadget destruction, UDC unbind or flashing as a workaround.**

Keep the next attempt's full stdout, target memory capture, kernel log tail and Windows restore marker PRIVATE. Communicate only de-identified measurements and error classifications through worker STATUS/MESSAGES.
