# Stock V851SE USB debugging: private-image offline audit (2026-11-19)

**Gate:** Offline only. No contact with dongle, changes to live USB, flashing, reboot, MTD writes, remote service starts, or changes to private stock artifacts were performed in this study. This describes **the exact stock Yunlian Linux `4.9.191`** from firmware `202507291728CA`, **not** CatPlay's new Linux 7.2 kernel. No unverified `CONFIG_*` assignment is presented as an extracted stock `.config`.

## Exact stock evidence and provenance

The previously saved original **extracted** stock images were found on the Windows laptop in the documented private backup directory `%LOCALAPPDATA%\Carlinkit\private-backups\v851se`:

| Artifact | Bytes | SHA-256 (previously public in `firmware-inventory.json`) | Verified on 2026-11-19 |
|---|---:|---|---|
| `v851se-stock-kernel.img` | 2,779,136 | `d25a9b16ce32c67cb0d94488bbd5739a8d548baa1f09806d6f9a14f9e81239c7` | Exact |
| `v851se-stock-rootfs.squashfs` | 12,976,128 | `fd551910bee12595ac5fd9d85f7cc38c200fdafb4b970e807af1fb592a4733bd` | Exact |

These exactly match the **installed UBI components AND original SWU payload hashes** documented in [stock component inventory](../../../docs/V851SE-STOCK-COMPONENTS.md) and [`firmware-inventory.json`](../firmware-inventory.json). The original whole `firmware.swu` **was not located** in a search of the laptop's home/WSL user file trees or DawnHA. Its verified component files **are present** and sufficient for this analysis. Do not recreate or publish the full SWU.

The kernel is a 2 KiB-page `ANDROID!` boot container containing a gzip-compressed ARM Linux image. It decompresses to **4,638,016 bytes** and contains `Linux version 4.9.191` (confirmed via the offline scanner). The Linux image, not a port-config guess, is the source of the binary markers reported here. The stock SquashFS has 616 inodes, gzip compression, 256 KiB blocks; it was extracted only into a *separate, private temporary directory* and read, leaving the original unchanged.

### Actual stock IKCONFIG outcome

`stock_usb_offline.py` scanned the exact SHA-verified Android boot payload and nested gzip-decoded Linux Image for the kernel's `IKCFG_ST` embedded marker. **No IKCONFIG block was found.** Consequently **no complete original `.config` has been extracted**. This is consistent with a build lacking `CONFIG_IKCONFIG`, but is **not proof that this symbol was disabled**, and certainly not proof that USB gadget features are absent.

The *reliable alternatives* used here are: exact stock kernel strings showing compiled-in source files/functions; complete stock `.ko` filesystem inventory; matching real stock gadget scripts; and the already captured live USB descriptors. These can establish the implementation path and some strongly implied built-in features, **but not a complete per-symbol `=y/=m/=n` list**. Future optional `/proc/config.gz` check over *separately approved* Wi-Fi ADB could resolve the rest; if absent, only a matching stock vendor build configuration or decompilation/symbol analysis can improve certainty. **Do not use a Linux 7.2 `.config` or even a public Tina 4.9 defconfig as stock evidence.**

## Capability matrix (exact stock kernel/rootfs)

