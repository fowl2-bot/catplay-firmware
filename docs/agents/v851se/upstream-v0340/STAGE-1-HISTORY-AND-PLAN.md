# ISSUE-419 — Stage 1: ancestry repair and selective v0.34.0 integration plan

**Date:** 2026-11-30

**Scope:** Stage 1 only. No upstream firmware source was merged. No device, NAND, FEL, flash, production, or credential operation was performed.

## 1. Verified source identities

| Item | SHA-1 | Tree / relationship |
|---|---|---|
| Local `port/v851se-i2c` head before Stage 1 | `7117244fe85760e39a2887430f02900859c83996` | Tree `e42351cfd60e2183905da7b2ed6a8079414d525d`; parent `810a7b4194991e0963f5d4f0ab9c0a9c179658b2` |
| Upstream annotated `v0.34.0` tag object | `d43203cb5c87c8b4380b3c5c7e0812a713d1a172` | Peels to the release commit below |
| Upstream v0.34.0 release commit | `ea282e0c60f854494037942409755b2feb2bd3c0` | Tree `58da733c8116c9eb32f38b2c7d04d69543d66fb2`; parent `7e0913e903519a95dabab3c8a47baa293fcb3079` |
| Verified merge base | `d530128192fd4c602e340ff71ab432a93c0acffe` | Tree `1728f0030628a664a02763ebf2f579c69b1ad8d3`; common ancestor of local head and release |
| Original local port commit | `a0047b313424cd9507b79733265dbb9a638633c0` | Local ancestor; its direct parent is `d530128...`; it is **not** an ancestor of the upstream release |
| Missing local ancestor restored in Stage 1 | `d221f88f34300c7a109b9edd106c1ad074005f1b` | Tree `02533dafa6c86ec914be4028a615db66006210e7`; parent `1d6c76f1d9c5678cf63b3d7b207bc425d94a8197`; local ancestor, not an upstream-release ancestor |
| Former shallow boundary | `5b386a76b0dad962fee84680dab5419e7c7d39be` | Tree `675498523fdbaa184686b65ce38d9082f8940e23`; direct child of the restored `d221f88...` |

The upstream range `d530128..ea282e0` contains **64 commits**, **302 changed files**, and `+31896/-10143` lines. The complete local-vs-release tree comparison is much larger: **740 changed paths**, `+32301/-57914` lines. A mass merge is therefore not an acceptable implementation strategy.

Machine-readable details are in [evidence/stage1-history.json](evidence/stage1-history.json). The complete 64-commit inventory, with path areas and planned disposition, is in [evidence/upstream-v0.34.0-commits.md](evidence/upstream-v0.34.0-commits.md).

## 2. History repair executed

### 2.1 Initial failure

The Orch checkout was shallow. Its shared bare hub contained the shallow boundary `5b386a76...`, but the parent object `d221f88f...` was absent. The upstream tag/commit objects were also absent. Consequently:

- `git cat-file -t d221f88f...` failed;
- `git merge-base 7117244... ea282e0...` failed;
- `git fsck` reported a broken link from `5b386a76...` to `d221f88f...`.

This matched the ISSUE-407 evaluation: normal ancestry traversal was blocked by missing history, not by a source conflict.

### 2.2 Exact restoration commands

Only the public, non-sensitive upstream repository was used:

```sh
git fetch --no-tags --no-write-fetch-head \
  https://github.com/catplay-labs/catplay-firmware.git \
  d221f88f34300c7a109b9edd106c1ad074005f1b

git fetch --unshallow --no-tags --no-write-fetch-head \
  https://github.com/catplay-labs/catplay-firmware.git master

git fetch --no-tags --no-write-fetch-head \
  https://github.com/catplay-labs/catplay-firmware.git \
  refs/tags/v0.34.0
```

The first command restored the exact missing commit and its ancestors. The second removed the artificial shallow boundary after the required ancestry was available. The third restored the exact annotated tag object. `--no-write-fetch-head` avoided creating fetch-result refs; no remote or branch ref was added.

The unshallow operation deepened the **shared Orch bare object store** and removed its shallow boundary. This is backward-compatible object/history completion: no commit, tree, branch, protected ref, or working-tree source file changed.

