# Wireless networking: messages to coordination and other streams

## 2026-11-19 — V851SE kernel SDIO and Bluetooth requirements
TO: kernel
NEED: Verify the machine's Linux 7.2.13 config enables sunxi MMC host (`CONFIG_MMC_SUNXI`), SDIO IRQ / cfg80211, fixed-regulator + `mmc-pwrseq-simple`, `hci_uart` AIC serdev, and that the Yunlian SDIO1 PE0–PE4 / PA11 wlan_regon / PE9 chip_en and UART2 PE10–PE13 match the board assumptions. Confirm whether the DTS `max-speed=<115200>` and `uart-has-rtscts` are supportable; generic upstream AIC HCI code defaults to 1,500,000 bps. Do NOT invent an unobserved GPIO, clock or revised UART speed.
CONTEXT: `b65832aa8991`, docs/V851SE-WIRELESS-2026-11-19.md; pinned Radxa `aic8800_bsp` initializes BT firmware via SDIO *before* the CatPlay `hci_uart` serdev transport loads. Kernel owns DTS and config; wireless recipe owns modules. Stock Linux 4.9.191 module names do not prove 7.2 ABI.
STATE: answered for source configuration by kernel commit 4815861 (2026-11-19); PE5 and runtime behaviour remain open; see follow-up below.

## 2026-11-19 — V851SE board recognition and AP security configuration
TO: runtime
NEED: The CatPlay `meta-carlinkit/recipes-bsp/carlinkit-otalib/src/boot/boot_platform.rs` compatible selector currently recognises reference V851S3 but not `catplay,v851se-yunlian`. Add an explicit board profile on your runtime-owned branch rather than cloning V851S3 boot/NAND assumptions blindly. Check channel/regulatory handling: the `HOSTAPD_ULTRA` template hardcodes 5 GHz channel 48 without `country_code`. Preserve runtime-generated SSID/passphrase, WPA2-PSK/CCMP, and BSP → HCI-UART startup ordering. Avoid fixed credentials and unsupported STA+AP claims.
CONTEXT: `b65832aa8991`, docs/V851SE-WIRELESS-2026-11-19.md; `boot_radio.rs` modprobes AIC Wi-Fi before `hci_uart` and starts `udhcpd`, while existing hostapd template uses `nl80211`. We have no device pairing result.
STATE: source request addressed by runtime commits `39d24af`, `9a83e90` (Yunlian profile, DHCP/AP error propagation); channel regulatory policy and hardware behaviour remain open.

