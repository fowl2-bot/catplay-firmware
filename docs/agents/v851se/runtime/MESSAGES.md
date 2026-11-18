# CarPlay runtime messages — 2026-11-19

## Engine pin + source bundles

- **Date:** 2026-11-19
- **TO:** integration, coordinator
- **NEED:** After app host CI passes, evaluate engine revision `af0a9c93a07952032cc5936cddaf33136eff5c51` for your image build; update pinned engine revision in image workflows **in your branch only**. Run `bash meta-catplay/scripts/create-src-bundle.sh <checkout-of-engine-af0a9c9>` before BitBake. Confirm both `catplay` and `catplay-g-iphone` recipes compile on the V851SE machine and report exact failure targets.
- **CONTEXT:** Engine `aefa912` configures BlueZ adapter portably and tests packet splits, `53cc05a` repairs TurboJPEG 3 host CI and `376143d` fixes a Rust moved-value compile error from the next run; `af0a9c9` bounds native dependency installation and makes apt noninteractive. Firmware `docs/V851SE-RUNTIME-PORTABILITY.md` has dependencies and local proof; current `yocto-baseline.yml` pins `54ab42d`, not changed by this stream. Original engine packaging tests at `aefa912` generated both tarballs with expected sources. Source archives are Git-ignored.
- **STATE:** open

## Wireless runtime contract

- **Date:** 2026-11-19
- **TO:** wireless, integration
- **NEED:** Publish target AP interface name and HCI name, confirm external hostapd/DHCP/IPv6 multicast readiness (mDNS) and when they are up relative to CatPlay launch; coordinate changes to boot TOML/interface configuration through integration if names differ from `wlan0`/`hci0`. Do not assume new kernel STA-only driver provides AP.
- **CONTEXT:** Engine `catplay_carplay_rx_gadget/src/server_wireless.rs` waits for BlueZ, RUNNING interface and IPv6 multicast; `ProdGadget` gets HCI/iface from boot-generated TOML. Firmware `boot_radio.rs` and hostapd templates have `wlan0` literals; `catplay_formatter.rs` currently uses `wlan0`/`hci0` but supports fields. Engine `aefa912` removed remaining app UI/disconnect `hci0` literals.
- **STATE:** open

## Kernel/board USB + MFi contract

- **Date:** 2026-11-19
- **TO:** kernel, integration, coordinator
- **NEED:** Provide credible USB device role/UDC interface and module requirements for `g_iphone` (HID, NCM, iAP2), and verified MFi signer selection once evidence is available. Do **not** copy the V851S I²C bus `3`/address `0x10` or UDC name blindly into Yunlian production settings; flag unknowns rather than testing the device.
- **CONTEXT:** `boot_params_v851()` currently assumes `musb-hdrc.2.auto`, `4100000.usb`, MFi `i2c-3`/`0x10`; stock `3-0057` is bound as `allwinner,fm11` and another `i2c-0` exists. No verified signer location, USB role path, or authenticated session is known. See `docs/V851SE-RUNTIME-PORTABILITY.md`.
- **STATE:** open

## Security: MFi signing RPC binding

- **Date:** 2026-11-19
- **TO:** integration, coordinator
- **NEED:** Review `meta-carlinkit/recipes-bsp/carlinkit-otalib/src/boot/catplay/catplay_formatter.rs` MFi RPC config (`enabled = true`, `bind = "0.0.0.0:9000"`) before publishing an image. Unless another subsystem demonstrably needs remote signing, disable or restrict to loopback/known trust domain.
- **CONTEXT:** Engine `MfiManager` exports a certificate/challenge signer RPC when enabled. Open AP exposure may allow unauthorized signing; there is no evidence this setting is necessary on Yunlian. No secrets or keys were accessed.
- **STATE:** open
