# V851SE cold-start and saved-phone reconnect — offline preparation (#991 / #992)

**Status: provisional offline evidence for PR #865 rev2 (rebased onto `port/v851se-i2c` head containing PR #878 `c46992f8cd8fd1e35fe2c7236ab11b5eeffe864f`, AU country gate, 2026-12-22; rev1 base was `27b786e53d21d9b3e43638384393e9a8da82b022`).**
Relative to rev1 base `27b786e`, PR #878 changed cited hostapd/boot paths (`boot_ultra.rs`, `hostapd_formatter.rs`, `hostapd_templates.rs`, `check_hostapd_policy.py`, `test_hostapd_policy.py`) plus AX1800 docs; the regulatory country-gate section below covers that delta. The earlier `10a2ddb..27b786e` base move touched only unrelated `stock-encoder-bench` and `V851SE-BT-UART-NAND-PARITY` files. This change adds and runs
offline documentation/static checks only; it does not edit product runtime code. No radio,
network, device, boot, flash, deployment, promotion or GitHub Actions were performed.
#332/#333 were not performed. Physical acceptance remains open and is not claimed. Recheck
if the #991 firmware/runtime pins or `catplay-firmware` HEAD move.

## Packaged service definitions

- C2A uses the BusyBox/mdev SysV init profile, not systemd:
  `meta-carplay/conf/distro/include/c2a/busybox.conf:4,10,18`
  (`INIT_MANAGER = "mdev-busybox"`, `DISTRO_FEATURES:append = " sysvinit"`,
  `VIRTUAL-RUNTIME_init_manager = "busybox"`).
  `meta-carplay/conf/distro/include/c2a/common.conf:15-25` packages `initscripts`, `busybox`,
  `bluez5`, `dbus`, `wireless-regdb-static`, `hostapd` and `wpa-supplicant`.
- Radio-facing services are installed disabled and started manually by boot Rust:
  `meta-catplay/recipes-apps/catplay-svc.inc:4` and
  `meta-carplay/recipes-connectivity/hostapd_%.bbappend:9` set
  `INITSCRIPT_PARAMS = "disable"`. No packaged unit or init script waits for a DHCP lease or
  orders AP startup; `carlinkit_otalib` owns ordering.
- Known service-liveness gap (not fixed here): `meta-catplay/recipes-apps/files/catplay.sh:19-27,58`
  starts `catplay_c2a` via `start-stop-daemon --start --background --make-pidfile`, never checks
  its status and unconditionally exits 0. `catplay_boot.rs` therefore observes success for a
  missing/failing CatPlay process on both cold setup and saved-phone reconnect. Fixing this
  needs a reviewed product change; no product edits were made in this offline-prep change.
- Hostapd init (`meta-carplay/recipes-connectivity/hostapd/init:31-34,60`) also exits 0;
  hostapd start status is owned by `Hostapd::start` / `retry_hostapd_launch` in `boot_ultra` /
  `hostapd_boot`.

## Cold-start set-up versus saved-phone reconnect

- One unbranched boot path. `boot_ultra.rs` mounts/classifies `/persist`
  (`mount_persist_with_fallback()` at :92), loads `/persist/config.txt` (`PersistConfig::load()`
  at :109; `persist_config.rs:7,33-35`) and runs the single `BootRadio::boot_radio()` at :375.
  There is no separate first-pairing boot branch.
- Remembered pairing is gated: `boot_persist.rs:49-61` requires verified flash backing **and**
  a verified Bluetooth bind (`verified_for_remembered_pairing()`), logged at
  `boot_ultra.rs:292`. `TemporaryTmpfs` and `Unverified` backing are diagnostic/ephemeral only.
- DHCP leases are ephemeral: `udhcpd_formatter.rs:26` writes
  `lease_file /var/lib/udhcpd.<instance>.leases`. `c2a-overlay-init.sh:44-48` mounts tmpfs on
  `/run` and places the root overlay upperdir at `/run/upper`, so `/var/lib` cannot survive a
  cold reboot. A saved phone must re-associate and obtain/renew a fresh lease on every cold
  boot; an old lease file cannot prove prior association or a prior lease.
- Saved-phone WPA association, BlueZ remembered-pairing reconnect and DHCP lease negotiation
  require target/hardware proof; no offline fixture here proves them.

## Ordering, delayed addressing and recovery at `c46992f` (rev2 base; originally reviewed at `27b786e`)

