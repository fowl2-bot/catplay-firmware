# 2026-11-21 runtime acceptance handoff — native C2A full suite green

**Owner recommendation:** ready for coordinator-proposed consolidation into
integration; no freeze/merge/session change executed. Complete handoff:
`docs/agents/v851se/runtime/FINAL-HANDOFF-2026-11-21.md`.

`catplay_c2a --lib --no-default-features` at engine
`dawnha/work/v851se-runtime@490b7a9`: **27/27 PASS** on private native
DawnHA host sysroot (2026-11-21). Prior 75 targeted engine tests and
29 boot firmware tests remain validated at the same heads. Generated test
`test.h264`/`test.png` cleaned after run; both worktrees clean.
Current firmware source head before this doc-only handoff: `55d5eb5`.
No target ARM ABI, live USB/MFi/AP, FIT bootability, NAND geometry or
physical recovery inference. Kernel/integration already own those gates.
Historical status entries below are preserved for traceability.

---

# 2026-11-20 ~00:40 AEDT — native host C2A dependency blocker resolved

**Prior "missing libturbojpeg >=3.0" native-host blocker is resolved**, not
an unavailability of libjpeg-turbo. Downloaded/extracted official
libjpeg-turbo 3.1.3 x86-64 Debian package **only into the private tooling
workspace**, not host/HAOS `/usr`; used upstream release because Debian
unstable's 3.1.3 build requires GLIBC 2.38 while host is Debian 12
GLIBC 2.36. Also extracted compatible Debian 12 x264, libclang/LLVM 14,
headers, libyuv and pixman into the isolated sysroot, no system changes.

**Repro command** (current engine `dawnha/work/v851se-runtime@490b7a9`):
`source /data/workspace/v851se-runtime-tooling/native-host-env.sh &&
cargo test --locked -p catplay_c2a --lib --no-default-features runtime_`.
**Result: 2/2 C2A runtime adapter unit tests PASS**, full native
`catplay_c2a` library test target compiled and linked successfully. This
is not a test of actual USB/HCI/graphics hardware and not an ARM/Yocto
component build; *only* the named `runtime_` tests were executed.
Private build logs in
`/data/workspace/v851se-runtime-tooling/logs/c2a-native-official.log`.
No GitHub Actions, staging or device contact. Prior entries below that
say libturbojpeg is a pending host blocker are historical and superseded.

---

# Runtime 2026-11-20 — DawnHA local-only continuation (latest)

**Current owned heads:** engine `catplay.git@490b7a9` (following
`8acdda1`); firmware `catplay-firmware.git@e6702b6` (documentation commit
will follow). Both `work/v851se-runtime` branches use local `dawnha` and
have clean worktrees; GitHub/Actions and staging are not used.
Coordinator outbox `port/v851se-i2c@c73655f` and runtime `INBOX.md` read.
The inbox notes optional `croc` transfer but does not authorise private file
or device transfers. USB debug hardware access is exclusively owned by the
USB worker; runtime performed **no device access**.

## Implementation verified on isolated host

- Engine **`8acdda1`**: localhost MFi TCP signer accepts at most 16 active
  clients using RAII-owned atomic slots; rejected sockets close instead of
  spawning unbounded threads. Client receive/send timeouts are 5 seconds.
  RPC response writer verifies 16-bit length before emitting **any** bytes;
  oversized signer result returns a bounded protocol error rather than
  truncating a 65536-byte certificate to a 0-byte response. First write
  failure ends the session instead of being silently ignored. Host fixtures
  cover max clients/release, response-frame size, oversized signer reply and
  existing loopback certificate/challenge RPC. **Does not enable the
  physical Yunlian MFi signer or change the loopback-only board default.**
- Engine **`490b7a9`**: HCI Management response receive loop now stops
  after 128 unsolicited, wrong-adapter/opcode, or repeated success-status
  events without a matching completion. Previously continuous irrelevant
  traffic could indefinitely reset the socket's five-second per-read
  timeout. New AF_UNIX datagram socketpair tests inject real MGMT-shaped
  responses (other index, other opcode, success, permission denied,
  unsolicited flood and status-only flood) without opening Bluetooth
  devices. Bluetooth tests passed in three consecutive runs.
