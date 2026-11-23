# ISSUE-87 — authentic five CatPlay USB gadget modules, isolated offline Kbuild

**2026-11-23 04:42 AEDT. Source proof: PASS; official Yocto package gate: OPEN.**
Owner `carplay.v851se.integration` on disposable branch
`test/v851se-20261121-reviewed`. No target dongle, ADB, Wi-Fi, HAOS,
firmware flash, staging, runtime module insertion or live gadget action.

## Pinned inputs and reproducibility

- Genuine already-built Clang 22.1.3 + Linux `7.2.13-c2a` output from kernel
  worker `work/v851se-kernel@0a4ce8f1108e835832c5b3fae7821f4263aa76a8`;
  final `.config` SHA-256 `10f39d0d1d1c16775042d23fab2960338ec3b7599bd9493498532d96c12baa10`
  and raw ARM `Image` SHA-256
  `03c4c638a12b8cc629a5fdb6fb933e957816facd67fbc6f451437af6a2f99668`.
- **Official** Yocto kernel module staging from completed kernel ISSUE-90:
  `build/tmp/work-shared/v851se-yunlian/kernel-build-artifacts/` under
  `/data/workspace/v851se-kernel-target-trial-20261120/`. The authentic
  `Module.symvers` has **7,852** exports, SHA-256
  `4b2ca735531767419dde992fdae3b70866e67734c7263a5f2d1b8e90bc0a9a48`;
  staged `kernel-abiversion`, kernel `kernel.release` and `UTS_RELEASE` are
  all `7.2.13-c2a`. Kernel owner's real `do_shared_workdir`/
  `do_compile_kernelmodules` **808/808 tasks PASS** precedes this work.
- The actual gadget source input is the **65,855-byte** generated local tar
  `meta-catplay/recipes-apps/files/catplay-g-iphone.tar.gz`, SHA-256
  `304ff8ed7373d890e260ed265d754dad4c6eaafac0bd0a51eff02e1fdc85e812`,
  containing five `obj-m` targets. This archive is locally provided and
  gitignored: a fresh checkout requires the same pinned bundle rather than
  claiming the recipe can download unavailable source.
- Copied the completed real Kbuild output (~225 MiB) into **only the
  integration-owned ignored** `build/issue87-private/kernel`. Adjusted that
  copy's `KBUILD_OUTPUT` reference; original Yocto output, source worktree and
  staging remained read-only and SHA-pinned. Extracted gadget tar into the
  same owned ignored `build/issue87-private/usb/.../g_iphone/` directory.
  Reused the pinned original recipe environment and host/native Clang/GCC12
  tooling without modifying its installed binaries. Acquired the exclusive
  `kernel-bitbake.lock` (opened read-only) during each bounded 2-job Kbuild,
  with MemAvailable/PSI/combined-RAM-swap/disk/time cutoffs; no concurrent
  build processes or kernel-owner scratch writes. This was **direct Kbuild**,
  not `bitbake catplay-g-iphone`.

## Actual compiler result and V851SE source correction

Initial isolated Kbuild failed in `gadget/iphone_class.c`: Clang 22 with the
kernel's `-Werror` rejects two C empty-parameter-list definitions
(`iphone_class_register()` and `iphone_class_unregister()`) as deprecated
non-prototypes. Their existing declarations in `iphone_class.h` already use
`(void)`. Added only these two source corrections as an actual recipe-local
patch, `meta-catplay/recipes-apps/src/0001-v851se-clang22-strict-prototypes.patch`,
using `SRC_URI:append` in `catplay-g-iphone_git.bb`. The `-Werror` build policy
is **not** relaxed. Test `.ci/test-v851se-gadget-clang22-patch.py` validates
actual pinned tar SHA, strict zero-fuzz patch applicability, recipe scope and
an intentional mismatched-source failure (3/3 PASS). The corrected extracted
source matches the patch exactly.

Second guarded `make -C OWN_KBUILD_OUTPUT ARCH=arm LLVM=1 LLVM_IAS=1 -j2
M=OWN_EXTRACTED_GADGET_SOURCE LOCALVERSION='' modules` **succeeded**, using
real official 7,852-symbol kernel exports. Kbuild's real `MODPOST`, five
`CC [M]` module metadata and five `LD [M] *.ko` steps completed without
fatal errors. One separate warning in `iap2_hid.c:137` about mixed `&&`/`||`
remains a possible future logic-review item; not proven a runtime defect.

