# Issue #1142: PR 977 runtime fixes and opt-in music low latency

**Status: host-side source and unit-test validation only. Not built with BitBake, not run on a device, not a release. No root cause of the reported music latency or stale-audio symptoms is proven by this change.**

## Delivery

- New recipe patch `meta-catplay/recipes-apps/files/0014-catplay-1142-pr977-and-music-low-latency.patch`, appended with `SRC_URI:append:v851se` after 0013. The runtime source pin stays at `8fba0bf4`; patches 0001 to 0014 apply in order with no fuzz on `git archive 8fba0bf4`.
- The patch touches only `c2a/catplay_c2a` and `carplay/catplay_carplay` sources (22 files). It carries no `Cargo.toml` or `Cargo.lock` change. The scratch-only vendored `libdbus-sys` line used for host tests is excluded and a CI test asserts its absence.
- Sources:
  - PR 977 commits `c3f76bcb`, `35457bf8` and `c4ae01d8`, ported onto `8fba0bf4` plus 0001 to 0013. `car_manager.rs` was adapted by hand to the 0012/0013 structure.
  - #1143 music low-latency work pinned at `3f6ee934ee83966b14a12a9bd0a225c6d9cfd2c0`.
- Dashboard: #981 merged at `7c70ff881003b7eb0aa49eb223c66179fd8c3e69` replaces the #1117 build `37368f69`. `admin-XHcPmVHX.js` replaces `admin-Bj9XGFjZ.js`; asset manifest sha256 `8deda4c1bf6aed94835899337f21e9313120fff207941fafa7aa3e0d2af87e31`. CSP and the storage gate are unchanged. Bundle sizes: HTML 49,799 B (br 10,918, gzip 12,867), JS 115,621 B (br 30,210, gzip 34,956).

## Behaviour

- **Teardown:** stale recorder samples are discarded at pause and stop so they cannot cross into the next stream. The stop log adds `stale_source_discarded` and `stale_source_discarded_total`; the `player_pause` log adds `stale_source_discarded`. These fields are aggregate sample counts only and log no audio content or identifiers.
- **Music backlog trim:** opt-in, music-only, frame-aligned (whole interleaved frames are dropped). Selection uses `requested_stream_type`, the stream type before the firmware's MainHighAudio to MainAudio remap. MainHighAudio is therefore eligible; voice, alerts and microphone streams are never trimmed. Test: `backlog_trim_is_music_only`.
- **Defaults preserved:** with `music_low_latency=false` (the default) behaviour matches 0013. The packaged 75 ms MainHighAudio knob and the 32 ms default are unchanged.

## Settings contract

| Key | Type | Range | Default | Applied |
|---|---|---|---|---|
| `music_low_latency` | bool | `true`/`false` | `false` | next audio stream SETUP |
| `music_low_latency_target_ms` | int | 20..=2000 | 150 | next audio stream SETUP |

Both keys live in `props.tsv`, are editable through the dashboard device settings, and are in the recovery-protected `/prop/` set in `boot_ultra.rs`. The web layer normalizes `1`/`0` to `true`/`false` before persisting, and c2a reads only the normalized form.

## Diagnostic contract

The audio pipeline state gains an optional `trimmed_samples` field: u64, cumulative, counted in interleaved samples. The server `AudioPipeline` DTO accepts it absent (older firmware) or present as an integer in 0..=1e12. It rejects `null`, negative values, strings, values above 1e12 and duplicate keys.

## Validation (offline)

| Suite | Command | Result |
|---|---|---|
| c2a (scratch tree, 0001 to 0014 applied) | `CARGO_PROFILE_DEV_DEBUG=0 CARGO_INCREMENTAL=0 cargo test --offline -p catplay_c2a` | 346 passed, 1 ignored |
| carplay (scratch tree) | `CARGO_PROFILE_DEV_DEBUG=0 CARGO_INCREMENTAL=0 cargo test --offline -p catplay_carplay` | 258 lib tests and 44 integration tests passed |
| carlinkit-otalib | `CARGO_PROFILE_DEV_DEBUG=0 CARGO_INCREMENTAL=0 cargo test --offline` | 278 passed, 2 failed |
| Firmware CI | `python3 -m pytest -q .ci/tests` | 296 passed, 34 skipped |

The two otalib failures already fail without this change because local fixtures are missing: `imx::signer::tests::test` needs `src/test.wic`, and `mini::ota::tests::test_parse` reads `/tmp/ota.bin`.

## Not done

No hardware, BitBake build, deployment, GitHub Actions or remote build. Latency improvement and stale-sample removal on a real head unit are unmeasured.
