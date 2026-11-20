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
