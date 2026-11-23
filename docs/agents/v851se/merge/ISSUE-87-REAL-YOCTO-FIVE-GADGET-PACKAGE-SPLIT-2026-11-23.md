# ISSUE-87 — actual Yocto five-module package split: accepted offline

**2026-11-23 AEDT, v851se-yunlian / Linux `7.2.13-c2a` / Clang 22.1.3.** This is genuine host-only `bitbake -c compile`, `-c install`, and `-c package` acceptance of the actual recipe, **not** a flashable firmware, deployed `.ipk` repository, live USB insertion or boot/recovery proof. It completes the precise scoped build/package-split gate of ISSUE-87. ISSUE-5/target release remain separately blocked.

## Authentic build and provenance

- Source recipe: `meta-catplay/recipes-apps/catplay-g-iphone_git.bb`, official `catplay-g-iphone.tar.gz` pinned source and its scoped strict-prototypes fix with legitimate `Upstream-Status: Pending`. No binary artifact has been checked into Git.
- Kernel source: existing owner-built actual Linux `7.2.13-c2a`; read-only canonical kernel source and independent **integration-owned** Kbuild output copy, with pinned SHA-256 of `.config` (`10f39d0d...`), `Module.symvers` (`4b2ca735...`) and ARM `Image` (`03c4c638...`). Added explicit kernel-abiversion and empty localversion checks after copying **the real original owner staging metadata** into own ignored output.
- Compiler/linker and `.modinfo` extraction: actual Clang/LLD/LLVM 22.1.3 from original owner's kernel native sysroot. In isolated `build/issue87-yocto/build/conf/local.conf`, `CATPLAY_OFFLINE_VERIFIED_KBUILD=1`, `INHIBIT_DEFAULT_DEPS=1`, private STAGING paths, absolute LLVM paths, `LLVM=1`, `ARCH=arm`. Off by default in the tracked recipe; normal builds remain unchanged. `module.bbclass` and `kernel-module-split.bbclass` remain the real unchanged Yocto implementations.
- No network: real `BB_NO_NETWORK=1`; source `PREMIRRORS` use the owner's existing **read-only** verified source download mirror, and sstate mirror read-only, with BitBake's own signature validation. Exclusive orch grants `host:dawnha-heavy-build`/`host:dawnha-build`, guarded own write-path, shared `kernel-bitbake.lock`, serial BitBake `BB_NUMBER_THREADS=1`, `PARALLEL_MAKE=-j1`, bounded process lifetime and memory PSI/disk floor.

## Root cause and narrow lawful dependency cut

A default module recipe inherited unnecessary GCC15 and full Linux7.2 tasks (original 1,109-task graph). The separately independently reviewed ISSUE-147 opt-in eliminates their specific cross-GCC default dependency and `make-mod-scripts:do_compile` edge when actual external Clang/Kbuild outputs are verified. In a genuine isolated Yocto `-n`, the graph fell to **522**, with no GCC/kernel rebuild.

The next package-chain blocker was genuine native `elfutils-0.194` source missing offline, transitively through generic `rpm-native` and `dwarfsrcfiles-native` default `PACKAGE_DEPENDS`. For **these five unstripped `.ko` kernel modules only**, `process_filedeps` is intentionally a no-op (`SKIP_FILEDEPS=1`) and debug-source splitting is intentionally disabled (`INHIBIT_PACKAGE_DEBUG_SPLIT=1`), so the private recipe override removes only `rpm-native dwarfsrcfiles-native` from `PACKAGE_DEPENDS`. This is not a global weakening of Yocto checks: no unrelated recipe is affected and all real `kernel-module-split` code still runs. `INHIBIT_PACKAGE_STRIP=1` preserves full ELF and `.modinfo` for independent checks. `file-native` remains a genuine dependency. Kernel module subpackage dependency metadata still derives from real `.modinfo` via `kernel-module-split`.

`kernel-module-split` itself invokes generic `OBJCOPY` (not `KERNEL_OBJCOPY`), so a further **private recipe-only** assignment of `OBJCOPY=${CATPLAY_OFFLINE_LLVM_BIN}/llvm-objcopy` was required after a real `do_package` failure on missing GNU cross-objcopy. This successfully performed the real modinfo extraction, rather than bypassing packaging. No stamp was forged, copied or marked successful manually.

