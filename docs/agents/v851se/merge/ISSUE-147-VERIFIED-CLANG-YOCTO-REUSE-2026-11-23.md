# ISSUE-147 — real reduced Yocto gadget graph using independently verified Clang/Kbuild

**2026-11-23. Status: source/metadata preflight only; host build resource NOT granted.** This is a separately scoped preparation for blocked ISSUE-87, **not** a gadget package or release acceptance. No actual `bitbake` task was executed; only real `bitbake -e` and `bitbake -n -c package`, plus independent offline Python tests, ran under the integration worker's private TMPDIR and the shared host OS BitBake lock. No peer files or devices were written.

## Why the original graph builds GCC and the kernel

`catplay-g-iphone_git.bb` inherits the normal `module`/`module-base` classes. `base.bbclass` prepends cross-GCC/compilerlibs/libc to `DEPENDS` unless `INHIBIT_DEFAULT_DEPS` is enabled. Independently, `module-base.bbclass` adds `make-mod-scripts:do_compile` to `do_configure[depends]`, which transitively schedules the genuine kernel compile/shared-workdir graph. The existing isolated Yocto `-n -c package` comprised **1,109 tasks** including GCC15 cross + GCC runtime and Linux7.2 configuration, kernel compilation and module shared staging. The producer's existing kernel outputs are real, but there is no reusable GCC cross compile stamp or sstate archive for this isolated workdir, and kernel do_compile also lacks a replayable sstate payload. Do not forge stamps or mark these jobs complete.

## Minimal conditional override — production default unchanged

The existing gadget recipe now supports an **off-by-default** `CATPLAY_OFFLINE_VERIFIED_KBUILD` opt-in. Only when it is explicitly `1` does its parse-time anonymous function remove the *single precisely matched* `make-mod-scripts:do_compile` task edge and append a Python `do_configure` preflight. In normal builds (flag absent/0), it leaves task dependencies and prefuncs untouched. The independent offline preflight rejects missing or foreign-owned Kbuild outputs, mismatched SHA-256 `.config`, `Module.symvers` and ARM `Image`, wrong Linux release, missing Clang/LLVM tools, or a compiler other than actual Clang22.1.3. Only the integration-owned kernel output copy is writable, not the producer kernel source. The standard `module_do_compile`, `module_do_install`, `kernel-module-split` and package tooling remain intact; this is **not** a replacement kernel module or fake package-split stage.

The ignored **integration-only** `build/issue87-yocto/build/conf/local.conf` is configured for the prototype with these *simultaneously required* entries (full absolute paths are in that private file, not production metadata):

```bitbake
CATPLAY_OFFLINE_VERIFIED_KBUILD:pn-catplay-g-iphone = "1"
INHIBIT_DEFAULT_DEPS:pn-catplay-g-iphone = "1"
# For this actual external Kbuild module, pkg-config is not consumed.
DEPENDS:remove:pn-catplay-g-iphone = "pkgconf-native"
# Owner source remains read-only; output is an independently hash-verified own copy.
STAGING_KERNEL_DIR:pn-catplay-g-iphone = "/absolute/read-only/producer/kernel-source"
STAGING_KERNEL_BUILDDIR:pn-catplay-g-iphone = "/absolute/integration-owned/kernel-build-copy"
CATPLAY_OFFLINE_KBUILD_PRIVATE_ROOT:pn-catplay-g-iphone = "/absolute/integration-owned/private-root"
CATPLAY_OFFLINE_LLVM_BIN:pn-catplay-g-iphone = "/absolute/pinned/clang-22.1.3-toolchain-bin"
PATH:prepend:pn-catplay-g-iphone = "${CATPLAY_OFFLINE_LLVM_BIN}:"
KERNEL_CC:pn-catplay-g-iphone = "${CATPLAY_OFFLINE_LLVM_BIN}/clang"
KERNEL_LD:pn-catplay-g-iphone = "${CATPLAY_OFFLINE_LLVM_BIN}/ld.lld"
KERNEL_AR:pn-catplay-g-iphone = "${CATPLAY_OFFLINE_LLVM_BIN}/llvm-ar"
KERNEL_OBJCOPY:pn-catplay-g-iphone = "${CATPLAY_OFFLINE_LLVM_BIN}/llvm-objcopy"
KERNEL_STRIP:pn-catplay-g-iphone = "${CATPLAY_OFFLINE_LLVM_BIN}/llvm-strip"
EXTRA_OEMAKE:append:pn-catplay-g-iphone = " LLVM=1 LLVM_IAS=1 ARCH=arm LOCALVERSION=''"
INHIBIT_PACKAGE_STRIP:pn-catplay-g-iphone = "1"
```