For another shallow Orch hub, the canonical coordinator command is:

```sh
python3 tools/orch.py repo deepen catplay-firmware --unshallow
```

Then repeat the verification below before any integration stage.

### 2.3 Post-repair verification

- `git rev-parse --is-shallow-repository` → `false`.
- `git rev-parse d43203cb...^{commit}` → `ea282e0c60f854494037942409755b2feb2bd3c0`.
- `git merge-base 7117244... ea282e0...` → `d530128192fd4c602e340ff71ab432a93c0acffe`.
- `d530128...` is an ancestor of both local head and upstream release.
- `a0047b3...` is a local ancestor whose direct parent is `d530128...`.
- `d221f88...` is now a local ancestor; it remains correctly **not** an ancestor of the upstream release.
- `git replace -l` → empty.
- `git fsck --full --no-reflogs` → no broken links, errors, or fatal messages.

**No graft, replace ref, rebase, filter-branch, synthetic snapshot commit, or history rewrite was created.** Normal merge-base computation is restored, but no merge was executed.

### 2.4 ISSUE-407 conflict inventory and planned resolution

The prior explicit-base synthetic merge reported **12 conflicts**. They remain the conflict map for selective integration; none was resolved by a mass merge in Stage 1.

| Conflict | Count | Planned stage | Resolution rule |
|---|---:|---|---|
| `.ci/build-fw.py` content | 1 | S2 | Preserve the local zlib fetch-signature repair while adopting hashserv snapshots. |
| `boot_platform.rs`, `boot_ultra.rs` content | 2 | S6 | Defer all upstream hunks; these are never-touch local recovery/persist files. |
| `catplay_formatter.rs`, `main.rs`, `nostd/small_fd.rs` content | 3 | S5 | Split by hunk; preserve exact Yunlian fail-closed, persist, watchdog, and diagnostic behavior. |
| `meta-sunxi/recipes-bsp/u-boot/u-boot_%.bbappend` content | 1 | S6 | Defer; the local pinned source, 60-patch V851SE stack, and artifact identity remain authoritative. |
| Three local AIC patches in a directory upstream renamed | 3 | S3 | `git mv` the exact blobs to the common AIC directory and update references; prove blob SHA identity. |
| `v851se-yunlian.dts` in a directory upstream renamed | 1 | S4 | Preserve the DTS bytes and compiled DTB identity; retain a compatibility recipe/path until proven. |
| `v851s3-dtb_git.bb` modify/delete | 1 | S4 | Do not accept upstream deletion blindly; retain or replace it with an equivalent V851SE-compatible recipe after output comparison. |

## 3. Protected local NAND/recovery invariants

### 3.1 Byte-verified build artifacts

| Artifact | Logical source | Bytes | Required SHA-256 | Observed SHA-256 | Result |
|---|---|---:|---|---|---|
| Boot0 `gp2only` full-page image | `catplay-nand-bringup/phase3-flasher/out/boot0-gp2only-full-page.bin` | 1,048,576 | `2042dd93ae5e0be37d05902d010cf2f0cb51b50ea5632e914cbe27bdb2381819` | same | PASS |
| Production U-Boot firmware FIT | `catplay-nand-bringup/f35sqa001g-boot/out/uboot-proper-fit.itb` | 302,150 | `0a20eacf88bea68be0bdadb717fa90fba6c59c7f616c6561867eb02cb083112d` | same | PASS |
| NAND Linux FIT (`fit_a` source) | `catplay-nand-bringup/nand-image/out/stage-n1-nand-mtd.fit` | 8,608,496 | `e1364b40116909018c6687fdf86505ba05c614eb690864cabd2fb4738067aebb` | same | PASS |
| RAM-console U-Boot | `catplay-nand-bringup/uboot-ram-console/u-boot.bin` | 139,216 | `fc34d08699a2d6edf20ede57aed50555c4187427ec96b714a0927386cb84dade` | same | PASS |

The checksum file is [evidence/protected-artifacts.sha256](evidence/protected-artifacts.sha256).

`secure_storage` remains protected by the live/backup checksum:

```text
f5fb04aa5b882706b9309e885f19477261336ef76a150c3b4d3489dfac3953ec
```

Stage 1 did **not** open, copy, parse, or rehash private partition contents. The checksum is tied to `HANDOFF-LIVE.md:171`, `gp2-final-runtime.txt:14`, and `gp2-boot0-live.txt:4`. Boot0, U-Boot, and `secure_storage` remain read-only in the production image; `fit_b` and UBI were not touched by the verified Bluetooth-fix flash session.

### 3.2 Architecture invariants

The integration must preserve all of the following:

1. **Boot chain:** BootROM → `gp2only` Boot0/SPL → U-Boot proper firmware FIT → `fit_a` Linux FIT → diagnostic PID 1. No reference-board NAND offsets, `sunxi-package`, raw-image fallback, or guessed physical geometry may be imported.
2. **FIT safety:** V851SE remains FIT-only with mandatory non-ignored hashes, fail-closed NAND identity/geometry behavior, and the existing FEL/watchdog hooks. U-Boot artifacts stay byte-identical unless a later stage explicitly and documentedly supersedes them.
3. **Persist overlay:** `rootfs` mounts read-only at `/mnt/rootfs`; `persist` mounts read-write at `/mnt/persist`; OverlayFS uses `/mnt/persist/upper` and `/mnt/persist/work`; the merged runtime is `/mnt/runtime`. The corrected Wi-Fi firmware hook, musl loader wrapper, and persistent HomeKit state remain intact.
4. **Diagnostic rootfs:** the L3b USB ACM/serial gadget, NCM, `rdinit=/init`, `console=ttyGS0,115200`, bounded receiver, and RAM-flasher `zero_nand` behavior remain unchanged. The diagnostic gadget must remain available during future bench work.
5. **Recovery:** explicit `REBOOT_FEL`, `gp2only` fallback, watchdog behavior, and the existing closed L2/L3/L4 hardware gates remain unchanged. No automatic RTC disarm, Boot0 flashing, or V851SE recovery gadget is enabled.
6. **Private data:** no stock dump, `secure_storage`, pairing/MFi material, credential, or production FIT may be copied into Git or published.

## 4. Never-touch list for ISSUE-419

No stage in this issue may modify, delete, rename, or regenerate these items.

### 4.1 External local architecture

- `catplay-nand-bringup/phase3-flasher/out/boot0-gp2only-full-page.bin`
- `catplay-nand-bringup/f35sqa001g-boot/out/uboot-proper-fit.itb`
- `catplay-nand-bringup/nand-image/out/stage-n1-nand-mtd.fit`
- `catplay-nand-bringup/uboot-ram-console/u-boot.bin`
- `catplay-nand-bringup/nand-image/**` builders, verifiers, DTBs, initramfs inputs, and outputs
- `catplay-nand-bringup/phase3-flasher/**` recovery/flash tooling and evidence
- `catplay-nand-bringup/f35sqa001g-boot/**` and `catplay-nand-bringup/spl-fel-window/**` local boot builds
- Private backups and all `secure_storage` contents
- The physical dongle, its partitions, and `/mnt/persist`

### 4.2 In-repository source and gates

The complete 190-file blob manifest is [evidence/protected-source-blobs.tsv](evidence/protected-source-blobs.tsv). Key paths are:

