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

## Failure-time reproducer — 2026-11-21 09:34 AEDT

**Scheduled/manual identity:** same exclusive USB worker, hourly task `6b00c86f46688191b868e44852cf3467`; this run was explicitly invoked by the user before the first scheduled 10:00 check. Independent Windows tmux session `$20` was created; no other active native G1 `-Execute` process, Windows on original Kronos WLAN, physical stock `1-2 05ac:12a8` with healthy native PnP and WSL original **385-byte** descriptor match. Windows PowerShell AST **0 errors**, no-change dry-run exit 0, current source/staged target hash identical to worker `d768202`. Real pinned stock ARM BusyBox target shell parse and 112 host regression tests had passed.

Exactly **one** Windows-native detached trial `g1-20261120T223447Z-enomem-capture-g1` submitted 09:34:47; private Windows run log and raw target stdout **remain off Git**. At 09:34:54 the stock firmware CGI, TCP ADB and target read-only preflight passed; 09:34:55 exact `/usr/bin/setsid /bin/sh ... preflight` returned success and native target process started. After 30s the host saw **`TARGET_ARMED_MARKER_OBSERVED=False`**, so **no GO, no UDC handoff, no new adbd or FunctionFS mount**, exactly as in the previous ENOMEM trial. Private native target stdout and surviving target RAM log explicitly show `mkdir: can't create directory '/sys/kernel/config/usb_gadget/g1': Out of memory` and `G1_MKDIR_FAILED`. The target's own clock differs from Windows local time; the before/after markers both read `11:33:07` on the target, but both are from this single 09:34:55 AEDT host trial. **Failure-time, same-second evidence:**

| Counter | Immediately before `mkdir g1` | Immediately after failure |
|---|---:|---:|
| `MemTotal` | 60,020 KiB | 60,020 KiB |
| `MemFree` | **14,308 KiB** | **14,296 KiB** |
| `MemAvailable` | **32,196 KiB** | **32,188 KiB** |
| `Slab` | 8,020 KiB | 8,020 KiB |
| Buddy free lists, Normal orders 0–10 | `6 3 5 1 1 0 1 1 1 2 2` | `7 3 6 2 2 1 2 0 1 2 2` |

Free buddy blocks of order 9 and 10 existed **at the failing allocation**, strongly arguing against simple system-wide page exhaustion or total high-order fragmentation as the cause. This still does not isolate which internal allocation or vendor branch returned `-ENOMEM`. Full private target stdout and RAM-log captures are **truncated at 8,192 characters** by the host evidence collector, so their absence of a `page allocation failure` warning cannot be asserted as full-ring absence. Both saved logs preserve the exact memory and syscall failure marker before truncation; zero native Windows stderr. Windows main restored original WLAN 09:35:29 and independent guard confirmed 09:37:35. Read-only DawnHA→WSL recovery SSH at 09:40 found **all 385 original USB descriptor bytes still identical**. The secure fallback was used for private-log/sysfs reads only, not device commands. No physical replug indicated by available host evidence.

**Offline stock image validation:** exact private 2,779,136-byte Android boot image, kernel payload 2,774,376 bytes, ARM zImage, embedded gzip payload decompresses in memory to 4,638,016-byte raw ARM Linux Image containing `Linux version 4.9.191`. No readable `gadgets_make` symbol string, and the embedded IKCONFIG marker was not found. This verifies kernel identity/provenance but **does not reveal the exact vendor-compiled `gadgets_make` instruction path**. Keep private image outside Git.

**Closer upstream reference:** Debian Linux **4.9.228** `drivers/usb/gadget/configfs.c`, lines around 3138–3193, has *two* root `gadgets_make` allocations capable of returning `-ENOMEM`: `kzalloc(sizeof(struct gadget_info), GFP_KERNEL)` and `kstrdup(name, GFP_KERNEL)` after initializing the root group. https://sources.debian.org/src/linux/4.9.228-1/drivers/usb/gadget/configfs.c/ . This is close upstream 4.9 reference only; **not verified vendor source for Yunlian 4.9.191**. No evidence of a one-gadget hard limit, need to adjust memory watermarks, or permission to unbind stock `sunxi` as a workaround. Next independent work: compare vendor 4.9.191 code or symbols if available offline; inspect slab/cgroup state or kernel warnings and ascertain if `-ENOMEM` is allocation-, configfs-, or vendor-policy-derived. Preserve physical-power-cycle recovery threshold.

**Future-only evidence improvement:** target failure branch now filters stock BusyBox `dmesg` through exact `/bin/grep -Ei ... | /usr/bin/tail -n 18` before echoing the failure log. The previous raw `dmesg -s 2048` could fill the Windows 8 KiB capture and obscure its ending. Exact stock rootfs SquashFS confirms `dmesg`, `grep`, and `tail` BusyBox symlinks. This revision passed 112 host source tests + `sh -n` but **was not deployed or run on the device**. Do not call it a kernel fix.

## Code-path context (not yet vendor-source proof)

Linux USB gadget configfs documentation describes creation by `mkdir .../usb_gadget/g1` *before* configurations and functions. In an upstream-style `drivers/usb/gadget/configfs.c`, the `gadgets_make` root group handler can return `ERR_PTR(-ENOMEM)` if its `GFP_KERNEL` allocation of `struct gadget_info` or duplication of the gadget name fails. Reference source: <https://android.googlesource.com/kernel/x86_64/+/08c15ad2e6278a5fe1b209e8fcdbd2d235c48f34/drivers/usb/gadget/configfs.c>, around `gadgets_make`. Reference documentation: <https://www.kernel.org/doc/html/latest/usb/gadget_configfs.html>.