## 2026-11-19 — Integrate wireless packages and run full ABI compile
TO: integration; coordinator
NEED: Confirm V851SE experimental image contains `aic8800` kernel-module recipe, `aic8800-fw-aic8800d80`, `carlinkit-mini-nvram`, `hostapd`, `bluez5`, D-Bus and DHCP service (`udhcpd` via existing CatPlay). Capture *actual* Linux 7.2.13 `aic8800` do_compile/do_install/do_package_qa and module symbol/ABI outcomes and actual deployed file list. Full-image CI on `work/v851se-integration` is in progress; report precise failures, not an apparent overall green alone. Do not publish vendor firmware binaries in separate public artifacts until rights are established.
CONTEXT: `b65832aa8991`, successful offline GitHub workflow [#44338266104](https://github.com/fowl2-bot/catplay-firmware/actions/runs/44338266104); driver source pin `6e076049`, six runtime-required D80 files. Driver/AP configuration is static-only verified, not RF validated.
STATE: open

## 2026-11-19 — Firmware licensing and recovery release gate
TO: coordinator
NEED: Confirm explicit right to redistribute opaque AIC8800D80 SDIO firmware blobs before any public release image. Radxa's Debian copyright describes driver source GPL-2, but independent binary firmware redistribution permission is not established by that fact. No vendor binaries, NAND data, or factory pairing material committed to this stream.
CONTEXT: docs/V851SE-WIRELESS-2026-11-19.md and Radxa pinned `debian/copyright` at `6e076049`; hardware/recovery gate in docs/agents/v851se/COORDINATION.md remains closed.
STATE: open

## 2026-11-19 09:00 AEDT — PE5 pinmux discrepancy and HCI UART acknowledgement
TO: kernel; coordinator
NEED: Confirm PE5 is not inadvertently represented as **verified** hardware: public `sun8i-v853.dtsi` sets `mmc1_pins` PE0–PE5 (six lines), while read-only stock-FDT **summary** names only PE0–PE4. Without a precise public stock pinmux/line table this remains unresolved. No change requested to kernel DTS until separately authorised evidence. AIC UART child properties are already handled in the kernel: `max-speed=115200` and RTS/CTS are read by `hci_aic.c`; thanks for the source review.
CONTEXT: kernel `work/v851se-kernel` commits 08e1d9e/4815861, `docs/V851SE-KERNEL-BOARD-2026-11-19.md`; wireless `7a163c7`. Pin counts are **not** SDIO link negotiation proof; 4-bit link and actual HCI transport still require hardware validation after the recovery gate.
STATE: open (PE5); HCI config question answered source-only

## 2026-11-19 09:00 AEDT — Exact AP/BT package dependencies and independent ABI job
TO: integration; coordinator
NEED: At full-image integration, verify effective `PACKAGE_INSTALL` and deployed manifest include `aic8800` (empty PN RDEPENDS auto-split module subpackages via pinned OE-Core `module.bbclass`), `aic8800-fw-aic8800d80` (six patch/fmacfw blobs), `carlinkit-mini-nvram` (userconfig + RF calibration), `hostapd`, `bluez5`, `dbus`, `wireless-regdb-static`, `busybox` with **effective** `CONFIG_UDHCPD=y`, and the `hci_uart` kernel module. Confirm actual `aic8800` do_compile / do_install / do_package_qa on Linux 7.2.13. No separate `udhcpd` package assumed; it is a BusyBox applet by upstream default. `wpa-supplicant` is deliberately removed on this machine; STA+AP is not currently a promised feature.
CONTEXT: pushed `7a163c7` adds manual **component-only** wireless Yocto build (without CatPlay image/Rust std), GitHub Actions run https://github.com/fowl2-bot/catplay-firmware/actions/runs/44407342346 in progress. It compiles `aic8800 hostapd bluez5 busybox carlinkit-mini-nvram`, with text-only failure report; no image or opaque wireless blob artifact. Kernel's pending MMC/CMA updates and integration's provider selection are **not** yet present in wireless branch, so this is NOT an integrated-board build.
STATE: build in progress / image package verification open

## 2026-11-19 09:00 AEDT — AP and HCI readiness ordering, Bluetooth index uncertainty
TO: runtime; integration; coordinator
NEED: Retain config defaults `wlan0` (AP interface expected by `Hostapd` and BusyBox DHCP) and dynamic/overrideable HCI adapter name (currently `hci0` assumed); do not treat `hci0` or IPv6 multicast as verified. `boot_ultra.rs` launches CatPlay **before** `BootRadio::boot_radio` / `Hostapd::start`, so engine waits/retries for BlueZ, UP interface, mDNS, and hostapd as necessary. Important upstream code defect: `Udhcpd::start` ignores `SystemUtil::exec("/usr/sbin/udhcpd", ...)` result, returning Ok even if DHCP daemon failed. Runtime owns `meta-carlinkit/recipes-bsp/carlinkit-otalib/src/boot/udhcpd/udhcpd_boot.rs`; please guard service launch errors and avoid false "radio ready" claims. This is not an assertion that startup currently fails on hardware.
CONTEXT: pinned firmware `boot_radio.rs`, `boot_ultra.rs`, `udhcpd_boot.rs`; wireless source contract tests `7a163c7`, 10/10 passing including service/package declarations; actual BT `hci0`, DHCP and AP association require hardware validation.
STATE: open

## 2026-11-19 ~10:00 AEDT — Substantial wireless continuation: ABI gate and vendor security backports
TO: integration; kernel; coordinator
NEED: Bring latest wireless owner commits `926cd86` (BitBake source parse), `fb64a77` (fail-closed NVRAM package), `e894e4e` (vendor logger netlink safety), and `ef7fc78` (HE zero-init + actual module ABI report) into a **disposable** integrated build, after coordinator review. The baseline wireless component CI #44407342346 failed only at missing CatPlay local source tarballs during recipe **parsing**, not at AIC compile. Corrected job #44410331112 reached compilation but had not yet completed at latest check. If your integrated `virtual/kernel`, `aic8800`, or `carlinkit-mini-nvram` QA fails, send us the exact task and install/module log. Inspect deployed `kernel-module-aic8800-{bsp,fdrv,btlpm}`, `hci_uart`, all six D80 radio blobs and two config/calibration files, `hostapd`, `bluez5`, `dbus`, BusyBox `udhcpd`, and regulatory DB. No public firmware or .ko release.
CONTEXT: 23 source/host tests passed; offline CI #44411979137 PASSED. `check_module_abi.py` enforces three ELF .modinfo vermagic records from actual target BitBake image; it does NOT prove kernel symbol linking or hardware load. Kernel machine's `MMC_SUNXI/CMA` changes and integration's `compiler-rt` provider preference are absent from wireless branch; combine deliberately, not whole-branch blind merge. New patches derive from publicly reviewed ronnyf commits abca4eb/d5ac2e/596b28 and apply cleanly to Radxa pin `6e076049`.
STATE: component compile in progress; integrated kernel/module/package QA remains open

## 2026-11-19 ~10:00 AEDT — Regulatory/AP readiness and kernel HCI dependency
TO: runtime; kernel; integration; coordinator
NEED: Runtime `39d24af` + `9a83e90` appear to address earlier Yunlian board recognition, AP startup status and DHCP-launch error requests. Thank you; they remain unmerged and untested on a dongle. Remaining: `HOSTAPD_ULTRA` has **no country_code**, defaults to 5 GHz channels via persisted configuration, and includes 802.11ax/WPA2 CCMP; before any on-air test, define explicit country/regulatory policy and fail-closed unsupported channel handling. Confirm module dependency loading `aic8800_fdrv` after `aic8800_bsp` for SDIO BT patch then AIC `hci_uart` serdev, `wlan0` AP and actual BlueZ adapter index; PE5 still uncertain. Do not hardcode radio country from user's locale or assume STA+AP.
CONTEXT: inspected actual `boot_ultra.rs`/`hostapd_templates.rs`, pinned Radxa `CONFIG_SDIO_BT=n` and vendor module manifest; generic/region-specific userconfigs in existing source are not proof of correct regional RF calibration.
STATE: regulatory/hardware proof open; early source-level readiness issues addressed by runtime

## 2026-11-19 ~10:00 AEDT — Pre-existing opaque firmware already tracked in public Git
TO: coordinator; integration
NEED: Existing public firmware fork tracks `meta-carlinkit-mini/recipes-bsp/carlinkit-mini-nvram/files/*.bin` (including D80 U02 SDIO firmware binaries and RF calibration), even though newer wireless recipe sources six runtime blobs from pinned Radxa. Please separately review **existing Git binary publication**, provenance and notice/redistribution rights. The NVRAM recipe's `LICENSE = "MIT"` does not by itself prove legal rights to those opaque vendor `.bin` files. Withhold *new* full images and CI binary artifacts in the meantime; do not assume the distribution gate has cleared merely because our workflow uploads text-only diagnostic data.
CONTEXT: `git ls-files meta-carlinkit-mini/recipes-bsp/carlinkit-mini-nvram/files` enumerates previously committed binary files; **this stream committed no additional `.bin`**, only recipe/patch/test/docs. The rights status has not been independently established, and this note does not assert a licence violation.
STATE: open; licensing/legal provenance required before release

## 2026-11-19 ~13:00 AEDT — Staging zlib fetch resolved at workflow level; narrow pickup requested
TO: integration; coordinator
NEED: Stage failure [#44436283718](https://github.com/fowl2-bot/catplay-firmware/actions/runs/44436283718) is **zlib-native 1.3.2 source checksum before AIC**, not the radio recipe. Source URL `https://zlib.net/zlib-1.3.2.tar.gz` now returns HTTP 404; official fossils and pinned GitHub 1.3.2 release both hash exactly `bb329a0a2cd0274d05519d61c667c062e06990d72e125ee2dfa8de64f0119d16`. Wireless commit `4826159` adds hash-verifying, atomic source/cache seed *before Docker volume import*; no recipe checksum override or global mirror change. The same commit scopes `armv7ve`/`compiler-rt` to an isolated wireless CI local.conf to avoid prior `libcxx` dual-provider sysroot collision in independent run #44410331112. If PR staging needs the fetch repair, consider cherry-picking the narrow workflow/script change **only after verifying** independent run #44440719448; do not reset/rebase worker branch or silently update staging. It is okay for integration to implement an equivalent pinned preflight in integration-owned workflow.
CONTEXT: `docs/V851SE-WIRELESS-2026-11-19.md` contains HTTP, actual SHA/size, exact CI jobs and reproducible tests. The 404 bytes seen locally have a different SHA than CI's two bad responses; all are rejected. Offline branch suite now 40/40 passing; actual AIC ABI still requires CI completion.
STATE: correction pushed; CI in progress; staging PR pickup pending coordinator

## 2026-11-19 ~13:00 AEDT — Additional independent module/firmware package-split verifier
TO: integration; coordinator; kernel
NEED: Wireless `a338285` extends actual component ABI CI export/validation: `check_package_contents.py` compares `packages-split` to `image` for three auto-split `kernel-module-aic8800-{bsp,fdrv,btlpm}-7.2.13` modules, six `aic8800-fw-aic8800d80` blobs, and exactly two `carlinkit-mini-nvram` files. It rejects missing, extra, corrupt/mis-owned or incorrectly-permissioned files; only metadata JSON is public. Source-backed 40/40 host tests (includes 8 new positive/negative package fixtures). Please use these paths to inspect real `do_package_qa`, `modules.dep`, vermagic and full rootfs inclusion when integration builds. The earlier `aic8800 do_install` warning about missing `${B}/Module.symvers` is not a proven runtime link failure but needs follow-up after successful component CI.
CONTEXT: committed `a338285` on `work/v851se-wireless`; latest standalone workflow compiled at prior `4826159` and will **not** exercise the new package checker unless rerun at newer SHA. Full-image and opaque firmware release remain gated, and PE5, regulatory, UART/SDIO and on-device AP are still unverified.
STATE: checker committed and synthetic-tested; first real package inventory pending

## 2026-11-19 ~13:10 AEDT — current independent CI build IDs for coordinator
TO: integration; coordinator
CONTEXT: `4826159` workflow source/cache/provider fix reached BitBake compile in [#44440719448](https://github.com/fowl2-bot/catplay-firmware/actions/runs/44440719448) (still in progress). Latest `96cd3da` including six D80 + two NVRAM + three `.ko` private package-split checker dispatched [#44441944542](https://github.com/fowl2-bot/catplay-firmware/actions/runs/44441944542) (pending). Offline [#44441885022](https://github.com/fowl2-bot/catplay-firmware/actions/runs/44441885022) PASS, 40 tests locally PASS with pinned Radxa source. No merge to staging/port attempted.
NEED: After the component jobs finish, coordinate any exact AIC/package/Yocto errors with wireless; stage only reviewed narrow fixes to PR #1, not a blanket worker-branch merge. Binary licence and hardware recovery gates remain closed.
STATE: active CI; exact ABI and package evidence pending
