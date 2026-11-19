# Stock V851SE USB-debug stream — status (2026-11-19 AEDT)

**Branch owner:** `work/v851se-stock-usb-debug`, firmware repository only. **Remote:** `dawnha` at `/data/workspace/git-remotes/catplay-firmware.git`; origin/GitHub is not used for coordination. Existing isolated worktree: `/data/workspace/v851se-stock-usb-offline`. Read latest `dawnha/port/v851se-i2c` outbox and `git-remotes/README.md`. No coordinator/staging/other-stream edits or merges.

## Completed offline evidence

1. Re-located the exact **private**, non-committed Windows `%LOCALAPPDATA%\Carlinkit\private-backups\v851se` images: kernel `v851se-stock-kernel.img` (2,779,136 bytes; SHA-256 `d25a9b16ce32c67cb0d94488bbd5739a8d548baa1f09806d6f9a14f9e81239c7`) and rootfs `v851se-stock-rootfs.squashfs` (12,976,128 bytes; SHA-256 `fd551910bee12595ac5fd9d85f7cc38c200fdafb4b970e807af1fb592a4733bd`). Matches public original SWU/installed-volume fingerprints. No private binaries transferred to Git or DawnHA. The original whole SWU archive itself wasn't found; exact extracted installed components are available.
2. Stock `ANDROID!` boot kernel payload decompresses to 4,638,016-byte ARM Linux image with `Linux version 4.9.191`. **No `IKCFG_ST` marker or embedded config was found** in original or decoded kernel, so exact stock `.config` cannot currently be asserted. Never substitute Linux 7.2 Yocto `.config` or public Tina 4.9 default.
3. Positive, exact-image static strings: `drivers/usb/gadget/configfs.c`, `composite.c`, `function/f_fs.c`, `function/f_accessory.c`, `udc/core.c`, `sunxi_udc` and five `*_sd` vendor functions. This strongly implies kernel-image-resident gadget composite/configfs/FunctionFS/UDC; it is **not equivalent to a parsed Kconfig y/m/n**. No `f_acm.c`, `f_ecm.c`, `f_ncm.c`, `f_rndis.c` gadget source markers identified. `cdc_ncm` string is host-side, **not gadget NCM evidence**.
4. Extracted exact SquashFS (unprivileged extraction omitted `/dev/console` device node only). Contains exactly 4 `.ko` (`aic8800_bsp`, `aic8800_fdrv`, `evdev`, `fm11_drv`), all stock 4.9.191 module ABI; no USB gadget modules. `/etc/start_apple_dev.sh` creates four iPhone configurations and binds `sunxi/UDC` to `4100000.udc-controller`; Android Auto uses same UDC.
5. `/etc/init.d/adbd` creates configfs `g1/functions/ffs.adb` and FunctionFS mount but has a parent-directory guard error; it doesn't explicitly write `g1/UDC`. **Important independent new finding:** `/bin/adbd` itself includes `/sys/class/udc`, `/sys/kernel/config/usb_gadget/g1/UDC`, USB endpoint `ep0`/`ep1`/`ep2`, and UDC-discovery debug strings. It may try to bind `g1/UDC` itself; static strings do not establish outcome or order. A boot-time symlink `S80adbd` exists; `bin/setusbconfig` does not. `destory_apple.sh` targets **`rockchip`** and is not a valid rollback for `sunxi`.
6. Added allowlisted exact-stock evidence booleans, input rootfs SHA verification, host-only fail-closed USB-debug readiness assessment, and enhanced **read-only** gadget ownership probe. No live operations or executable USB rebind script.

## Additional offline historical evidence (separate from the new private-image analysis)

Re-opened existing **40** privately saved earlier Wi-Fi ADB JSON reports on laptop WSL, using new pure-host allowlisted `stock_usb_capture_summary.py`: **38** `/proc/modules` snapshots contained only loaded `aic8800_bsp` and `aic8800_fdrv`, **0** gadget modules; of **38** `/proc/mounts` snapshots, **37** mounted configfs and **0** mounted FunctionFS. This is useful *past running-kernel evidence*, not current UDC ownership, USB ADB activation or a complete Kconfig. Raw captures were not copied, committed or published; parser tests use synthetic JSON. There was no new ADB/device traffic.

## USB bind/rollback preparatory research — offline only

