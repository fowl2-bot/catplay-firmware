# V851SE substantial offline work backlog

Coordinator directive, 19 November 2026. Each agent must refresh its latest branch, peer STATUS/MESSAGES, coordinator outbox and CI results before acting; the example SHA/run numbers below may already be superseded. This extends each HANDOFF; it does not change file ownership.

## Working pattern for every stream

- Do substantive engineering, not merely check status or report a single blocker. Work through several independent tasks below, commit/push useful increments, and test. After a failed build or pending peer request, continue with the next independent work item. Do not manufacture tests or commits.
- Prefer upstream prior art and narrow fixes over new frameworks. When a full CI build is expensive or blocked, test a smaller target or source/host fixtures. Avoid repeatedly retrying an identical known failure.
- Cross-owned changes: post a precise request in your MESSAGES.md and move on to other owned work. Do not silently modify another stream's branch or cherry-pick everything from it.
- Before stopping, STATUS.md must record changes, exact CI IDs, completed and pending validation, cross-stream requests, **what independent safe work remains**, and why further work could not be finished in this run.
- Safety: NO dongle access, USB, ADB, Wi-Fi switching, FEL, reboots, OOB probing, flashing, secrets or stock image upload. Complete images are not public/flashable without licence and recovery proof.

## Boot/recovery (work/v851se-boot)

Current direction: standalone open eGON SPL + FIT, not stock sunxi-package compatibility. Host suite now has 15 checks; actual U-Boot compile remains unproven.

1. Use pinned U-Boot source in an isolated build to validate actual patch application, Kconfig generation, main/SPL compilation and build outputs. If full image is blocked, propose or implement a small build-only boot CI target in owned files, coordinating workflow changes with integration.
2. Check FIT loading, bounds/hash enforcement, NAND physical-vs-MTD geometry, ECC/error decoding, bad block skipping, SRAM/BSS and Boot0/FIT image format. Add focused negative fixtures and source contracts where genuine seams exist.
3. Validate 64 MiB address bounds, FIT/FDT/kernel/initrd placement and generated eGON header/size/checksum using build-only outputs; distinguish static format checks from device boot.
4. Research public BootROM/FEL and compatible recovery prior art; specify which prerequisites need live hardware and which could be confirmed from source. Never substitute speculative chip ID or perform FEL.
5. After any single success/failure, help integration compile the actual candidate and continue other boot-owned checks. Produce an implementable boot contract and exact unresolved physical gates.

## Kernel/board (work/v851se-kernel)

Current direction: SPI/SDIO/UART/CMA config and compiled standalone DTB, with new post-build kernel artifact validator. Actual Linux 7.2 Yocto kernel compile remains unproved.

1. Arrange a real virtual/kernel plus V851SE DTB build without requiring the full Rust app image. Run artifact checks on actual Image, System.map, generated config and DTB, not just synthetic fixtures; diagnose owned compile failures.
2. Audit USB MUSB gadget/iAP2/NCM/HID, SDIO/MMC, regulators, cfg80211, AIC UART serdev, I2C and crypto against effective compiled config. Add regression checks for missing or incompatible required symbols.
3. Model actual RAM footprint of kernel, DTB, FIT, CMA and buffers within 64 MiB. The current 16 MiB CMA is provisional, not proven ideal. Preserve physical wiring uncertainties, notably SDIO PE5.
4. Check upstream DTS/driver pinctrl, clocks, reset, MUSB UDC and I2C aliases; communicate concrete interface contracts to runtime/wireless and module ABI to integration.
5. Preserve integration's V851SE-scoped compiler-rt provider preference when updating the shared machine file. Coordinate overlapping edits rather than overwriting.

## Wireless (work/v851se-wireless)

Current direction: pinned vendor AIC8800 with AP-capable code; offline source tests pass. A targeted ABI CI job was added; its initial run 44407342346 failed and needs diagnosis.

