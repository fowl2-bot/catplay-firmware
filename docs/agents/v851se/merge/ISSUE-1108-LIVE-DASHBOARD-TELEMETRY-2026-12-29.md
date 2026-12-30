# ISSUE-1108 — live WebUI/dashboard telemetry wiring

Offline firmware-side wiring and host tests only; no device, flash, reboot,
network listener, dashboard asset change or catplay runtime change was made.

## Wired on the firmware side

- `meta-catplay/recipes-apps/files/catplay.sh`: before starting
  `/usr/bin/catplay_c2a`, creates `/run/catplay` (`mkdir -p`), enforces mode
  `0700` and owner `0:0`, and exports `CATPLAY_PRIVATE_SNAPSHOT_EXPORT=1` only
  when preparation succeeds. A preparation failure is logged to the CatPlay
  log and the daemon still starts without telemetry; the private-dir guard is
  never widened.
- `meta-carlinkit/.../boot/catplay/catplay_boot.rs`: best-effort boot-time
  preparation of `/run/catplay` with `O_NOFOLLOW` directory verification,
  `fchmod 0700`, `fchown 0:0`; logs a warning and omits the opt-in env on
  failure, then still starts CatPlay. Rootfs `c2a-overlay-init` mounts `/run`
  as tmpfs in both C and shell boot paths before daemon start.
- `meta-carlinkit/.../boot/boot_ultra.rs`: `start_web_best_effort` now calls
  `WebServer::new_local_diagnostics(WEB_PORT)`. In the Yunlian boot flow
  `run_yunlian_boot_flow` completes `start_radio` (which sets
  `wlan0 192.168.50.2/24` and starts hostapd) before it returns; the web
  server is started after that return and remains best-effort/fork-isolated.
- `meta-carlinkit/.../web/mod.rs`: the AP-bound local-diagnostics context
  keeps the existing `/run/catplay` snapshot directory, expected UID `0`,
  host/peer/merge/MALFORMED fail-closed checks, and supplies
  `phone_session_only: true`, `phone_identifiers_enabled: false`,
  `platform_radio: Some(Radio::detect())`, and a real, safely resolved UDC
  sysfs directory when available. `phone-identifiers` disclosure stays
  disabled/403; phones only expose the anonymous current-session projection
  from `status-v1.json`.
- `meta-carlinkit/.../web/tools/deep.rs`: production UDC resolution opens the
  fixed `/sys/class/udc/musb-hdrc.2.auto` class entry, resolves its kernel
  symlink via `/proc/self/fd`, requires the canonical path to remain under
  `/sys/devices/` with no `..`/`.` components, and leaves USB at 503 if any
  check fails. USB then reads only `state` and `current_speed` via the
  existing bounded, no-follow, read-only UDC sample path.

## Sources returning 200 once the runtime exporter runs

- `GET /api/v1/status`: fresh private `/run/catplay/status-v1.json` (same
  existing schema/ownership/mtime checks).