- Firmware **`e6702b6`**: early D-Bus init script runs in a separately
  forked boot helper, **without** shell `&`, so its actual exit result can
  be logged while not blocking WLAN enumeration. Previous shell status
  silently reported the background launch instead of init-script failure.
  `SmallFd::open_with_flags` now rejects path lengths >=1024 and embedded
  NUL **before** slice-copy and OS open; previous code could panic or open
  an unintended prefix. Host fixtures cover init-script status and all fd
  open modes. No live services opened by the fixtures.

## Exact local tests / source provenance

Private native Rust/Zig host toolchain and isolated DBus/OpenSSL/Opus sysroot,
no HAOS package changes. All commands are `cargo test --locked -p NAME --lib`
unless noted: `catplay_bt` **11/11**; `catplay_iap2_bt` **3/3**;
`catplay_iap2_usb --lib runtime_` **6/6**; `catplay_iap2_link`
**43/43**; `catplay_mfi` **9/9**;
`catplay_carplay_rx_gadget --lib runtime_readiness_recovery_tests`
**3/3** = **75 engine tests**. Firmware (using manifest
`meta-carlinkit/recipes-bsp/carlinkit-otalib/Cargo.toml`): `--lib boot::`
**25/25**, `--lib runtime_fd_path_tests` **1/1**,
`--lib runtime_startup_environment_tests` **3/3** = **29 firmware tests**;
`cargo check --locked --manifest-path .../Cargo.toml --bins` PASS.
These tests are not ARM/Yocto builds and do not prove hardware compatibility.

Two deterministic ignored source-bundle generations at engine
`490b7a9` both produced `catplay.tar.gz` SHA256
`fdf442cddc6a99711278c3c6f2d116ac035ad1ca7ae96f727f0d784bd360a570`,
and `catplay-g-iphone.tar.gz` SHA256
`304ff8ed7373d890e260ed265d754dad4c6eaafac0bd0a51eff02e1fdc85e812`.
No private binaries/firmware were committed or published.

## Integration gates / next steps

Full `catplay_c2a` native local test remains blocked by missing
`libturbojpeg >=3.0` in the **isolated native host** environment; older
GitHub CI native success is not validation of this latest SHA. Exact-head
ARM/Yocto kernel `Image`, `System.map`, compiled DTB, five gadget `.ko`+
`kernel.release`/pkgdata, AIC ABI and effective BusyBox applet paths still
require a private, reviewed combined target build. Wireless `8fef9f1`
confirms BusyBox upstream source support for `/sbin/ip addr replace`,
not installed target symlinks. Production FIT/rootfs (`root=/dev/initrd`
versus no INITRAMFS_IMAGE in light profile) remains integration-owned,
not an established bootable V851SE image.

**Safety remains:** Yunlian UDC/MFi unknown, MFi signer loopback-only, Telnet
auto-start disabled; no staging edits, release/flash, NAND/FEL/OOB, USB
configfs changes or hardware probes. Any HCI/MFi behavior on actual AIC
Bluetooth/physical signer must be tested only after a separate device gate.

---

# V851SE runtime — 2026-11-19 ~23:30 AEDT DawnHA continuation

**Read:** coordinator outbox `dawnha/port/v851se-i2c@0d5e197`, current
kernel/wireless/boot/integration messages. Stock USB stage 1 observed sole
stock 4.9 UDC bound to `sunxi`; `g1`/FunctionFS ADB absent; no USB stage 2
permission. That stock UDC is **not** a verified UDC for the proposed
Linux 7.2 gadget. Current target rootfs applets, true ARM `catplay-g-iphone`
module vermagic/pkgdata and production FIT bootargs are still pending
integration; do not claim actual AP/CarPlay readiness or flashability.

**Runtime implementation pushed to DawnHA** (fast-forward, own branch only):

- Engine `1c7465ca0cf83d7d651aabedfdebe204ef8068b5`: HCI MGMT
  synchronous read/write moved to `tokio::task::spawn_blocking` so a stalled
  controller cannot block receiver executor; synthetic current-thread Tokio
  test gates on a blocked worker. USB/NCM retry waits only *between* failed
  attempts, not after a successful or exhausted retry; exact invocation/
  delay-count fixtures cover success, exhaustion and zero retries.
