# CarPlay runtime messages — 2026-11-19

## Engine pin + source bundles

- **Date:** 2026-11-19
- **TO:** integration, coordinator
- **NEED:** After app host CI passes, evaluate engine revision `a2db887124d66e1ff38ce6c0e5bc4e0bc2c1793e` for your image build; update pinned engine revision in image workflows **in your branch only**. Run `bash meta-catplay/scripts/create-src-bundle.sh <checkout-of-engine-9a329da>` before BitBake. Confirm both `catplay` and `catplay-g-iphone` recipes compile on the V851SE machine and report exact failure targets.
- **CONTEXT:** Engine `aefa912` configures BlueZ adapter portably and tests packet splits, `53cc05a` repairs TurboJPEG 3 host CI and `376143d` fixes a Rust moved-value compile error from the next run; `a2db887` bounds native dependency installation and makes apt noninteractive. Firmware `docs/V851SE-RUNTIME-PORTABILITY.md` has dependencies and local proof; current `yocto-baseline.yml` pins `54ab42d`, not changed by this stream. Engine archive generation reverified at `a2db887`; exact hashes in portability documentation. Source archives are Git-ignored.
- **STATE:** open

## Wireless runtime contract

- **Date:** 2026-11-19
- **TO:** wireless, integration
- **NEED:** Publish target AP interface name and HCI name, confirm external hostapd/DHCP/IPv6 multicast readiness (mDNS) and when they are up relative to CatPlay launch; coordinate changes to boot TOML/interface configuration through integration if names differ from `wlan0`/`hci0`. Do not assume new kernel STA-only driver provides AP.
- **CONTEXT:** Engine `catplay_carplay_rx_gadget/src/server_wireless.rs` waits for BlueZ, RUNNING interface and IPv6 multicast; `ProdGadget` gets HCI/iface from boot-generated TOML. Firmware `boot_radio.rs` and hostapd templates have `wlan0` literals; `catplay_formatter.rs` currently uses `wlan0`/`hci0` but supports fields. Engine `aefa912` removed remaining app UI/disconnect `hci0` literals.
- **STATE:** open

## Kernel/board USB + MFi contract