- `GET /api/v1/events`: `events-v1.json` (same-boot + freshness gates).
- `GET /api/v1/diagnostics/headunit`: `headunit-v1.json` (fresh active-session observation; #1109 rev2 heartbeat refreshes while car remains active and disconnect/reconnect clears it).
- `GET /api/v1/diagnostics/audio`: `audio-v1.json` (strict DTO/freshness).
- `GET /api/v1/diagnostics/audio/pipeline`: `audio-pipeline-v1.json`.
- `GET /api/v1/diagnostics/system`: strict 12-key DTO/range/freshness and
  same-boot/private-permission validation of `/run/catplay/system-v1.json`;
  the firmware route is wired and the runtime exporter is integrated into the
  recipe as patch `0007-catplay-1108-system-v1-exporter.patch` (runtime PR
  #957). It publishes a bounded atomic `system-v1.json` every snapshot tick;
  until the exporter runs, the route remains fail-closed 503.
- `GET /api/v1/diagnostics/health`: live host `CLOCK_REALTIME` +
  `CLOCK_BOOTTIME`; uptime only, other fields remain unknown/null.
- `GET /api/v1/diagnostics/wifi`: production-only live probe (explicit
  `live_sources` context): platform `Radio::detect()`; interface
  `/sys/class/net/wlan0/operstate`; hostapd process presence; channel and
  frequency derived from the running `/etc/hostapd.conf` channel/hw_mode.
  Mode/state/channel/frequency are real; signal, client count, tx retries and
  disconnects stay null until a measured source exists.
- `GET /api/v1/firmware`: production-only live metadata from `/etc/version`
  (image/rootfs/build marker), `/proc/sys/kernel/osrelease` (kernel) and
  `statvfs("/persist")` (real capacity/free bytes); update state remains
  `unknown` until an updater exists.
- `GET /api/v1/diagnostics/recovery`: production-only boot-medium probe when
  board identity matches V851SE Yunlian and `/proc/mtd` contains `fit_a`;
  reports `boot_medium: "nand"` only. Slot, image integrity, recovery-test and
  fallback fields remain unknown/null.
- `GET /api/v1/phones`: session-only projection derived from validated
  `status-v1.json`; no pairing inventory, identifiers or selection.
- `GET /api/v1/diagnostics/usb`: only when the fixed UDC class entry resolves
  to a real `/sys/devices/...` directory; unknown tokens stay unknown, and a
  failed live read returns 503 without falling back to stale snapshot data.

## Exact remaining producer gaps (not fabricated)

- `/api/v1/diagnostics/wifi`: measured client count, signal, tx retries and
  disconnect counters still need a real source (hostapd control interface or
  nl80211); currently null while AP state/channel/frequency are live.
- `/api/v1/firmware`: update state remains `unknown` until an updater exists;
  the `/etc/version` marker is the reproducible build timestamp, not a unique
  release ID (SOURCE_DATE_EPOCH=420).
- `/api/v1/diagnostics/recovery`: active/fallback slot, image integrity,
  recovery-test evidence and last-boot classification still need a verified
  producer (U-Boot slot reporting and integrity evidence); only boot medium is
  asserted today.
- `/api/v1/actions` and `POST /api/v1/actions/{id}`: controller/preconditions
  remain unwired and handlers unverified; `GET` stays 503 and `POST` 403.
- `/api/v1/phones/identifiers`: remains disabled (`403` POST / non-GET) and
  no identifier snapshot producer is required for the anonymous dashboard.

## Unsynced device wall clock contract

The V851SE production image has no trustworthy wall-clock initialization
(`CONFIG_RTC_HCTOSYS` off and no NTP/time-set service); a cold boot therefore
starts at the Unix epoch plus uptime. The diagnostics contract is honest about
that rather than inventing a date:

- private snapshot timestamps and generated health/USB `sampled_at` values are
  accepted for RFC3339 years `1970..=2200`, while relative freshness
  (`age <= 60 s`), same-boot, file-mtime, UID/mode and symlink checks remain
  unchanged;
- every firmware HTTP response carries an RFC 7231 `Date` header generated from
  the same device clock, so a local browser client can validate snapshot age
  relative to device time rather than comparing an unsynced device timestamp
  to the browser's wall clock;
- an epoch timestamp is surfaced as epoch time (1970), never normalized or
  fabricated as a current date.

This requires the dashboard consumer to use the response `Date` header for
live freshness (tracked in #1110); older offline snapshot viewers continue to
use the browser clock.

## Runtime repo note (outside this workspace)

The exporter env/dir wiring above is sufficient for the existing pinned
CatPlay runtime `8fba0bf4fdeec8123d3a071b30026959649e1fc6` to publish
`status-v1`, `events-v1`, `headunit-v1`, `audio-v1` and
`audio-pipeline-v1` via `RuntimeSnapshotPublisher`; its `main_init.rs`
`snapshot_opt_in()` accepts exactly `"1"`. No runtime schema change is needed
for those five. Live System diagnostics is integrated as runtime patch
`0007-catplay-1108-system-v1-exporter.patch` (carrying runtime PR #957,
catplay source `ed280e8f`, merged runtime `c2dcf69f`): `RuntimeSnapshotPublisher`
now publishes a bounded atomic private `system-v1.json` (max 2048 bytes) from
`system_diagnostics::collect()` every snapshot tick, invalidates it on
startup, drop and publish error, and keeps the runtime bundle pin at
`8fba0bf4` unchanged. Reading `/proc` from the web process instead would
report the wrong process RSS and is not substituted. No other runtime change
is required for the wired endpoints.

## Audio negotiation follow-up (2026-12-30)

Live car `/info` (LG Electronics PD, CarPlay 210.81) advertises MainAudio PCM
8/16/24 kHz mono input and 8/16/24 mono + 44.1/48 kHz stereo output, and
AltAudio PCM 44.1/48 kHz stereo output. After patch 0006 the iPhone received
only PCM realtime entries (plus MainHighAudio AAC-LC); iOS never opened an
audio stream (audio-v1/audio-pipeline-v1 503, output route only iPhone).
Patch `0008-catplay-1109-aac-eld-realtime.patch` adds AAC-ELD masks matching
the filtered PCM shapes for MainAudio Default/Telephony/SpeechRecognition/
Alert and AltAudio Default, with a live LG PD profile test. Runtime pin stays
8fba0bf4; patch order is 0001-0004, 0005, 0006, 0007, 0008.
