# Issue #1156: phone picker, setup dismissal and single session home on the packaged firmware

**Status: host-side source and unit-test validation only. Not built with BitBake, not run on a device, not a release.**

## Delivery

Patches apply after 0020 on runtime pin `8fba0bf4`, with `patch -p1 -F0`.

- `0021-catplay-1156-native-phone-picker.patch`: CatPlay #1155 (PR 989, `5f575ea8`): phone picker, one-time phone switch, orphan touch release.
- `0022-catplay-1156-dismissible-setup-guidance.patch`: CatPlay #1158 (PR 990, `f1c0a3a4`): `Back to CatPlay` and fallback decline instructions.
- `0023-catplay-1156-single-session-home.patch`: CatPlay #1159 (PR 992, `360ccf28`): one home with Connections, Diagnostics, About, Resume CarPlay and Back to car.

The pin, `props.tsv`, Cargo files, packaged logo and font, dashboard assets, `carplay/` and audio proxy code are unchanged.

## Adaptations to the pin (0021)

- `server_wireless.rs` keeps the pinned durable last-connect cache writes next to the new phone selection code.
- `overlay_manager.rs` keeps the parked dashboard next to the phone bridge.
- `car_manager.rs` keeps the pinned live `native_dashboard` switch instead of the upstream environment-only gate. The phone bridge is attached even while the dashboard is parked; a parked dashboard never reads or acts through it.
- The touch dashboard test helper sets `dashboard_env_forced = true`, as 0019 did for the knob helper.

0022 and 0023 apply without adaptation.

## Toggle, authority and WebUI

- `native_dashboard` stays default false. With it off, the url-less RequestUI keeps the proxy path and no native screen takes input (`url_request_and_disabled_dashboard_keep_the_proxy_path`).
- The picker only queues an action. The phone control runner revalidates it against a fresh list before acting. A switch is held in memory and does not rewrite the priority list; a pinned peer still wins.
- The WebUI's `phone_control.txt` request and status contract is unchanged. A WebUI request abandons a picker switch in progress and then runs.

## Verification (host)

Patches 0001 to 0023 on a fresh checkout of `8fba0bf4`: no fuzz, no rejects. The only offset is the existing one in 0011 (hunk 8, 4 lines). Tests ran on that tree with `CARGO_PROFILE_DEV_DEBUG=0 CARGO_INCREMENTAL=0 PKG_CONFIG_PATH=/tmp/review975-dbus LD_LIBRARY_PATH=/tmp/review975-dbus/lib cargo test --offline`.

| Suite | Result |
|---|---|
| catplay_c2a | 458 passed, 1 ignored; the ignored preview export passed when run explicitly |
| catplay_carplay_rx_gadget | 67 passed |
| catplay_bt | 51 passed |
| Firmware CI (`python3 -m pytest -q .ci/tests`) | 309 passed, 34 skipped |

40 synthetic 800x480 captures were generated with `CATPLAY_NATIVE_PREVIEW_DIR`. The logo used equals `catplay-1147-logo.png` and CatPlay `360ccf28` (sha256 `ffd08c5e…`); `Exo2-Light.otf` equals `360ccf28` (sha256 `ea1b4f05…`).

While porting, the #1157 test `dashboard_sub_mode_keeps_input_local_and_returns_to_the_session_home` failed once in a parallel run at the 0021 stage and passed on 8 isolated reruns. 0023 replaces it.

## Hardware acceptance (not done)

Parked Hyundai i30 PD, 800x480, only after separate flash authorization:

1. Verify disabled behaviour first.
2. Enable the dashboard, reconnect, and log the selected input and display capability without identifiers.
3. During music, open via the CarPlay icon. Navigation stays local and audio continues. Resume without reconnect. Repeat with Back to car.
4. Check pairing code comparison and cancellation on both ends, with no unintended acceptance, and confirm the next setup step.
5. Switch to a second bonded phone, then confirm the persistent priority is unchanged.
6. Check safe fallback on unavailable input and device loss.

Record UI and audio observations separately.
