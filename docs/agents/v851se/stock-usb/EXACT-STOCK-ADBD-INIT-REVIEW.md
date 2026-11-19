# V851SE: exact stock adbd init-source review, 2026-11-20

**Scope:** Offline analysis only. User/coordinator advance permission for a bounded volatile USB experiment is **conditional**; do not run Gate A while any mandatory safety preflight or daemon-autobind review fails. No live gadget writes occurred in this review.

## Provenance and implementation

Laptop WSL stock rootfs component was found outside Git in the existing private-backups directory. `stat` returned **12,976,128 bytes** and SHA-256 `fd551910bee12595ac5fd9d85f7cc38c200fdafb4b970e807af1fb592a4733bd` (matching the original stock `202507291728CA` inventory). `unsquashfs` selectively extracted `bin/adbd` and `etc/init.d/adbd` into private WSL cache. `readelf` confirms a stripped, dynamically linked, **ELF32 LE ARM EABI5** `/bin/adbd`, with musl interpreter and entry point `0x11dd4`; size 104060 bytes. No target binary was executed. The private init shell script is 1,979 bytes. No full script or private firmware copied into Git.

**Exact source facts from `/etc/init.d/adbd`:**

1. Init uses OpenWrt procd `start_service`, `PROG=/bin/adbd`, with `procd_set_param command $PROG -D`. The documented TCP-only one-shot CGI launches `adbd` directly; **it does not prove the procd path was run**. Default `ADB_TRANSPORT_PORT` is commented out, so a setting may originate from another source. A separate runtime TCP transport was nevertheless proved in Stage 1.
2. An optional `/bin/setusbconfig adb` is attempted only when that program exists; exact stock rootfs audit did **not** find `/bin/setusbconfig`.
3. The guard `test -d /sys/kernel/config/usb_gadget || { mount -t configfs ...; mkdir .../g1; write gadget idVendor/idProduct/manufacturer/product; }` is **logically wrong on an already-mounted stock configfs**. When `/sys/kernel/config/usb_gadget` exists (it did in live Stage 1), the entire `mkdir g1`/identity block is skipped. The remainder of the init script still assumes `g1` exists and tries to create/configure children.
4. It conditionally creates `g1/configs/c.1` with attributes and strings, `g1/functions/ffs.adb`, a `g1/configs/c.1/ffs.adb` symlink, then `/dev/usb-ffs/adb`, mounting `functionfs` for `adb` with uid/gid 2000. These operations can fail if `g1` is absent; no local fail-stop is apparent around each step. The script also writes a serial string into `g1/strings/0x409/serialnumber`, without an explicit guard that the gadget exists. Keep any serial number private.
5. **The script itself does not write `g1/UDC`, nor unbind `sunxi/UDC`.** This is *not* proof that the binary never performs a UDC write. Actual `/bin/adbd` has both `g1/UDC` and `/sys/class/udc` markers. Its open/write control flow is unresolved until ARM disassembly.
6. No shown teardown path removes the created g1/functionfs objects, and `shutdown` merely emits a message. Never rely on invoking the stock script as a safe setup/rollback helper.

## Why the previously proposed direct switch was blocked

With the stock `sunxi` gadget already bound to the only UDC, temporary standalone TCP ADB was started. Live read-only output listed only `sunxi` and reported absent `g1` and absent FunctionFS mountpoint. The defective init guard explains why running *that init path* could fail to prepare `g1`, but its invocation during the prior CGI cycle is **not established**. Therefore the source supports a plausible mechanism, not a proven causal chain for that earlier absence. `f_fs` compiled-in markers support availability but do not substitute for live successful creation.

## Conditional Gate A, precise source-derived write allowlist — NOT EXECUTABLE

Only if source analysis proves no unguarded autonomous binding, the host can recover independently of the MCP tunnel, current owner/baseline match, and the user has physical power-cycle access:

| Stage | Allowed volatile object/change | Read-only postcondition |
| --- | --- | --- |
| A1 | `mkdir` **new** `/sys/kernel/config/usb_gadget/g1` only if absent | `sunxi/UDC` unchanged, `g1/UDC` empty, one UDC only |
| A2 | Set g1 USB VID/PID and g1 strings from **exact stock script**, never copy serials to Git | unchanged sunxi UDC and live TCP ADB |
| A3 | Create only g1 `configs/c.1`, configuration string dir, and set attributes from exact stock script | no unexpected gadget owner |
| A4 | Create only g1 `functions/ffs.adb` and link it in `configs/c.1/ffs.adb` | function directory/link exists, UDC still stock-owned |
| A5 | Create `/dev/usb-ffs/adb` RAM/virtual mountpoint only if not already present; mount `functionfs adb` only if not mounted | FunctionFS mount shows in `/proc/mounts`; readiness recorded, never assumed 1 |

Reverse cleanup must **only** affect objects individually recorded as created by this run, and only while `g1/UDC` is demonstrably empty and `sunxi/UDC` remains bound: unmount new FunctionFS mount (only if no process holds it); unlink newly created config function symlink; rmdir newly created function/config/string directories in dependency order, then `g1`; remove new `/dev/usb-ffs/adb` mountpoint if empty. A cleanup error, unknown owner, daemon-open endpoint or changed descriptor requires **stop** and potentially user power-cycle. In particular, never `rm -rf` configfs or execute stock `destory_apple.sh` (targets `rockchip`). Never create a second daemon/restart the current one under Gate A; `ffs.adb/ready` may therefore remain 0.

**No Gate B** unless the existing single TCP-serving daemon has **demonstrably opened FFS ep0**, `ready=1`, and the explicitly approved 30-second UDC switch is independently protected from MCP/Wi-Fi loss. A future service restart/new daemon is a **different risk requiring fresh approval** under coordinator outbox `c73655f`.

## Blocking uncertainty

The stock binary's **autonomous UDC-binding code path is now confirmed**, rather than merely suspected: its FFS USB worker calls `open(g1/UDC, O_RDWR)` and `write(fd, selected_udc_name, strlen(name))`. This proves a bind **attempt** when the branch runs, not a successful bind against stock `sunxi`. The conditional approval's safe unbound-Gate-A premise is not guaranteed; stop live configfs work pending a revised user-approved daemon lifecycle plan. See `ADBD-STATIC-DISASSEMBLY-RESULT.md`. There is no honest way to promise an unbound `g1` is safe during daemon restart; the exact disassembly confirms the reason. Future work requires a revised, separately approved live probe with independent host control. On the attempted follow-up, Laptop-WSL MCP lost initialization and then its tmux socket while querying local package availability. Remote execution is **not currently reliable enough to approve a live configfs trial**. Recheck both upon reconnection; do not infer dongle issue from tunnel issue.