Linux stable reviewed a 4.9 configfs fix for **function-order corruption after a failed UDC bind** in the 4.9.251 release candidate ([reviewed patch](https://lkml.iu.edu/hypermail/linux/kernel/2101.1/02346.html)). Stock `4.9.191` predates that codebase; vendor backport is **unknown**, so any attempt must verify **full host USB descriptors after restoration**, not merely that `sunxi/UDC` accepts a write. FunctionFS upstream docs require that FunctionFS userspace setup precede UDC binding; the future **read-only** probe now prints `ffs.adb/ready` when available and counts `adbd` processes without exposing command lines.

`usb_gadget_rollback_model.py` exercises **nine named pure-memory scenarios** with 11 synthetic tests: successful mock restore, failed bind, competing autonomous `adbd` binder, Wi-Fi loss, host crash timeout, failed stock rebind, corrupted function ordering, unknown owner, and watchdog death. Known unrecoverable states are reported as **manual recovery**, never as safe. No device/process/kernel or actual detached watchdog testing was possible. The existing readiness checker remains fail-closed.

## Further research: 4.9/7.2 USB driver distinction and deterministic proof preparation

- Stock kernel from exact backup has `sunxi_udc`-specific binary markers and creates `/sys/kernel/config/usb_gadget/sunxi/UDC` bound to `4100000.udc-controller`. The **separate** experimental Linux 7.2 kernel worker branch `dawnha/work/v851se-kernel` DTS at `meta-sunxi/.../sun8i-v853.dtsi` maps the **same** `usb@4100000` address with **`allwinner,sun8i-a33-musb`**. Reusing a register address is not proof of UDC compatibility or equivalent gadget functions. Communicated via `MESSAGES.md`.
- Allwinner Tina's public gadget configfs guide, Android `init.usb.configfs.rc` and a [2026-11-10 proposed OpenEmbedded adbd patch series](https://lore-kernel.gnuweeb.org/all/20261110-android-tools-adbd-v1-8-cc2176f381c3@gmail.com/T/) support careful sequencing: FunctionFS userspace readiness must precede UDC binding to avoid enumeration races. Modern AOSP/that **unmerged** patch are not proof of exact Yunlian 4.9 userspace behaviour.
- Built `usb_descriptor_baseline.py` (requires complete saved iPhone `05ac:12a8`, four configs, config values 1–4, numeric fields and ordered interfaces/endpoint descriptors) and `usb_readonly_snapshot.py` (strict, redacted offline probe parser). No real baseline or new hardware session. Expanded fail-closed `usb_gadget_readiness.py` with explicit baseline/restore readiness gates.

## Host verification

- `python3 -m unittest discover -s tools/carlinkit-diag/tests -v`: **66 tests passed** on DawnHA Python 3.12, including 9 stock-image, 5 gadget-readiness, 3 historical-report redaction **11 rollback-model**, **9 descriptor-comparison** and **8 probe-parser** tests.
- `python3 -m compileall -q tools/carlinkit-diag/stock_usb_offline.py tools/carlinkit-diag/usb_gadget_readiness.py tools/carlinkit-diag/usb_gadget_rollback_model.py`, `sh -n tools/carlinkit-diag/ondevice-usb-readonly.sh`, `git diff --check`: passed.
- Ran current offline scanner directly on **both private original component files on laptop WSL**; exact kernel and rootfs hash booleans true, IKCONFIG false, all 11 allowlisted static userspace evidence flags consistent with manual inspection; four modules. Output stayed under private WSL `/tmp`. Previous Windows `windows-wifi-usb-watch.ps1 -SelfTest` passed with no network or dongle calls.
- Hardware-based USB ADB/CDC/rollback tests: **none performed or authorised**. GitHub CI is unavailable; tests above are host-only, not live-device validation.

## Feasibility conclusion

**Most plausible:** a strictly volatile switch from the existing `sunxi` iPhone gadget to `g1/ffs.adb`, contingent on Wi-Fi ADB surviving, verified ownership, independent detachable RAM-only rollback, and explicit separate approval. **Not demonstrated safe.** The sole UDC cannot service two bound gadget drivers simultaneously, and stock `adbd` may attempt `g1` binding itself. This will interrupt iPhone/CarPlay USB enumeration, even with zero flash writes. A truly non-disruptive USB debug addition to the current stock iPhone gadget is **not evidenced**.

**Not currently practical:** CDC ACM or ECM/NCM/RNDIS by loading stock modules—none are shipped, and compiled-in gadget support is unverified. `cdc_ncm` in kernel does not prove device-mode NCM.

## Remaining blockers (all require separate permission if they touch dongle)

- Read-only observe stock `/proc/config.gz` availability, `sunxi/UDC`, `g1/UDC`, `/sys/class/udc`, FunctionFS state, processes/boot races and USB userspace daemon mode.
- Prove Wi-Fi ADB service continuity across USB de-/re-enumeration (currently **not proven**), independent watchdog rebind to known original gadget, and non-reboot recovery without persistent modifications.
- Independently assess if `adbd`'s internal UDC claim could trigger an unsafe race on stock; no automatic second `adbd` start. No live USB serial/Ethernet claims.
- Keep existing NAND backup recovery gate separate: OOB/physical restore remains incomplete; never flash or reboot as automatic mitigation.

Report/matrix: `tools/carlinkit-diag/docs/V851SE-STOCK-USB-OFFLINE.md`. Interface note to coordinator and runtime/kernel peers: `docs/agents/v851se/stock-usb/MESSAGES.md` and `docs/agents/v851se/STOCK-USB-OFFLINE-HANDOFF.md`.
