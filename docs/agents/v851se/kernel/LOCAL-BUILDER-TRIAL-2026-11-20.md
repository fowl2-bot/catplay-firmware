# V851SE kernel-worker: guarded DawnHA native Yocto bootstrap, 2026-11-20 AEDT

Status: **pinned source fetched and unpacked, kernel-scoped metadata parses, native Perl build succeeded, kernel patches/target compile not yet complete**. All content below documents actual private offline trials, not production FIT/USB/hardware evidence.

## Ownership and safety

User approved conservative single-job local compilation, requiring coordinator notification first. Coordinator was notified by kernel-branch commit `89c386e`, pushed to `dawnha` before starting any build. Source worker worktree `work/v851se-kernel` only; **no stage promotion, peer modifications, live HAOS package installation, USB/MTD/NAND/FEL, flashing or device operations**. Scratch remains outside Git at `/data/workspace/v851se-kernel-target-trial-20261120` (not a real HAOS service). Use `nice -n 15 ionice -c 3`, `BB_NUMBER_THREADS = "1"`, `BB_NUMBER_PARSE_THREADS = "2"`, `PARALLEL_MAKE = "-j1"`, `PARALLEL_MAKEINST = "-j1"`, `BB_PRESSURE_MAX_MEMORY = "15000"`, `ulimit -v 6500000` (per process, **not** aggregate/cgroup), `BB_DISKMON_DIRS` stop around 50 GiB and halt around 45 GiB, manually monitor 70 GiB scratch planning budget and preserve >=50 GiB free on `/data`. BitBake server/worker may outlive killed foreground command briefly; verify `/proc` before declaring trial stopped. No background build remains running at latest check.

## Exact pinned source and metadata

All public Yocto gitlink source fetches verified in the private scratch (these commits are **not** all current integration stream heads):

| repo | SHA prefix |
|---|---|
| bitbake (version 2.18.0) | `acfe02f` |
| openembedded-core | `5d1aa5c` |
| meta-clang | `ef0d22f` |
| meta-openembedded | `14282a0` |
| meta-freescale | `2245584` |
| meta-rust | `4751b33` |
| meta-lts-mixins-rust | `00c30d0` |

The source overlay symlinks those submodules plus **read-only** repository-owned meta-carplay/meta-catplay/meta-sunxi/etc from this worker's HEAD. Exact selected `MACHINE="v851se-yunlian"`, `DISTRO="c2a-musl"`, Linux `7.2.13` / branch `linux-7.2.y`, `SRCREV=3c172eede0d6b889ead876f45cc843070209208f`, Clang/LLD enabled, 16 MiB configured CMA, and `arm-oe-linux-musleabi` were confirmed with **real `bitbake -e virtual/kernel`**. Runtime media/USB functions and completed target ELF ABI are **not** confirmed.

Base Debian 12 Dev Shell container lacks BitBake and standard compiler tooling. Downloaded Debian packages to scratch and privately extracted a build-tool sysroot. Reused boot-stream's **existing** extracted host GCC12, binutils, make, headers and libs (read-only) with private `gcc`, `g++`, `cpp`, `as`, `ld`, `gawk` and `file` wrappers; any needed shared libraries and `/usr/share/misc/magic.mgc` were extracted in scratch. `en_US.UTF-8` generated with local `localedef` and `LOCPATH`, with `LOCPATH` and Python path passed through BitBake's environment filter. No system-wide changes or sudo.

Kernel-only parse initially failed because *three* CatPlay application recipes (`catplay`, `catplay-bench`, `catplay-g-iphone`) refer to absent local source `*.tar.gz`. A **private, kernel-only `BBMASK`** excludes precisely those three recipes; remove this mask and supply actual sources for genuine gadget/rootfs builds. With that limitation, **`bitbake -p`: 1,769 recipes parsed, 0 errors**. This does not prove integrated application/gadget metadata works.

`bitbake -c fetch linux-sunxi` **SUCCESS**: exact pinned upstream kernel commit available in private Yocto Git download cache. `bitbake -c unpack linux-sunxi` **SUCCESS**: genuine kernel 7.2.13 source unpacked into the private BitBake work directory; not a synthetic/Image fixture. `bitbake -n virtual/kernel v851s3-dtb` resolved a roughly 1,502-task cold dependency graph; `-n` enumerated tasks only, not compilation success.

## Concrete bootstrap failures and fixes

Initial host sanity: required 25 executables; added local private wrappers. `quilt-native` configure initially failed because private `gawk` lacked `libsigsegv.so.2` in BitBake's sanitized task environment; supplied local library + wrapper. Later quilt sysroot processing required local `file` (`libmagic.so.1` and `magic.mgc`); supplied both. `m4-native` configure needed private `gcc`, `as` and linker dependency paths; the `-fuse-ld=bfd` path needed explicit GCC `-B` pointing to the extracted binutils. `zlib-native` had cached failed configure probes from before that repair and therefore incorrectly selected static-only mode; after force-rerunning **only** zlib configure, it detected shared library support and compiled its native stage.