- `boot_ultra.rs`: forked early D-Bus/BlueZ/radio preload, receiver admission gate
  (`decide_receiver_admission` :237; Yunlian denied without verified UDC/MFi/recovery/persist
  evidence), g_iphone/CatPlay only when admitted, single `BootRadio::boot_radio()` :375,
  optional p2p startup, hostapd only when `radio_started` :416-429, and recovery only through
  `start_recovery_if_admitted` (:32-42), at most once per boot (:438-441, :446-460).
- `boot_radio.rs:117-133`: wait for `wlan0` (10 s) -> `hci_uart` -> `setup_wlan()` ->
  `Udhcpd::start(Wlan)`. `setup_ap_addresses` (:176-194) performs strict Yunlian IPv4/IPv6
  `ip addr replace` and `link set up`, propagating every failure before DHCP starts; the p2p
  path (:138-140) is analogous.
- `udhcpd_boot.rs:55-127`: config is written before launch; 3 attempts
  (`UDHCPD_START_ATTEMPTS = 3` :90), 250 ms settle (:93), per-instance
  `ps | grep -F 'udhcpd <config path>' | grep -v grep` liveness (:136), and 500 ms delay only
  between attempts (:95, :119-125). Exhaustion returns `Err("failed to start udhcpd")`, mapped
  to `RadioError::UdhcpdStart`, sets `radio_started = false` and keeps hostapd off. Worst-case
  added delay is bounded (~1.75 s), with no delay after the last attempt.
- Post-start check: `boot_ultra.rs:446-464` forks a 10 s sleep then greps hostapd (or
  wpa_supplicant when p2p) only and starts admitted recovery on failure. It does **not** probe
  udhcpd. A udhcpd process that dies after the 250 ms settle/probe or after hostapd starts is
  not detected by this watchdog. BusyBox `ps` argv truncation would fail closed during the
  initial probe but is not verified on target.
- Yunlian receiver/recovery admission remains denied without verified board/UDC/MFi/recovery/
  persist evidence (`boot_platform.rs:288,379,383,461,493`). Cold-start/saved-phone CarPlay
  therefore cannot claim success until #991 supplies that evidence; this is intended
  fail-closed behavior, not a #992 DHCP defect.

## Regulatory country gate (cleared offline; operator decision recorded)

Operator decision (#991 comment 5120, 2026-12-22): **AU**. PR #878 (rev4 @
`c46992f8cd8fd1e35fe2c7236ab11b5eeffe864f`, merged, review 1417 approved) sets
`DEFAULT_REGULATORY_COUNTRY = "AU"` and applies the same configurable value to both
`HOSTAPD_ULTRA` (`country_code=AU`) and `P2P_ULTRA` (`country=AU`).

Deterministic offline confirmation (no RF/hardware): rendering the real `HOSTAPD_ULTRA`
template with test SSID/passphrase values and running
`tools/v851se-wireless/check_hostapd_policy.py` exits 0 and writes the report. This is
asserted by `test_hostapd_country_preflight_passes_with_operator_au` in
`test_startup_cold_reconnect.py` (temporary rendered config/report; no credentials/SSID in
output). It confirms the template/preflight contract only — not regulatory compliance,
not real RF permission, and not on-device association.

## Offline checks run at `c46992f` / rev2 (no product/hardware)

