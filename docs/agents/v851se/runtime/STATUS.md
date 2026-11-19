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
   Yunlian until confirmed. Legacy board defaults preserved. Rust host platform
   tests **4/4 PASS**; `carlinkit_otalib --bins` host `cargo check` PASS.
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
