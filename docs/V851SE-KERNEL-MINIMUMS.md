# V851SE kernel configuration minimums for the single-iPhone CarPlay path

**2026-12-23 - offline source/config audit for #1070 (child of #991).**
No hardware, boot, flash, NAND, RF, shared-mirror, release or GitHub Actions work was
performed. This document records source and configuration evidence only; it is not a
boot, USB-enumeration, MFi or in-car proof.

## Inputs and exact references

| Input | Exact reference |
| --- | --- |
| Base kernel config | `meta-sunxi/recipes-kernel/linux-sunxi/files/v851s_defconfig` (shared V851S3 reference, inherited by the Yunlian machine) |
| Board overrides | `meta-sunxi/conf/machine/v851se-yunlian.conf` (`CONFIG_I2C_GPIO=y`, `CONFIG_MMC_SUNXI=y`, `CONFIG_CMA_SIZE_MBYTES=16`) |
| Recipe extra config | `meta-sunxi/recipes-kernel/linux-sunxi/linux-sunxi_git.bb:149` (`CONFIG_LOCALVERSION` = Kconfig-quoted `"-c2a"`) |
| SoC / board DT | `meta-sunxi/recipes-kernel/linux-sunxi/files/arch/arm/boot/dts/allwinner/sun8i-v853.dtsi`, `meta-sunxi/recipes-kernel/v851s3-dtb/files/v851se-yunlian.dts` |
| Runtime source | `meta-catplay/recipes-apps/reviewed-source-pin.json`: runtime commit `0a5c94ffa23afef144a65c493cdbbe4d010aa315`, `catplay.tar.gz` SHA-256 `a4dfba6f...1135e9`, `catplay-g-iphone.tar.gz` SHA-256 `1879c0cd...7568d4` |
| Build receipt | `docs/V851SE-991-BUILD-RECEIPT.json` (PR 889 / #1066, merged head `5842ffbb`) |
| Prior audits | `docs/V851SE-KERNEL-BOARD-2026-11-19.md`, `docs/V851SE-RUNTIME-PORTABILITY.md` |

**Resolved-config limitation.** The deployed resolved defconfig is identified in the
build receipt as `linux-defconfig-v851se-yunlian-7.2.13+git-r7.txt`, SHA-256
`10f39d0d1d1c16775042d23fab2960338ec3b7599bd9493498532d96c12baa10`. It is not stored in
this checkout, so every symbol below is audited from the tracked base defconfig plus the
machine and recipe overrides that produce it. The receipt proves that this effective config was
built and deployed; it does not prove boot or hardware behaviour.

## Evidence table

Line numbers are for `v851s_defconfig` at the audited pin unless a path is given.

| Area | Symbol | Evidence path | Expected | Actual | Status |
| --- | --- | --- | --- | --- | --- |
| Audio | `CONFIG_SOUND` | `v851s_defconfig:2287` | not required | not set | OK |
| Audio | `CONFIG_SND`, `CONFIG_SND_USB_AUDIO`, `CONFIG_USB_F_UAC1/UAC2` | absent from base config | not required | unset | OK |
| Display | `CONFIG_DRM` | `v851s_defconfig:2269` | not required | not set | OK |
| Display | `CONFIG_FB` | `v851s_defconfig:2274` | not required | not set | OK |
| Display | `CONFIG_BACKLIGHT_CLASS_DEVICE` | `v851s_defconfig:2281` | not required | not set | OK |
| Display | `CONFIG_PWM` | `v851s_defconfig:2878` | not required | not set | OK |
| Input | `CONFIG_INPUT` | `v851s_defconfig:1283` | not required | y | OK (inherited, harmless) |
| Input | `CONFIG_INPUT_EVDEV` | `v851s_defconfig:1293` | not required | not set | OK |
| Input | `CONFIG_INPUT_KEYBOARD`, `CONFIG_INPUT_TOUCHSCREEN` | `v851s_defconfig` | not required | not set | OK |
| Input/HID | `CONFIG_HID_SUPPORT` | `v851s_defconfig:2288` | not required | not set | OK |
| Input/HID | `CONFIG_USB_HID`, `CONFIG_HIDRAW` | absent | not required | unset | OK |
| USB gadget | `CONFIG_USB_GADGET` | `v851s_defconfig:2417` | y | y | OK |
| USB gadget | `CONFIG_USB_LIBCOMPOSITE` | `v851s_defconfig:2439` | y | y | OK |
| USB gadget | `CONFIG_USB_CONFIGFS` | `v851s_defconfig:2444` | y | y | OK |
| USB gadget | `CONFIG_USB_CONFIGFS_NCM` / `CONFIG_USB_F_NCM` | `v851s_defconfig:2448` / `:2443` | y | y | OK |
| USB gadget | `CONFIG_USB_CONFIGFS_ACM` / `CONFIG_USB_F_ACM` | `v851s_defconfig:2446` / `:2440` | not required | y | OK (unused) |
| USB gadget | `CONFIG_USB_CONFIGFS_F_FS` | `v851s_defconfig:2455` | conditional | not set | CONDITIONAL - see below |
| USB UDC | `CONFIG_USB_MUSB_HDRC` | `v851s_defconfig:2352` | y | y | OK |
| USB UDC | `CONFIG_USB_MUSB_SUNXI` | `v851s_defconfig:2360` | y | y | OK |
| USB UDC | `CONFIG_USB_MUSB_DUAL_ROLE` | `v851s_defconfig:2355` | y | y | OK |
| USB PHY | `CONFIG_USB_PHY` / `CONFIG_PHY_SUN4I_USB` | `v851s_defconfig:2409` / `:2908` | y | y | OK |
| USB role | `CONFIG_USB_ROLE_SWITCH` | `v851s_defconfig:2481` | y | y | OK |
| Configfs | `CONFIG_CONFIGFS_FS` | `v851s_defconfig:3035` | y | y | OK |
| MFi | `CONFIG_I2C_CHARDEV` | `v851s_defconfig:1392` | y | y | OK |
| MFi | `CONFIG_I2C_MV64XXX` | `v851s_defconfig:1423` | y | y | OK |
| MFi | `CONFIG_I2C_GPIO` | `v851se-yunlian.conf` | y | y (machine override) | OK |
| iPhone link | `CONFIG_USB_USBNET` / `CONFIG_USB_NET_CDC_NCM` | `v851s_defconfig:1219` / `:1224` | y | y | OK |
| Supporting | `CONFIG_BT` | `v851s_defconfig:838` | y | y | OK |
| Supporting | `CONFIG_CFG80211` | `v851s_defconfig:887` | y | y | OK |
| Supporting | `CONFIG_WATCHDOG` / `CONFIG_SUNXI_WATCHDOG` | `v851s_defconfig:1718` / `:1741` | y | y | OK |
| Supporting | `CONFIG_MMC_SUNXI` | `v851se-yunlian.conf` | y | y (machine override) | OK |

## Why audio, display and input have no kernel minimum

- **Runtime consumers.** The pinned CatPlay runtime has no `/dev/snd`, `/dev/fb`,
  `/dev/dri` or `/dev/input` access and no ALSA, SDL2 or DRM Rust package in the target
  crate graph. `catplay_fb` is an in-memory RGBA/NV12 surface and H.264 encoder; video and
  audio are software-processed and proxied over the USB/NCM/iAP2 transports. This matches
  the earlier source inspection recorded in `docs/V851SE-RUNTIME-PORTABILITY.md`.
- **g_iphone.** `usb/catplay_iap2_usb_host/g_iphone/gadget/iphone_audio.c` is a
  "Minimal iPhone UAC1 AudioStreaming emulator: silence over ISO IN" built on
  `usb_ep_*` requests and `linux/usb/audio.h` descriptor structs, with no `snd_*` calls.
  `iphone_hid.c` uses HID request constants from `<linux/hid.h>` but registers no HID
  device and calls no HID core. `docs/V851SE-KERNEL-BOARD-2026-11-19.md` recorded the
  same conclusion from the pinned engine source.
- **Board DT.** `v851se-yunlian.dts` defines no codec, panel, backlight, key or touch
  node. `sun8i-v853.dtsi` has I2S controllers (disabled) but no audio codec or display
  controller.
- **Other machines.** The production `clk-mini-ultra-nor_defconfig` has `CONFIG_SOUND`
  and `CONFIG_INPUT` off; `imx6ul-c2a_defconfig` enables `CONFIG_SND` with no codec,
  USB-audio or SoC-audio driver. `CONFIG_DRM`/`CONFIG_FB` are off on all three.

Enabling generic `SOUND`, `DRM`, `INPUT_EVDEV` or `HID_SUPPORT` without a driver or
consumer would add dead code and RAM use on a 64 MiB board, so they stay off.

## Conditional USB gadget function: FunctionFS

`usb/catplay_iap2_usb_gadget/src/gadget/gadget.rs` builds the car-side gadget with
`usb_gadget::function::custom::Custom`; in `usb-gadget` 0.7.6 that function is
FunctionFS (`src/function/custom/mod.rs:35`, configfs name `ffs`). It is used by
`catplay_carplay_rx_gadget/src/server.rs` (`CarPlayUsbGadget`), which is gated by that
crate's `usb` feature. `c2a/catplay_c2a/Cargo.toml` enables no such feature, so the
shipped `catplay` binary does not include this path.

If wired-USB receiver support is enabled later, this board will need
`C2A_KERNEL_EXTRA_CONFIG[CONFIG_USB_CONFIGFS_F_FS] = "y"` (the shared defconfig disables
it at `v851s_defconfig:2455`). Other CatPlay machines already enable it:
`imx6ul-c2a_defconfig:2470` and `clk-mini-ultra-nor_defconfig:1865`. It is deliberately
not enabled now because no packaged flow uses it; the NCM recovery gadget and the
g_iphone composite do not need FunctionFS.

## Remaining runtime/hardware gaps (recorded on #991, not kernel-config gaps)

1. g_iphone audio is a silence-only UAC1 playback stream; there is no media playback and
   no microphone capture implementation. Real CarPlay audio/Siri/call acceptance is
   unproven.
2. The MFi signer location is unverified: stock `i2c-3` shows an `allwinner,fm11` at
   `0x57`, but its function and the signer wiring are unknown. No signer identity or
   certificate provisioning is proven.
3. UDC and USB role-switch instance names are not established on hardware; the board DT
   has no boot-params node supplying them.
4. No actual boot, USB enumeration, iPhone pairing, audio/video session or in-car
   operation has been observed.

## Recheck triggers

- `LINUX_VERSION`/`SRCREV` or the base defconfig changes.
- `meta-catplay/recipes-apps/reviewed-source-pin.json` changes, especially if the
  `catplay_carplay_rx_gadget` `usb` feature becomes part of the product build.
- A new `/dev` consumer or kernel driver is added to the packaged runtime.
- The machine overrides in `v851se-yunlian.conf` change.