Final isolated `bitbake -n -c package catplay-g-iphone` reported **150 tasks, 145 already up-to-date**, with five genuine recipe jobs scheduled: `do_deploy_source_date_epoch`, `do_configure`, `do_compile`, `do_install`, `do_package`. No GCC/kernel recompilation jobs. Final real `bitbake -c package catplay-g-iphone` executed **and succeeded for all five**, including real five-module compile/install/packaging. Final task log is in the ignored private `build/issue87-yocto/logs/issue87-real-yocto-package-2006042.log` with `NOTE: Tasks Summary: Attempted 150 tasks of which 145 didn't need to be rerun and all succeeded.`

## Actual artifacts and evidence

Actual BitBake recipe root (ignored/unpublished): `build/issue87-yocto/build/tmp/work/v851se_yunlian-oe-linux-musleabi/catplay-g-iphone/git/`.

`image/lib/modules/7.2.13-c2a/updates/` contains **exactly five** genuine installed ARM ELF relocatable modules, also each in the matching **real Yocto** `packages-split/kernel-module-<name>-7.2.13-c2a/lib/modules/7.2.13-c2a/updates/`:

| Module | Package | Real SHA-256 (installed and package-split identical) |
| --- | --- | --- |
| `g_iphone.ko` | `kernel-module-g-iphone-7.2.13-c2a` | `10eb865b911389e96c33d68052ecb8f10c51edac6760f21ae026d29d319e9df3` |
| `iap2_char.ko` | `kernel-module-iap2-char-7.2.13-c2a` | `aba7d72feaab414b4ebcc96fafd2b350ed7c1228f6596986236f5539c6a25642` |
| `iap2_hid.ko` | `kernel-module-iap2-hid-7.2.13-c2a` | `5d5f4db4bb682b4362660a418eb6a067fca5f6d88811c1d086f9e560d10a6be7` |
| `iap2_usb_bulk.ko` | `kernel-module-iap2-usb-bulk-7.2.13-c2a` | `27483dec1c8ae362bfb238f9fa0f6b071b4ef2b2d5cd90d16f6d13d78b2e81b4` |
| `iap2_scan.ko` | `kernel-module-iap2-scan-7.2.13-c2a` | `a403c47f1a2583f73ba7955b059a9856efb163d3e3f826cc27b2572fa97f9520` |

The existing **independent strict checker** `.ci/check-v851se-kernel-gadget-abi.py --root build/issue87-yocto/build --kernel-release-file build/issue87-private/kernel/include/config/kernel.release --kernel-config-file build/issue87-private/kernel/.config --validate-package-split --report build/issue87-yocto/logs/issue87-actual-packages-split-abi-acceptance.json` returned exit 0, `module_count: 5`, `package_split_validated: true`, `resolved_kernel_config_features_validated: true`, release `7.2.13-c2a`, vermagic **`7.2.13-c2a ARMv7 p2v8`**, ELF32 ARM ET_REL, same bytes+hashes in `image` and real `packages-split`. Actual report stays **private**, containing hashes/metadata, not module bytes. The final `.ci/tests/test_*.py` suite: **110 total tests, 109 passed and one expected skip**; official patch source fixture also PASS. No fabricated package directory, sstate stamps or synthetic acceptance.

## Remaining boundaries

- **`do_package_write_ipk` has not run.** This report proves authentic Yocto `packages-split` (scope of ISSUE-87), not a finished installable `.ipk` file or signed package repository.
- No target device, live USB, recovery mode, CarPlay enumeration, runtime loading, MFi protocol or network/AP test was attempted. This is a host build/ABI gate only.
- No release/FIT/UBI/flash operations authorised by this ticket. Further kernel image integration, external gadget boot, CMA and safe recovery requirements of ISSUE-5 still need separate approval and validation.

**Acceptance recommendation:** source/build/package evidence is ready for independent review. The untracked/private Yocto scratch should remain available until review, not rewritten into public Git binaries.