| Feature / question | Verified evidence | State and qualification |
|---|---|---|
| UDC / device mode | The actual dongle enumerated as `05ac:12a8`, iPhone-emulation, four configs; `/etc/start_apple_dev.sh` binds `4100000.udc-controller` | **Working USB peripheral mode**. Source strings contain `sunxi_udc`, `allwinner,sunxi-udc`; strongly indicates built-in **Allwinner sunxi UDC**, not necessarily MUSB. Driver is part of kernel image; no stock UDC `.ko`. |
| MUSB (`CONFIG_USB_MUSB*`) | The uncompressed stock Linux image has `sunxi_udc` traces; no matching MUSB marker from the configured allowlist | **Not evidenced**. Do not infer MUSB just from the Allwinner SoC or the newer port. Exact stock Kconfig value unknown. |
| Gadget core / composite | Stock image contains `drivers/usb/gadget/composite.c` and `drivers/usb/gadget/udc/core.c`; host descriptors and startup script corroborate | **Strong evidence built in**, with exact `CONFIG_USB_GADGET`/`CONFIG_USB_LIBCOMPOSITE` names/assignments unextracted. |
| Configfs gadget | Stock image contains `drivers/usb/gadget/configfs.c`, `configfs-gadget`, `fs/configfs/...`; `/etc/start_apple_dev.sh` mounts configfs and builds gadget | **Strong evidence built in**. Actual driver-backed configfs provisioning is the preferred path over externally sourced kernel modules. |
| Custom iPhone functions | `ptp_sd`, `audio_sd`, `hid_sd`, `mux_sd`, `vsc_sd` strings in stock Linux image and matching five functions in `start_apple_dev.sh`; USB descriptors match script's configurations | **Provided in stock kernel** and configured by vendor. No replacement/driver hijack needed to identify it. |
| FunctionFS and ADB USB function | Stock image contains `drivers/usb/gadget/function/f_fs.c` and `Function FS Gadget`; `/etc/init.d/adbd` creates `functions/ffs.adb`, mounts `-t functionfs adb`; real `/bin/adbd` references `/dev/usb-ffs/adb/ep0..2` | **Strong evidence built-in FunctionFS and USB-capable ADB userspace**. USB ADB enumeration/handshake **not yet observed**. |
| Wi-Fi ADB | Previously observed `adbd` `CNXN`, connected `get-state`, functioning shell and controlled shutdown on stock `192.168.50.100:5555` via `submition.cgi` | **Proven temporary TCP shell transport**; preserve as remote control and rollback channel. Not proof that USB ADB runs simultaneously. |
| CDC ACM / serial gadget | No ACM interface in existing USB descriptors; stock kernel strings lack `drivers/usb/gadget/function/f_acm.c` marker and `g_serial` evidence | **Not exposed; support unknown / no module**. There is no `g_serial.ko`/`usb_f_acm.ko` in the *complete* stock rootfs. USB `/dev/ttyGS0` and a serial login are not established. |
| CDC ECM gadget | No ECM interface, no `f_ecm.c` marker, no matching `.ko` | **Not exposed; support unknown / no module**. No basis for assuming `usb0` Ethernet. |
| CDC NCM gadget | No NCM interface, no `f_ncm.c` gadget marker, no matching `.ko` | **Not exposed; support unknown / no module**. Stock image does include `cdc_ncm` **USB host-side network-driver** strings; this is **not** proof of NCM gadget support. |
| RNDIS gadget | No RNDIS interface, no `f_rndis.c` marker, no matching `.ko` | **Not exposed; support unknown / no module**. Generic `RNDIS` strings cannot distinguish host-side from gadget-side support. |
| Existing USB networking userspace | Stock wireless AP (`AIC8800`) and services; configfs script's `.usb0` function-instance suffixes | **Wi-Fi networking proven**, not USB Ethernet. `.usb0` in a function name is NOT a `usb0` Linux network interface. |
| Dynamic kernel module support | Exactly four `.ko` in stock rootfs: `aic8800_bsp`, `aic8800_fdrv`, `evdev`, `fm11_drv`; all `4.9.191 preempt mod_unload ARMv7 thumb2 p2v8` vermagic | **Modules are supported**, but **no gadget modules are shipped**. Standard gadget functions cannot simply be `modprobe`-loaded from stock files. External module ABI/toolchain/recovery would be additional risk. |

`CONFIG_USB_GADGET=y`, `CONFIG_USB_CONFIGFS=y`, `CONFIG_USB_CONFIGFS_F_FS=y`, and the sunxi UDC being built into the kernel are **strong inferences** from exact compiled-in code and installed scripts, **not verbatim extracted Kconfig values**. The corresponding other USB gadget function `=y/m/n` choices remain unresolved.

### Independently re-analysed historical running-state captures (no new device access)

Read **40 previously captured private Wi-Fi ADB JSON reports** from the laptop's existing Git-ignored `tools/carlinkit-diag/reports/v851se/adb/`. The new fully offline `stock_usb_capture_summary.py` selectively inspects the `adb.modules.stdout` and `adb.mounts.stdout` fields and outputs allowlisted aggregate counts **without** printing device IDs, raw shell results, timestamps, IPs or private paths.

