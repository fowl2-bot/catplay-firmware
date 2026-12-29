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

## Remaining integration

- #1109 audio runtime rev2 and the recipe patch `0005` overlap are handled in
  the following firmware integration commit/runtime pin update.
- Existing honest producer gaps (system/wifi/firmware/recovery/actions)
  remain fail-closed 503/404 as documented in
  `ISSUE-1108-LIVE-DASHBOARD-TELEMETRY-2026-12-29.md`.
