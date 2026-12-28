#991 r17 re-provision + signature-neutral jobs mechanism proof - TERMINAL RECEIPT: **STOPPED at the first missing private input (glib fix overlay patch); no pass started, no retry**

**Identity:** the MCP T3 binding in this launcher is `IDENTITY_CONFLICT (logical_hint_missing)`, so mutations were made through the Orch CLI with the ambient runtime identity `opencode:ses_d8b37622dffeG4UkaErl0pjTGu` (same Orch control plane, identity requirement met). No other identity was used or invented.
**Workspace/checkout:** ws-2267-yehcr3 / chk-2245-ndmzmd -> `/data/workspace/meta-orchestrator-state/worktrees/ws-2267-yehcr3/catplay-firmware` (fresh isolated Orch workspace created for this pass; ws-2202-ks3gmx and ws-2217-2j73ap were not entered or touched)
**Exact HEAD:** b50fcb5e60f7cb69534ec30e0bcebc86ec91902d (verified `git rev-parse HEAD`, clean checkout)
**New private scratch (outside /tmp/opencode):** `/data/workspace/991-r17-scratch.82e10039` - on /data (the 235 GiB device backing /), not exposed to the /tmp cleanup that deleted `/tmp/opencode/991-compile-ws2211` (cmt 4000). Size at receipt: 3.4 GiB total (catplay-src clone 3.3 GiB, shim-extract 117 MiB, bundles 6.5 MiB).

## Input verification (COO 4016 step 1, in the stated order)
| # | Input | Expected | Result |
| - | ----- | -------- | ------ |
| 1 | `0001-meson-require-strlcpy-declaration.patch` | sha256 `4bc47b0152a34c2554f64b7538d25230ccc4416b161c4561fff40f0968d1133a` | **MISSING - FIRST MISSING INPUT** |
| 2 | `glib-2.0_%.bbappend` (fix overlay) | sha256 `d2564bc1966bfce7a2788b64a7e2401b81e5bc177d0e6c8541c390a99b462700` | **MISSING - NEXT** |
| 3 | libstdc++ shim | sha256 `6e764bb02380605da25436e371408945a9b383e747d1f1ae35d98a5cc092eb4b` | **VERIFIED** |
| 4 | `catplay.tar.gz` | sha256 `a4dfba6fac62875af85ef41274aaa951c88876ffb81727ea784c5d2c001135e9`, 6,732,762 B | **VERIFIED** |
| 5 | `catplay-g-iphone.tar.gz` | sha256 `1879c0cdd7eef206dae76fd2c91a65d5e433f68265c709077a79b7a09e7568d4`, 67,503 B | **VERIFIED** |

Provenance of the verified inputs (no fetch/network):
- **shim:** extracted from the local DL uninative tarball `/media/dawnha_storage/@archive/yocto-live-cache/downloads/uninative/2b63a078c26535e0786e87f81ae69509df30f4dce40693004c527bd5e4ab2b85/x86_64-nativesdk-libc-5.1.tar.xz` -> `x86_64-linux/usr/lib/libstdc++.so.6.0.34`; hash matches the 3992/4000 receipt exactly.
- **bundles:** regenerated offline from the local hub `/data/workspace/git-remotes/catplay.git` at the pinned runtime commit `0a5c94ffa23afef144a65c493cdbbe4d010aa315` (`meta-catplay/recipes-apps/reviewed-source-pin.json`) with `meta-catplay/scripts/create-src-bundle.sh --commit ... --output-dir ...`; script per-blob verification 1608 + 38 committed entries; hashes and sizes match the pin and the 3992/4000 receipts exactly.

Re-provision sources inspected for DL/SSTATE (provenance recorded, nothing fetched):
- DL: `/media/dawnha_storage/@archive/yocto-live-cache/downloads` (shared local mirror; uninative tarball verified above).
- SSTATE: `/media/dawnha_storage/@archive/ssd-offload-20261209/yocto-sstate-cache` (2.2 GiB, archived 2026-12-09 - a valid local source, but it predates the r15/r16 1012-1030 stamp state, which was private and is gone with the cmt 4000 deletion).
- Build/toolchain for a parse-only run exists offline at `/data/workspace/v851se-pinned-yocto-build-20261120` (private apt sysroot + hosttools) and `/data/workspace/v851se-pinned-yocto-sources-20261120`.

Why the two fix inputs are reported missing (searched, not assumed):
- Name search across `/tmp`, `/data/workspace`, `/media/dawnha_storage`, `/data/home`, `/opt`, `/srv`, `/var/tmp`: no matching patch; every `glib-2.0*.bbappend` found hashes to `67ff11c8e00437bf69da5b1669f5da7c8d06870e3fd61862b9287499ad9b683b` (repo version) or `51b983d61f09c8e3aaeb1808f6b5b2228271af52926f2ca69917f4e4b813fa70` (meta-clang trial) - neither is `d2564bc1...`.
- `catplay-firmware.git` hub: no blob for either file in any ref (branches and the 174 `refs/orch/prs/*` refs); 1037 unreachable objects were also scanned - no strlcpy/glib-2.0 fix blob.
- The recorded copies existed only in the deleted `/tmp/opencode/991-compile-ws2211/fix-r8-glib/` (cmt 3907/3924/3925); the external deletion (cmt 4000) removed that whole tree. Nothing was fabricated and nothing was taken from other-owned workspaces.

## Gate snapshot at declaration (2026-12-14T14:14:00Z) - recorded; pass not started
- MemAvailable = 4,999,836 kB (4.77 GiB) -> >= 4 GiB PASS
- PSI memory full avg10 = 0.00 -> < 1.0 PASS
- / free = 98,866,708 KiB (94.29 GiB) -> >= 38 GiB PASS
- Private scratch now = 3,482,052 KiB; declared peak 30 GiB (31,457,280 KiB) per cmt 3825; effective cap = min(31,457,280, scratch_now + free_now - 33,554,432) = 31,457,280 KiB
- Diskmon floors recorded verbatim (STOPTASKS 35G / HALT 30G); no build ran, so diskmon never armed.

## Not executed (COO 4016 stop rule)
- No BitBake invocation at all: no parse, no `-e`, no `-S`/sigdata dump, no do_compile/do_install, no image/rootfs/FIT, no fetch, no relocation, no retry.
- No jobs mechanism was applied or hashed; no global `export CARGO_BUILD_JOBS` was used anywhere.
- No heavy-build lease was acquired because no heavy work started (nothing to release; no concurrent build/GC apply).
- r18 sizing is **not recommended from this receipt** (mechanism unproven). Informational only: the r16 cold rate 360 tasks/100 min over the 1187-task graph implies ~330 min at jobs=1 if that rate held; a stamps=0 effective cap would be min(declared peak, scratch0 + free0 - 33,554,432) KiB and must be recomputed after the missing inputs are restored and the mechanism is proven.

## Next
Restore the two private fix inputs (`4bc47b01...` patch, `d2564bc1...` bbappend) from the owning thread/scratch or re-authorize authoring them, then re-dispatch r17. Next missing input after the patch: the bbappend.

**Cleanup:** ws-2267-yehcr3 dropped after this receipt; the new scratch `/data/workspace/991-r17-scratch.82e10039` is kept for the next attempt. No hardware, flash, release, secrets or GitHub Actions; holds preserved.