| Previously captured fact | Aggregate, exact offline result |
|---|---|
| Saved ADB reports | 40 |
| Valid `/proc/modules` snapshots | 38; loaded modules seen: **`aic8800_bsp` and `aic8800_fdrv` only** |
| Gadget `.ko` seen in loaded module snapshots | **0 of 38** |
| Valid `/proc/mounts` snapshots | 38 |
| Configfs filesystem mounted | **37 of 38** |
| FunctionFS filesystem mounted | **0 of 38** |

**Interpretation:** Running system evidence corroborates that configfs works on the stock kernel, and no gadget modules are required for the stock iPhone function. These are historical snapshots captured during temporary **TCP** ADB sessions; the current state is unknown. Absence of a FunctionFS mount in those captures is consistent with USB ADB being inactive then, but **does not** prove FunctionFS is disabled or unavailable. The remaining `1/38` mount capture without configfs may represent timing or incomplete output and has not been explained. `/proc/modules` lists only loaded modules, not all compiled modules or built-in features; the full rootfs `.ko` inventory is a separate source. The raw report files remain private.

Reproduction, using a directory containing *existing* privately retained reports:

```bash
python3 stock_usb_capture_summary.py /private/path/to/reports/v851se/adb
```

The scanner does not contact ADB, the device, network, or USB, and does not re-run old diagnostics. It can only establish the state of the old captures, not live USB preflight readiness.

### Rootfs script-specific issues and limitations

- `/etc/start_apple_dev.sh` creates configfs gadget `sunxi` with four iPhone configurations (`PTP`, audio/HID, multiplexor and the vendor "Apple USB Ethernet"-labelled configuration) and binds **`4100000.udc-controller`**. This exactly explains prior host-side descriptors and why Apple USB Ethernet is not equivalent to CDC ECM/NCM.
- `/etc/start_auto_dev.sh` uses the **same** `sunxi` gadget and UDC for a Google-style MTP function; stock protocol mode switching is not a spare second UDC.
- `/etc/init.d/adbd` configures a separate **`g1`** configfs gadget with `ffs.adb` but **does not itself bind `g1/UDC`**. The stock `/bin/adbd` ELF contains `/sys/class/udc`, `/sys/kernel/config/usb_gadget/g1/UDC` and UDC lookup/selection diagnostics: **the binary may perform the binding on its own**. Whether that succeeds, races `sunxi` or fails while `sunxi` owns the UDC remains untested. Its creation guard is also flawed: it checks existence of the *parent* `/sys/kernel/config/usb_gadget`, not `g1`; if the parent is already mounted but `g1` absent, it skips creating `g1` and subsequent `g1/...` creation fails. It has a boot `S80adbd` symlink, but startup success and whether `g1` exists on this particular running device are unobserved. `/bin/setusbconfig` was not present in the inspected rootfs.
- The actual ARM32 musl `/bin/adbd` supports FunctionFS transport (`/dev/usb-ffs/adb/ep0`/`ep1`/`ep2`) and includes `ADB_TRANSPORT_PORT`/`service.adb.tcp.port` strings. **Concurrent Wi-Fi and USB transports are not yet proven**. Launching another `adbd` or stopping the original can sever the only current diagnostic channel.
- `/etc/destory_apple.sh` misleadingly targets gadget **`rockchip`**, not `sunxi`; **do not use it as cleanup/rollback**. Rootfs contains proprietary binaries and private defaults; raw scripts/images must never be committed.

## Reproduction and host tests (NO device access)

On laptop WSL or Windows, with **existing private** paths only, from `tools/carlinkit-diag`:

```bash
# WSL: private files already exist in Windows AppData/Local/Carlinkit/private-backups/v851se.
# Set STOCK_DIR to that actual private directory, not a repository path.
python3 stock_usb_offline.py --kernel "$STOCK_DIR/v851se-stock-kernel.img" \
  --rootfs "$STOCK_DIR/v851se-stock-rootfs.squashfs" \
  --report /tmp/v851se-stock-usb-audit-private.json
# Or: --swu /private/path/firmware.swu (if the original is found later).
python3 -m unittest discover -s tests -p 'test_stock_usb_offline.py' -v
sh -n ondevice-usb-readonly.sh
```

On the exact saved stock rootfs, all 11 allowlisted userspace evidence flags from the audit returned as expected (10 positive, missing `setusbconfig` negative), including the `adbd` binary UDC bind path. The rootfs match flag is only asserted for an SHA-256-matched input file; arbitrary extracted directories are explicitly marked unverified.

