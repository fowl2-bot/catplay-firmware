# Issue #1157: native session home and pairing screen on the packaged firmware

**Status: host-side source and unit-test validation only. Not built with BitBake, not run on a device, not a release.**

## Delivery

- `0019-catplay-1157-native-session-home.patch`: CatPlay #1153 (PR 986, `552cb3b4`) ported onto runtime pin `8fba0bf4` after 0001 to 0018. The CarPlay icon opens a native session home (`SessionAction`, `enter_session_home`) in `car_manager.rs`, `overlay_manager.rs`, `native_dashboard/controller.rs`, `ui_renderer.rs` and `ui_state.rs`, plus the session home tests and `docs/NATIVE-DASHBOARD.md`.
- `0020-catplay-1157-native-pairing-screen.patch`: CatPlay #1154 (PR 987, `91682739`). Native pairing screen with Cancel/Pair, setup guidance (`NativePairingSetup`), pairing code validation (`pairing_code_valid`) and `car_confirms` in `overlay_default.rs`, `overlay_manager.rs`, `controller.rs`, `ui_renderer.rs` and `ui_state.rs`.
- Both apply with `patch -p1 -F0` (no fuzz) and are text only. Recipe lines in `catplay_git.bbappend` after 0018 and before `do_patch:append`. `props.tsv`, `reviewed-source-pin.json`, `Cargo.toml`, `Cargo.lock`, the packaged logo and font, and the compiled dashboard assets are unchanged. No file under `carplay/`, no phone control IPC (`phone_control`) and no audio file (`audio_proxy.rs`) is touched.

## Adaptations to the pin

Upstream hunks that did not apply to the pin were placed by hand. Only context differs; behaviour matches the reviewed PRs.

- `car_manager.rs`: the `SessionAction` import goes after the pinned `merge_audio_formats_observed` import, and the `session_home` and `pairing_setup` fields follow `pairing_generation`.
- `car_manager_airplay_tests.rs`: the session home test module is appended at the end. Its helper builds `IphoneConnected { handle, identity: None, admitted }` (the pin has the `identity` field) and sets `dashboard_env_forced = true` in `enable_dashboard`. The pinned reconcile calls `apply_dashboard_preference`, which parks a dashboard set through `set_dashboard` unless the preference is on; without the flag six session home tests time out. This is test setup only.
- `overlay_default.rs`: `pairing_code_valid` and `code_in_range` sit above the pinned `pairing_overlay_state()`, which now sets `car_confirms: !kernel`. `overlay()` filters `pending_pairing()` through `pairing_code_valid`. The code range test joins the existing `mod tests`.
- Pinned tests that build the pairing state gain `car_confirms` (`true`/`false` in `overlay_default.rs`, `true` in `native_dashboard_preference_waits_for_pairing_and_mirror_to_finish`).

## Behaviour

- Opt-in, unchanged: the existing `native_dashboard bool - false` row in `props.tsv` (#1114) gates the native dashboard, the session home, the native pairing screen and the post-pairing setup guidance. The firmware does not set `CATPLAY_NATIVE_DASHBOARD`; that developer override exists in source only.
- One change from #1154 also applies with the dashboard off: the default pairing overlay shows and accepts only Just Works or a numeric code of at most six digits (`pairing_code_valid`); any other request is not displayed and is rejected. The overlay state also carries `car_confirms` (true unless the kernel pairing window is open), as in the reviewed PR.
- #1156 ports the picker separately and is not part of these patches.

## Not done

- No hardware test, BitBake build, flash, push or GitHub Actions.
- The #1156 picker.

## Verification (host)

Scratch tree from `git archive 8fba0bf4`, patches 0001 to 0020 by `patch -p1 -F0`, logo copied per #1147. A fresh re-application is identical to the tree the tests ran on (`diff -r`, test outputs aside). Flags: `CARGO_PROFILE_DEV_DEBUG=0 CARGO_INCREMENTAL=0 PKG_CONFIG_PATH=/tmp/review975-dbus LD_LIBRARY_PATH=/tmp/review975-dbus/lib cargo test --offline --lib -p catplay_c2a`.

| Suite | Result |
|---|---|
| catplay_c2a, 0001 to 0019 | 371 passed |
| catplay_c2a, 0001 to 0020 | 383 passed, 1 ignored (0018 baseline: 354 passed, 1 ignored) |
| Native renders (`CATPLAY_NATIVE_PREVIEW_DIR`, `native` and `pairing_screens` tests) | Passed. 800x480 session home, session dashboard and pairing screens checked by eye with the packaged `assets/logo.png` (= `catplay-1147-logo.png`) and `Exo2-Light.otf` |
| Firmware CI (`python3 -m pytest -q .ci/tests`) | 306 passed, 34 skipped |

catplay_carplay, catplay_carplay_rx_gadget, catplay_iap2_bt and carlinkit-otalib were not re-run; no file in them changed.
