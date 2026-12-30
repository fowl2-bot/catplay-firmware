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
  `phone_session_only: true`,
  `phone_identifiers_enabled: config.live_sources` (#1111),
  `platform_radio: Some(Radio::detect())`, and a real, safely resolved UDC
  sysfs directory when available. `GET /api/v1/phones` only exposes the
  anonymous current-session projection from `status-v1.json`; identifiers
  are disclosed only by the confirmed private POST described below.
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
  #1111 (patch 0011): `underruns`/`overruns` are measured PCM xrun episodes,
  counted when the ring consumer commits a read (`catplay_ring`
  `XRunCounters`), never inferred from occupancy or missing data; null until
  both rings of the active stream have been sampled.
- `GET /api/v1/diagnostics/audio/pipeline`: `audio-pipeline-v1.json`.
- `GET /api/v1/diagnostics/system`: strict 12-key DTO/range/freshness and
  same-boot/private-permission validation of `/run/catplay/system-v1.json`;
  the firmware route is wired and the runtime exporter is integrated into the
  recipe as patch `0007-catplay-1108-system-v1-exporter.patch` (runtime PR
  #957). It publishes a bounded atomic `system-v1.json` every snapshot tick;
  until the exporter runs, the route remains fail-closed 503.
- `GET /api/v1/diagnostics/health`: live host `CLOCK_REALTIME` +
  `CLOCK_BOOTTIME`; uptime plus bounded measured sources when present
  (`/sys/class/thermal/thermal_zone0/temp` SoC temperature, watchdog sysfs
  armed state and `WDIOF_CARDRESET` boot reason). Service restarts and
  brownouts stay null; absent thermal/watchdog sources stay unknown/null.
- `GET /api/v1/diagnostics/wifi`: production-only live probe (explicit
  `live_sources` context): platform `Radio::detect()`; interface
  `/sys/class/net/wlan0/operstate`; hostapd process presence; channel and
  frequency derived from the running `/etc/hostapd.conf` channel/hw_mode;
  `client_count` from a bounded hostapd control-socket `STATUS` query
  (`/var/run/hostapd/wlan0`, 50 ms poll bound; failures keep null). Signal
  stays null (an AP has no own RSSI). #1111: `disconnects` counts
  nl80211 `NL80211_CMD_DEL_STATION` events for wlan0's ifindex on the "mlme"
  multicast group since the server subscribed (`tools/wifi_monitor.rs`); it is
  null before subscription and permanently null after any possible loss
  (ENOBUFS/recv error, truncated or malformed datagram, ifindex change, above
  1e9). Only kernel datagrams (nl_pid 0) count; station addresses are never
  stored. `tx_retries` is a bounded request-time `NL80211_CMD_GET_STATION`
  dump read only when hostapd reports exactly one station; it is the kernel
  `NL80211_STA_INFO_TX_RETRIES` and null when the attribute is absent, zero or
  several stations are dumped, or the reply is incomplete, out of sequence or
  from a re-created interface. TX_FAILED and partial confirmation counts are
  never substituted. Pinned driver limitation: the AIC8800 SDIO fdrv
  (radxa-pkg/aic8800 6e076049) `rwnx_fill_station_info()` fills TX_FAILED but
  not TX_RETRIES, and `rwnx_tx.c:647-664` requests firmware TX confirmations
  only for action/(re)assoc-response management frames and EAPOL/WAI, so on
  that driver `tx_retries` stays null; hostapd 2.11 `STA` output has no retry
  field either.
- `GET /api/v1/firmware`: production-only live metadata from `/etc/version`
  (raw reported image marker), `/proc/sys/kernel/osrelease` (kernel) and
  `statvfs("/persist")` (real capacity/free bytes). `rootfs_version`,
  `build_id` stay null (not independently measured); update state remains
  `unknown` until an updater exists.
- `GET /api/v1/diagnostics/recovery`: production-only evidence when board
  identity matches V851SE Yunlian and `/proc/mtd` contains `fit_a` or `fit_b`;
  `boot_medium: "nand"`, active/fallback slot labels and last_boot/normal or
  fallback come from exact partition labels plus U-Boot `c2a.boot_slot=` /
  `c2a.boot_fallback=` bootargs tokens. `image_integrity` stays unknown.
  `fallback_available` (#1111) comes only from validating the non-running
  slot's FIT read-only the way U-Boot `catplay_ab_boot` boots it (`mtd read`
  skipping bad blocks, `bootm` verify): default configuration, referenced
  image types (kernel `arch=arm`) and every crc32 hash must match for `true`;
  a definitive defect gives `false`; unknown active slot, missing/duplicate
  fallback partition, read/ECC errors, unsupported hash algorithms, external
  data or signatures stay null. A partition label alone never sets it. The
  full read runs in a forked lowest-priority child at most once per 300 s
  per web-server process (killed after 30 s), never on the web thread; a
  verdict is served only while a 60 s-throttled head/tail fingerprint of the
  FIT still matches and the verdict is under 600 s old, so a slot rewritten
  by `ota` reads null until rescanned, and the first poll after start is
  null. `recovery_tested` is `observed` only on a confirmed fallback
  boot (otherwise unknown). Duplicate/invalid/conflicting tokens fail closed
  to unknown. `/api/v1/diagnostics/logs` applies best-effort redaction to
  common MAC/IP/SSID/name/ID assignments (including quoted JSON/`Some(...)`
  values, BlueZ/hyphen MAC forms and trailing sentence dots; IPv6 and
  arbitrary free text are not guaranteed) and reads a bounded tail that
  tolerates log growth during the read.
- `GET /api/v1/phones`: session-only projection derived from validated
  `status-v1.json`; no pairing inventory, identifiers or selection.
- `POST /api/v1/phones/identifiers` (#1111): the only non-action POST that
  receives the device context. It requires the live-sources production
  context, the local management Host, a same-origin `Origin`,
  `X-CatPlay-Action: 1`, a JSON content type and exactly `{"confirm":true}`
  (at most 64 bytes). It returns the fresh, private (0600, expected UID)
  `phone-identifiers-v1.json` written by the CatPlay runtime from the
  admitted phone's InitialSetup (patch 0011); a stale, missing or invalid
  snapshot is 503 and nothing is cached. Identifiers never appear in
  `status-v1.json`, `/api/v1/phones`, logs or exports; `/select` stays 403.
- `GET /api/v1/diagnostics/usb`: only when the fixed UDC class entry resolves
  to a real `/sys/devices/...` directory; unknown tokens stay unknown, and a
  failed live read returns 503 without falling back to stale snapshot data.

## Exact remaining producer gaps (not fabricated)

- `/api/v1/diagnostics/wifi`: `tx_retries` has a producer but no source on
  the pinned AIC8800 driver (see above), so it is null on V851SE hardware;
  AP signal is not applicable. `disconnects` is measured since subscription.
- `/api/v1/firmware`: rootfs_version/build_id, update state and updater
  evidence remain unavailable until real independent sources exist; the
  `/etc/version` marker is the reproducible build timestamp, not a unique
  release ID (SOURCE_DATE_EPOCH=420).
- `/api/v1/diagnostics/recovery`: image integrity remains unknown until a
  real integrity source exists. `fallback_available` is validated offline
  against the production fitImage (sha256 `eac5bd3b…`, 12686211 bytes) and
  in-memory corruptions only; the `/dev/mtdN` read path (bad-block mapping,
  ECC stats, real NAND read time) is untested on hardware.
- `/api/v1/actions` and `POST /api/v1/actions/{id}`: controller/preconditions
  remain unwired and handlers unverified; `GET` stays 503 and `POST` 403.
- `/api/v1/phones/identifiers`: only the currently admitted phone is
  reported (one slot); there is no pairing inventory, and selection stays 403.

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
