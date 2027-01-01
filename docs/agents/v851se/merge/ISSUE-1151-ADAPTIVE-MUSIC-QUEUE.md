# Issue #1151: adaptive music queue on the packaged firmware

**Status: host-side source and unit-test validation only. Not built with BitBake, not run on a device, not a release. No latency improvement is measured.**

## Delivery

- `0017-catplay-1151-adaptive-music-queue.patch`: CatPlay #1146 (PR 984, `8464e147`, diff against `7c70ff88`) ported onto runtime pin `8fba0bf4` after 0001 to 0016. It applies with `patch -p1 -F0` (no fuzz). Adds `AdaptiveBounds`, the lateness-driven target in `rtp_recorder.rs`, `RtpTxPacer::lateness`, the 5 ms handoff fade-in, the `RtpSessionTx` tests and `docs/MUSIC-ADAPTIVE-QUEUE.md`.
- `0018-catplay-1151-music-adaptive-queue-switch.patch`: reads the new persisted switch in `c2a/catplay_c2a/src/device_switches.rs`. The firmware does not use the `CATPLAY_MUSIC_*` environment; the existing `music_low_latency` path reads `props.tsv` at each music SETUP through `DeviceSwitches::music_backlog_trim`, so the new switch follows that path.
- Firmware: `props.tsv` row `music_adaptive_queue bool - false`, recovery write rejection in `boot_ultra.rs` (`/prop/music_adaptive_queue`), and validation through the existing bool type in `props.rs` (`true`/`false`/`1`/`0`, others rejected). Recipe lines in `catplay_git.bbappend`. `reviewed-source-pin.json`, `Cargo.toml`, `Cargo.lock` and all compiled dashboard assets are unchanged.

## Behaviour

| `music_low_latency` | `music_adaptive_queue` | Result at next music SETUP |
|---|---|---|
| false | false | No trim (default, unchanged) |
| true | false | Fixed trim at `music_low_latency_target_ms`, no ramp (unchanged) |
| any | true | Adaptive. Implies enabled, as `CATPLAY_MUSIC_ADAPTIVE_QUEUE` does in #1146 |

- Adaptive reuses `music_low_latency_target_ms` (20..=2000, default 150) as the start target, clamped into the #1146 default bounds of 60 to 400 ms. The bounds are not configurable through settings; `music_adaptive_min_ms` and `music_adaptive_max_ms` were not added.
- Applied at the next music stream SETUP, not to a stream already playing. Voice, Siri/telephony, microphone and non-music streams still get no trim or ramp (`music_backlog_trim` in `audio_proxy.rs` is unchanged).
- The switch is bool-typed and must appear exactly once in `props.tsv` with value `true`. A missing file, duplicate, wrong type or other value keeps it off.

## Not done

- **Dashboard control:** none. The bundle is unchanged, so the setting is reachable through the props API only. #1148 owns dashboard source and #1152 embeds that reviewed bundle.
- **Actual vs configured target:** the adaptive target is recorder-internal and no diagnostic exposes it, so nothing is recorded and no value is estimated. `music_low_latency_target_ms` is only the start value.
- No hardware A/B of adaptive vs fixed (#1109), BitBake build, flash, push or GitHub Actions.

## Verification (host)

Scratch tree from `git archive 8fba0bf4`, patches 0001 to 0018 by `patch -p1 -F0`, logo copied per #1147; it is byte-identical to the tree the tests ran on. Flags: `CARGO_PROFILE_DEV_DEBUG=0 CARGO_INCREMENTAL=0 PKG_CONFIG_PATH=/tmp/review975-dbus LD_LIBRARY_PATH=/tmp/review975-dbus/lib cargo test --offline --lib`.

| Suite | Result |
|---|---|
| catplay_carplay | 290 passed |
| catplay_c2a | 354 passed, 1 ignored (one new test for the switch, precedence, bounds and strict parsing) |
| carlinkit-otalib (`cargo test --offline`) | 278 passed, 2 failed; `imx::signer::tests::test` and `mini::ota::tests::test_parse` need missing local fixtures and fail without this change |
| Firmware CI (`python3 -m pytest -q .ci/tests`) | 303 passed, 34 skipped |

catplay_carplay_rx_gadget and catplay_iap2_bt were not re-run; no file in them changed.