`perl-native 5.42.0:do_compile` then failed `ext/Errno/Errno_pm.PL: No error definitions found` at task 161/291, *not* Linux source error. Precise cause: this container lacks `/usr/include/errno.h`; `Perl Config{locincpth}=''`; fallback configured `cppstdin='gcc -E -P'` and emitted no file line markers, so no errno headers were scanned. The boot worker's extracted glibc host sysroot **does** have a real `usr/include/errno.h` and `gcc -E -dM` emits the expected definitions. Restricted private build config fix:

```bitbake
PACKAGECONFIG_CONFARGS:append:pn-perl-native = " -Dlocincpth=/data/workspace/v851se-boot-local-toolchain/extract/usr/include"
```

Forced only `perl-native:do_configure`, confirmed new `config.sh` contains the header directory, then completed **real `perl-native:do_compile`** successfully (BitBake `do_compile` stamp present). Fresh generated `ext/Errno/Errno.pm` SHA256 `055d7d9b32311322375dee643f3eb2e1cc91c4d60c95a10728c3306412d1d7fe` contains `ENOENT=2`, `EINTR=4`, `EACCES=13`. **Do not move this host-directory override to production target metadata**; it is solely a disposable private host fix.

After that repair, `bitbake -c patch linux-sunxi` resumed successfully through native prerequisites to **task 181 of 291** (`openssl-native 3.5.7:do_compile`), with no new specific compiler or recipe failure; bounded sessions ended while its serial compiler was still running. Check `logs/kernel-source-patch-9.log`, `-10.log`; the actual OpenSSL task log is in private `build/tmp/work/x86_64-linux/openssl-native/3.5.7/temp/`. The patch stage **has not succeeded yet** and no current target `Image`, `System.map`, resolved Linux `.config`, ELF `.ko`, modpost or production FIT exists from this run. The private source layer is the worker branch snapshot and not latest integrated exact-head sources.

## Resume procedure and gates

Use only a foreground, bounded `bitbake -c patch linux-sunxi` from the private build directory with private `PATH`, `PYTHONPATH`, `LOCPATH`, native boot-toolchain `LD_LIBRARY_PATH` and `BB_ENV_PASSTHROUGH_ADDITIONS`, `umask 022`, per-process `ulimit -v`, `nice`/`ionice` and disk/PSI checks described above. BitBake caches completed work; avoid restarting `-f configure` now that the Perl source is fixed. If `openssl-native` completes, proceed with source patch QA, then plan `-c configure linux-sunxi` and ultimately production-equivalent target LLVM kernel compilation after reviewing exact integration HEAD. The large LLVM/musl target toolchain dependency tree remains ahead; 8 GiB host memory and 70 GiB scratch are **untested for that full stage**. Never mistake native GCC successes for Clang-LTO 7.2 ARM outputs.

At last bounded stop check: private scratch approximately 4.7 GiB, `/data` about **148 GiB free**, `MemAvailable` about **5.6 GiB**, swap free about **1.65 GiB**, memory PSI low, **no trial-owned BitBake server/worker/run.do_compile processes remain**. Keep absolute original stock and worker devices untouched; do not publish private downloaded binaries.

## 2026-11-20 late afternoon AEDT — pinned Linux source patch-stack blockers corrected and replayed

The guarded low-resource BitBake trial resumed natively with a monitored foreground PTY, **one BitBake task and one Make job**, `nice`/`ionice`, >=50 GiB free-disk floor, 70 GiB scratch planning limit, >=1.5 GiB `MemAvailable`, >=768 MiB remaining swap, process `ulimit -v` and a ~430-second wall limit per run. `openssl-native`, `re2c-native`, `ncurses-native`, `zstd-native` and genuine `linux-sunxi:do_kernel_checkout` all passed. The cold `linux-sunxi:do_patch` prerequisite graph reached **task 237/291**, `cmake-native:do_configure`, whose native bootstrap compilation exceeded the bounded windows **without a reported compilation error**. This is NOT a completed `do_patch` nor an actual Linux Clang build; no target `Image`, `System.map`, resolved Linux `.config` or kernel module ELF is yet available. All watchdog/PTY sessions exited; no abandoned build workers. Kernel source remains pinned at upstream `3c172eede0d6b889ead876f45cc843070209208f`.

