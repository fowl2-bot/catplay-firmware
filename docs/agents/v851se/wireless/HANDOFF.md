# Stream 3: Wi-Fi AP, Bluetooth and network stack (offline)

Branch: work/v851se-wireless. Coordinator: port/v851se-i2c and docs/agents/v851se/COORDINATION.md.
**No wireless dongle access, Wi-Fi switching, USB or device diagnostics.**

## First reading
- docs/V851SE-YUNLIAN-PORT.md and docs/V851SE-OFFLINE-RESEARCH-2026-11-19.md.
- Existing upstream CatPlay AIC8800 recipe: meta-carlinkit-mini/recipes-bsp/aic8800/aic8800_git.bb with pinned radxa-pkg source and patches.
- Existing radio connectivity recipes in meta-carplay/recipes-connectivity and meta-carplay/recipes-radio. Newer AIC8800D80 SDIO mainline submission supports station mode but not yet AP; do NOT assume it replaces a SoftAP driver.

## Own
- meta-carlinkit-mini/recipes-bsp/aic8800/**; meta-carplay/recipes-connectivity/{hostapd,wpa-supplicant,bluez5} files; new wireless-only build/tests.
- docs/V851SE-WIRELESS-*, wireless/STATUS.md and wireless/MESSAGES.md.
- Request any kernel SDIO, USB or GPIO changes from Stream 2, do not edit its DTS.

## Do
1. Compare pinned current vendor driver, new AIC8800 D80/D80N upstream candidates, firmware availability/licensing, and known Wi-Fi AP capabilities. Inspect real source and history before proposing a rewrite.
2. Establish a buildable V851SE Wi-Fi/Bluetooth driver+firmware **package**; verify module/kernel ABI assumptions and document legal redistribution limitations.
3. Identify AP mode, advertised security, hostapd, station coexistence and Bluetooth pairing stack gaps. Use host-only mocks/compilation to validate what is possible; do not claim RF success or iPhone pairing.
4. Send to kernel a concise list of missing kernel CONFIG/SDIO/power interfaces; send to integration required packages/services.

## First deliverable
Driver/AP compatibility matrix, at least one reproducible offline package/config test, and the exact requirements needed for functional SoftAP later.

## Excluded
Core CatPlay protocol (runtime), kernel board wiring (kernel), full image builds (integration), direct device tests, speculative MFi firmware.
