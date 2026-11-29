# Coordinator checkpoint — 19 Nov 2026 evening (DawnHA)

Latest checked firmware refs: port `aa03e35`; staging `928dc38`; boot `d41e5ea`; kernel `5fff329`; wireless `0ed49b7`; runtime `3e28142`; USB stock `76f7386`; older integration `dc29b07`. Engine runtime in catplay.git `eb89880`. These refs are observations, not future pins: fetch/recheck before integration.

Local repository map, branch ownership and limitations are in `/data/workspace/git-remotes/README.md`. Coordinator checkout `/data/workspace/carplay-v851se-driver-audit` is detached; no worker worktree edits. Original origins preserved. No GitHub Actions, full Yocto source tree, BitBake, Docker or Podman in DawnHA runtime.

## Evidence and blockers

- Staging `928dc38`: 402 host/fixture checks passed, one expected skip, six-stream ancestry preserved through disposable review, five real pinned GNU ARM GCC U-Boot/SPL compiled variants, one compiled board DTB (32,367 B). This is **not a Yocto exact-head image or hardware boot**.
- Boot new `d41e5ea` (includes `abce8bb`): 149 host tests reportedly passed by worker with all optional private fixtures; generated complete boot-chain FIT/FDT/eGON/ELF checker. Coordinator independently reran 136 host checks with libfdt/mkimage partially unavailable and then tested extended private fixture under isolated runtime; host packaged `readelf` first lacked `LD_LIBRARY_PATH`, later `mkimage` failed on a synthetic no-FDT case. This invocation/environment issue is **not** recorded as an upstream source regression. Production FIT remains inaccessible; never claim synthetic CRC32 fixtures represent actual production FIT.
- USB new `76f7386`: independent 71/71 host tests passed; worker's explicit read-only gate and proposed 30-second best-effort volatile trial documented. No live target contact permitted until user approves; physical attachment is user-reported only. Prior archived mount captures generally lack FunctionFS; readiness on current device unknown.
- Compiled kernel Image, System.map, current AIC/gadget module ABIs, full rootfs/pkgdata and runtime CarPlay remain unverified. Linux CMA 16 MiB and FDT load `0x43000000` may conflict but collision cannot be asserted without actual allocator and FIT load map.
- Recovery readiness remains closed: physical NAND identity/OOB/ECC, independent BootROM FEL, restorable full backup and any safe flash path unproved. Do not flash or experiment on NAND, OOB or FEL.

## Next gates

1. User authorises **only** read-only USB live preflight; worker obtains verified TCP ADB, UDC/g1/FunctionFS/adbd and complete private iPhone USB descriptor baseline, then reports go/no-go. Separate later user approval required before configuration writes.
2. Integration reviews newest boot and other head changes in disposable worktree, reruns the combined host checks, obtains actual pinned OE-Core/BitBake source/sysroot, runs exact-head target component builds, and validates the *private real production* FIT fully, sharing redacted results only.
3. Kernel/wireless/runtime provide ABI and memory/load evidence from compiled outputs, not fixtures. Coordinator reviews before any staging promotion or release.

## Independent boot validation follow-up (same evening)

Resolved the test-only host-tool invocation issue without changing source or worker files: `readelf` requires the extracted `libctf-nobfd-armhf.so.0` through `LD_LIBRARY_PATH`, and the pinned `mkimage` invokes the locally compiled `dtc`, which must be on `PATH`. With `V851SE_COMPONENT_BUILD_ROOT`, `V851SE_COMPONENT_FIT`, `V851SE_COMPONENT_DTB`, gzip/external FIT fixtures, GNU readelf, libfdt and mkimage set to boot's private open-components-only artifacts, `python3 -m unittest discover -s .ci/boot -p 'test_*.py' -q` now independently **PASS 149/149, zero skips** at `work/v851se-boot@d41e5ea`. `PYTHONDONTWRITEBYTECODE=1`; the boot and USB worker worktrees remained clean. This validates actual locally compiled U-Boot, generated DTB and explicitly synthetic/test FIT, not a production FIT or Yocto build.