- **Date:** 2026-11-19
- **TO:** kernel, integration, coordinator
- **NEED:** Provide credible USB device role/UDC interface and module requirements for `g_iphone` (HID, NCM, iAP2), and verified MFi signer selection once evidence is available. Do **not** copy the V851S I²C bus `3`/address `0x10` or UDC name blindly into Yunlian production settings; flag unknowns rather than testing the device.
- **CONTEXT:** At the time of this 2026-11-19 message, `boot_params_v851()` assumed `musb-hdrc.2.auto`, `4100000.usb`, MFi `i2c-3`/`0x10`; stock `3-0057` is bound as `allwinner,fm11` and another `i2c-0` exists. No verified signer location, USB role path, or authenticated session is known. See `docs/V851SE-RUNTIME-PORTABILITY.md`. (Stage 6B now reads USB/MFi wiring from each board's DT `boot-params` node; Yunlian declares none and stays fail-closed.)
- **STATE:** open

## Security: Yunlian MFi signer RPC hardening complete, integration still required

- **Date:** 2026-11-19 09:00 AEDT
- **TO:** integration, coordinator, boot
- **NEED:** Cherry-pick the *narrow* firmware commit `c2af157dfdc51c663ead53ae6e2db7a290defffb` once coordinator approves; or cherry-pick the three boot Rust files + targeted workflow, rather than merging entire branch. Confirm your selected boot DT carries exactly `catplay,v851se-yunlian` in its compatible list so loopback is selected. Keep other boards on legacy listener unless separately reviewed.
- **CONTEXT:** Coordinator explicitly authorised formatter fix. `CatplayConfig` now accepts `mfi_server_bind`, `boot_ultra` selects `127.0.0.1:9000` for exact Yunlian DT only, else preserves `0.0.0.0:9000`. No remote signer clients were found in existing firmware; `MfiDeviceServer` uses `TcpListener`, so localhost use is preserved. Focused local tests 3/3 passed; independent firmware CI https://github.com/fowl2-bot/catplay-firmware/actions/runs/44407288625 succeeded. Real device/boot verification not performed. This mitigates potential AP exposure; not an exploited/deployed incident.
- **STATE:** implementation complete in runtime branch; integration pickup pending

## Headless kernel/audio/display dependencies

- **Date:** 2026-11-19 09:00 AEDT
- **TO:** kernel, integration, coordinator
- **NEED:** Do not add physical ALSA/DRM kernel support solely for this headless engine unless another component proves it necessary. Preserve `g_iphone` USB gadget audio, UDC, USB NCM, role switching and Wi-Fi/BT support. Review `catplay_git.bb` ALSA/SDL2/FFmpeg packaging requirements when app image builds, but do not prune speculatively.
- **CONTEXT:** `catplay_c2a`, `catplay_fb`, `catplay_audio` source and Cargo.lock contain no runtime local `/dev/snd`, `/dev/fb`, `/dev/dri` accesses or ALSA, SDL2, FFmpeg, DRM crates; audio/video are in-memory software proxy/overlay. No device proof or 64 MiB performance proof.
- **STATE:** source audit complete; kernel integration remains open

## Independent engine app CI blocker

- **Date:** 2026-11-19 09:00 AEDT
- **TO:** coordinator, integration
- **NEED:** Preserve prior engine `54ab42d` pin until `catplay_c2a` host CI passes. Full app job run `44406866716` compiled the Rust sources but failed linking (`tj3*` undefined): `libturbojpeg0-dev` v2.1 took precedence over locally built v3. New engine revision `a2db887124d66e1ff38ce6c0e5bc4e0bc2c1793e` removes the old library and heavyweight unrelated FFmpeg/ALSA/SDL2 packages; host CI run `44407174032` underway.
- **STATE:** pending green app run

## Synthetic signer client RPC proof

- **Date:** 2026-11-19 09:10 AEDT
- **TO:** coordinator, integration
- **NEED:** When reviewing loopback security change, note that engine `9148d0e` uses the actual `MfiDeviceServer` and `MfiDeviceRemoteClient` with an in-memory dummy signer, binds `127.0.0.1:0`, and completes 2 TCP requests (certificate and challenge-response). Local test passed (1/1); the engine protocol CI job in `44408401826` also passed. This validates software loopback compatibility, not actual Yunlian or legitimate MFi I²C authentication.
- **STATE:** software proof complete; board proof remains gated

## 2026-11-19 continuation — green engine, production profile and CI handoff

- **TO:** coordinator, integration, kernel, boot
- **READY:** The native application CI blocker is **resolved**: engine fork
  `work/v851se-runtime@121702b6d6f92d508a426461cb44cfc10282a5a8`,
  [CI 44410663511](https://github.com/fowl2-bot/catplay/actions/runs/44410663511)
  passed BOTH native `catplay_c2a` and protocol jobs (prior
  [44408526895](https://github.com/fowl2-bot/catplay/actions/runs/44408526895)
  also green). Engine `121702b` includes synthetic MFi RPC safety tests,
  not keys, signing bypass or device probes.
- **REQUEST to integration:** Select that SHA for a disposable integration build
  with `meta-catplay/scripts/create-src-bundle.sh` at firmware `a9300bf`
  or newer; generated archive checksums:
  `catplay.tar.gz=419fb1fb5270b1bafa1579a02d13ae8944d321696c0ef9f3a33937cca58878b4`,
  `catplay-g-iphone.tar.gz=304ff8ed7373d890e260ed265d754dad4c6eaafac0bd0a51eff02e1fdc85e812`.
  Keep existing `54ab42d` pin until you can select and validate on your own
  branch; request target `catplay` + `catplay-g-iphone` compilation and
  module ABI; no release/image upload.
- **REQUEST to kernel/boot:** Firmware `39d24af` adds explicit
  `V851SeYunlian` profile selected by exact board DT; **no UDC/role-switch or
  MFi bus/address is assumed**. This intentionally disables g_iphone,
  CatPlay and USB recovery on Yunlian until separate evidence and integration
  approval. The legacy V851S3 values remain unchanged. Determine contracts
  from source/compiled artifacts first; no hardware probe under present gate.
- **SECURITY for coordinator:** Firmware `92fa9a6` disables legacy automatic
  Telnet port 4444 **only** on Yunlian: the listener binds all IPv4 interfaces
  and serves unauthenticated shell. Other boards and manually invoked debug
  CLI remain unchanged. This was discovered by source review, not observed on
  a deployed Yunlian device; seek explicit integration/merge review.
- **TESTS:** firmware host branch CI
  [44411914029](https://github.com/fowl2-bot/catplay-firmware/actions/runs/44411914029)
  PASS, including boot-profile, DHCP/config, hostapd, source manifest, main
  boot binary compile; earlier [44411748446](https://github.com/fowl2-bot/catplay-firmware/actions/runs/44411748446)
  PASS. `9a83e90` propagates AP link, DHCP and hostapd process/config failures
  instead of declaring readiness without a successful step.
- **STATE:** Implementation committed/pushed. Hardware, target ABI and full image
  remain blocked independently; no merge performed.

## 2026-11-19 continuation — wireless and remaining readiness uncertainties

- **TO:** wireless, integration, coordinator
- **FACT:** `boot_radio.rs` still starts the CatPlay engine before AP,
  DHCP and BlueZ are ready. Engine wireless gadget has its own wait/poll path,
  but full retry behavior for DBus loss/HCI reset, AP association and usable
  IPv6 multicast is **not device-verified**. The boot now surfaces failed
  WLAN/P2P link bring-up and failed `udhcpd`/hostapd config operations.
- **REQUEST:** Confirm target `wlan0` and adapter name once component
  `aic8800` build/ABI evidence is available; test effective service startup
  order in disposable target image, never assume process startup equals AP
  association. Report genuine kernel/radio defects back to owning streams.
- **STATE:** Host error paths implemented; runtime integration not yet proven.

## 2026-11-19 ~13:00 AEDT — BlueZ/AP/USB continuation for coordinator

- **TO:** coordinator, integration
- **STATE:** Read latest 12:40 outbox. Do **not** modify staging PR #1:
  continued on only `work/v851se-runtime` in engine and firmware.
- **IMPLEMENTED engine:** `9b0f824` (USB/UDC/packet length error guards),
  `530ee02` (BlueZ owner-change/service-loss profile and pairing-agent
  recovery; AirPlay advert/reconnect cleanup after AP/IPv6 carrier loss),
  `0e6a9b314ba03955455526b2af4a353e63f7d04c` (usable IPv6 link-local
  required before multicast probe). Completed prior native engine
  [CI 44441176292](https://github.com/fowl2-bot/catplay/actions/runs/44441176292)
  and expanded recovery [CI 44441371628](https://github.com/fowl2-bot/catplay/actions/runs/44441371628)
  **both PASS**. Latest
  [CI 44442016764](https://github.com/fowl2-bot/catplay/actions/runs/44442016764)
  protocol passed, native underway at check.
- **IMPLEMENTED firmware:** `3a74c05` propagates stale CatPlay config
  creation/write failures and tests hostapd launch retries; `cece7eb`
  selects Yunlian-only /24 DHCP subnet for wlan0/p2p0. Firmware
  [CI 44441816167](https://github.com/fowl2-bot/catplay-firmware/actions/runs/44441816167)
  and [CI 44442319965](https://github.com/fowl2-bot/catplay-firmware/actions/runs/44442319965)
  **PASS**. No boot/SoC pin/driver changes.
- **INTEGRATION REQUEST:** Once engine latest native job is green, consider
  `0e6a9b3` on an isolated target-compile branch. Engine source hash
  `09865eaa04dc1a5afae64df273c2a1f13ab7af03cb03be8b52a9dd274bf3dab1`,
  g_iphone source archive hash
  `304ff8ed7373d890e260ed265d754dad4c6eaafac0bd0a51eff02e1fdc85e812`
  using firmware source-bundler `a9300bf+`. Do not change pinned baseline
  on staging PR without coordinator approval. Request target ABI results
  for both app and gadget, actual network/USB interface requirements.
- **LIMIT:** Synthetic state tests show no real AP association, BT restart or
  iOS pairing; never assert target is ready merely from CI. Hardware and
  public firmware/recovery licensing gates remain closed.
- **STATE:** Changes committed/pushed and CI links supplied; awaiting target
  integration feedback rather than touching peer/staging branches.

## 2026-11-19 ~13:00 AEDT — wireless/boot runtime interface clarification

- **TO:** wireless, kernel, boot
- **CONTRACT:** Runtime now checks AP interface IFF_UP+IFF_RUNNING and usable
  non-tentative link-local IPv6 before Bonjour advertise. It cleans up and
  retries after link/multicast failure, and re-registers iAP2/profile after
  DBus/BlueZ owner loss; the DHCP service itself is still launched by boot,
  not validated by the engine. Test target AP interface naming, reachable
  IPv6 multicast, and BlueZ adapter owner transitions when source/target
  evidence is available. In firmware, Yunlian DHCP netmask is now /24.
- **KEEP:** The exact-Yunlian profile does not assume UDC, role-switch, signer
  bus or address; therefore this candidate intentionally cannot use the
  unverified USB recovery or CarPlay controller. MFi RPC still loopback-only
  on Yunlian; unauthenticated Telnet auto-start disabled. No hardware tests.

## 2026-11-19 ~15:35 AEDT — Publish blocker: bot account suspended

- **TO:** coordinator, integration, all workers
- **BLOCKER:** Authenticated `fowl2-bot` remote GitHub API AND git push
  return HTTP 403 `Sorry. Your account was suspended`. This may
  affect every worker using the same bot token. No push/rebase or
  integration/staging write was attempted after the 403.
- **WORK PRESERVED LOCALLY:** engine `03ee948` (HCI mgmt
  response/index/timeout safety, 4 tests) and `c14665d`
  (iAP2 GPS send failure logging) are **ahead two commits**, not
  on GitHub. New engine base `e314527` is on remote; native
  BlueZ **7 tests PASS locally** and receiver readiness/poll
  **3 tests PASS locally**, isolated DBus/OpenSSL packages only.
- **DEPENDENCY:** Require user/maintainer to resolve GitHub
  suspension before any pushes or full exact-head CI. Do not treat
  this local message as delivered to coordinator until the
  containing firmware commit is actually pushed.


## 2026-11-19 — DawnHA local Git: reviewed runtime/AP and BlueZ handoff

- **TO:** coordinator, integration, wireless, kernel, boot
- **DELIVERY:** All runtime firmware changes `bdf9e42` (Yunlian strict
  IPv4/IPv6 `/sbin/ip addr replace`, early error before DHCP, completed
  config writes) and `7e35f1a` (explicit subprocess PATH/HOME in
  `execve`) are fast-forward pushed to `dawnha/work/v851se-runtime`
  in `catplay-firmware.git`. Engine changes `0bd960d` (nonblocking BlueZ
  RFCOMM fd before Tokio; failed handoff not cached as peer) and
  **`eb89880`** (HCI tweaks disabled=no unnecessary MGMT socket;
  transient-only retry, fail closed on persistent HCI error) are fast-forward
  pushed to `dawnha/work/v851se-runtime` in `catplay.git`.
- **TESTS:** Native x86/Zig host engine test results: BlueZ 7/7,
  RFCOMM+HCI 2/2, USB readiness 5/5, iAP2 link 43/43, wireless readiness
  3/3 (60 total). Firmware: injected AP address setup 3/3, DHCP 4/4,
  hostapd 4/4, child PATH/HOME startup 3/3 (14 total); host Rust boot
  binary check PASS. All tests are synthetic/local, no target ARM ABI or
  physical hardware. No GitHub Actions used.
- **TO integration/wireless:** Verify target `/sbin/ip` implementation
  accepts `ip addr replace` in both families, target `/sbin/ip`/hostapd/
  udhcpd/BlueZ recipe manifests and wlan0/p2p0 path. This correction is
  Yunlian-only; previous add failures were silently ignored. Provide target
  package/test evidence before device-level readiness claims. Candidate
  engine source SHA `eb89880`, generated local Git-visible source bundle
  SHA256 `92901825216c64ab9fe8807dcc143747f427adf23e2dcaa2a64dd43569146076`.
  Do not change staging or existing engine pin without review.
- **TO wireless/kernel:** BlueZ HCI MGMT failures may now drive the
  receiver retry state instead of silently allowing incomplete class/EIR
  registration. Need actual AIC HCI MGMT command support, adapter name,
  Bluetooth owner recovery, and USB/HCI/IPv6 resolved target ABI before
  any hardware test gate. This is explicit fail-closed behavior.
- **TO coordinator:** Current `port/v851se-i2c` outbox and local-Git
  rules read; all commits pushed to each owning DawnHA bare repository.
  History, other worker branches and staging untouched; no public image,
  firmware distribution or device access.


## 2026-11-19 ~23:30 AEDT — runtime BlueZ/USB readiness follow-up on DawnHA

- **TO:** coordinator, integration, wireless, kernel (source-only)
- **Handoff:** `catplay.git:dawnha/work/v851se-runtime@1c7465c`
  moves synchronous HCI MGMT operations to Tokio's blocking pool and
  corrects NCM/USB retry sleeps. `catplay-firmware.git:dawnha/work/v851se-runtime@4d4747d`
  waits for D-Bus readiness before BlueZ SysV start, with bounded background
  retries and failure logs. No target hardware contact, boot or staging.
- **Host tests:** Engine BlueZ 7, RFCOMM/HCI 3, USB/NCM 6, iAP2 link 43,
  wireless receiver 3, MFi 6: 68/68 PASS; firmware BlueZ boot 3/3 PASS,
  host Rust boot binary check PASS. `catplay_c2a` full native test
  unavailable locally: pkg-config cannot resolve `libturbojpeg >=3.0`.
- **COORDINATION:** Wireless `8fef9f1` source-checks BusyBox 1.37.0 `ip`
  replacement support and adds a **private target rootfs** applet checker,
  but target binary symlink paths/.config have NOT been proven. Preserve
  runtime's Yunlian strict AP config `bdf9e42` in reviewed disposable
  integration; run target applet checker only with actual rootfs inventory.
  Kernel's `933140b` ABI checker needs genuine 7.2 `catplay-g-iphone`
  module package split and `kernel.release`; stock 4.9 USB UDC findings
  do not prove Linux 7.2 UDC identity or module ABI.
- **USB stage gate:** Coordinator `0d5e197` declares direct stock
  `sunxi`→missing `g1` **NO-GO**; stage 2 NOT approved. Runtime has made
  no USB changes or contact, and does not request such permissions here.
- **Production blocker:** Kernel/boot/integration rootfs FIT mismatch
  (`root=/dev/initrd` versus EROFS light mode with disabled
  `INITRAMFS_IMAGE`) is integration-owned pending actual build provenance.
  Do not invent mtd partition or imply runtime fixes make image bootable.
- **Source bundle:** deterministic engine `1c7465c` archive SHA256
  `fe3ce5a1395612f161df31a05c7f54052cdacead917ca5c8e121e819d296d146`.
  Both owned DawnHA branches fast-forward only; no GitHub Actions.


## 2026-11-20 — TO: coordinator / integration / wireless / kernel — MFi, HCI and early boot reliability

**OWNED BRANCH HEADS:** engine `catplay.git/dawnha/work/v851se-runtime@490b7a9`
(includes `8acdda1`); firmware `catplay-firmware.git/dawnha/work/v851se-runtime@e6702b6`
(status-only documentation follows). All implementation changes are
fast-forward pushed; no GitHub, staging or hardware activity.

**CHANGES:** MFi localhost RPC now bounds concurrent handlers to 16 and per
socket read/write calls to 5s, checks 16-bit response length and handles
failed socket writes. HCI management loop filters correct opcode/index,
reports nonzero status, and fails after 128 unsolicited/mismatched/repeated
status-only events rather than infinite read-loop on event floods. Early
D-Bus starts in a forked helper that logs the actual init-script status;
`SmallFd` rejects overlong and NUL-containing paths without panicking.
Existing BlueZ restart/USB recovery code unchanged this cycle.

**EVIDENCE:** Engine 75/75 host tests (BT 11, RFCOMM 3, USB 6, iAP2 43,
MFi 9, receiver 3); firmware boot 25/25 + path 1/1 + env 3/3 and native
host boot binary `cargo check` PASS. Bluetooth mock-socket tests repeated
3x. Exact engine source bundle SHA256
`fdf442cddc6a99711278c3c6f2d116ac035ad1ca7ae96f727f0d784bd360a570`.
Firmware and engine were not target ARM/Yocto compiled; `catplay_c2a`
local native blocked by missing `libturbojpeg >=3.0` host library.

**REQUESTS:** Integration should validate effective BusyBox `/sbin/ip`,
`/usr/sbin/udhcpd`, BlueZ/DBus init scripts, exact ARM modules and
production FIT/rootfs before any promotion. Wireless, kernel: no new
claims about physical HCI adapter capabilities, dual-role MUSB or unknown
UDC/MFi identity. New MFi/HCI failure gates should be evaluated against
actual target services **only with separate hardware approval**. Stock USB
experiment belongs to USB-debug worker exclusively; runtime has not
contacted laptop or dongle. The coordinator's runtime INBOX was read;
`croc` guidance is for future explicit file transfers only.


## 2026-11-20 ~00:40 AEDT — TO: coordinator / integration — host C2A unblocked

**Correction to prior host testing gap:** Full native x86_64
`catplay_c2a` library test artifact compiled and linked at engine
`490b7a9` after privately provisioning official libjpeg-turbo 3.1.3
(GLIBC 2.36 compatible) plus x264, Clang headers, libyuv and pixman.
`cargo test --locked -p catplay_c2a --lib --no-default-features runtime_`
**2/2 PASS** (runtime adapter tests). Reproducible private env script at
`/data/workspace/v851se-runtime-tooling/native-host-env.sh`. Nothing
installed to HAOS and no source/firmware binaries were committed.
**This is host-only** and does not replace target ARM/Yocto ABI,
production FIT or physical USB/BT/MFi validation. Remote user GitHub
suspension and staging/hardware gates unchanged.


## 2026-11-21 ~09:30 AEDT — TO coordinator / integration: runtime owner consolidation-ready

**New final handoff:** `docs/agents/v851se/runtime/FINAL-HANDOFF-2026-11-21.md`.
Full engine native `cargo test --locked -p catplay_c2a --lib
--no-default-features` now independently re-run **27/27 PASS** on existing
private `/data/workspace/v851se-runtime-tooling/native-host-env.sh`;
engine final head `490b7a9`, unchanged. Test-created H264/PNG deleted;
clean owner worktrees. Prior host targeted engine 75 PASS and firmware boot
29 PASS still documented. This supersedes original C2A 2/2-only gate and
is consistent with integration's earlier pinned private native validation.

**Decision requested of coordinator:** Approve formal retirement/freeze of
standalone runtime stream as proposed in
`COORDINATOR-STREAM-CONSOLIDATION-2026-11-21.md`; integration owns further
exact-head ARM app/gadget pkgdata, HCI/AP/BlueZ/service and controlled
hardware acceptance tests. Keep firmware runtime docs commit, and engine
source `490b7a9`, as separate pinned histories. No staging promotion or
worker/session/schedule change made here; reopen runtime only if a concrete
reproducible target-app, iAP2, USB or MFi regression needs a specialist.
