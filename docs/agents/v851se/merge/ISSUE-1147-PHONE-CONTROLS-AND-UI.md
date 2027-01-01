# Issue #1147: phone controls and charcoal idle UI on packaged CatPlay

**Status: host-side source and unit-test validation only. Not built with BitBake, not run on a device, not a release.**

## Delivery

- `0015-catplay-1147-phone-controls.patch`: CatPlay #1118 (`184f37fc`, `0ad6d76a`) and #1122 (`12dedb6b`, `985a7f84`) ported onto the runtime pin `8fba0bf4` after 0001 to 0014. Preferred iPhone order, deliberate disconnect, independent forget cleanup, device name, radio config validation, and the `phone_control.txt` / `phone_control_status.txt` IPC with a 16-id replay window. Source commits apply unchanged. The only manual merge is the end of `server_wireless.rs`, where both test modules are kept.
- `0016-catplay-1147-charcoal-ui-logo.patch`: #1136 (`0f0a10ae`) and #1137 (`645b0694`), text part only (`ui_state.rs`, `ui_renderer.rs`). No animation; #1135 is not ported.
- `catplay-1147-logo.png` (sha256 `ffd08c5ef5ca461bc8116436231bddcba4ffde6e7e142c255b2c6e908a4fdae7`): binary logo. The recipe `do_patch:append:v851se` copies it over `assets/logo.png` and deletes `logo.jpg`, because patches in this layer are text only.
- `reviewed-source-pin.json` is unchanged; the reviewed bundle stays at `8fba0bf4`. No `Cargo.lock` change (the only manifest change enables the `time` feature of the already locked `tokio`). hostapd is not touched.

## Compatibility with the packaged web side

`meta-carlinkit/.../web/phone.rs` (#1125) already writes the same files (`phone_control.txt`, `device_name.txt`), reads `phone_control_status.txt`, and uses `/persist`. The commands are `disconnect_phone`, `forget_phone`, `resume_phone_connections` and `set_phone_priority`; no action was added. Phone addresses are not logged or exported by these patches beyond what the #1118/#1122 source already does.

## Verification (host)

Scratch tree `/tmp/ws3256`: `git archive 8fba0bf4`, patches 0001 to 0016 by `patch -p1 -F0`, plus the logo copy. Result is byte-identical to the cherry-picked tree.

`CARGO_PROFILE_DEV_DEBUG=0 CARGO_INCREMENTAL=0 PKG_CONFIG_PATH=/tmp/review975-dbus LD_LIBRARY_PATH=/tmp/review975-dbus/lib cargo test --offline --lib`:

| Crate | Result |
|---|---|
| catplay_carplay | 276 passed |
| catplay_c2a | 353 passed, 1 ignored |
| catplay_carplay_rx_gadget | 65 passed |
| catplay_iap2_bt | 13 passed |

The firmware CI tests under `.ci/tests` cover the recipe wiring.

## Gaps

- No BitBake build, no ARMv7 cross build, no device run. Multi-HID, low latency, pairing and an active session are unchanged by source inspection only; nothing was measured.
- The runtime only acts on commands while a car session is live (`no_receiver` otherwise). The device name applies at next boot, and hostapd SSID alignment is not done (out of scope).
- Correction (PR 983 review, nonblocking): the embedded dashboard bundle `admin-XHcPmVHX.js` does contain phone command and device name controls; an earlier version of this note said it had none. They call the `/api/v1/phones/control` and `/api/v1/device/name` routes. Whether they work on a device is not verified here.
- Logo: the visual result was not inspected on the 800x480 target.