| Actual ARM32 ELF ET_REL | Bytes | SHA-256 |
| --- | ---: | --- |
| `g_iphone.ko` | 91,440 | `994ced3e5056613f15b1ec70501a61a4c57b9345f8026bfa5b4293ea1ce45b3f` |
| `iap2_char.ko` | 15,140 | `170429962d0be285dee5f2572c6fc62e40935bb7ff6d483d91caf75e823a4465` |
| `iap2_hid.ko` | 13,948 | `3104463512a397b2eaa5abeb8ecf4792478f89758043a8331317e56f2af5f847` |
| `iap2_usb_bulk.ko` | 12,072 | `d8ff9d45fe64db9bd576b16fefafc56bd6343fb922112247b7224feae2feb678` |
| `iap2_scan.ko` | 22,120 | `db3ed4814b8d3079a7b82f23d21fb3a142a0e576311fff78d986b08554b7278f` |

Independently verified each actual `.ko` ELF class **ELF32 little-endian ARM
ET_REL**, `.modinfo` via genuine GNU `readelf`, all five `vermagic` exactly
**`7.2.13-c2a ARMv7 p2v8`**, and each module's SMP/unload/modversions tokens
against the *real* generated kernel `.config`. The private second
`make modules_install` returned success and installed precisely these five
byte-identical files under the **owned private**
`build/issue87-private/installed/lib/modules/7.2.13-c2a/updates/`.
`DEPMOD=/bin/true` deliberately prevented host depmod side effects; this
is NOT a claim that an actual target dependency database was generated.

Rhizome recorded read-only tests `issue87-authentic-five-arm32-ko-vermagic-integration`
and `issue87-five-real-kbuild-installed-arm-ko-abi` both **PASS**. Full module
SHA/vermagic outputs live in their private test evidence; binary artifacts
are untracked, ignored and **not** published in Git.


## 2026-11-23 10:09 AEDT: first authentic isolated Yocto metadata and task-graph preflight

Under a **fresh** claimed Rhizome ISSUE-87 attempt with separate
`host:dawnha-heavy-build` logical resource and only our integration worktree
write path, inspected host process/OS locks and built an independent BitBake
workspace **entirely under** the existing gitignored
`build/issue87-yocto/`. The only layer changed from the peer kernel's
read-only source overlay is `meta-catplay` (this owned branch with the tested
Clang22 two-declaration patch); all other upstream layers are referenced
read-only. Private configuration has separate `TMPDIR`, `DL_DIR`, `SSTATE_DIR`,
hash equivalence database and BitBake socket. The previous kernel worker's
sstate is specified as a **read-only** mirror, never as a writable cache.
`BB_NO_NETWORK=1`, `BB_FETCH_PREMIRRORONLY=1`, serial BitBake, `-j1`,
`RM_WORK_EXCLUDE` and 50-GiB `BB_DISKMON` floor remain. An authenticated
2.3-MiB *copy* of the kernel's published `7.2.13-c2a` staging headers,
`Module.symvers` and config exists in this private TMPDIR, with original SHA
and version verified; **copying does not mark dependent Yocto kernel tasks
complete** and is not being represented as a producer-side task.

Actual BitBake **`-e catplay-g-iphone` PASS** and resolves the **real gadget**
recipe, with source `catplay-g-iphone.tar.gz` plus
`0001-v851se-clang22-strict-prototypes.patch`, correct owned TMPDIR and
`STAGING_KERNEL_BUILDDIR`, and no kernel-only BBMASK. The recipe's effective
`KERNEL_CC` selects **`arm-oe-linux-musleabi-gcc`/GNU bfd**, rather than the
previous manual Kbuild's actual Clang22; a full compiler path/ABI still
needs real recipe testing, not extrapolation from our Clang-built ELF proof.

An independently guarded actual **`bitbake -n -c package catplay-g-iphone`**
no-execution graph finished successfully and exposed **1,109 dependencies,
only five marked not requiring rerun**. It schedules `gcc-cross_15.3:do_compile`,
`linux-sunxi:do_configure`, `linux-sunxi:do_compile` and
`linux-sunxi:do_compile_kernelmodules` before the target's genuine
`do_compile`, `do_install`, `do_package`. The complete task-graph log,
effective `-e` metadata and kernel-stage SHA inputs are retained only in
`build/issue87-yocto/logs/` (not committed). An independent Rhizome
`issue87-isolated-bitbake-package-dryrun-expected-duplicate-kernel-block`
recorded test **PASS** verifies these exact inputs and hard dependency edges.

**No real recipe task was executed.** Repeating the already completed huge
LLVM kernel and cross-toolchain build under a new 60-GiB-free filesystem with
an existing 50-GiB disk abort floor would be a redundant, risky build and
violate the no-competing/duplicated-heavy-build constraint. BitBake's `-n`
"succeeded" means its **dry-run only**, not that 1,109 tasks executed or
that a complete runtime package exists. In particular, the strict actual
`--validate-package-split` acceptance gate remains **OPEN**. Do not enable
live USB/flash or assume `KERNEL_CC=GCC` is interchangeable with the
Clang22-proven target module build.

