# ISSUE-166: optional firmware device tools stale bridge snapshot rejection

**Date:** 2026-11-24 AEDT. **Scope:** offline firmware source/host-static validation only; no target device, USB, networking, flash, live firmware service, exporter, scheduler or heavy build.

## Proven defect / upstream interface

ISSUE-165's separate dashboard/engine producer offers bounded private snapshot exports `events-v1.json` and `headunit-v1.json`, each in an owned `0700` directory as `0600` files. Before this change, the optional firmware `meta-carlinkit/recipes-bsp/carlinkit-otalib/src/web/tools.rs` consumer opened both with `mtime_now=None`: a valid producer file could outlive its engine or a firmware reboot, and `/api/v1/diagnostics/headunit` would show stale car capabilities as if current. The plaintext WebUI still calls the tools dispatcher with `None` context and routes fail closed (`503`), so this is a **source-only correction before any live bridge wiring**, not a runtime telemetry launch.

## Changed contract

- `/api/v1/events` and `/api/v1/diagnostics/headunit` now read private snapshots with `Some(ctx.now_unix)` and `Some(ctx.now_monotonic_ms)`; the latter must be derived by a future caller from Linux **`CLOCK_BOOTTIME`**, not simply a process's elapsed time. Reject age greater than 60s, future file mtime more than 5s ahead of wall clock, file mtime preceding this boot's calculated start (second-level truncation only), untrusted ownership/permissions/symlinks/hardlinks, oversize and concurrent in-place updates. The unchanged Wi-Fi/firmware private snapshot paths retain their own existing wall-clock freshness policy.
- Event `FlightEvent.uptime_ms` entries now must not be in the future relative to the actual boot's elapsed time, in addition to existing monotonic sequence/uptime and strict DTO validation. This catches a high-uptime snapshot from an earlier boot even if its file is recently touched.
- Head-unit `car_observed_at` must be within the same bounded wall-clock freshness interval; even a fresh file holding old car-handshake content is unavailable (`503`). Inline head-unit payloads also get this age check. This is intentionally stricter than a historical capability archive: this endpoint is for active-session diagnostics, not storage of older cars.
- Existing fail-closed unwired `None` context, safe host management boundary and all other API endpoints remain unchanged. There is **no** new producer/process manager, WebUI authentication bypass, private-directory creation, RTC/USB action or background process.

## Actual limitations (do not mistake this for a full producer liveness guarantee)

A crash can leave a snapshot eligible **for up to 60 seconds**, and a producer with write access could refresh file mtime while replaying old event content. A verified active-session identity, heartbeat exporter and cleanup/unlink-on-disconnect must be wired separately by the owning engine/runtime worker before advertising these endpoints as truly live. The firmware's future production `DeviceToolsContext.now_unix` and `now_monotonic_ms` values must come from trustworthy CLOCK_REALTIME/CLOCK_BOOTTIME reads with correct UID; an arbitrary caller-supplied context is not an attestation of the producer's PID or session. A cross-boot wall clock step/time drift can conservatively reject legitimate content; never skip checks to hide this.

## Verification / evidence

- Existing Rust `tools.rs` native tests expanded with real temp-file fixtures: `0600`/`0700` same-owner valid current boot, stale age 61s, age 55s but preboot when current uptime is 50s, +6s future mtime, stale after simulated uptime reset, old in-memory event ring (uptime regression across boot), stale 2-minute head-unit observation, current head-unit payload and symlink rejection. No hardware touched.
- `.ci/tests/test_v851se_device_tools_snapshot_freshness_source.py` checks the **actual firmware source** for active-route boot+mtime checks, event uptime, head-unit age, preserved private-file safety and existence of the native negative fixtures. Full `.ci/tests` suite is also run.
- The active DawnHA shell has no `cargo`/`rustc` on PATH or common preinstalled toolchain prefixes and the shared host has only about **26 GiB free**, far below its normal 50 GiB protected host build cutoff. **Rust compilation/native Rust tests are NOT claimed green** in this offline change. Run the normal `cargo test --lib` and no-std cross-check on a suitable authorised host/build workspace before promotion; independently review the production device timestamp sources and publisher session lifecycle.

**Status:** Source-only mitigation submitted for independent review. Not deployed and no live bridge/exporter activated. All live USB/FEL/MTD/release gates remain closed.