- `.ci/boot/**`, `.ci/v851se_boot_failure_recovery_contract.py`, `.ci/check-v851se-config.py`, and the V851SE boot/rootfs/RAM-diag contract tests;
- `.github/workflows/v851se-merge-gate.yml`;
- `docs/V851SE-BOOT-CONTRACT.md`, `docs/V851SE-BACKUP-RECOVERY.md`, `docs/V851SE-STOCK-COMPONENTS.md`, and `docs/V851SE-YUNLIAN-PORT.md`;
- `meta-sunxi/conf/machine/v851se-yunlian.conf`;
- `meta-sunxi/recipes-bsp/u-boot/u-boot_%.bbappend`, `meta-sunxi/recipes-bsp/u-boot/files/v851s3/**`, the Yunlian board DTS, shared failure-hook/FIT-hash patches, and shared NAND patches;
- `meta-sunxi/recipes-kernel/linux-sunxi/linux-sunxi_git.bb`, `meta-sunxi/recipes-kernel/linux-sunxi/files/v851s_defconfig`, and `meta-sunxi/recipes-kernel/v851s3-dtb/**`;
- `meta-carplay/conf/system/include/c2a/machine-boot/fit-erofs-light.conf`, `meta-carplay/conf/system/include/c2a/persist/ubifs.conf`, `meta-carplay/classes/kernel-fitimage-c2a.bbclass`, `meta-carplay/recipes-kernel/linux-yocto-fitimage.bbappend`, and `meta-carplay/recipes-core/c2a-overlay-init*`;
- `meta-carlinkit/recipes-bsp/carlinkit-otalib/src/boot/{boot_platform.rs,boot_ultra.rs,boot_persist.rs,persist_config.rs,recovery_gadget.rs}`, `watchdog.rs`, and `mini/ota_nand_flasher.rs`;
- `tools/carlinkit-diag/**` and `tools/v851se-ram-diag/**`.

Upstream changes that touch these paths are rejected or deferred. They are not silently conflict-resolved.

### 4.3 Shared files with protected V851SE semantics

The following are not blanket immutable, but any edit must be additive or a reviewed split that leaves the local V851SE sections and behavior unchanged:

- `.ci/build-fw.py` — retain the local zlib fetch-signature repair from `7117244...`;
- `meta-carlinkit/recipes-bsp/carlinkit-otalib/src/boot/{boot_params.rs,boot_tail.rs,catplay_formatter.rs,main.rs,mod.rs,nostd/small_fd.rs,radio.rs}` and `meta-carlinkit/recipes-bsp/carlinkit-otalib/src/flash.rs`;
- `meta-carplay/classes/{devicetree_c2a,c2a-image-rootfs,image-c2aflash}.bbclass`;
- `meta-sunxi/conf/machine/include/v851s3/**`;
- `meta-sunxi/recipes-kernel/sunxi-dtb/**` if the common DTB recipe is introduced.

In particular, upstream DT-driven USB/MFi/MMC refactors must not fill in Yunlian's deliberately unverified UDC, role-switch, or signer fields. `BootPlatform::V851SeYunlian`, `recovery_io() == None`, disabled unauthenticated Telnet, loopback-only MFi, and the existing watchdog/persist flow remain fail-closed.

## 5. Staged selective integration plan

Each stage is a separate reviewed change set. No stage may mass-merge the release. Commit-level dispositions are in the inventory; mixed commits must be split by path/hunk rather than cherry-picked wholesale.

### Stage 2 — CI/hashserv snapshot integration

**Candidate upstream commits:**

- `be35d76193781ca277421c2109315672971233ca` — WireGuard bootstrap timeout.
- `a51c82d915109d2d158d260f92cc0839049ecfc4` — SQLite connection cleanup.
- `82926deaf6cd02cf64792aa9c633888836cbfd3b` — local hashserv snapshots.
- `9915e71a77e7075c6268e662b52c9b738dd1cb4f` — replace shared hashserv networking with snapshot merging.

**Conflict resolution:** reconcile upstream `.ci/build-fw.py` snapshot logic with the local OE zlib fetch-signature retention in `7117244...`. Preserve V851SE job selection, offline/private-artifact gates, and existing workflow allowlists.

**Stage gates:** `.ci/tests` suite; workflow/source contract tests; `git diff --check`; common protected gates below. No boot/kernel/rootfs source changes.

### Stage 3 — AIC radio relocation and shared source fixes

**Candidate upstream commits:**

- `e7136fbd8177bfb8635204a5b00c877be6c49c3f` — move AIC8800 recipes/calibration to the common layer.
- `1aae220d0d077c88e5f0a93ccf9a81a2d874c9dc` — ARMv5 RX/TX alignment.
- `c007b131dff30112255f8a2aad7bf941402b9af4` — SDIO function-one discovery.
- `0a04900d7597b8c5efaf562334c816deb847836d` — disable SD probing on dedicated Wi-Fi hosts.
- `cd79194ce88588d9c830f020778c1f16c3b1550a` — fixed-point Opus on soft-float targets.