The analyzer uses only Python stdlib; `unsquashfs` is additionally needed for direct SquashFS. It tolerates **only** the expected unprivileged `dev/console` character-device creation warning, not arbitrary corrupt extraction; alternatively use `--rootfs` pointing at an *already extracted* private directory. Report has allowlisted `CONFIG_*` names, known kernel marker names, module filenames and **keyword names** from startup scripts; it does not print or redistribute binaries, script bodies, unique serials, credentials or device secrets. Save reports **outside Git**. Synthetic tests reject unknown kernel release as stock-config evidence and check cpio CRC, absent IKCONFIG, redaction and module inventory.

CI runs tests on Python 3.10/3.13, Linux/Windows, shell/PowerShell syntax and `windows-wifi-usb-watch.ps1 -SelfTest` (which issues **no TCP, USB, ADB, route or device calls**). This investigation intentionally does **not** exercise the device during CI.

## Further upstream review and fault simulation (2026-11-19; offline only)

- **Linux gadget configfs and FunctionFS sequencing:** Linux gadget-test documentation describes creating the `ffs` instance, mounting FunctionFS, starting userspace to initialise descriptors and only **then** binding a gadget to a UDC. A FunctionFS `ready` attribute can reflect descriptor readiness, **not** successful USB ADB enumeration. This is why the future *read-only* probe now observes `g1/functions/ffs.adb/ready` if present. Source: [Linux USB Gadget Testing](https://docs.kernel.org/usb/gadget-testing.html).
- **Important old-kernel rollback hazard:** Linux stable reviewed a patch in January 2021, ["usb: gadget: configfs: Preserve function ordering after bind failure"](https://lkml.iu.edu/hypermail/linux/kernel/2101.1/02346.html), for the **4.9.251** release candidate. The patch describes an unsuccessful configfs bind that can move an existing function to the front of a configuration, changing the order when rebound. Our device advertises **4.9.191**; **we have not proved whether the vendor backported the fix or whether this kernel's custom gadget is affected**. Therefore even a successful `sunxi/UDC` rebind must **not** be called restoration until the host's full USB configuration/interface descriptors and iPhone function behaviour match baseline. Do not attempt to fix an unknown mismatch by continuing configfs mutations.
- **Stock daemon can be another binder:** The saved stock `/bin/adbd` contains both `/sys/class/udc` and `g1/UDC` paths; the stock `S80adbd` init script does not itself bind `g1`. A USB experiment must not start an additional `adbd` without establishing whether it independently binds a gadget and whether its TCP instance survives. Existing Wi-Fi ADB is sufficient for many initial software probes; USB ADB should not be prioritised over the port if there is no specific USB-only debugging need.

`python3 usb_gadget_rollback_model.py` is a **strictly in-memory**, zero-device-access fault simulation with regression tests, NOT a live watchdog or a safe switching script. It exercises: initial stock binding, finite timeout, failed FFS bind, unexpected stock-`adbd` claim, loss of TCP ADB, host controller crash with mock timeout, independent-watchdog death, unknown competing vendor gadget, failed stock rebind, and altered stock function ordering. A model "successful rollback" reports `stock_binding_restored_unverified_on_host` deliberately: it does not claim the original host descriptors or the device itself are restored.

The simulation exposes **unrecoverable-by-software cases**: failed stock rebind, unknown controller ownership, changed function order, and watchdog failure. Even when all host tests pass, those cases require manual recovery. **A genuine independent recovery path must be established before any state-changing dongle USB test**. No current offline test can prove such a path exists.

## Reversible *future* PoC, conditional on fresh approval

**Step 0 — offline go/no-go:** FunctionFS USB ADB is the most plausible first experiment because both the installed `ffs.adb` gadget recipe and `adbd` support it. **Do not prioritize USB ACM or Ethernet** unless new evidence confirms their gadget functions. The stock iPhone gadget owns the UDC; a separate `g1` cannot simply bind alongside it. No assumption of harmless live configfs changes is warranted.

**Step 1 — preserve Wi-Fi control before touching USB:** On laptop use **Ethernet for Internet**, stay connected to dongle's Wi-Fi (`192.168.50.0/24`) with no Wi-Fi default gateway, keep WSL/tunnel on Internet route, and identify `192.168.50.100` as reachable via Wi-Fi. The already working one-shot CGI-started *Wi-Fi* ADB must have a verified session and independent way to reconnect; do **not** kill its `adbd` process. The host watcher `pwsh -NoProfile -File ./windows-wifi-usb-watch.ps1 -CheckExistingAdb -Samples 60` is read-only with respect to dongle services: it reports existing TCP 5555, an existing ADB get-state, best route interface and redacted PnP VID:PID set. **Do not run that watcher on the dongle until the user authorises live observation.** It never invokes `adb connect` or changes USB configuration.

**Step 2 — read-only target preflight:** When individually approved, use an existing Wi-Fi ADB shell to run `sh -s < ondevice-usb-readonly.sh` without writing to target. Record: `/proc/config.gz` if available (privately), UDC enumeration, `sunxi/UDC`, `g1` existence, the **actual `sunxi/UDC` and `g1/UDC` bindings**, function-instance names, FunctionFS mount and `/proc/modules`. Investigate process startup/flags privately, without releasing sensitive command lines. Establish the actual shell UID, whether any vendor process dynamically rebinds UDC, and whether a second UDC exists. The script reads names only; do not publish entire `/proc/cmdline` or serials.

**Step 3 — require verified rollback BEFORE changing anything:** Prepare a reviewed **tmpfs-only independent timed rebind watchdog**, using the *observed actual* prior `sunxi/UDC` value, which restores it after a bounded timeout even if ADB/host drops. Confirm the watchdog's process lifetime and priority, no persistent `setprop` or init-script changes, adequate available RAM, and separate ability to restart TCP ADB without relying on USB. Preflight should be fail-closed if `sunxi/UDC` is not the expected sole binding or startup scripts race it. A reboot/power cycle is NOT part of the proposed fallback, as it has not been authorised here. Do not trust `destory_apple.sh` as a revert script.

**Step 4 — only then, with explicit separate approval for state-changing configfs operations:** Temporarily disconnect only the current `sunxi` gadget from the UDC, prepare a minimally scoped `g1` configfs ADB function and FunctionFS mount in RAM, use the already-installed USB-capable `adbd`, then bind `g1` to the verified vacant UDC. This necessarily causes USB re-enumeration and can interrupt CarPlay/Android Auto. Do not change NOR/NAND, `/etc`, `UDISK`, kernel, init scripts, USB host vendor requests, factory secrets, or flags. Verify host PnP/USB ADB separately **without killing Wi-Fi ADB**. Any failure or timeout unbinds `g1` and rebinds `sunxi` through the timed watchdog; verify iPhone `05ac:12a8` descriptor restoration and TCP ADB heartbeat. If the stock `adbd` cannot simultaneously sustain Wi-Fi and USB, abort this design rather than sacrificing Wi-Fi control. The exact executable switch/rebind script is *intentionally withheld* until read-only preflight and review establish the correct live state.

**Step 5 — if future optional CDC experiments are actually supported:** For serial first require a real ACM function and a suitable *non-root* getty; for Ethernet require a true gadget ECM/NCM/RNDIS function, host driver, interface addresses, DHCP/routing and secure access rules. These functions are **not** currently proven present. Never infer `usb0` from `.usb0` function names, and never expose a root shell as an automatic serial login. With one UDC, USB gadget switching still needs the same timed rollback and Wi-Fi path.

### Configfs, FunctionFS and UDC control flow — additional independent research

**Relevant external sources:** Allwinner Tina's [Linux USB configfs guide](https://tina.100ask.net/SdkModule/Linux_USB_DevelopmentGuide-04/) documents the generic `g1/functions/ffs.adb`/FunctionFS plus `g1/UDC` binding model; Android's [configfs init script](https://android.googlesource.com/platform/system/core/+/refs/heads/main/rootdir/init.usb.configfs.rc) explicitly waits for `sys.usb.ffs.ready=1` before binding. A [2026-11-10 OpenEmbedded patch series](https://lore-kernel.gnuweeb.org/all/20261110-android-tools-adbd-v1-8-cc2176f381c3@gmail.com/T/) describes a real readiness/UDC-bind race where early binding left the USB device offline, and proposes a userspace readiness signal. **The patch series was under review when inspected, not a validated fix on this stock daemon.** Neither generic Allwinner examples nor modern AOSP code establish the precise Yunlian proprietary daemon's control flow.

**Important cross-kernel distinction:** the exact **stock 4.9.191** Linux binary contains **`sunxi_udc`** and scripts bind **`4100000.udc-controller`**. The experimental **7.2** CatPlay port's current public DTS sources instead declare the `usb@4100000` MMIO node as **`allwinner,sun8i-a33-musb`**. **Same register base does not prove the same UDC driver, endpoint allocation, DMA, string attributes, or USB gadget ABI.** Kernel/runtime workers must validate the real Linux 7.2 UDC contract independently; do not treat the stock configfs name as a 7.2 `UDC` path guarantee.

**New offline preparation, without dongle access:**

- `usb_readonly_snapshot.py /private/saved-ondevice-usb-readonly.txt` parses a *separately approved and previously saved* read-only text inventory into a strictly allowlisted JSON summary: stock release, UDC enumeration, `sunxi/UDC` and `g1/UDC` values, FunctionFS endpoint presence/ready attribute, and `adbd` process count. It cannot observe TCP connectivity or supply live USB permission; missing or malformed evidence remains unknown. Private serials/unknown stdout are never emitted.
- `usb_descriptor_baseline.py /private/before-lsusb-v.txt /private/after-lsusb-v.txt` does **no USB I/O**; it validates each complete stored `lsusb -v` capture is stock **`05ac:12a8` with exactly four configurations** (values 1–4), then compares ordered configurations, interfaces, alternate settings, endpoints and allowlisted numeric descriptor fields. It catches structural reordering after a failed bind, unlike checking for VID:PID reappearance alone. It does **not** claim that the HID report payload, USB control exchanges, iAP2 functionality or Wi-Fi ADB service are restored; retain private captures and compare those separately. It refuses incomplete/missing/mismatched captures instead of reporting success.

No actual complete baseline USB text file has been supplied to these new tools; tests are **synthetic**, not real-device comparator evidence. Their purpose is to prepare verifiable gates for a later approved read-only session.

### Static review gate (no device contact)

`python3 usb_gadget_readiness.py` prints **blocked** with the current unknown live state. Optionally pass `--snapshot /private/sanitized-observations.json` once real read-only observations are separately authorised. It requires exact stock identity, single correct UDC and original `sunxi` binding, `g1` proved unbound, independent Wi-Fi ADB, preservation of TCP service, proof of detached RAM-only rollback, no vendor auto-rebind, a non-reboot recovery route, a complete saved **four-configuration host descriptor baseline** and a post-rebind host descriptor check, and **fresh explicit USB-change approval**. Every unknown blocks; even a complete hypothetical snapshot returns **offline review only**, never execution authority. No gadget control commands are emitted.

**A strictly no-flash / no-persistent-write method is conditionally plausible for USB ADB only.** A temporary configfs/FunctionFS binding change is volatile but still **live state-changing**: it interrupts USB iPhone/CarPlay transport, may break the sole hardware debugging access, and can be raced by the running proprietary program. It is not automatically safe merely because the kernel image remains untouched. The stock rootfs supplies no CDC gadget modules; ACM, ECM, NCM and RNDIS remain poor first PoC targets.

### Explicit blockers / stop conditions

1. Full exact stock `.config` unavailable from offline IKCONFIG; `/proc/config.gz` not checked live.
2. A single observed UDC name, already owned by stock `sunxi`; active binding, gadget ownership, and potential vendor rebind behaviour need read-only live checks.
3. `g1` lifecycle and shipped init script are inconsistent; `/bin/adbd` itself carries a UDC binding path that may race `sunxi`; must not assume `S80adbd` gives a working USB endpoint.
4. USB ADB's ability to run *concurrently* with active TCP ADB is unverified.
5. No standard CDC gadget `.ko` or confirmed compiled-in ACM/ECM/NCM/RNDIS function; host-side class string evidence is insufficient.
6. No proven automated, detached, RAM-only gadget rollback; **no USB configuration writes are approved** without it.

Coordination: this audit lives on **`work/v851se-stock-usb-debug`**, separate from `port/v851se-i2c`, staging PR #1 and all five worker branches. Kernel/integration/runtime streams should use these exact stock findings as *reference*, **not** replace their Linux 7.2 target build contracts. See [the cross-stream note](../../../docs/agents/v851se/STOCK-USB-OFFLINE-HANDOFF.md).
