# V851SE CatPlay runtime: offline portability and integration contract

**2026-11-19 — host-only research and testing; NOT a device validation or flashable image.**

Engine fork: `fowl2-bot/catplay`, `work/v851se-runtime` at
[`121702b6d6f92d508a426461cb44cfc10282a5a8`](https://github.com/fowl2-bot/catplay/commit/121702b6d6f92d508a426461cb44cfc10282a5a8),
which includes the Bluetooth portability implementation
[`aefa912248e881e9598fd2cf8bc26be09a797c22`](https://github.com/fowl2-bot/catplay/commit/aefa912248e881e9598fd2cf8bc26be09a797c22).
Upstream engine at `54ab42d657330d49eacb13099de6563a2922a240` remains the pinned baseline in `yocto-baseline.yml` until the image integration owner selects another revision.

## Data path and existing prior art

```text
Car USB head unit
  <-> UDC / g_iphone kernel gadget / iAP2 USB link / NCM IPv6
  <-> catplay_carplay_tx_gadget (CarPlay transmitter, car Bonjour)
  <-> c2a/catplay_c2a (session, audio / video proxy, overlay)
  <-> catplay_carplay_rx_gadget (AirPlay receiver, Bonjour)
  <-> wlan AP and Bluetooth BlueZ / iAP2 discovery
  <-> iPhone (wireless CarPlay)
           MFi signer -> iAP2 authentication / HomeKit setup
```

* Engine entry point: `c2a/catplay_c2a/src/main_init.rs`, loading `./c2a.toml` or `/etc/catplay/catplay.conf`, then starting `MfiManager`, `HomeKitManager` and `CarPlayOutputManager`.
* Boot-time TOML writer: firmware `meta-carlinkit/recipes-bsp/carlinkit-otalib/src/boot/catplay/catplay_formatter.rs`; boot launcher in `.../catplay_boot.rs` and `.../boot_ultra.rs`. The radio, AP, DHCP and interfaces are **not** created by `catplay_c2a` itself.
* Wired transmitter: `catplay_carplay_tx_gadget/src/client.rs`, `usb/catplay_iap2_usb_host` (`g_iphone` kernel module), and `usb/catplay_iap2_usb/src/ncm_helper.rs`. Requires functioning USB device-mode controller, role switching, iAP2/HID and USB-NCM networking; IPv6 link-local and car Bonjour discovery are already implemented upstream.
* Wireless receiver: `catplay_carplay_rx_gadget/src/server_wireless.rs` waits for configured BlueZ HCI, WLAN MAC, running interface and usable IPv6 multicast, then advertises an AirPlay server on TCP port 5000. The `hci` and interface name are supplied by `ProdGadgetConfig`.
* Auth: `c2a/catplay_c2a/src/mfi_manager.rs` supports I²C signer, remote signer or provisioned local identity (sensitive; never commit/export credentials). A real licensed/supported signer and correct board wiring are required; mock protocol tests do **not** bypass authentication.
* Audio/video: `c2a/catplay_c2a/src/proxy_rpc/audio_info.rs` already has head-unit-specific audio negotiation tests. `c2a/catplay_fb` and `carplay/catplay_carplay` provide video, framebuffer and encoded streams. This has not been performance-tested under 64 MiB RAM.
* Existing host test machinery: `core/catplay_iap2_link/src/link_layer/tests` uses duplex endpoints and a mock clock, `core/catplay_iap2_link/src/packet_coder.rs` exercises framing, and `core/catplay_plist/tests` holds synthetic/published plist fixtures. Reused rather than inventing a fake head unit.

Upstream issues [#24](https://github.com/catplay-labs/catplay/issues/24) (iAP2-over-HID role switch) and [#55](https://github.com/catplay-labs/catplay/issues/55) (IPv4-first Bonjour / stale packets) show live compatibility gaps. Neither is evidence that the Yunlian board works.

## Portability improvement

The configured `bluetooth.device` was passed to the wireless gadget, but pairing UI registration (`overlay_default.rs`) and an iPhone `DisableBluetooth` command (`car_manager.rs`) hard-coded `hci0`. Engine commit `aefa912` propagates the configured HCI from `ProdGadgetConfig` through `CarManager`, `OverlayManager`, `OverlayPolicyDefault`, and BlueZ disconnect. The existing wireless gadget already accepted an HCI string and was preserved.

Two new iAP2 host tests cover every split of a synthetic packet over a streaming Bluetooth-style transport, and preservation of an incomplete buffer after a strict USB-style decode error. Two extra tests verify non-default BlueZ adapter selection and malformed peer handling (these latter tests require the full native host toolchain). No pairing material, vendor image, serials or hardware captures are in the repository.

## Runtime interfaces for parallel work

| Owner | Required contract | Evidence and open question |
|---|---|---|
| Wireless | A usable `wlan0`-equivalent interface in AP mode, `hostapd`, DHCP, multicast IPv6 and BlueZ adapter name passed in generated CatPlay TOML | Boot code currently hard-codes `wlan0`, `hci0`, `192.168.50.2/24`; engine can consume configurable `wifi.device` and `bluetooth.device` but boot radio/network generation also needs to match |
| Kernel | UDC/device role + `g_iphone` kernel module compatibility, USB NCM/iAP2 HID handling, BlueZ socket support, WLAN and I²C userspace devices | USB/MFi wiring is read from the DT `boot-params` node (`main-udc`, `main-role-switch`, `main-rs-name`, `mfi-bus`, `mfi-addr`); the reference DTS declares `musb-hdrc.2.auto`, `4100000.usb`, bus `3` and address `0x10`, while Yunlian declares no USB/MFi wiring and stays fail-closed. Actual Yunlian UDC/OTG topology and driver compatibility remain unverified |
| Kernel / integration | Correct MFi backend selection or safe explicit failure (never guess an I²C address) | Reference boot values bus `3`, address `0x10` are **not board evidence**. Stock `i2c-3` has `3-0057` (`allwinner,fm11`), plus `i2c-0`; signer location is unknown |
| Integration | Engine pin, `catplay` Rust and `catplay-g-iphone` kernel-module source bundles, essential libraries, launcher order | `yocto-baseline.yml` currently pins old engine `54ab42d`; upgrade to **exact** engine SHA above only after host-app CI and integration review |
| Integration / security | Keep Yunlian signer RPC loopback-only by exact DT match | Runtime firmware commit `c2af157` binds `127.0.0.1:9000` only when `compatible` includes `catplay,v851se-yunlian`; older board families retain legacy `0.0.0.0:9000`. Loopback should permit local RPC, but real boot DT identity and MFi backend remain unverified |

`[bluetooth] enabled=false` and `[wifi] enabled=false` in the existing boot TOML do **not** mean the runtime is radio-independent: `ProdGadget` still initializes a wireless CarPlay receiver when `[gadget] enabled=true`. Boot orchestration owns radio setup.

The full recipe `meta-catplay/recipes-apps/catplay_git.bb` depends on `upx-native`, `ffmpeg-mini`, `libsdl2`, `alsa-lib`, `libusb1`, `x264`, `libopus`, `libopusenc`, `libfdk-aac`, `pixman`, `libyuv`, `dbus`, `openssl-slim`, `libjpeg-turbo`; it runtime-depends on `catplay-g-iphone`. `catplay-g-iphone_git.bb` separately builds the `g_iphone` out-of-tree module against `${STAGING_KERNEL_DIR}`. Boot start ordering must provide the right drivers/interfaces before runtime handshake.

## Reproduction — host only

With a normal Rust/C++ toolchain and native dependencies from the engine's `Dockerfile.ci` (TurboJPEG **3.0+**, not Ubuntu 24.04's 2.1.5):

```sh
# In fowl2-bot/catplay at the exact engine commit above:
cargo test --locked -p catplay_iap2_link --lib
cargo test --locked -p catplay_plist --tests
cargo test --locked -p catplay_c2a --lib --no-default-features runtime_adapter_tests
# Smaller portable feature sets, independently checked on DawnHA:
cargo check --locked -p catplay_iap2_link --no-default-features --features std,lingo
cargo check --locked -p catplay_plist --no-default-features
```

On the DawnHA shell, the first two commands passed **40/40** and **54/54**, respectively, with an isolated Rust 1.100.0 + Zig 0.14.1 toolchain under `/data/workspace/v851se-runtime-tooling`. Full app tests could not run in that minimal local host: missing native `pkg-config`/DBus development files. Engine GitHub Actions `V851SE runtime host tests (no device)` installs native deps to execute the full app gate. Its initial run at `aefa912` passed protocol fixtures but failed on Ubuntu's TurboJPEG 2.1.5; engine commit `53cc05a` reuses the engine `Dockerfile.ci` procedure to build TurboJPEG 3.0.1. The subsequent `376143d` fixes the async Bluetooth handler compile error found in CI. **CI app test should not be considered passing without a completed green run.** Full `catplay_iap2_link --no-default-features` **without `std`** does not currently compile (i128 clock arithmetic vs `Duration`, and ungated `Legacy` variant). This is an upstream feature-set limitation, **not** required by the Linux/Yocto V851SE binary, which uses `std` and `lingo`.

Integration bundle milestone, run in firmware checkout:

```sh
bash meta-catplay/scripts/create-src-bundle.sh /path/to/engine-checkout
sha256sum meta-catplay/recipes-apps/files/catplay*.tar.gz
```

At exact engine commit `a2db887`, the resulting archives were verified with:

* `catplay.tar.gz`: SHA256 `0a646d4a154eda22dc1b1e0100bf1fd028581a7bd3960a5f84e096b3d777d9cb`
* `catplay-g-iphone.tar.gz`: SHA256 `304ff8ed7373d890e260ed265d754dad4c6eaafac0bd0a51eff02e1fdc85e812`

The complete engine checkout (including `.github` changes) is part of the first bundle, so recalculate these hashes if the engine revision changes. Archives are Git-ignored and **are not public release artifacts**.

## Deferred hardware-only proof gates (no authorization granted)

1. Verified non-destructive rescue and backup path before any boot/flash work, independently owned by boot/recovery.
2. Linux bring-up under **64 MiB**, memory pressure/oom behaviour, kernel modules and correct UDC/I²C/radio enumeration.
3. Actual car-side USB gadget enumeration, iAP2/HID and NCM state, IPv6 and head-unit Bonjour handshake.
4. Legitimate MFi authentication from **verified** signer/wiring; no key extraction or security bypass.
5. Bluetooth discovery/reconnect, AP broadcast and association, DHCP and IPv6 multicast, AirPlay negotiation.
6. Phone/head-unit CarPlay audio/video/HID session, teardown/recovery and CPU/memory/thermal headroom.

None of these were attempted; no dongle, laptop radio, flashing, OTA or live USB was accessed.

## Coordinator 08:50 AEDT checkpoint response

The exact-target security fix landed in firmware commit `c2af157dfdc51c663ead53ae6e2db7a290defffb` (independent test workflow `V851SE runtime boot config host tests`).
The boot-configuration formatter now accepts `mfi_server_bind`; the boot caller selects `127.0.0.1:9000` **only** when the runtime DT's NUL-delimited compatible list contains exactly `catplay,v851se-yunlian`. A new helper checks actual DT compatible files and returns false otherwise. This prevents changing Imx, Ingenic, V821 or other V851S3 reference boards. No configured caller of `MfiDeviceRemoteClient` was found in this firmware; engine `MfiDeviceServer` is a standard `TcpListener`. Local-only clients can still reach loopback; this is a source/host assertion, **not** a runtime or network test on the dongle.

Focused host Rust tests in `carlinkit_otalib` passed (formatter legacy + Yunlian: 2, DT exact-match: 1). The entire library has three other failing pre-existing tests (a hostapd expected-string mismatch and tests requiring missing Imx / OTA files); do not report the full suite as passing. The dedicated branch CI targets only the specific security tests and passed.

**ALSA/DRM kernel question:** source inspection of `catplay_c2a`, `catplay_fb`, `catplay_audio` and `Cargo.lock` shows no ALSA, SDL2, FFmpeg or DRM Rust package and no `/dev/snd`, `/dev/fb`, or `/dev/dri` access in the headless CarPlay proxy/overlay. Frames are composed/encoded in memory (pixman/libyuv/x264/TurboJPEG); sound is processed by software codecs (Opus, AAC) then proxied over the USB/CarPlay transports. Thus **no local ALSA/DRM sound card or display device appears necessary** for headless runtime operation. The USB *gadget audio* functions, NCM and role switch remain required and are independent of physical ALSA/DRM. Packaging still lists `alsa-lib`, `libsdl2` and `ffmpeg-mini`; avoid changing that Yocto recipe until integration verifies its dependency graph. 64 MiB RAM viability remains wholly unproven.

**Native app CI:** engine `a5beb99` reached complete Rust source compilation but linked to system TurboJPEG 2.1 from `libturbojpeg0-dev` instead of the freshly built TurboJPEG 3, giving undefined `tj3*` symbols. Engine `a2db887` removes unused ALSA, SDL2, FFmpeg and system TurboJPEG development packages from the host CI apt graph, retains the separately built TurboJPEG 3, and targets the previous slow EC2 archive by mirror replacement. Full app results must be read from the latest run; keep `yocto-baseline.yml` pinned at `54ab42d` until green.

### Synthetic loopback signer transport proof

Engine commit `9148d0e` adds a real local TCP listener test in `catplay_mfi` using a synthetic signer and the **production `MfiDeviceRemoteClient`** API. It exercises certificate read and challenge-response over `127.0.0.1` with no Apple credentials or hardware, and passed locally (1/1), then in engine CI's protocol job (run `44408401826`). The fake credentials are test-only and not a substitute for real MFi. Engine `a2db887` also corrects the Bluetooth adapter test's expectation for `macaddr`'s canonical uppercase formatting.

Engine `9a329da`'s full native application CI (`44407174032`) reached full compilation and linkage, then ran the adapter tests: 1 passed, 1 failed because `macaddr` displays upper-case hex; this is a **test-only assertion**, fixed in `a2db887` and queued for rerun `44408526895`. The latest engine SHA retains source changes and uses a smaller native apt graph (no SDL2, ALSA, FFmpeg or system libturbojpeg-dev) and a freshly built TurboJPEG 3. Retain the existing image pin until a completed green run.

## Continuation results — host CI green, board profile and startup gates

**Supersedes earlier pending-CI notes above.** Full engine CI
[44408526895](https://github.com/fowl2-bot/catplay/actions/runs/44408526895)
and [44410663511](https://github.com/fowl2-bot/catplay/actions/runs/44410663511)
both passed protocol and native `catplay_c2a` jobs. Latest engine `121702b`
adds five MFi negative-path tests that reject oversized challenge lengths,
malformed UTF-8, unexpected response statuses, missing addresses and absent
TCP listeners; all six MFi tests (including the earlier positive synthetic
server/client path) pass locally and in the engine protocol CI.

A new **Yunlian-specific `BootPlatform::V851SeYunlian`** detects the exact
`catplay,v851se-yunlian` compatible before falling back to generic V851S.
It preserves normal V851S3 defaults only on that reference profile. Yunlian
UDC, USB role-switch name and MFi I²C signer are represented as unavailable,
**not guessed from reference hardware**, and block CatPlay/g_iphone and
configfs USB recovery until verified. A functioning USB recovery path is
therefore *not available* from this offline candidate, and this is not yet
device/flash-ready. Coordination requires kernel/boot to supply exact names,
interfaces and legitimate signer evidence before any change to that gate.

The legacy auto-started `TelnetServer` port 4444 binds `INADDR_ANY` and
executes `/bin/sh` for unauthenticated connections. Runtime firmware
`92fa9a6` suppresses **automatic** Telnet on the Yunlian profile only;
other families' legacy behavior and explicit CLI command are untouched.
This is a source-observed potential vulnerability, not an incident report.

Firmware `9a83e90` now propagates `wlan0`/`p2p0` link-up failures,
`udhcpd` process failures and hostapd config write failures. Boot code still
does not prove actual WPA association, DHCP lease, DBus readiness or multicast
availability before signalling overall radio startup. Wireless gadget has
its own waits, but device resets/restarts need later synthetic and target
tests. Tests: boot platform **4**, DHCP **8**, hostapd **2**,
configuration formatter **2**, deterministic source-bundle fixture **1**;
host-compiled the boot binary entry point. Firmware CI
[44411914029](https://github.com/fowl2-bot/catplay-firmware/actions/runs/44411914029)
at `9a83e90` PASS. No real Yocto target ABI, device, or release proof.

`create-src-bundle.sh` now uses sorted Git-visible tracked/modified/new
source manifest, **not recursive checkout tar**; ignored generated files,
including nested `target/`, and ignored firmware blobs are omitted. This
preserves dirty development sources while avoiding machine-dependent artifacts.
A throwaway Git repository test confirms repeatability across mtime changes.
At latest engine `121702b`, generated real archives reproducibly hash:

- `catplay.tar.gz`: `419fb1fb5270b1bafa1579a02d13ae8944d321696c0ef9f3a33937cca58878b4`
- `catplay-g-iphone.tar.gz`: `304ff8ed7373d890e260ed265d754dad4c6eaafac0bd0a51eff02e1fdc85e812`

Archives remain local and Git-ignored, and image `yocto-baseline.yml`
still pins the older baseline engine `54ab42d`, pending a reviewed
integration-owned change. No source archive, full image, opaque radio blob or
flashable release was publicly uploaded by this stream.

## 12:40 coordinator continuation — BlueZ/AP/USB recovery gates

The owner-controlled engine fork `work/v851se-runtime` now points to
`0e6a9b314ba03955455526b2af4a353e63f7d04c` (superseding the older
engine commit/hashes quoted above). No integration/staging branch was modified.

- Engine `530ee02`: D-Bus resource closure and BlueZ NameOwnerChanged
  invalidates only matching profile/agent registration generations;
  zero/stale values cause the wireless receiver and overlay to re-register
  after their normal retry delays. AirPlay advertising and reconnect paging
  are stopped after WLAN carrier loss or lost multicast. Tests are host-only
  fixtures, not live bluetoothd service restarts.
- Engine `0e6a9b3`: Checks `IFF_UP|IFF_RUNNING` *and* non-tentative,
  DAD-successful link-local IPv6 in `/proc/net/if_inet6` before mDNS probe.
  Rechecks during advertising, rather than merely requiring an unchanged
  interface MAC. IPv6 readiness test exercises missing/other-interface,
  tentative and DAD-failed synthetic rows.
- Engine `9b0f824`: Rejects invalid or overlong interface names before
  fixed C ioctl buffers, forbids silently selecting a different UDC when
  an explicit controller name is missing, propagates USB enumeration errors
  and validates iAP2 outgoing frame length before writing to the codec
  buffer. Host packet fixtures cover corruption and new-session recovery.
- Firmware `3a74c05`, `cece7eb`: Fail reported CatPlay config writes,
  test service-launch retries, and match the Yunlian /24 AP DHCP subnet
  without changing older boards.

Reproduction: `cargo test --locked -p catplay_iap2_link --lib` **43 pass**;
`cargo test --locked -p catplay_iap2_usb --lib runtime_` **5 pass**;
the actual x86 native app/BlueZ and wireless source/test jobs passed at
[44441371628](https://github.com/fowl2-bot/catplay/actions/runs/44441371628).
Firmware host/test jobs passed at
[44441816167](https://github.com/fowl2-bot/catplay-firmware/actions/runs/44441816167)
and [44442319965](https://github.com/fowl2-bot/catplay-firmware/actions/runs/44442319965).
For latest engine `0e6a9b3`, source archive SHA256 is
`09865eaa04dc1a5afae64df273c2a1f13ab7af03cb03be8b52a9dd274bf3dab1`,
g_iphone archive SHA256
`304ff8ed7373d890e260ed265d754dad4c6eaafac0bd0a51eff02e1fdc85e812`.
The latest
[CI 44442016764](https://github.com/fowl2-bot/catplay/actions/runs/44442016764)
was still running its native job at time of documentation (protocol passed).

Residual uncertainty: no actual BlueZ daemon restart/connection, AP
association/DHCP lease, IPv6 mDNS receiver, USB iAP2 roundtrip, Yunlian
UDC/role-switch or signer identity. No hardware access or flashable release.
Target image pin remains integration-owned, with no staging cherry-pick.

## 15:35 AEDT continuation (not remotely published)

Engine `e314527` has been pushed and adds bounded 500ms BlueZ waits /
250ms AP carrier waits versus the former 50ms outage loop; synthetic
readiness/poll tests passed locally (3/3). Two further engine commits
`03ee948` and `c14665d` remain **only in local Git** because
GitHub reports the authenticated `fowl2-bot` account suspended (403).
These harden HCI mgmt IO/adapter reply matching and record GPS iAP2
send errors. Local isolated native DBus toolchain `catplay_bt --lib`
tests all 7 passed; native wireless readiness tests 3 passed. No live
Bluetooth, phone, USB or firmware modifications. Re-run complete
remote CI after access is restored; do not advance integration engine
pin from the last known green SHA without independent validation.


## DawnHA local-only validation cycle, 2026-11-19

Active engine head `eb89880` now goes to `dawnha/work/v851se-runtime`
(rather than the suspended GitHub account); firmware boot/radio code heads
`bdf9e42` and `7e35f1a` are in the firmware bare remote. These
supersede historical pending-push notes earlier in this document.

The AIC/Yunlian AP gets strict, idempotent IPv4/IPv6 setup results before
starting DHCP. Config writers reject failures and handle partial writes.
All fork+exec bootstrap paths now pass explicit minimal PATH/HOME.
BlueZ RFCOMM descriptors are made nonblocking before Tokio registration,
and failed handoffs do not update last-connected peer. Required HCI EIR/
class setup failures propagate to receiver restart; only documented
transient statuses are retried. Tests use local Unix sockets, fake commands
and native crates; no radio, device or USB interaction. Latest engine
Git-visible source bundle SHA256:
`92901825216c64ab9fe8807dcc143747f427adf23e2dcaa2a64dd43569146076`.

Combined targeted native tests passed (engine 60, boot 14; host-only).
The full target image/real ARM/BlueZ/AP/USB functionality remains unproven.
Check availability of target `/sbin/ip addr replace` before any integration
promotion. GitHub Actions and staging were not used.


## 23:30 AEDT DawnHA reliability continuation

Current engine `1c7465c` avoids blocking the Tokio executor on synchronous
HCI MGMT IO (socket reads remain bounded by existing per-read timeouts)
and removes redundant USB retry sleeps; local focused tests 68/68 PASS.
Firmware BlueZ helper `4d4747d` starts asynchronously after a bounded
D-Bus-ready retry rather than backgrounding a SysV shell prematurely;
3 host fixtures PASS. Both sets are source/host evidence only.

Full `catplay_c2a` native local test attempt stopped at missing
`libturbojpeg >=3.0`; previous GitHub CI native success is on older
engine sources. The target BusyBox applet paths, Linux 7.2 gadget module
ABI, rootfs/FIT coherence and real iPhone/USB/HCI/AP remain unchecked.
No stock USB reconfiguration is permitted: stage-1 findings show no `g1`
configfs gadget / ADB FunctionFS readiness. Local source-archive hashes
are in runtime `STATUS.md`; no opaque binaries were copied into Git.


## 2026-11-20 DawnHA host-only MFi/HCI/early-boot regression cycle

Engine `8acdda1` hardens localhost MFi signer RPC (16-slot concurrency
cap, 5-second socket IO, checked response lengths/failed writes), and
engine `490b7a9` bounds HCI Management out-of-order/event-flood loops,
validated with synthetic local AF_UNIX datagrams. Firmware `e6702b6`
observes real D-Bus early init-script failures while keeping the boot path
asynchronous and rejects malformed `SmallFd` paths before `open(2)`.
Latest tests: engine 75 targeted host PASS; firmware 29 targeted host
PASS plus host boot bin check PASS; **no target or hardware proof**.
Engine `490b7a9` deterministic source bundle SHA256 is
`fdf442cddc6a99711278c3c6f2d116ac035ad1ca7ae96f727f0d784bd360a570`.
Actual Linux 7.2 UDC/gadget ABI, AIC radio pairing, MFi I2C device and
production FIT remain unverified. No stock USB or staging changes.