**Known rename conflicts:** preserve the exact bytes of the three local patches added under the old Mini Ultra AIC directory:

- `bsp-prealloc-txq-off.patch`
- `he-radiotap-zero-init.patch`
- `logger-ring-name-safety.patch`

Move them to the common AIC directory with `git mv`, update recipe references, and prove their Git blob SHAs are unchanged. Keep local patch order after the upstream patches.

**Stage gates:** `tools/v851se-wireless` suite; AIC recipe/source-hash checks; package-graph tests; common protected gates. No bootloader, kernel pin, FIT, or NAND/recovery change.

### Stage 4 — DTB recipe consolidation and obsolete-layer cleanup

**Candidate upstream commits:**

- `b763abefc0df9b089bad735607bb2b1eee2a238a` — common DTB recipe / X1600 FDT externalization.
- `1da66d3ac37dbddb4956f3d051914d882df6f205` — move X1600 machines/recovery tools.
- `49cf8fb1610f26f97c6dbb020f21c79209001634` — remove obsolete Mini Ultra recipes/layer.
- `42d4cfd13f12ba939880363ed4cb4877f66aeb30` — remove obsolete Letux recipe/board files.
- `4d5d7f7d39b30ec648e161f74fbabbf843a45e32` — replace X1600 Letux machines.

**Conflict resolution:** the upstream release deletes `v851s3-dtb_git.bb` and relocates DTS files. Retain a V851SE compatibility path or update the common recipe without changing the `v851se-yunlian.dts` bytes or compiled DTB output. Do not delete the local V851SE recipe until its consumer and output identity are proven. Remove the Mini Ultra layer only after Stage 3 and a repository-wide old-path consumer audit.

**Stage gates:** V851SE configuration checks; DTB compile and byte-for-byte comparison with the pre-stage DTB; recipe parse/consumer audit; common protected gates. Boot0/U-Boot/FIT artifact SHAs remain unchanged.

### Stage 5 — Safe boot/OTA primitives and other-platform additions

**Candidate upstream commits:**

- `f212d1dc6227a772ecdc3b41ccad76509aaefb8a` — owned descriptors/exact positional I/O.
- `997c80887a4b053db96e62d096bdc55d3609b687` — bounded DT property readers.
- `5d4febf0e362c96ec8cc3c71016dfaa125c95eb8` — ARMv5 Rust alignment/non-PIE.
- `c23f4892dac8dadcb653506bd7f4b1e936083b85` — host Anyka recovery/FEL transport only; omit the V851S3 recovery-config hunk.
- `b39597dd5a75234813a84be7f8cd93037f9fdf03` — host recovery-mode validation.
- `5009e89564644ff3e79d49efc9927aca3140c705` — host FEL reconnect diagnostics.
- `8f98242b3c31eaf282d3b8cb97f2c7d299b2dfa8` — other-platform NOR layout changes only; preserve local flash/main behavior.
- `de40a67d7b2344fbe8b57d941ce9d3135c5b6658` — other-platform X1600 NOR FIT layout only.

**Conflict resolution:** split every mixed commit and reject hunks touching the never-touch list. Upstream DT-driven USB/MFi/MMC refactors and the shared SPI-NOR geometry class are deferred to S6 because they edit never-touch boot files or rootfs/flash classes with protected local semantics. No OTA or recovery feature is enabled for V851SE.

**Stage gates:** carlinkit-otalib host tests/build; `.ci/tests`; wireless tests; exact V851SE profile/recovery contract; common protected gates. No hardware execution.

### Stage 6 — Optional kernel/U-Boot/recovery supersession (default: do not execute)

This stage is **not authorized** by the current offline integration scope. It includes Linux 7.2.15, shared U-Boot/OpenSBI changes, legacy uImage paths, FIT-rootfs/MTD changes, Rust overlay-init replacement, SPI-NOR OTA, Sunxi recovery-bootarg changes, DT-driven USB/MFi/MMC refactors, and shared SPI-NOR geometry. It also includes upstream commits that would edit the protected kernel/U-Boot recipes (`ed54e5d`, `06d98c9`, `0e5f3bb`, `8c0fb92`) or never-touch boot files (`4644574`, `d392a03`, `a6b75e4`, `3d1d3fd`) and therefore cannot be applied as whole commits under this issue. The exact commits are marked S6 in the inventory.

