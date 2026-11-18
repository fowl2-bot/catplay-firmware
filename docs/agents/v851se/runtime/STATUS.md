# CarPlay runtime status — 2026-11-19

- **State:** Engine implementation and host protocol milestone pushed; complete application CI not yet certified; no hardware access.
- **Firmware branch:** `work/v851se-runtime` (`fowl2-bot/catplay-firmware`); this docs/status commit.
- **Engine branch:** `fowl2-bot/catplay` `work/v851se-runtime`, `376143dab6ec16cd760ef9494b1e1c4efef9738f`. Functional engine commit: `aefa912248e881e9598fd2cf8bc26be09a797c22`.
- **Implemented:** Configured HCI adapter propagated to overlay pairing and Bluetooth disconnect (no remaining hardcoded `"hci0"` in `catplay_c2a/src`); mock USB/Bluetooth iAP2 packet split tests; dedicated branch CI with full host app job; dependency map in `docs/V851SE-RUNTIME-PORTABILITY.md`.
- **Local host proof:** `cargo test --locked -p catplay_iap2_link --lib`: **40 passed**. `cargo test --locked -p catplay_plist --tests`: **54 passed**. `git diff --check`: clean. Reduced-feature `cargo check` passed for iAP2 `std,lingo` and plist no-default-features (not iAP2 no-std). Runtime source bundling verified at engine `376143d` (hashes in portability doc).
- **CI:** `https://github.com/fowl2-bot/catplay/actions/runs/44338886153`: protocol job passed; full app job failed due packaged TurboJPEG 2.1.5 being below required 3.0. Engine CI dependency fix pushed in `53cc05a`; that run progressed to the app and found a moved-value Rust error. Fixed in `376143d`; the latest CI run is pending.
- **Full native local test:** blocked by missing `pkg-config` and DBus development files on minimal DawnHA shell; use GitHub Actions native-dependency job for the application compile proof.
- **Boot/image proof:** not attempted; runtime build and synthetic tests do not imply hardware functionality. Existing image workflow pins engine `54ab42d`, unchanged here.
- **Cross-stream requests:** see `MESSAGES.md` for integration revision pin/CI, wireless AP/BlueZ/interface contract, kernel USB/MFi wiring; MFi server `0.0.0.0:9000` security review.
- **Next:** inspect new CI result; fix any app Rust/API errors discovered; ask integration to run complete image assembly only after selecting exact SHA; defer all live checks and MFi probing until separate authorization.
