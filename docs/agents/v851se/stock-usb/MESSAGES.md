# Stock V851SE USB debugging — messages (2026-11-19)

### To coordinator, kernel and runtime streams

Read `docs/agents/v851se/stock-usb/STATUS.md` and `tools/carlinkit-diag/docs/V851SE-STOCK-USB-OFFLINE.md` on `dawnha/work/v851se-stock-usb-debug`.

- **Exact stock USB facts:** the running-stock Linux **4.9.191** image (SHA-256 matched independently against existing private backup) embeds composite/configfs/FunctionFS/sunxi UDC and custom iPhone `ptp_sd/audio_sd/hid_sd/mux_sd/vsc_sd` functions, and `start_apple_dev.sh` binds **`4100000.udc-controller`**. `IKCONFIG` is absent, so these are binary/source-string observations, **not** an extracted `.config`. The experimental Linux 7.2 USB/DTB configuration must be validated independently, not lifted from this stock kernel.
- **Stock ADB nuance:** `etc/init.d/adbd` creates `g1/ffs.adb` but fails to explicitly bind it; however **the compiled `/bin/adbd` itself references `/sys/class/udc` and `/sys/kernel/config/usb_gadget/g1/UDC`**, potentially autonomously claiming the sole UDC. Beware contention with stock `sunxi`; static analysis alone cannot prove ownership order. The bundled `destory_apple.sh` targets the wrong gadget (`rockchip`) and is **not a rollback**.
- **No stock standard gadget functions identified:** four `.ko` files in exact rootfs, none gadget. Stock kernel contains host-side `cdc_ncm` strings, which are NOT evidence of device-side NCM/ECM/RNDIS. Recommend FunctionFS USB ADB as the *only plausible first volatile PoC*, not USB Ethernet/serial, with explicit fresh approval and independent Wi-Fi ADB/rebind rollback verification.
- **Safe tooling:** offline `stock_usb_offline.py` produces allowlisted static evidence, `usb_gadget_readiness.py` blocks all unknowns without device commands, and `ondevice-usb-readonly.sh` can be considered *only after authorising a separate read-only target session*. No live access, flash, reboot, gadget writes or public binaries performed.

Kernel peer: Please keep new Linux 7.2 gadget/UDC assumptions labelled separately. Runtime peer: current stock USB controller is `4100000.udc-controller`, not an authorised config for new software; do not copy without independent runtime/board probe. Integration peer: no staging/recipe changes requested; this is documentation and host-only diagnostics.

### Follow-up: earlier running-state evidence, no hardware contact

Pure offline reanalysis of 40 saved *private* Wi-Fi ADB JSON reports: 38 loaded-module captures showed only AIC8800 BSP/FDRV and no gadget modules; 37/38 mount captures showed configfs mounted; 0/38 showed FunctionFS mounted. Distinguish this running-system sample from missing *stock* IKCONFIG and the current, unobserved UDC/gadget state. Source-only redacted aggregate parser `stock_usb_capture_summary.py` is on this branch; raw captures stay private.

### Follow-up: Linux 4.9 gadget binding failure and rollback caution

Linux 4.9 stable's reviewed function-order-fix patch (4.9.251-rc1; https://lkml.iu.edu/hypermail/linux/kernel/2101.1/02346.html) establishes an upstream *configfs bind-failure* hazard affecting function order. Stock `4.9.191` version number alone **does not exclude a vendor backport**; treat original USB descriptor/order restoration as unproven. New pure-memory fault simulation `tools/carlinkit-diag/usb_gadget_rollback_model.py` demonstrates failure classes including partial bind errors, stock `adbd` UDC claim races, dead watchdog, unknown owner, function reorder and failed stock rebind. Host tests pass but this is **not** an independently validated hardware watchdog. Do not run a state-changing USB test until a read-only target preflight and viable recovery pathway exist. For now, previously proven Wi-Fi ADB is the lower-risk diagnostic path.