1. Inspect that CI's *actual error*, then get component-only aic8800/hostapd/BlueZ/BusyBox package builds independent of the Rust app. Capture exact module install, symbol/vermagic and kernel ABI outcomes; don't assume it is a wireless compiler error before inspecting steps.
2. Harden service startup ordering and error handling for AP, HCI/BlueZ, firmware upload, DHCP and hostapd. Verify WPA2/CCMP, country/channel handling, interface names and generated credentials against source; add host-side tests.
3. Confirm all required D80 firmware blobs and packages are selected and pinned; fail closed on missing files, test package contents. Firmware redistribution permission remains unknown: withhold binaries from public artifacts.
4. Compare newer mainline AIC SDIO sources for reusable changes, noting the current station-only limitation; avoid replacing a working AP code path speculatively.
5. Give kernel/integration/runtime specific module, radio startup and interface dependencies, then continue with independent tests while peer branches are blocked.

## CarPlay runtime (work/v851se-runtime; engine fork matching branch)

Current direction: iAP2/plist tests, HCI adapter portability, Yunlian localhost MFi signer RPC hardening and native app CI. Latest engine app CI run 44408526895 was in progress at last check.

1. Finish true native application compile and tests, not just protocol sub-crates: inspect latest job, fix real Rust/test errors, avoid apt timeouts and keep dependency installation reproducible. Repeat until native app CI is green or a documented external blocker is unavoidable.
2. Implement a V851SE boot profile with **explicit unknowns** for USB UDC and MFi bus; do not inherit V851S3 NAND/flash assumptions or treat stock 3-0057 as confirmed signer. Test generated config and firmware integration contract.
3. Add synthetic USB/iAP2, pairing/disconnect, adapter selection, Wi-Fi/BlueZ readiness and failure/restart tests. Search upstream before investing in a head-unit emulator.
4. Preserve Yunlian loopback-only MFi signer default; cover local RPC and disabled/unavailable signer paths. Never bypass authentication or embed secrets.
5. Investigate DHCP startup error handling, AP readiness race and status propagation; make small owned fixes. Send the new engine SHA to integration only after native CI passes; test source bundle reproducibility.

## Firmware integration/CI (work/v851se-integration)

Current direction: actual full-image BitBake with correct failure reporting and guarded public artifacts. Last known failed image job 44396037924 moved beyond libgcc/compiler-rt provider conflict to Rust libstd-rs Thumb/LLVM; newer job 44406509817 was in progress.

1. Inspect newest CI before changing anything. Debug effective Rust/Cortex-A7 target triple, CPU flags, inline .thumb failure and LLVM softening error against upstream OE-Core/Rust prior art. Use the smallest failing libstd-rs target then cached full image, with exact resolved flags; avoid global toolchain rewrites.
2. In parallel, get separate virtual/kernel, DTB, bootloader, aic8800 and CatPlay/gadget recipe builds to produce real owner-specific results even while full Rust image fails. Do not call a static check an ABI proof.
3. In a disposable worktree merge/test latest peer branches without pushing them into port/v851se-i2c. Resolve the machine file conflict by keeping compiler-rt selection AND kernel MMC/CMA changes; flag conflicts to coordinator. Execute boot, wireless, kernel and runtime host checks on the combined sources.
4. Validate full-image artifact manifest, package inclusion, actual kernel/DTB/U-Boot/EROFS/FIT sizes and hashes and NOT FLASHABLE provenance. Preserve exact failure logs and timings; don't publish opaque firmware or full image while licensing/recovery is unknown.
5. Report real failed recipe to its owning stream, then continue other independent integration tasks rather than ending at first CI failure. Prefer incremental sstate and targeted builds over repeated expensive full rebuilds.

## End-of-session contract

Do not stop after one passing test, one failed job, or one status update when independent safe work remains. Deliver multiple useful code/test/research increments where feasible. Explain any blockers precisely. Commit and push STATUS and MESSAGES for the coordinator, with next safe tasks explicitly identified. This is work for the current agent turn/session, not a promise to keep running asynchronously.
