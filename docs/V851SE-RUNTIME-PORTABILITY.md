# V851SE CatPlay runtime: offline portability and integration contract

**2026-11-19 — host-only research and testing; NOT a device validation or flashable image.**

Engine fork: `fowl2-bot/catplay`, `work/v851se-runtime` at
[`376143dab6ec16cd760ef9494b1e1c4efef9738f`](https://github.com/fowl2-bot/catplay/commit/376143dab6ec16cd760ef9494b1e1c4efef9738f),
which includes the Bluetooth portability implementation
[`aefa912248e881e9598fd2cf8bc26be09a797c22`](https://github.com/fowl2-bot/catplay/commit/aefa912248e881e9598fd2cf8bc26be09a797c22).
Upstream engine at `54ab42d657330d49eacb13099de6563a2922a240` remains the pinned baseline in `yocto-baseline.yml` until the image integration owner selects another revision.

## Data path and existing prior art

```text
Car USB head unit
  <-> UDC / g_iphone kernel gadget / iAP2 USB link / NCM IPv6
  <-> catplay_carplay_tx_gadget (CarPlay transmitter, car Bonjour)
  <-> c2a/catplay_c2a (session, audio / video proxy, overlay)
  <-> catplay_carplay_rx_gadget (AirPlay receiver, Bonjour)
  <-> wlan AP and Bluetooth BlueZ / iAP2 discovery
  <-> iPhone (wireless CarPlay)
           MFi signer -> iAP2 authentication / HomeKit setup
```

* Engine entry point: `c2a/catplay_c2a/src/main_init.rs`, loading `./c2a.toml` or `/etc/catplay/catplay.conf`, then starting `MfiManager`, `HomeKitManager` and `CarPlayOutputManager`.
* Boot-time TOML writer: firmware `meta-carlinkit/recipes-bsp/carlinkit-otalib/src/boot/catplay/catplay_formatter.rs`; boot launcher in `.../catplay_boot.rs` and `.../boot_ultra.rs`. The radio, AP, DHCP and interfaces are **not** created by `catplay_c2a` itself.
* Wired transmitter: `catplay_carplay_tx_gadget/src/client.rs`, `usb/catplay_iap2_usb_host` (`g_iphone` kernel module), and `usb/catplay_iap2_usb/src/ncm_helper.rs`. Requires functioning USB device-mode controller, role switching, iAP2/HID and USB-NCM networking; IPv6 link-local and car Bonjour discovery are already implemented upstream.
* Wireless receiver: `catplay_carplay_rx_gadget/src/server_wireless.rs` waits for configured BlueZ HCI, WLAN MAC, running interface and usable IPv6 multicast, then advertises an AirPlay server on TCP port 5000. The `hci` and interface name are supplied by `ProdGadgetConfig`.
* Auth: `c2a/catplay_c2a/src/mfi_manager.rs` supports I²C signer, remote signer or provisioned local identity (sensitive; never commit/export credentials). A real licensed/supported signer and correct board wiring are required; mock protocol tests do **not** bypass authentication.
* Audio/video: `c2a/catplay_c2a/src/proxy_rpc/audio_info.rs` already has head-unit-specific audio negotiation tests. `c2a/catplay_fb` and `carplay/catplay_carplay` provide video, framebuffer and encoded streams. This has not been performance-tested under 64 MiB RAM.
* Existing host test machinery: `core/catplay_iap2_link/src/link_layer/tests` uses duplex endpoints and a mock clock, `core/catplay_iap2_link/src/packet_coder.rs` exercises framing, and `core/catplay_plist/tests` holds synthetic/published plist fixtures. Reused rather than inventing a fake head unit.

Upstream issues [#24](https://github.com/catplay-labs/catplay/issues/24) (iAP2-over-HID role switch) and [#55](https://github.com/catplay-labs/catplay/issues/55) (IPv4-first Bonjour / stale packets) show live compatibility gaps. Neither is evidence that the Yunlian board works.

## Portability improvement

The configured `bluetooth.device` was passed to the wireless gadget, but pairing UI registration (`overlay_default.rs`) and an iPhone `DisableBluetooth` command (`car_manager.rs`) hard-coded `hci0`. Engine commit `aefa912` propagates the configured HCI from `ProdGadgetConfig` through `CarManager`, `OverlayManager`, `OverlayPolicyDefault`, and BlueZ disconnect. The existing wireless gadget already accepted an HCI string and was preserved.

Two new iAP2 host tests cover every split of a synthetic packet over a streaming Bluetooth-style transport, and preservation of an incomplete buffer after a strict USB-style decode error. Two extra tests verify non-default BlueZ adapter selection and malformed peer handling (these latter tests require the full native host toolchain). No pairing material, vendor image, serials or hardware captures are in the repository.

## Runtime interfaces for parallel work

| Owner | Required contract | Evidence and open question |
|---|---|---|
| Wireless | A usable `wlan0`-equivalent interface in AP mode, `hostapd`, DHCP, multicast IPv6 and BlueZ adapter name passed in generated CatPlay TOML | Boot code currently hard-codes `wlan0`, `hci0`, `192.168.50.2/24`; engine can consume configurable `wifi.device` and `bluetooth.device` but boot radio/network generation also needs to match |
| Kernel | UDC/device role + `g_iphone` kernel module compatibility, USB NCM/iAP2 HID handling, BlueZ socket support, WLAN and I²C userspace devices | Reference `boot_params_v851()` assumes `musb-hdrc.2.auto` and `4100000.usb`; actual Yunlian UDC/OTG topology and driver compatibility remain unverified |
| Kernel / integration | Correct MFi backend selection or safe explicit failure (never guess an I²C address) | Reference boot values bus `3`, address `0x10` are **not board evidence**. Stock `i2c-3` has `3-0057` (`allwinner,fm11`), plus `i2c-0`; signer location is unknown |
| Integration | Engine pin, `catplay` Rust and `catplay-g-iphone` kernel-module source bundles, essential libraries, launcher order | `yocto-baseline.yml` currently pins old engine `54ab42d`; upgrade to **exact** engine SHA above only after host-app CI and integration review |
| Integration / security | Review whether MFi signer RPC should bind to all interfaces | Existing boot TOML generation enables `[mfi.server]` on `0.0.0.0:9000`, potentially exposing a signing service on the AP; the V851SE image should restrict/disable this unless justified |

`[bluetooth] enabled=false` and `[wifi] enabled=false` in the existing boot TOML do **not** mean the runtime is radio-independent: `ProdGadget` still initializes a wireless CarPlay receiver when `[gadget] enabled=true`. Boot orchestration owns radio setup.

The full recipe `meta-catplay/recipes-apps/catplay_git.bb` depends on `upx-native`, `ffmpeg-mini`, `libsdl2`, `alsa-lib`, `libusb1`, `x264`, `libopus`, `libopusenc`, `libfdk-aac`, `pixman`, `libyuv`, `dbus`, `openssl-slim`, `libjpeg-turbo`; it runtime-depends on `catplay-g-iphone`. `catplay-g-iphone_git.bb` separately builds the `g_iphone` out-of-tree module against `${STAGING_KERNEL_DIR}`. Boot start ordering must provide the right drivers/interfaces before runtime handshake.

## Reproduction — host only

With a normal Rust/C++ toolchain and native dependencies from the engine's `Dockerfile.ci` (TurboJPEG **3.0+**, not Ubuntu 24.04's 2.1.5):

```sh
# In fowl2-bot/catplay at the exact engine commit above:
cargo test --locked -p catplay_iap2_link --lib
cargo test --locked -p catplay_plist --tests
cargo test --locked -p catplay_c2a --lib --no-default-features runtime_adapter_tests
# Smaller portable feature sets, independently checked on DawnHA:
cargo check --locked -p catplay_iap2_link --no-default-features --features std,lingo
cargo check --locked -p catplay_plist --no-default-features
```

On the DawnHA shell, the first two commands passed **40/40** and **54/54**, respectively, with an isolated Rust 1.100.0 + Zig 0.14.1 toolchain under `/data/workspace/v851se-runtime-tooling`. Full app tests could not run in that minimal local host: missing native `pkg-config`/DBus development files. Engine GitHub Actions `V851SE runtime host tests (no device)` installs native deps to execute the full app gate. Its initial run at `aefa912` passed protocol fixtures but failed on Ubuntu's TurboJPEG 2.1.5; engine commit `53cc05a` reuses the engine `Dockerfile.ci` procedure to build TurboJPEG 3.0.1. The subsequent `376143d` fixes the async Bluetooth handler compile error found in CI. **CI app test should not be considered passing without a completed green run.** Full `catplay_iap2_link --no-default-features` **without `std`** does not currently compile (i128 clock arithmetic vs `Duration`, and ungated `Legacy` variant). This is an upstream feature-set limitation, **not** required by the Linux/Yocto V851SE binary, which uses `std` and `lingo`.

Integration bundle milestone, run in firmware checkout:

```sh
bash meta-catplay/scripts/create-src-bundle.sh /path/to/engine-checkout
sha256sum meta-catplay/recipes-apps/files/catplay*.tar.gz
```

At exact engine commit `376143d`, the resulting archives were verified with:

* `catplay.tar.gz`: SHA256 `40bdb2f567def9aabe829ffe437aee169212300f11a10dcc4d3dad3c36769998`
* `catplay-g-iphone.tar.gz`: SHA256 `304ff8ed7373d890e260ed265d754dad4c6eaafac0bd0a51eff02e1fdc85e812`

The complete engine checkout (including `.github` changes) is part of the first bundle, so recalculate these hashes if the engine revision changes. Archives are Git-ignored and **are not public release artifacts**.

## Deferred hardware-only proof gates (no authorization granted)

1. Verified non-destructive rescue and backup path before any boot/flash work, independently owned by boot/recovery.
2. Linux bring-up under **64 MiB**, memory pressure/oom behaviour, kernel modules and correct UDC/I²C/radio enumeration.
3. Actual car-side USB gadget enumeration, iAP2/HID and NCM state, IPv6 and head-unit Bonjour handshake.
4. Legitimate MFi authentication from **verified** signer/wiring; no key extraction or security bypass.
5. Bluetooth discovery/reconnect, AP broadcast and association, DHCP and IPv6 multicast, AirPlay negotiation.
6. Phone/head-unit CarPlay audio/video/HID session, teardown/recovery and CPU/memory/thermal headroom.

None of these were attempted; no dongle, laptop radio, flashing, OTA or live USB was accessed.
