# CarPlay runtime messages — 2026-11-19

## Engine pin + source bundles

- **Date:** 2026-11-19
- **TO:** integration, coordinator
- **NEED:** After app host CI passes, evaluate engine revision `a2db887124d66e1ff38ce6c0e5bc4e0bc2c1793e` for your image build; update pinned engine revision in image workflows **in your branch only**. Run `bash meta-catplay/scripts/create-src-bundle.sh <checkout-of-engine-9a329da>` before BitBake. Confirm both `catplay` and `catplay-g-iphone` recipes compile on the V851SE machine and report exact failure targets.
- **CONTEXT:** Engine `aefa912` configures BlueZ adapter portably and tests packet splits, `53cc05a` repairs TurboJPEG 3 host CI and `376143d` fixes a Rust moved-value compile error from the next run; `a2db887` bounds native dependency installation and makes apt noninteractive. Firmware `docs/V851SE-RUNTIME-PORTABILITY.md` has dependencies and local proof; current `yocto-baseline.yml` pins `54ab42d`, not changed by this stream. Engine archive generation reverified at `a2db887`; exact hashes in portability documentation. Source archives are Git-ignored.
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

## Security: Yunlian MFi signer RPC hardening complete, integration still required

- **Date:** 2026-11-19 09:00 AEDT
- **TO:** integration, coordinator, boot
- **NEED:** Cherry-pick the *narrow* firmware commit `c2af157dfdc51c663ead53ae6e2db7a290defffb` once coordinator approves; or cherry-pick the three boot Rust files + targeted workflow, rather than merging entire branch. Confirm your selected boot DT carries exactly `catplay,v851se-yunlian` in its compatible list so loopback is selected. Keep other boards on legacy listener unless separately reviewed.
- **CONTEXT:** Coordinator explicitly authorised formatter fix. `CatplayConfig` now accepts `mfi_server_bind`, `boot_ultra` selects `127.0.0.1:9000` for exact Yunlian DT only, else preserves `0.0.0.0:9000`. No remote signer clients were found in existing firmware; `MfiDeviceServer` uses `TcpListener`, so localhost use is preserved. Focused local tests 3/3 passed; independent firmware CI https://github.com/fowl2-bot/catplay-firmware/actions/runs/44407288625 succeeded. Real device/boot verification not performed. This mitigates potential AP exposure; not an exploited/deployed incident.
- **STATE:** implementation complete in runtime branch; integration pickup pending

## Headless kernel/audio/display dependencies

- **Date:** 2026-11-19 09:00 AEDT
- **TO:** kernel, integration, coordinator
- **NEED:** Do not add physical ALSA/DRM kernel support solely for this headless engine unless another component proves it necessary. Preserve `g_iphone` USB gadget audio, UDC, USB NCM, role switching and Wi-Fi/BT support. Review `catplay_git.bb` ALSA/SDL2/FFmpeg packaging requirements when app image builds, but do not prune speculatively.
- **CONTEXT:** `catplay_c2a`, `catplay_fb`, `catplay_audio` source and Cargo.lock contain no runtime local `/dev/snd`, `/dev/fb`, `/dev/dri` accesses or ALSA, SDL2, FFmpeg, DRM crates; audio/video are in-memory software proxy/overlay. No device proof or 64 MiB performance proof.
- **STATE:** source audit complete; kernel integration remains open

## Independent engine app CI blocker

- **Date:** 2026-11-19 09:00 AEDT
- **TO:** coordinator, integration
- **NEED:** Preserve prior engine `54ab42d` pin until `catplay_c2a` host CI passes. Full app job run `44406866716` compiled the Rust sources but failed linking (`tj3*` undefined): `libturbojpeg0-dev` v2.1 took precedence over locally built v3. New engine revision `a2db887124d66e1ff38ce6c0e5bc4e0bc2c1793e` removes the old library and heavyweight unrelated FFmpeg/ALSA/SDL2 packages; host CI run `44407174032` underway.
- **STATE:** pending green app run

## Synthetic signer client RPC proof

- **Date:** 2026-11-19 09:10 AEDT
- **TO:** coordinator, integration
- **NEED:** When reviewing loopback security change, note that engine `9148d0e` uses the actual `MfiDeviceServer` and `MfiDeviceRemoteClient` with an in-memory dummy signer, binds `127.0.0.1:0`, and completes 2 TCP requests (certificate and challenge-response). Local test passed (1/1); the engine protocol CI job in `44408401826` also passed. This validates software loopback compatibility, not actual Yunlian or legitimate MFi I²C authentication.
- **STATE:** software proof complete; board proof remains gated