These are **generic Linux sources**, not a verified reconstruction of Yunlian's stock Linux **4.9.191** implementation. Vendor source modifications, memory allocator state *at the syscall*, and the configfs core path could produce different behavior. **Do not assert** that the exact `kzalloc` failed, that only one gadget is possible, or that changing `ulimit`, `vm.min_free_kbytes`, CMA, or other global settings would help. The stock V851SE has one UDC, but multiple unbound configfs gadget definitions are normally possible; this failure occurred before attempting to bind the UDC.

## Exact-version upstream source-path review — 2026-11-21 ~09:52 AEDT

**Improvement over prior generic sources:** Retrieved **published `gregkh/linux` stable tag `v4.9.191`** *exactly matching `uname -r` of the stock Yunlian dongle* to an offline, temporary DawnHA scratch folder, without changing or copying firmware/kernel artifacts into Git. Reviewed these original C files and recorded verified hashes:

- [`fs/configfs/dir.c` at v4.9.191](https://github.com/gregkh/linux/blob/v4.9.191/fs/configfs/dir.c): SHA-256 `5c2cf6d0d2a4f2ebd176ba7357b98a36356cd8e03e2582337667152b8c8093ba`.
- [`drivers/usb/gadget/configfs.c` at v4.9.191](https://github.com/gregkh/linux/blob/v4.9.191/drivers/usb/gadget/configfs.c): SHA-256 `25307fe8a8881387d64f12d9c995663f7a281cae1e7f7b62c505b8b8dce2ae5d`.

This is **exact-version upstream**, still **NOT validated vendor-modified Yunlian source**. In the exact-version upstream `mkdir` call graph, several distinct errors can appear indistinguishably as userspace `ENOMEM`:

| Stage | Exact-version source evidence | How it can report ENOMEM |
|---|---|---|
| `configfs_mkdir` before gadget callback | `fs/configfs/dir.c:1309–1313` | `kmalloc(name_length+1, GFP_KERNEL)` returns null; `ret=-ENOMEM` |
| Gadget `gadgets_make` | `drivers/usb/gadget/configfs.c:1416–1418,1455–1464` | `kzalloc(sizeof(*gi),GFP_KERNEL)` or `kstrdup(name,GFP_KERNEL)` fails; returns `ERR_PTR(-ENOMEM)` |
| Group directory creation | `fs/configfs/dir.c:170–182,276–307` | `configfs_new_dirent()` calls `kmem_cache_zalloc(configfs_dir_cachep,GFP_KERNEL)`; `configfs_create`/inode allocation can also fail |
| Group attach and default groups | `fs/configfs/dir.c:662–712,811–883` | `configfs_attach_group` may propagate failed `populate_attrs` or `populate_groups`; `create_default_group` explicitly initializes `ret=-ENOMEM` if `d_alloc_name` fails |
| Nested gadget default groups | `drivers/usb/gadget/configfs.c:1420–1436` | Gadget creates default `functions`, `configs`, `strings`, `os_desc` groups; failure attaching any can propagate through `configfs_mkdir` as allocation failure |

**Crucial correction:** Earlier notes spoke of *two* `gadgets_make` allocations as though they were the only likely root path. They are only two of **multiple** normal upstream v4.9.191 `mkdir g1` allocation sites, and actual stock Yunlian modifications remain unknown. The observed **14,308 KiB free + two order-10 blocks** at failure time rules out simple full-system exhaustion but does not distinguish slab `kmem_cache_zalloc`, dentry/inode allocation, memcg-specific limits, fault-injection, or vendor code.

**Next diagnostic-first approach (no new gadget writes in this revision):** `-InspectOnly` now plans small target-filtered read-only checks: `/proc/kallsyms` grep for `gadgets_make` and `configfs_mkdir`; `/proc/slabinfo` grep for `configfs`; debug/tracing directory/available-filter-functions checks; and presence of old private `/tmp/catplay-volatile-g1-once` and `usb_gadget/g1` roots. All output is bounded to 8192 chars and retained only in private Windows reports. Distinguish a missing symbol from hidden `kallsyms` or absent CONFIG_KALLSYMS; **no tracing or kprobes are installed**, and no kernel allocation condition has been fixed. This is future-only code, 112 host tests and shell syntax PASS, not native Windows or device tested. Any future dynamic trace must be volatile, evidence-backed, cleanly reversible, and within the user's physical power-cycle recovery threshold.

## Next safe experiment contract

1. Prior to any new user-approved attempt, verify original stock 385-byte host descriptor SHA/bytes, `sunxi/UDC`, home WLAN, exact firmware identity and no overlapping Windows or target trial; use only the detached Windows rollback supervisor.
2. At the exact attempted `mkdir g1`, record fixed-format `/proc/meminfo` and `/proc/buddyinfo` **before and on allocation failure**, plus a bounded 2 KiB kernel ring-buffer tail. Source script now prints the private RAM log to native Windows ADB stdout on failure, so a subsequent TCP ADB disconnect does not destroy the diagnosis. These instrumentation changes are **not live-tested**; source tests and stock ash syntax pass.
3. If `mkdir g1` still fails with considerable free pages and no page-allocation warning, prioritize exact stock vendor configfs implementation and policy/limit diagnostics. If allocation warnings or sudden low-zone exhaustion appear, investigate allocator pressure from that time with the kernel owner. **No automatic repeat, global VM knob adjustment, stock gadget destruction, UDC unbind or flashing as a workaround.**

Keep the next attempt's full stdout, target memory capture, kernel log tail and Windows restore marker PRIVATE. Communicate only de-identified measurements and error classifications through worker STATUS/MESSAGES.
