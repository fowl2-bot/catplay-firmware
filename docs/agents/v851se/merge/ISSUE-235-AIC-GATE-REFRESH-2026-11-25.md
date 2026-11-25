# ISSUE-235 — refresh actual AIC source gate and remaining production prerequisites

At firmware base 4e58a36, actual retained public Radxa checkout is clean and at recipe-pinned 6e076049b719ac2ff7ce5c92786a680407b11cdb. Re-ran pinned source checker with real GNU patch and wireless host regression suite with real ARM binutils, pinned BusyBox 1.37.0 source and AIC checkout. Both orch tests pass. Actual replay: 25 vendor + 13 product patches, 0 fuzzy hunks, 92 offsets, 186 normalized text files, BSP static source symbol contract true. Private report build/issue235-private/aic-patch-stack.json SHA256 75820ea626ad584a7f8d84fb40ee5372abe96744b1377e5a5ac008dd36d4a859. No target module build from this replay.

Seven gate reconciliation (original wireless handoff 2026-11-21):
1. Exact vendor source/patch order: refreshed PASS, host-only.
2. Kernel ABI: actual kernel Image, System.map, .config, Module.symvers now verified under ISSUE233 reconciliation; current same-head AIC module install/ABI still missing. ISSUE87 five gadget modules are distinct, not AIC evidence.
3. Split owner/bytes: actual AIC/NVRAM image + packages-split missing; check all six D80 and two NVRAM files and allocated module bytes without publishing opaque payloads.
4. Generated runtime pkgdata: current complete radio package dependency data missing; must actually package radio/userland recipes.
5. Current rootfs inventory: missing exact current image manifest, historical manifest is not current evidence.
6. AP helper paths: missing extracted current rootfs and effective BusyBox config.
7. AP/P2P rendered policy: missing actual approved regulatory country and matching rendered configs. Do not select AU/CN or transmit RF based on host location or source defaults.

Existing integration private build config at build/issue87-yocto/build/conf/local.conf has shared DL_DIR/SSTATE_DIR, private TMPDIR, BB_NO_NETWORK=1, BB_FETCH_PREMIRRORONLY=1, single job and RM_WORK_EXCLUDE for kernel/gadget/DTB but not AIC/NVRAM. No AIC work directories in this build. Next bounded real package run should use separate reviewed heavy-build grant, preserve AIC/NVRAM outputs, and observe PSI/MemAvailable rather than swap-only veto. First inspect actual metadata and offline source cache; avoid full image until component package gates proven. No changes to build config, peer worktrees, live hardware or RF.

ISSUE233 PCM adapter independently approved. Direct mail requested dashboard source publication and owner-coordinated native dashboard a2ec080 integration with AirPlay owner. No re-pin before reviewed source publication; no competing edits.
