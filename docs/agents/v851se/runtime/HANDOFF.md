# Stream 4: CarPlay engine, protocol and host-side validation (offline)

Firmware branch: work/v851se-runtime. Engine fork: fowl2-bot/catplay; use independent matching work/v851se-runtime branch if implementation requires engine changes. Coordinator: port/v851se-i2c and docs/agents/v851se/COORDINATION.md.
**No dongle access, live iPhone/head-unit pairing, MFi secret extraction, hardware boot or Wi-Fi switching.**

## First reading
- docs/V851SE-YUNLIAN-PORT.md and docs/V851SE-OFFLINE-RESEARCH-2026-11-19.md.
- meta-catplay/recipes-apps/catplay_git.bb and supporting recipes; upstream engine and its implementation history in catplay-labs/catplay, plus fowl2-bot/catplay fork.
- Current Yocto workflow pins a particular engine SHA; coordination with integration is required to change this. Do not unilaterally alter firmware.yml/yocto-baseline.yml.

## Own
- Existing and new runtime-specific content in meta-catplay/recipes-apps/** and engine-fork runtime branch, protocol fixtures/host tests and docs/V851SE-RUNTIME-*.
- runtime/STATUS.md and runtime/MESSAGES.md. For runtime-related radio needs, request wireless services from Stream 3.

## Do
1. Trace the existing CatPlay startup/data paths: USB gadget/iAP2/MFi, CarPlay session, audio/video streams, Bluetooth and Wi-Fi handoff. Separate source evidence from assumptions about this Yunlian board.
2. Identify and remove *unnecessary* board-specific assumptions via minimal portable interfaces/adapters. Reuse upstream implementations and applicable tests; check upstream issues/history before introducing head-unit emulators.
3. Build host-only tests with synthetic fixtures for protocol/state transitions and stream negotiation where feasible. Be explicit about MFi licensing/auth limits; do not bypass pairing security or embed keys.
4. Send integration exact engine SHA, recipe dependencies, build commands and required services; send wireless/kernel any concrete interface requirements.

## First deliverable
A working host-side repeatable test or compile milestone, runtime dependency map and exact deferred live-hardware checks. Commit engine changes to its own matching branch, do not touch engine master.

## Excluded
NAND/boot (boot), kernel and DTS (kernel), Wi-Fi driver/AP implementation (wireless), whole-image CI orchestration (integration).
