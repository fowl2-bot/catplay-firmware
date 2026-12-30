# ISSUE-1110 — embed rev3 dashboard against verified #1108 contract

Offline firmware embed only; no hardware, flash, reboot or live-call action.

## Source and build

- Dashboard source: `catplay` main commit
  `6e039db07025ec1b15ea7b52426907213daa7451` (#1110 rev3, which includes
  #1110 response-handling fixes plus response-`Date` freshness for unsynced
  device clocks and epoch timestamp acceptance).
- Built offline from an exact `git archive` of that commit in a private temp
  directory with the pinned existing `node_modules` (package-lock
  `212833a99db885ae80e99b77bcccc67941cd01c26baa2b2d0968c29a599b4ad8`):
  `vp build`, `scripts/precompress.mjs`, `scripts/verify-dist.mjs` passed.
- Assets copied byte-for-byte into
  `meta-carlinkit/recipes-bsp/carlinkit-otalib/src/web/assets/`:
  - `admin.html`: 39,629 B identity / 8,766 B Brotli / 10,475 B gzip;
    manifest sha256 `78c2547520f9f0c23f1394d61a2fecbd341737a55334976e6c06827abcd90e99`
  - `assets/admin-DsRUHubH.js`: 77,201 B identity / 19,904 B Brotli /
    22,609 B gzip.
- `assets.rs` fixed-path allowlist, Yocto recipe/bbappend SRC_URI and the
  pinned asset test now reference `admin-DsRUHubH.js`; old
  `admin-FSlsVAA-.js` route and files are removed.
- `meta-catplay/recipes-apps/reviewed-source-pin.json` dashboard metadata now
  records `main@6e039db0` and the new manifest hash.

## Verification

- Python `test_v851se_webui_assets.py`: 4/4 passed (exact manifest, six
  sha256 variants, gzip roundtrip/frontend link, fixed no_std allowlist,
  unique Yocto recipe entries).
- Python `test_v851se_live_dashboard_wiring.py`: 9/9 passed.
- Rust `cargo test --offline --lib web::`: 58/58 passed (includes asset sizes,
  route allowlist, response Date/epoch tests).
- Browser/Playwright smoke remains unavailable offline; #1110 source rev3 was
  independently approved with its compiled asset/hash tests.

## Runtime audio integration (#1109 rev2)

- Runtime pin stays the reviewed `8fba0bf4` tree; #1109 rev2 code is applied
  as `0006-catplay-1109-audio-fallback-heartbeat.patch` (tree-compatible with
  `catplay` head `ea0bc18c603ec6f1351f7a512b949bbcd619594f`).
- Recipe patch `0005` keeps only the non-audio #991 durability/perf/TCP/
  passkey hunks; its `audio_info.rs`, `audio_defaults.rs`, and snapshot hunks
  were removed. Sequential offline `git apply --check` on `8fba0bf4` of
  0001-0004 + trimmed 0005 + 0006 passed.
- Patch 0006 carries car-supported PCM fallback (48k stereo-only car can
  negotiate playable telephony/speech/default output + coherent duplex input),
  redacted negotiation diagnostics, exact audio-v1 compatibility, and the
  active head-unit heartbeat refresh.
- Existing honest producer gaps (system/wifi/firmware/recovery/actions)
  remain fail-closed 503/404 as documented in
  `ISSUE-1108-LIVE-DASHBOARD-TELEMETRY-2026-12-29.md`.

## Field diagnostics export embed (2026-12-30)

- Dashboard source: catplay `ef0afff3478f079aeed8e80fe98d9f0dad55476c`
  (extends the support export to all read-only diagnostics endpoints plus
  bounded CatPlay/dmesg log tails and advertised actions).
- Rebuilt offline with the pinned Node modules, `vp build`, `precompress.mjs`
  and `verify-dist.mjs`; manifest sha256
  `2e5d7c6db0a5bbd5c3a9760a5425f910ddd2cc006c35742951229adf3e2300f7`.
- Embedded asset: `/assets/admin-DddKbHC9.js` (80,303 B identity / 20,645 B
  Brotli / 23,474 B gzip); old `admin-DsRUHubH.js` removed from allowlist,
  recipe and tests. Brotli warning threshold (>24 KiB total) is exceeded by
  the new diagnostics export; budget impact is small for the FIT image.
- Firmware `/api/v1/diagnostics/logs` exports only the recent RAM-backed
  CatPlay and boot dmesg tails (128 KiB + 32 KiB bounded read; ANSI-cleaned
  lines; best-effort redaction of common MAC/IP/SSID/name/ID assignments;
  bounded read tolerates log growth and caps lines after redaction). Release
  logging omits debug-level pairing output, but the log exporter is not a
  guarantee against arbitrary free-text secrets or every identifier format.