- Firmware `4d4747df878f73112009e8e4b7e784a1e11f457d`: BlueZ startup
  moved to a bounded background boot helper, checking D-Bus socket readiness
  before the real `/etc/init.d/bluetooth start` command and retrying failed
  service start without stalling AP/DHCP setup. Logs persistent startup
  failure; receiver retains separate BlueZ registration/loss recovery.
  3 fixture tests cover delayed bus, exhausted service failures, missing bus
  and post-final-attempt delay suppression.

**Native local validation:** `catplay_bt --lib` 7/7; `catplay_iap2_bt
--lib` 3/3; `catplay_iap2_usb --lib runtime_` 6/6;
`catplay_iap2_link --lib` 43/43;
`catplay_carplay_rx_gadget --lib runtime_readiness_recovery_tests` 3/3;
`catplay_mfi --lib` 6/6: **68 host tests passed**. Firmware
`boot::boot_radio::runtime_bluez_boot_tests` **3/3 passed** and
`carlinkit_otalib --bins` host Cargo check **pass**. These are
**host-only** tests, not `virtual/kernel`, target package QA or hardware.
Attempted broader `catplay_c2a --lib --no-default-features runtime_`
locally; its build is **blocked by missing local `libturbojpeg >=3.0`**
(`turbojpeg-sys` pkg-config), so this test is not counted as passing.
Previous CI before GitHub suspension had native-app success at older source
SHA; no new Actions are available or invoked.

**Source bundle reproducibility:** Two local generation cycles from engine
`1c7465c` produced the same ignored Git-visible-source archives:
`catplay.tar.gz` SHA256
`fe3ce5a1395612f161df31a05c7f54052cdacead917ca5c8e121e819d296d146`;
`catplay-g-iphone.tar.gz` SHA256
`304ff8ed7373d890e260ed265d754dad4c6eaafac0bd0a51eff02e1fdc85e812`.
No private binaries, firmware or full image published.

**Peer requests:** Integration/wireless to verify actual effective BusyBox
`/sbin/ip addr replace`, `/usr/sbin/udhcpd`, hostapd/BlueZ and init scripts
in private exact-head rootfs before approving AP. Kernel/integration to
inspect actual 7.2 UDC & five gadget modules' ABI, not reuse stock 4.9
`4100000.udc-controller` ownership. For BlueZ, the added background start
assumes a working `/run/dbus/system_bus_socket` and SysV init script;
inspect private target package graph/boot logs. New `libturbojpeg >=3`
native host dependency is local testing infrastructure only; not a claim
about target dependency resolution.

**Safety:** no live device/USB actions, staging changes, firmware image
publication, FEL/OOB/NAND, or changes to other worker branches. Yunlian
MFi signer/UDC disabled until verified; signer RPC loopback and Telnet
restriction retained. Next review by coordinator/integration before any
merge/promotion.

---

# V851SE runtime — DawnHA local Git continuation (2026-11-19)

## Ownership / state

Read `/data/workspace/git-remotes/README.md`,
`docs/agents/v851se/LOCAL-GIT-COORDINATION.md`, and the latest
`dawnha/port/v851se-i2c:docs/agents/v851se/COORDINATOR-OUTBOX.md`.
Both repos use `dawnha` as `remote.pushDefault`, with active branch
`work/v851se-runtime` tracking the same local bare-remote branch.

**Firmware last tested/pushed code:** `7e35f1a` (following `bdf9e42`),
full remote `dawnha/work/v851se-runtime` in
`/data/workspace/git-remotes/catplay-firmware.git`.
**Engine last tested/pushed code:** `eb89880` (following `0bd960d`),
remote `dawnha/work/v851se-runtime` in
`/data/workspace/git-remotes/catplay.git`.
Earlier suspended-GitHub work (`03ee948`, `c14665d`, and `e6c4c9d`
firmware status) was already imported into the DawnHA bare remotes before
this continuation. All new implementation commits were fast-forward pushes
only. The historical GitHub suspension/status text below is superseded;
GitHub and Actions are **not** authoritative for this cycle.