`read-only/producer/kernel-source` means an existing *authentic* kernel source workdir. The private build copy must contain the exact kernel `7.2.13-c2a`, signed input/output SHAs recorded in ISSUE-87 and the Kbuild source symlink. The clang/LLD version 22.1.3 was actually checked from the producer's native sysroot. No project tarballs, ELF bytes or private kernel files are added to Git. Paths above are placeholders; they must never be pasted unmodified as a build command.

## Actual metadata experiment (not compiled)

The original unmodified recipe environment reported `DEPENDS="pkgconf-native gcc-cross-arm virtual/compilerlibs virtual/libc"` and `KERNEL_CC=arm-oe-linux-musleabi-gcc ... -fuse-ld=bfd`. After the new gated metadata variant, **actual `bitbake -e catplay-g-iphone` PASS** reported `DEPENDS="pkgconf-native"`, `INHIBIT_DEFAULT_DEPS="1"`, and `KERNEL_CC="clang"`, `KERNEL_LD="ld.lld"`, with the externally staged source/kernel paths. An actual guarded `bitbake -n -c package catplay-g-iphone` **PASS** then planned **522 tasks**, with **zero GCC-cross/GCC-runtime/linux-sunxi compile/configure/shared-workdir tasks** while retaining `catplay-g-iphone:do_compile`, `do_install`, `do_package`. After removing unnecessary `pkgconf-native` locally and pinning absolute paths to the already-built Clang22.1.3/LLD/LLVM tools, a **second genuine guarded `bitbake -n -c package` also PASS**: still exactly **522** tasks, no duplicate cross-GCC/runtime/kernel task. The final real private log `build/issue87-yocto/logs/issue147-reduced-bitbake-n-30b3acc1f0.txt` accounts for **518 normal running tasks + 2 explicitly marked noexec tasks + 2 BitBake already-current tasks**, with **zero unexplained task slots**. `.ci/check-v851se-yocto-taskgraph.py` independently reports `safe_to_execute_without_rebuild=true` and `true_yocto_package_pass=false`. `safe_to_execute_without_rebuild` means only the absence of the identified duplicate GCC/kernel work; it is **not a claim of adequate storage, credentials, CPU budget, complete sysroot, a completed package or live device acceptance**.

The reduction is real and significant (**1,109 -> 522 planned tasks**), but **522** still includes numerous host-native package dependency builds (`rpm-native`, `dwarfsrcfiles-native`, library tooling). The existing host had roughly **54–55 GiB disk free** against its BitBake 50-GiB stop threshold and only ~5 GiB of usable safety headroom. A full 522-task execution is therefore **not approved or safe by extrapolation**. Changing hash equivalence to empty was tested and explicitly rejected by the Yocto `OEEquivHash` handler; it was reverted in private local.conf. The host BitBake lock later became BUSY; we did not bypass it or run competing metadata/build commands.

## Required final gate

1. Obtain the coordinator-only reviewed `orch` reconciliation of **blocked ISSUE-87** and the **exclusive host-heavy-build logical resource**, with an independently confirmed clean OS lock. The user requested continuation, but a user message is not an `orch` coordinator grant.
2. Real final private local.conf has already been independently `-n` checked and all 522 graph slots classified: the expensive GCC/kernel chain is absent. Next verify taskhash compatibility for any *genuine* native sstate reuse, reduce the large native packaging chain further, or secure safely reviewed additional disk headroom. The shared host safety floor is **not** automatically waived by this source change. No fabricated sstate, stamp import or dependency-free fake Yocto package acceptance.
3. Under a legitimate host-heavy lease, use serial, memory/PSI/disk-limited **real** `bitbake catplay-g-iphone -c package` with its genuine upstream dependencies. Retain real workdir `image` and `packages-split`, then check five ARM32 relocatable `.ko`, SHA-256, actual `7.2.13-c2a` vermagic and `.ci/check-v851se-kernel-gadget-abi.py --validate-package-split` against that actual root.
4. This does **not** authorise device boots, module insertion, USB/AP actions, production TLS credentials, flash, staged FIT image or ISSUE-5 release.
