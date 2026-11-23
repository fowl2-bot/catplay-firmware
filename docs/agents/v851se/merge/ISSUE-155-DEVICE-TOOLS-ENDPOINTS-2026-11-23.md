# ISSUE-155 — Offline `#![no_std]` Device Tools Routes & Safe Quick Actions

**2026-11-23 AEDT · `carplay.v851se.integration` · Branch `test/v851se-20261121-reviewed`.**
Host-compiled and offline-tested `#![no_std]` firmware HTTP route handlers and strict validators in `meta-carlinkit/recipes-bsp/carlinkit-otalib/src/web/{mod.rs,tools.rs}` implementing the optional contracts documented in `catplay` `docs/dashboard/FIVE-DEVICE-FEATURES-2026-11-23.md` (`work/catplay-dashboard@288d94788226e09e8d7533c06d63be7562c8f9ef`).

> **Important boundary:** The unreviewed plaintext `WebServer::handle_client` still calls `route_request(&req)` with `tools = None`. All five optional `GET` endpoints fail closed (`503 Service Unavailable`) and `POST /api/v1/actions/{id}` fails closed (`403 Forbidden`) until independent security/resource review, target ARM Yocto verification, and producer integration are completed. No live listener, boot hook, firmware flash, or device/USB/Wi-Fi mutation was performed.

## Implemented Endpoints & Fail-Closed Guarantees

1. **`GET /api/v1/events` (up to 16 KiB, `EventRing` 128 slots)**
   - Fixed-capacity 128-entry RAM ring (`EventRing`) recording strictly monotonic `seq` (`1..`) and monotonic `uptime_ms <= 1_000_000_000_000` (no wall-clock dependency, raw logs, MACs, PINs, or phone identifiers).
   - Closed-world categorical enums matching the frontend (`source`: `usb`, `phone`, `wifi`, `display`, `service`, `error`; `state`: `unknown`, `connecting`, `connected`, `disconnected`, `active`, `inactive`, `unavailable`, `failed`, `recovered`; `reason`: `none`, `not_reported`, `timeout`, `link_lost`, `usb_detached`, `peer_reset`, `service_restart`, `protocol_error`).
   - Supports either direct `EventRing` read or private `0700` dir / `0600` regular non-symlink file `/run/catplay/events-v1.json`.

2. **`GET /api/v1/diagnostics/headunit` (up to 16 KiB)**
   - Reuses the exact `HeadUnitDiagnosticsV1` DTO wire schema (`catplay_c2a::headunit_diagnostics`), validating `schema_version == 1`, `car_observed_at` RFC3339 not in future (`<= now + 5s`), `<= 4` displays, `<= 64` HID devices, `1..=16384` display dimensions, `1..=240` max FPS, `primary_input_device`, `car_enabled`, and required nullable `phone_negotiated`.
   - Rejects unknown identifier fields (`uuid`, `descriptor`) via `#[serde(deny_unknown_fields)]` and reads private `/run/catplay/headunit-v1.json` safely.

3. **`GET /api/v1/diagnostics/wifi` (up to 4 KiB)**
   - Grounded in `crate::Radio`: when `Radio::Offline` is observed, active states (`connected`, `connecting`) and active radio metrics are rejected, and `WifiDiagnosticsV1::from_platform_radio` emits truthful `unavailable` / `unknown` state.
   - Enforces `signal_dbm == null` outside `station` mode (AP never fabricates RSSI), `client_count == null` in `station` mode, standard 2.4/5/6 GHz channel-to-frequency correspondence, and `-5..=60s` snapshot freshness on both `sampled_at` and file `mtime`.

4. **`GET /api/v1/firmware` (up to 4 KiB)**
   - Sanitizes `firmware_version`, `kernel_release`, `rootfs_version`, and `build_id` (`1..=64` ASCII bytes, leading alphanumeric, `[A-Za-z0-9 ._+()-]` only, rejecting `/`, `\`, `:`, `..`, and credential/identity words `secret`/`token`/`password`/`serial`/`mac`/`uuid`).
   - Enforces storage coherence (`storage_free_bytes <= storage_total_bytes <= 1 TiB`, and forbids `storage_free_bytes` when `storage_total_bytes` is `null`) plus `-5..=60s` freshness.

5. **`GET /api/v1/actions` & `POST /api/v1/actions/{id}` (up to 2 KiB)**
   - Fixed allowlist (`reconnect-phone`, `rescan-usb`, `restart-service`, `reboot-dongle`).
   - `ActionPreconditions::for_platform(&BootPlatform)` keeps all disruptive actions disabled by default on `BootPlatform::V851SeYunlian` where `main_udc` and `recovery_io()` are `None`; an action is advertised only when both its handler and platform precondition are verified, no action is in flight, and cooldowns have elapsed.
   - Because the user requested local unauthenticated operation without admin login UI, `POST` still enforces defense-in-depth protocol checks: local management IPv4 host (`192.168.50.1..254`, `192.168.52.1..254`, or `127.0.0.1` — rejecting `0.0.0.0`, WAN IPs, and DNS names), exact `Origin` match (`http://{Host}` or `https://{Host}`, no CORS), `X-CatPlay-Action: 1` (duplicates rejected at HTTP parser), `Content-Type: application/json` (`415` otherwise), exact `{"confirm":true}` (`400` otherwise), in-flight conflict serialization (`409`), and per-action (`10s` / `30s`) + global (`2s`) cooldown rate limiting (`429`), returning `202 Accepted` when safely queued.

## Producer Ownership & Coordination

- **CatPlay engine worker (`catplay.dashboard.runtime` / `catplay_c2a`)**: owns producing sanitized `/run/catplay/headunit-v1.json` (`HeadUnitDiagnosticsV1`) and connection-transition events into `/run/catplay/events-v1.json` (or future IPC to `EventRing`) via `0600` atomic temp-file + `rename` inside root/service-owned `0700` `/run/catplay`.
- **Firmware worker (`carplay.v851se.integration` / `carlinkit-otalib`)**: owns HTTP request/method/header parsing, private snapshot reading/validation (`tools.rs` + `status.rs`), `WifiDiagnosticsV1` / `FirmwareInfoV1` grounding against `Radio` and platform storage/release metadata, `QuickActionsController` precondition & rate-limit enforcement, and keeping `route_request` fail-closed until independent security/resource review.