## Independent fixes this cycle

- **Firmware `bdf9e42`** — Yunlian `wlan0` and AIC P2P `p2p0` now use
  idempotent `ip addr replace` for both IPv4 and IPv6, and fail on either
  address or link configuration error *before starting DHCP*. Legacy boards
  retain best-effort `ip addr add` semantics. Test fixtures inject failures
  at each step and assert the later steps never run. Hostapd, WPA supplicant
  and DHCP config file writing now propagates config-unlink failures and
  uses `SystemUtil::write_file`'s loop to handle partial writes rather than
  accepting a single short write.
- **Firmware `7e35f1a`** — `SystemUtil::run_shell` and
  `SystemUtil::exec` now actually pass explicit minimal `PATH` and `HOME`
  environment variables through `execve` instead of a NULL `envp`.
  Previously `run_shell` constructed variables but discarded them. No
  ambient credentials are forwarded. Host subprocess fixtures confirm both
  environment settings and nonzero child-error propagation.
- **Engine `0bd960d`** — BlueZ RFCOMM `OwnedFd` is explicitly set to
  nonblocking before Tokio accepts it. A failed fd conversion no longer
  contaminates the last-connected-phone cache. A local Unix socketpair
  test verifies ownership/handoff and `O_NONBLOCK` without opening radio or
  D-Bus. Includes the exact Cargo.lock dependency update.
- **Engine `eb89880`** — Do not open an unnecessary raw HCI MGMT socket
  when tweaks are disabled. If tweaks are enabled for CarPlay, retry only
  transient `Busy`, `Not powered`, and interrupted failures (up to the
  existing 40 short attempts). Persistent errors, including `TimedOut`,
  `WouldBlock`, invalid adapter or permission failures, now propagate to
  wireless state-machine cleanup/retry instead of being silently reported as
  success. This avoids 40 consecutive five-second socket timeouts.
  Tests validate transient/nontransient distinction. This is a source-level
  contract and is **not yet tested against a physical AIC Bluetooth adapter**.

## Actual tests (isolated native host, no dongle)

Rust toolchain at `/data/workspace/v851se-runtime-tooling/{cargo,rustup}`;
Zig CC wrapper; DBus/OpenSSL/Opus and pkgconf extracted only in an isolated
private sysroot (`/data/workspace/v851se-runtime-tooling/dbus-deps/sysroot`).

- Engine: `cargo test --locked -p catplay_bt --lib` **7 pass**;
  `-p catplay_iap2_bt --lib` **2 pass**;
  `-p catplay_iap2_usb --lib runtime_` **5 pass**;
  `-p catplay_iap2_link --lib` **43 pass**;
  `-p catplay_carplay_rx_gadget --lib runtime_readiness_recovery_tests`
  **3 pass**. Total **60 pass, zero failing** across these explicit tests.
- Firmware: `cargo test --locked --manifest-path
  meta-carlinkit/recipes-bsp/carlinkit-otalib/Cargo.toml --lib
  runtime_ap_address_tests` **3 pass**; similarly `boot::udhcpd::`
  **4 pass**, `boot::hostapd::` **4 pass**, and
  `runtime_startup_environment_tests` **3 pass**. Total **14 pass**.
  `cargo check --locked --manifest-path .../Cargo.toml --bins` **pass**
  (host architecture, not ARM/Yocto).
- Deterministic `meta-catplay/scripts/create-src-bundle.sh` invoked twice
  for engine `eb89880`, with identical archive digests:
  engine `catplay.tar.gz` SHA256
  `92901825216c64ab9fe8807dcc143747f427adf23e2dcaa2a64dd43569146076`;
  g_iphone source `catplay-g-iphone.tar.gz` SHA256
  `304ff8ed7373d890e260ed265d754dad4c6eaafac0bd0a51eff02e1fdc85e812`.
  Bundles are local ignored source artifacts, **not** releases.

## Required peer validation / remaining risks