If an operator later requests any of these changes, they require a new explicit stage that:

1. names each superseded local file/artifact and why;
2. preserves or deliberately replaces the pinned 7.2.13-c2a kernel and U-Boot source/patch stack;
3. rebuilds and independently reviews Boot0/U-Boot/FIT/DTB outputs;
4. records old and new artifact SHAs and the precise semantic differences;
5. keeps all hardware/flash/production gates closed unless separately authorized.

No S6 commit is part of the next-stage implementation list.

### Stage 7 — Other-platform machines, docs, and final cleanup

**Candidate upstream commits:**

- `a769c6bb8ed03bd0e903eb909ac560e8066070b0` — Anyka main/recovery machines.
- `7e0913e903519a95dabab3c8a47baa293fcb3079` — Anyka build matrix.
- `ea282e0c60f854494037942409755b2feb2bd3c0` — V821B AIC8800D80 machines.
- `a6125a76eaa22f3902928d8b9771aec5c7de0303` — V821 bootloader-artifact bundle move.
- `06e964fbaaa5a3d2337998320283c48035b00fd0` — remove unused X1600 exploit helper.
- `30c83c9f07faddad125fceda267567fa98383d0b` — remove unused Brandy/private toolchain recipes.
- `d337f587d9db898054b621b6c186669638235504` — remove obsolete c2rv kernel bundle.

The Anyka/V821B machine and matrix commits are conditional: they depend on upstream kernel-recipe changes that are protected under this issue. Apply only the cleanup commits unless a separate kernel supersession is approved; do not add unusable machine definitions merely to claim release parity.

**Stage gates:** full host/source suites; old-path consumer audit; public/private artifact policy checks; common protected gates; independent review. No release, deployment, or hardware operation.

## 6. Common gates for every stage

Every stage must produce fresh evidence for all of these:

```sh
git diff --exit-code <stage-base> -- <never-touch paths>
python3 .ci/v851se_boot_failure_recovery_contract.py --json
python3 .ci/boot/check-v851se-boot.py --json
python3 .ci/check-v851se-config.py
python3 -m unittest discover -s .ci/tests -p 'test_*.py' -q
python3 -m unittest discover -s .ci/boot -p 'test_*.py' -q
git diff --check
git fsck --full --no-reflogs
```

Also re-run `sha256sum -c evidence/protected-artifacts.sha256` against the protected artifact copies, or record equivalent direct SHA-256 checks. `secure_storage` remains evidence-only unless a separately authorized private readback is provided; never copy it into Git.

A stage passes only if:

- all never-touch source blobs match the Stage-1 base;
- Boot0, U-Boot, FIT, and RAM-console U-Boot hashes match Section 3.1;
- the `secure_storage` checksum remains `f5fb04aa...` in authoritative evidence;
- persist-overlay and diagnostic-rootfs contracts still pass;
- no hardware/production gate was opened;
- an independent reviewer approves the exact stage head.

## 7. Stage-1 verification evidence

Passed:

- boot-failure/recovery source contract;
- V851SE boot source contract;
- V851SE configuration consistency;
- redundant boot-copy self-test;
- `.ci/tests`: 150 tests, 7 skipped;
- `.ci/boot`: 81 tests, 6 skipped;
- `tools/v851se-wireless`: 156 tests, 11 skipped;
- protected artifact SHA-256 checks;
- `git diff --check`;
- full Git object connectivity (`git fsck`, no broken links).

Not claimed as passed:

- `tools/v851se-ram-diag`: 6 tests ran; two build-proof tests require the intentionally absent private `build/issue87-private/kernel/arch/arm/boot/Image`. No private image was fetched or substituted. This is an environment limitation, not a source regression, and the docs-only Stage-1 diff does not touch that tool.

Stage 1 adds documentation and evidence only. The concrete next implementation stage is **Stage 2 — CI/hashserv snapshot integration**, followed by Stages 3, 4, 5, and 7. Stage 6 remains closed by default.