Prerequisites: merged #992 inputs present
(`git merge-base --is-ancestor 6a3bb9e6d4487b85e46580d67c3327b08cf37c70 HEAD` -> 0 for PR #679;
`62fd8dc25f88f156668c8280d75092f63e5f2e41` -> 0 for PR #770).

```sh
# Python static/contract tests (all offline)
PYTHONDONTWRITEBYTECODE=1 /opt/devshell/venv/bin/python3 -m unittest discover \
  -s tools/v851se-wireless -p test_radio_startup.py -v          # 6/6 OK
PYTHONDONTWRITEBYTECODE=1 /opt/devshell/venv/bin/python3 -m unittest discover \
  -s tools/v851se-wireless -p test_hostapd_policy.py -v         # 12/12 OK
PYTHONDONTWRITEBYTECODE=1 /opt/devshell/venv/bin/python3 -m unittest discover \
  -s tools/v851se-wireless -p test_startup_cold_reconnect.py -v # 7/7 OK (new checks)
PYTHONDONTWRITEBYTECODE=1 /opt/devshell/venv/bin/python3 -m unittest discover \
  -s tools/v851se-wireless -p 'test_*.py' -q                    # 164 tests OK, 11 skipped

# Focused Rust fixtures (cached target dir; no device/daemon spawned)
CARGO_TARGET_DIR=/tmp/opencode/cargo-992-target cargo test --offline --locked --lib \
  --manifest-path meta-carlinkit/recipes-bsp/carlinkit-otalib/Cargo.toml <filter>
# udhcpd 8/8, boot_radio 7/7, persist 8/8, boot_params 10/10, hostapd 5/5, yunlian 17/17 (rev2 @ c46992f)
```

The new `test_startup_cold_reconnect.py` checks packaged BusyBox/SysV definitions and disabled
radio services, catplay config-before-start ordering, the shared persist/radio path for cold
setup and saved-phone restart, the remembered-pairing flash+bind gate, bounded DHCP retry/
liveness and ephemeral lease path, recovery admission/one-attempt gating, the exact
post-start-watchdog scope (hostapd/wpa_supplicant only, no udhcpd) and the AU
AP/P2P `check_hostapd_policy.py` preflight passing on a rendered HOSTAPD_ULTRA config. These
are source contracts plus one CLI fixture, not target runtime proof.

## Coverage and remaining uncertainty per path

| Path | Verified offline at `c46992f` (rev2; see notes) | Remaining uncertainty / next proof |
|---|---|---|
| First cold setup | Packaged BusyBox/SysV init + manually disabled radio services; one persist+radio path; AP IPv4/IPv6/link-up before DHCP; bounded udhcpd launch/liveness/fail-closed; operator AU country gate cleared (#878) and AP hostapd preflight passes offline with AU (P2P AU asserted in template; P2P preflight covered by test_hostapd_policy.py); Rust `udhcpd` 8/8, `boot_radio` 7/7, Python `test_startup_cold_reconnect` 7/7 + `test_radio_startup` 6/6. | `catplay.sh` masks CatPlay start failure; no real SDIO/WLAN association, DHCP lease, CatPlay service start or phone setup proof; no regulatory-compliance/RF claim. |
| Saved-phone cold restart | `/persist/config.txt` load before radio start; remembered pairing requires verified flash backing + verified BlueZ bind; tmpfs overlay makes `/var/lib` leases ephemeral. | No real hardware proof of flash backing classification, BlueZ remembered-pairing reconnect, saved-network WPA association, DHCP renewal/lease, or cold reboot persistence. |
| Delayed addressing / association without lease | Strict AP address/link setup before DHCP; 3 attempts, 250 ms settle, per-config liveness probe, 500 ms between-attempt delay, exhaustion -> hostapd off; fixtures cover exec-fail-then-ok and exit-0-then-die. | BusyBox `ps` argv rendering on target; udhcpd dying after the 250 ms settle; udhcpd death after hostapd start is not covered by the hostapd/wpa_supplicant-only 10 s watchdog; real association/DHCP lease unproven. |
| Recovery after failed attempt | Bounded retries inside one radio start; hostapd gated on `radio_started`; recovery only via admission gate at most once per boot; Yunlian admission remains fail-closed. | No whole-radio restart; no physical dhcpd/hostapd failure simulation; recovery gadget denied on Yunlian by design until #991 evidence; no target recovery/restore proof. |

### Suggested on-device capture for a later authorized hardware stage (NOT performed)

With separate hardware authorization and after the policy/admission gates are cleared, capture
from the target: `dmesg | grep '\[boot\]'`; `ps | grep -E 'hostapd|udhcpd'`; `ip -4 addr show wlan0`;
`ip -6 addr show wlan0`; and `cat /var/lib/udhcpd.wifi.leases` immediately after association and
again after ~30 s, for both first setup and saved-phone cold reboot. Inspect CatPlay start status
and `/persist/config.txt` presence, and avoid printing SSID/PSK material or credentials.
Physical acceptance (#991) and #332/#333 remain open.

## Remaining blockers and recheck trigger

1. ~~Operator/regulatory decision for an explicit AP/P2P regulatory country~~ — **cleared**
   (AU, #991 5120; PR #878 c46992f merged). Artifact manifest must still record the configured
   country+source when the candidate artifact is produced (follow-up, not in #992).
2. #991 verified Yunlian board/UDC/MFi/recovery/persist evidence to clear the admission gate.
3. Real hardware/radio/iPhone acceptance: WPA association, DHCP lease, saved-phone reconnect,
   udhcpd survival after the settle window, and CatPlay service-start failure propagation
   (requires a reviewed product change for `catplay.sh` masking and optionally the post-start
   watchdog coverage gap).
4. Recheck this offline prep if #991 pins or `catplay-firmware` HEAD move beyond the current
   reviewed base; current evidence is provisional to this HEAD.