To avoid spending more native CMake time before finding actual source failures, an **independent offline GNU patch replay** was performed from clean scratch Git clones of that exact pinned upstream Linux source using the original `bitbake -e virtual/kernel` `SRC_URI` and `FILESPATH` ordering. Before patching, the recipe's two `do_install_*_dtsi` source-injection files (`sun300i-v821b.dtsi`, `sun8i-v853.dtsi`) were staged into each scratch clone. GNU `patch --batch --forward -p1` found **five actual reject barriers** in the original 93-entry source series (other patches sometimes used offset/fuzz):

1. **#46** GigaDevice SPI-NAND clone VID D8: final `gigadevice.c` hunk assumed a blank context line after upstream's final `};` that does not exist. Made the blank line an explicit addition rather than context.
2. **#62** AF_ALG async `ctr(aes)`: bogus all-zero `index 000000000000..111111111111` made GNU patch interpret an existing `algif_skcipher.c` as an added file. Removed invalid index metadata, keeping the same four code lines.
3. **#79** sun4i-ss V821 variant: V821 variant struct hunk rejected despite apparent context match. Regenerated two exact-context hunks against the source after patch 78, preserving original variant and DT table additions.
4. **#80** standalone V821 TRNG: `Kconfig` and `Makefile` had bogus zero blob indices and context-free insert hunks, interpreted as attempts to create existing files. Rebased with proper context, inserting the new option **before `endif # HW_RANDOM`** and the object entry at the Makefile end; original 141-line driver source retained verbatim.
5. **#82** V821 DMA MBUS enable clock: one of six `sun6i-dma.c` hunks failed although the remaining five applied with fuzz. Rebased all six hunks from the actual pre-82 source to its intended post-82 source, preserving functionality.

Verified the resulting **independently reconstructed post-93 source trees are byte-identical** outside `.git`/reject metadata. Replayed the final **actual worker-tree patched files** again from a third *fresh* pinned checkout: **93/93 GNU patches PASS**, 2 DTS includes, **11 patches require at least one fuzzy hunk**. The reusable checked-in `.ci/check-v851se-kernel-patch-stack.py` independently repeated this from the real effective BitBake environment: **PASS 93/93**, verifying the clean source HEAD matches `SRCREV`, requiring a new disposable output directory, and failing on missing patches or rejects. Four negative tests also passed (wrong SHA, empty patch list, missing patch and existing destination). This is an **offline GNU patch compatibility gate**, not a substitute for true BitBake quilt, Clang-LTO, target ABI, boot or hardware validation. Do not infer V821 hardware is present on V851SE from patches that also target V821.

Other host suites remain green: **6/6 config tests, 46/46 artifact/memory tests, 23/23 gadget ABI tests, 8/8 compiled-DTB tests**, compiled prior generated DTB contract PASS. `git diff --check` on nested patch-file text flags context lines that begin with the inner `+ ` unified-diff syntax; real generated-tree equivalence and GNU patch replay are the meaningful source checks for those files. All four large disposable audit Git clones were safely deleted after collecting private logs; native BitBake work/download caches retained. Post-cleanup scratch approximately **5.4 GiB**, `/data` approximately **147 GiB free**, available memory above 5 GiB, swap free ~1.6 GiB. No private binary payload, physical device, staging or peer branch was modified.

Reproduction on DawnHA (new `--output-dir` must not exist; a full disposable source checkout consumes approximately 2.1 GiB):

```sh
python3 -B .ci/check-v851se-kernel-patch-stack.py \
  --bitbake-env /data/workspace/v851se-kernel-target-trial-20261120/logs/kernel-effective-env.txt \
  --kernel-source /data/workspace/v851se-kernel-target-trial-20261120/build/tmp/work-shared/v851se-yunlian/kernel-source \
  --output-dir /data/workspace/v851se-kernel-target-trial-20261120/patch-audit-next \
  --patch-tool /data/workspace/v851se-kernel-target-trial-20261120/bin/patch
```

**Next release evidence:** resume guarded native CMake/remaining dependencies to complete real `linux-sunxi:do_patch`; continue resolved `.config` and production Clang/LTO `Image`, `System.map`, 5 gadget `.ko` + `modpost`/package-split. BitBake may still report different Quilt behavior, and 11 GNU fuzz-bearing source patches warrant careful review before treating the stack as stable. Use a reviewed exact-head integrated source branch for final ABI validation; this bootstrap is still isolated kernel-worker source. No hardware or image release authorization.

## 2026-11-20 18:25 AEDT — REAL Yocto Linux 7.2.13 do_patch PASS

**Validated production-source patch milestone:** `bitbake -c patch linux-sunxi` **returned 0** in the private guarded build, BitBake `Tasks Summary: Attempted 291 tasks of which 252 didn't need to be rerun and all succeeded.` `linux-sunxi-7.2.13+git-r7:do_patch` and both V853/V821 `do_install_*_dtsi` and `do_kernel_metadata` **Succeeded**. Genuine task log: `build/tmp/work/v851se_yunlian-oe-linux-musleabi/linux-sunxi/7.2.13+git/temp/log.do_patch.670402`; launcher log `logs/kernel-source-patch-guarded-after-cmake-20261120.log`, all under `/data/workspace/v851se-kernel-target-trial-20261120`. Private patched source contains the five repaired patch effects. Not an ARM compile/boot.