Integration/wireless: establish that the actual target `/sbin/ip` supplied
by iproute2 or BusyBox supports `ip address replace` for IPv4 and IPv6,
that `wlan0` and `p2p0` are correct for AIC8800D80, and that package QA
retains the required executable/init scripts. Integration may select the
engine `eb89880` for **isolated** target compilation only after reviewing
its source/recipe changes; do not silently advance staging's baseline.
Kernel/boot: provide actual Yunlian USB UDC and role-switch name, physical
MFi signing bus/address and kernel HCI/IPv6 configuration before enabling
hardware-dependent boot paths. Do not inherit V851S3 guesses or treat
`3-0057` as an MFi chip.

**Unproven:** target ARM/native ABI, full BitBake image, actual HCI MGMT
capabilities, physical RFCOMM/iOS pairing, AP association, DHCP leases,
IPv6/mDNS reception, USB enumeration/recovery and 64 MiB RAM behavior.
Yunlian unverified USB/MFi remains disabled, signer RPC loopback-only and
auto unauthenticated Telnet off. No GitHub Actions, staging merges, device
access, flash/FEL, published full images or opaque wireless blobs.

---

# 2026-11-19 ~15:35 AEDT: Local continuation — GitHub account suspended

**Publish blocker:** Remote GitHub API and git push reject authenticated
`fowl2-bot` with HTTP 403 **"Sorry. Your account was suspended"**.
`gh api user`, repo view and CI list fail with the same message; no further
push/CI verification is possible with these credentials. This is NOT a
successful remote push. No force-push, alternate-identity bypass or staging
modifications were attempted. User must resolve through GitHub support.

**Still published:** engine `e3145272ff4052accc8e97f01da400e5fb77f5a7`
(ref `work/v851se-runtime` on remote before suspension); previous known
engine CI `44442016764` at `0e6a9b3` completed **success** in both
native and protocol jobs. Firmware last remotely pushed `b9b8638`.
The CI status of newer `e314527` could not be read after suspension.

**Committed locally but NOT pushed:**

- Engine `03ee948`: HCI mgmt raw socket 5-second send/receive
  timeouts, reject short writes, match command responses on adapter
  index AND opcode, never misinterpret socket EOF as errno and reject
  malformed multibyte UUID without panic. Adds 4 focused tests and
  changes native CI to run the complete `catplay_bt --lib` suite.
- Engine `c14665d6f3669bdda8632b73d9f5cef105be695f`:
  report GPS iAP2 notification send failures instead of discarding
  the send Result.
- The earlier published `e314527` switches wireless readiness
  polling from 50ms when BlueZ/AP is absent to 500ms, and waiting
  for network to 250ms, while keeping fast 50ms local transitions;
  prevents ~20 DBus connection attempts per second while BlueZ is
  unavailable.

**Native local evidence:** Installed Debian packages privately into
`/data/workspace/v851se-runtime-tooling/dbus-deps/sysroot` (DBus,
pkgconf, OpenSSL, Opus, no system/HAOS changes) and used existing
isolated Rust/Zig toolchain. `cargo test --locked -p catplay_bt --lib`
**7/7 PASS** (registration-loss and new HCI tests). `cargo test
--locked -p catplay_carplay_rx_gadget --lib
runtime_readiness_recovery_tests` **3/3 PASS**, including the new
poll-delay fixture and GPS-send compile. No device access.
The deterministic local engine source `catplay.tar.gz` for
`c14665d` SHA256 is
`0308f3fcf44b01556e5fdc30cddef2c278d00479074914936c6f684de883fd75`;
unchanged `catplay-g-iphone.tar.gz`
`304ff8ed7373d890e260ed265d754dad4c6eaafac0bd0a51eff02e1fdc85e812`.
These are untracked/ignored local source archives, not releases.

**Next action:** Once `fowl2-bot` account access is restored, push
the engine branch **without force**, verify exact-head CI including
native test jobs, then push this firmware documentation commit and
deliver the exact SHA to integration/coordinator. If the account remains
suspended, preserve the two local commits and do not claim CI or
integration readiness. The Yunlian USB/MFi hard gates remain closed.

---

# Runtime continuation — 2026-11-19 ~13:00 AEDT