**Safe next dependency:** Review a narrow, legitimate local Yocto build plan
that consumes the already-authenticated producer kernel staging and existing
read-only compiler/sysroot content **without rerunning `linux-sunxi:do_compile`**,
under an independent resource/OS lock and within disk limits. A forced
`bitbake -b` recipe task skipping dependencies, copied/fabricated package
payloads, or symlink writes into the kernel owner's scratch must not be
mistaken for normal Yocto package evidence. Until then preserve ISSUE-87
as partially complete, not DONE, and keep ISSUE-5 blocked.

## Gates remaining closed

**No authentic `catplay-g-iphone` Yocto recipe `do_install`, `do_package`
or `packages-split` evidence** has been generated for these five modules.
Consequently, the stricter existing `.ci/check-v851se-kernel-gadget-abi.py`
`--validate-package-split` gate cannot yet pass on real recipe artifacts.
Do **not** manufacture fake BitBake workdirs or copy Kbuild files into
`packages-split` to claim this. Next task is to run the exact patched recipe
in an **independently guarded integration-owned isolated Yocto TMPDIR** with
legitimate kernel staging, retain actual install/package outputs and run the
existing checker against them. Avoid competing with the kernel owner's
private BitBake scratch and lock. If that build requires additional scratch
or host-resource reservations, obtain them from Rhizome first; do not silently
write into the kernel owner's Yocto tree.

Even official packaging would be **build-only** evidence. `ISSUE-5` remains
BLOCKED pending physical EROFS/UBI root-medium mapping, production FIT/initrd
load addresses, complete 64 MiB/CMA/FDT runtime placement, USB gadget runtime
acceptance and recovery. No boot, pairing, MFi, performance, flash or release
approval follows from these compiled modules.

## Follow-up isolated offline evidence — 2026-11-23, orch control plane

The earlier standalone five-module build was **re-audited** under a fresh fenced `orch` ISSUE-87 attempt with the actual ignored `.ko` bytes still present. The test reused the authoritative `.ci/check-v851se-kernel-gadget-abi.py` ELF32 ARM ET_REL, `.modinfo` and kernel-config/vermagic helpers, independently checked all five byte hashes, exact `7.2.13-c2a ARMv7 p2v8` vermagic strings, the real kernel `.config` SHA `10f39d0d1d1c16775042d23fab2960338ec3b7599bd9493498532d96c12baa10` and `Module.symvers` SHA `4b2ca735531767419dde992fdae3b70866e67734c7263a5f2d1b8e90bc0a9a48`. **5/5 PASS**, verified ELF payloads and privately installed modules, **not** Yocto package split or device insertion. Separate expected-negative official package-split checker against the actual isolated Yocto TMPDIR **PASS as a rejection**: no `catplay-g-iphone` recipe install image exists. Never substitute manual installed `.ko` for a real Yocto `packages-split` output.

The authentic `bitbake -c patch` attempt in that isolated TMPDIR is documented as having failed on `quilt-native:do_fetch` because `BB_NO_NETWORK=1` and the **private** DL_DIR lacked the trusted `quilt-0.69.tar.gz`. The already-completed kernel owner's read-only DL_DIR contains that archive with Yocto recipe's exact pinned SHA-256 `555ddffde22da3c86d1caf5a9c1fb8a152ac2b84730437bd39cc08849c9f4852`; a separately checksum-verified **copy** now exists only in the integration-owned ignored private DL_DIR. No checksum or source is fabricated, no `.done` or BitBake stamps were copied, no network was accessed and no new BitBake task was executed this turn. This removes one missing-source blocker, **not** the demonstrated 1,109-task GCC/kernel dependency graph or resource authorization gate.

The three-case portable pinned-source patch fixture formerly required a standalone GNU `patch` binary, absent from this DawnHA shell. It now uses GNU `patch --fuzz=0` when available or strict `git apply --unidiff-zero --check` plus apply as a fallback. The patch is zero-context by design, while the independently SHA-pinned original input and unique strict-prototype source tokens guard accidental source drift; its deliberate drift-negative test must fail. **3/3 PASS** with Git fallback; no changes to module C, Kbuild outputs, kernel or recipe build flags. This test-portability update is source assurance only.

**Resource/deployment gate:** The `orch` claim grants this worker only its private integration worktree, **not** the exclusive host-heavy-build resource necessary for actual recipe tasks. The coordinator has been notified of the exact missing resource and safe plan. At the latest checked point the host volume had about 56 GiB free against an enforced 50 GiB BitBake task-stop floor, insufficient for an uncontrolled second GCC15+LLVM kernel build. Do not run `do_compile`/`do_package`, mark fabricated stamps, write peer scratch, or claim real Yocto package acceptance until the reviewed resource is granted and the task graph can avoid redundant full builds. Keep ISSUE-5 release/flash blocked independently.