Important native build lesson: `cmake-native_4.3.1.bb` uses `do_configure[cleandirs] = "${B}"`, so each previous short (~90s/430s) interrupted retry **reset** CMake bootstrap progress. A supervised resource-guarded uninterrupted run to 1,780s passed real `cmake-native:do_configure`, `:do_compile`, `:do_populate_sysroot` and `ninja-native` (first phase stopped after task 253/291 at duration limit). Subsequent guarded cached run completed all 291 tasks in 427s. No pressure: memory PSI avg10=0%, /data ~146GiB available, scratch ~6.3GiB, MemAvailable ~5.5GiB, swap ~1.6GiB free, no leftover BitBake server/workers. All five source patch corrections in `0af6fb5` are now genuinely accepted by BitBake's patch mechanism (supersedes offline GNU patch validation). Next: target-specific `do_kernel_configme`/`do_configure` and real Clang-LTO compiler/toolchain, check exact ABI and physical 64MiB image safety. No changes to HAOS host packages, peers/staging or attached device.

## 2026-11-20 ~19:00 AEDT — genuine LLVM 22.1.3 native compiler bootstrap

After genuine successful Linux `do_patch` (291/291), launched guarded `bitbake -c kernel_configme linux-sunxi` with unchanged kernel-only source masking, the same pinned seven layer commits, `BB_NUMBER_THREADS=1`, `PARALLEL_MAKE=-j1`, `BB_PRESSURE_MAX_MEMORY=15000`, `ulimit -v 6500000` and conservative memory/disk/watchdog thresholds. **Real non-executing `bitbake -n -c kernel_configme linux-sunxi`: 455 task DAG, 291 previously completed.** In the next foreground guarded phase, actual `llvm-project-source 22.1.3` **do_fetch/do_unpack/do_patch PASS** (private cache tarball `dl/llvm-project-22.1.3.src.tar.xz`), native `llvm-tblgen-native 22.1.3` **do_compile/do_install/do_populate_sysroot PASS**, native `binutils 2.46.1` **do_compile PASS**, and `llvm-native 22.1.3:do_configure PASS`. `clang-cross-arm:do_fetch` also passed, but **the cross compiler has NOT yet been compiled or installed**.

The real `llvm-native 22.1.3:do_compile` subsequently reached **Ninja step 322 of 2,898** without a compiler error; guarded wall-time cutoff **1,780 seconds** ended the BitBake parent at about 18:56 AEDT with expected exit 143 / `reason=duration`, **not a recipe failure**. The native LLVM build directory and completed Ninja objects remain in private scratch for incremental retry; `llvm-native:do_compile` has **not** succeeded or stamped yet. `linux-sunxi:do_kernel_configme` itself has **not executed**; target resolved `.config`, ARM raw `Image`, `System.map`, modules and production FIT all still missing. No host binary path from private sysroot should be used as an ARM ABI claim. The native GCC/LLVM builds are CPU-duration limited at `-j1`, **not** currently memory/space constrained.

Private logs: `logs/kernel-configme-dryrun.log`, `logs/kernel-configme-guarded-20261120.log`, and actual `build/tmp/work/x86_64-linux/{llvm-tblgen-native,binutils-native,llvm-native}/*/temp/log.do_compile.*`. Scratch ~**11 GiB**, `/data` **141 GiB free**, `MemAvailable` **~5.7 GiB**, swap free **~1.6 GiB**, memory PSI near zero at shutdown. `/proc` scan of both command line **and cwd** confirms **zero** trial BitBake servers/workers/compilers remain. No host packages installed, cgroups delegated, active Home Assistant services restarted, peer worktrees/staging changed, or physical USB/NAND/FEL/flash touched. Preserve the existing cache and resume the same guarded `kernel_configme` target rather than forcing LLVM reconfigure and losing Ninja output.

Safety tool improvement in private scratch: `bin/guarded-kernel-configme.sh` now ignores benign `du` traversal races over ephemeral binutils-generated filenames and **fails closed** if scratch size cannot be measured; `bash -n` PASS. No code/build recipe altered for this monitoring fix. Runtime/CatPlay `catplay-g-iphone.tar.gz` remains absent from worker snapshot and three app recipes deliberately masked in the kernel-only metadata parse; unmask only with reviewed source bundle and coordinator/integration coordination. `llvm-native` 2,898 compile steps at `-j1` imply more than one guarded session; do not assume a target Image exists just because LLVM source and native TableGen are now real.
