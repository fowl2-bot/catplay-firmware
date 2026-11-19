# Coordinator decision — stock V851SE temporary USB ADB experiment

Date: 2026-11-19 AEDT
Owner: work/v851se-stock-usb-debug
Context: Stock Yunlian Linux 4.9.191, not the new CatPlay kernel.

## Decision / risk posture

The goal is a convenient USB debug shell **without losing Wi-Fi ADB**, not bootloader recovery. A volatile configfs USB gadget switch is materially lower risk than NAND flashing, OOB probing or changing Boot0. It may interrupt iPhone USB emulation and stop enumeration; a manual power cycle is an acceptable practical fallback when the hardware is connected again, because ordinary stock boot scripts should reconstruct the gadget. This expectation is **not a guaranteed recovery path**: the old 4.9 configfs binding bug and stock adbd's possible autonomous UDC claim could cause unexpected runtime behavior. A failure should not be mistaken for a permanently bricked device.

Do **not** add a heavy, unproven recovery framework as a prerequisite solely for a volatile USB mode test. Prefer simple, bounded controls with an easy manual power-cycle fallback. Do not equate this with proving firmware/NAND recovery; that safety gate stays closed.

## USB research stream — next work

1. Continue offline now: review the already prepared read-only target probe, strict descriptor baseline/compare, USB gadget ownership model, and an exact proposed short volatile test/rollback sequence. Identify whether the **same stock adbd** can maintain TCP ADB while USB is reconfigured without killing/restarting it. Avoid unnecessary bespoke tooling and tests.
2. Once **the user has attached the dongle and separately approved live access**, verify laptop Ethernet Internet + dongle Wi-Fi, stable TCP ADB, and capture *actual* read-only UDC, sunxi/UDC, g1/UDC, FunctionFS, process state and standard host USB descriptors. Compare them against known stock defaults. Do not infer live state from archived data.
3. Then **request distinct approval for a state-changing USB test**. If preflight is as expected, propose temporarily releasing the stock sunxi gadget and switching the sole verified UDC to FunctionFS USB ADB using only RAM/configfs. Maintain Wi-Fi ADB, avoid starting/killing another adbd without first proving transport behavior, and make any script fail closed on mismatched UDC/owner or unknown state.
4. Preferred result: USB ADB works, TCP ADB remains reachable and the stock iPhone USB gadget is restored afterwards. A short in-memory watchdog / bounded automatic revert is desirable **if demonstrably reliable**, but manual power-cycle recovery is acceptable if the USB runtime wedges. Compare complete USB descriptors after restoration, not just UDC bind status.
5. Record exact evidence, hazards and a concise go/no-go decision on the worker branch. Keep private captures out of Git. No persistent modifications, NAND/MTD/bootloader changes, FEL, firmware flash or unapproved physical tests.

**Current authorisation: research and offline preparation only.** The device is not attached; no current live-device access or USB reconfiguration is being requested or authorised by this message. The user will approve live preflight and later a state-changing experiment separately.

## Why this differs from the earlier position

The earlier plan required an independently proven recovery-grade watchdog before *any* USB gadget switch. The coordinator now accepts bounded operational risk and a manual power cycle for a strictly volatile USB experiment. This does **not** relax the separate bootloader/NAND recovery gate for booting custom firmware.

Report remaining substantive blockers, not an indefinite list of synthetic safeguards.