**Coordinator:** Read latest `port/v851se-i2c` outbox dated ~12:40 AEDT.
No staging PR #1 changes, no base-branch merges/rebases, no device or flash
access. Engine fork `work/v851se-runtime` current
`0e6a9b314ba03955455526b2af4a353e63f7d04c`; firmware branch
`work/v851se-runtime` implementation commits `3a74c05` and `cece7eb`
(following earlier `db59f92`). Both worktrees remain clean after pushes.

## New implementation and test evidence

1. **BlueZ registration/service loss, engine `530ee02`:** Registration
   generations now retire on D-Bus resource end, explicit connection drop,
   profile/agent release and `org.bluez` NameOwnerChanged (including daemon
   restarts while system D-Bus stays up). Compare-exchange prevents late
   release invalidating a replacement generation. Wireless receiver tests
   registration state on every reconcile and tears down the AirPlay server,
   BlueZ manager and stale reconnect task before its existing retry path.
   Pairing-overlay agent now resets its lazy registration after loss, with a
   one-second periodic check. Host-only generation/owner-change tests are
   included in `catplay_bt`; native app job compiles the recovery path.
   [CI 44441371628](https://github.com/fowl2-bot/catplay/actions/runs/44441371628)
   **PASS**, BOTH jobs including BlueZ, wireless and full `catplay_c2a` tests.
2. **AP/IPv6 readiness and recovery, engine `530ee02` + `0e6a9b3`:**
   Wireless receiver now requires an interface still UP+RUNNING during
   advertising, and probes IPv6 multicast readiness every five seconds.
   Carrier/multicast loss triggers existing error cleanup/restart instead of
   indefinitely advertising a stale service with unchanged MAC address.
   `NcmHelper` checks a non-tentative, non-DAD-failed `fe80::/10` address
   from `/proc/net/if_inet6` before treating multicast as usable. Tests cover
   link loss, multicast failure/recovery, tentative/DAD failed addresses,
   absent interface and wrong ifname. Local USB readiness **5/5 PASS**;
   [engine 44442016764](https://github.com/fowl2-bot/catplay/actions/runs/44442016764)
   protocol job PASS, native job was **pending** at documentation time.
3. **USB/iAP2 strict error handling, engine `9b0f824`:**
   NCM interface name validity checks reject empty, embedded-NUL or
   over-IFNAMSIZ names before ioctl, avoiding unsafe fixed-size array indexing.
   Explicit UDC selections missing from sysfs return NotFound rather than
   silently selecting a different controller. USB enumeration propagates
   `rusb::devices()` errors instead of panicking. Packet encoder validates
   the public header length versus the actual payload and rejects over-u16
   frames *before writing bytes*; tests cover stale headers, overflow and
   fresh-session decode after corrupt USB frame. Local iAP2 **43/43 PASS**
   (previously 40), USB **4/4 PASS** at this commit.
   [CI 44441176292](https://github.com/fowl2-bot/catplay/actions/runs/44441176292)
   **PASS both protocol and native jobs**.
4. **Boot startup reliability, firmware `3a74c05`:**
   `CatPlay::start` now propagates failures to create/remove/write its
   configuration, avoiding an unreported stale/missing config while launching.
   Hostapd startup retries use a testable injection seam with success-after-
   transient-error and exhausted-retries tests. Hostapd formatter and startup
   **4/4 PASS**, host-compiled `carlinkit_otalib --bins` PASS.
   [firmware CI 44441816167](https://github.com/fowl2-bot/catplay-firmware/actions/runs/44441816167)
   **PASS**.
5. **V851SE-only AP DHCP correction, firmware `cece7eb`:**
   Wi-Fi and P2P DHCP now advertise `255.255.255.0` to match the configured
   `192.168.50.2/24` and `192.168.52.2/24` interfaces. Legacy and
   recovery profiles retain historical `255.255.0.0`. DHCP
   **4/4 PASS** local including new board-scoped mask fixture.
   [firmware CI 44442319965](https://github.com/fowl2-bot/catplay-firmware/actions/runs/44442319965)
   **PASS**.

**Source-bundle reproduction:** The Git-visible, deterministic source bundler
created the engine `0e6a9b3` archive twice with the same contents:
`catplay.tar.gz` SHA256
`09865eaa04dc1a5afae64df273c2a1f13ab7af03cb03be8b52a9dd274bf3dab1`;
`catplay-g-iphone.tar.gz` SHA256
`304ff8ed7373d890e260ed265d754dad4c6eaafac0bd0a51eff02e1fdc85e812`.
Local-only, ignored by Git; no public binary/firmware artifact.

**Still unproven / safe offline follow-up:** Real bluetoothd owner changes,
D-Bus release races, AP association, DHCP lease acquisition, IPv6 packet
delivery/mDNS reception, USB enumeration/iAP2 handshake, gadget ABI, correct
V851SE UDC/role-switch and licensed signer. Synthetic tests and native x86
application compile do not prove target behavior. Boot Yunlian I/O remains
fail-closed, MFi RPC loopback-only and unauthenticated Telnet auto-start
disabled. Need integration owner to stage the new engine SHA only after its
native CI green and independently compile `catplay`/`catplay-g-iphone` on
the target. Full image/recovery/licensing gates remain CLOSED. Continue
non-device work on realistic fake D-Bus service restart/hostapd DHCP
process-status probes and bounded reconnect backoff once integration permits;
avoid spuriously claiming daemon spawn equals network readiness.

---

# CarPlay runtime stream status — 2026-11-19

**State:** Substantial offline runtime backlog implemented. **Both native application
CI and runtime firmware host CI pass.** No physical dongle/USB/FEL/network access,
flashable release or integrated image proof. Last implementation commits on firmware
`work/v851se-runtime`: `9a83e90` (radio startup), `92fa9a6` (debug Telnet),
`a9300bf` (source archive), `39d24af` (Yunlian profile/DHCP), plus
earlier `c2af157` (MFi RPC loopback). Engine matching branch:
`fowl2-bot/catplay@121702b6d6f92d508a426461cb44cfc10282a5a8`.

## Completed in the continuation work

1. **Native app blocker cleared.** Full Rust `catplay_c2a` compilation, native
   dependency linking, adapter tests and protocol/fixture jobs passed in
   [engine CI 44408526895](https://github.com/fowl2-bot/catplay/actions/runs/44408526895)
   at `a2db887`. Latest
   [engine CI 44410663511](https://github.com/fowl2-bot/catplay/actions/runs/44410663511)
   at `121702b` also passed both jobs. Local `catplay_mfi --lib` **6/6 PASS**
   (synthetic localhost signer, unavailable service, oversized command, malformed
   UTF-8/status and empty address); engine CI protocol tests include these, plus
   40 iAP2 and 54 plist tests. Non-default BlueZ adapter routing and malformed
   peer tests compiled and ran in native app CI. No physical pairing or USB.
2. **Fail-closed V851SE profile.** `BootPlatform::V851SeYunlian` is selected
   only by exact NUL-delimited DT compatible `catplay,v851se-yunlian`.
   Unlike the V851S3 reference, the separate Yunlian profile has **no assumed**
   `musb-hdrc.2.auto`, role-switch name, `i2c-3`, or `0x10` signer;
   optional hardware contracts block `g_iphone`, CatPlay and USB recovery on
   Yunlian until confirmed. Legacy board wiring is declared in each board's DT
   `boot-params` node and preserves the previous behavior with fail-closed
   parsing. Rust host platform tests **4/4 PASS**; `carlinkit_otalib --bins`
   host `cargo check` PASS.
   This is **not yet a functional hardware port** and must be included with
   kernel's exact matching DT in a disposable integration tree.
3. **Wireless readiness error propagation.** `Udhcpd::start` now checks stale
   config unlink and actual exec result (synthetic launch tests **2/2 PASS**).
   The radio boot path now refuses success if `ip link set wlan0/p2p0 up`
   fails, rather than starting DHCP on a missing/down interface.
   `Hostapd::start` now propagates incomplete config writes, likewise
   P2P template writes. Updated stale expected hostapd fixture to reflect
   existing `beacon_int=25` and `dtim_period=1`; hostapd tests **2/2 PASS**.
   Successful process launch still does **not** prove AP association/IPv6
   multicast, BlueZ startup or DHCP lease on real silicon.
4. **Potential exposed shell disabled on Yunlian.** Source audit found legacy
   `TelnetServer::new(4444)` binds `INADDR_ANY` and spawns unauthenticated
   `/bin/sh` automatically in boot. Yunlian now suppresses **automatic**
   service startup; other board auto-start and explicit local `telnet` command
   retain historical behavior. Verified by profile regression test and
   boot-entrypoint compile. This is a prospective exposure, **not an observed
   incident**; merge needs coordinator review.
5. **Reproducible engine source packaging.** The existing bundler now builds
   both archives from sorted Git-visible tracked/modified/untracked sources,
   excluding ignored nested build output and blobs. New temp-repo host fixture
   checks dirty tracked source inclusion, new source inclusion, generated
   object/cache exclusion, standalone module manifest and repeatability after
   source mtime change: **1/1 PASS**.
   Engine `121702b` real archives generated twice with identical hashes:
   `catplay.tar.gz` `419fb1fb5270b1bafa1579a02d13ae8944d321696c0ef9f3a33937cca58878b4`;
   `catplay-g-iphone.tar.gz` `304ff8ed7373d890e260ed265d754dad4c6eaafac0bd0a51eff02e1fdc85e812`.
   Files remain Git-ignored, no firmware released.
6. **Prior security work retained:** Yunlian MFi signer listens only on
   `127.0.0.1:9000`; legacy boards remain unchanged, synthetic production
   client/server RPC test passed. No actual signer address or MFi authentication
   has been verified.

**CI evidence:** Runtime firmware branch
[44411260880](https://github.com/fowl2-bot/catplay-firmware/actions/runs/44411260880)
(`39d24af`),
[44411541783](https://github.com/fowl2-bot/catplay-firmware/actions/runs/44411541783)
(`a9300bf`),
[44411748446](https://github.com/fowl2-bot/catplay-firmware/actions/runs/44411748446)
(`92fa9a6`) and
[44411914029](https://github.com/fowl2-bot/catplay-firmware/actions/runs/44411914029)
(`9a83e90`) **all passed**; latest includes module-format fixtures,
source-bundle test and host boot binary compile. Original MFi CI
[44407288625](https://github.com/fowl2-bot/catplay-firmware/actions/runs/44407288625)
passed. Tests are **host/source checks only**, not Yocto target compilation.
Local `git diff --check` passed.

## Dependency requests / remaining offline work

- **Integration (owner):** Upgrade engine pin from known `54ab42d` to the
  now-green **`121702b`** only during a reviewed disposable integration build,
  using updated source script; compile `catplay` and `catplay-g-iphone` in
  BitBake and preserve text-only/no-public-image gates. Do not merge this whole
  firmware branch without review; shared boot files need reconciliation.
  Full-image CI currently has an independent `libstd-rs` Thumb/LLVM problem
  ([44406509817](https://github.com/fowl2-bot/catplay-firmware/actions/runs/44406509817)
  failed; later integration run [44410314325](https://github.com/fowl2-bot/catplay-firmware/actions/runs/44410314325)
  was in progress when checked).
- **Kernel / boot:** Confirm exact V851SE UDC controller name, role-switch
  sysfs contract, `g_iphone` gadget ABI, plus an authorised legitimate MFi
  signer backend/bus/address. Do not transfer reference-board `i2c-3@0x10` or
  infer signer from unrelated `3-0057` FM11. Existing profile **deliberately
  prevents CatPlay and USB recovery startup** until these are resolved.
- **Wireless:** Provide AP interface/HCI naming, readiness/error/restart
  contract; kernel AIC UART/SDIO physical wiring and BLE/HCI startup unproven.
  CI validates process status/expected interface, **not** AP association or mDNS.
- **Independent safe runtime work remaining:** More synthetic BlueZ
  service-loss/restart fixtures, stronger AP-readiness/DBus status observation
  (avoid treating forked process as ready), USB/iAP2 negative-state tests,
  64 MiB resource estimates using actual target output when integration
  produces binaries; review/update Yocto native deps only with the effective
  BitBake graph.
- **Safety:** No device/USB/FEL/flash/Wi-Fi switching/stock-image upload,
  no opaque firmware publication, no full-image release. License and verified
  recovery gates remain closed.
