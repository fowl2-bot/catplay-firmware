# V851SE kernel module staging evidence (offline, nonflashing)

**Canonical target:** built Linux `7.2.13-c2a` ARM kernel (`Image`, `vmlinux.o`, `System.map`) from ISSUE-3. No hardware operation is involved.

## Read-only kernel export recovery

The completed `linux-sunxi:do_compile` already produced genuine `vmlinux.o` and a native `scripts/mod/modpost`; because it did not execute `do_compile_kernelmodules`, its `Module.symvers` is absent. We generated the **built-in** exports using the pinned native Kbuild tool from a symlink named exactly `vmlinux.o` inside the kernel role's authorised output directory. See `generate-v851se-kernel-exports.py`.

Verified input `vmlinux.o` SHA-256: `4707458c9a7fe16d0979163c7b63fd76bbb6f75b6191ad8ec5e329526db2cb7e`.

Verified 7,838-line generated `Module.symvers` SHA-256: `33f56a3941fc323c4407b144f4cfbd89ff8d0780c7a48ccd12f56dfeb4a4e88d`.

`CONFIG_MODVERSIONS` is disabled, so CRC fields are zero; that alone is not an error. The generated table does **not** contain exports from the three configured but unbuilt in-tree modules (`BT_RTL`, `BT_HCIUART`, `CRC_CCITT`).

## CatPlay USB source API compatibility preflight

The external five-gadget-module source uses the upstream USB API and ships a
private copy of `libcomposite/composite.c`. Its `EXPORT_SYMBOL_GPL(...)`
lines in that copied file are **commented out**; therefore they do not by
themselves prove a duplicate-export build failure. Crucially,
`usb_gadget_register_driver()` is **a kernel header macro** in Linux 7.2,
expanding to `usb_gadget_register_driver_owner(driver, THIS_MODULE,
KBUILD_MODNAME)`. The actual exported symbol is `*_owner`, not
`usb_gadget_register_driver`.

The strict export preflight now checks 16 relevant kernel link symbols from the
real built-in Kbuild symbol table and the resolved device USB/role Kconfig
flags. This is a **source/API availability audit only**; C structure-layout,
module linking, live UDC binding, and runtime USB role switching are not yet
verified. In particular, `/sys/class/usb_role` presence is not guaranteed by
CONFIG_USB_ROLE_SWITCH=y alone.

## Minimal offline staging preflight

`stage-v851se-kernel-exports-offline.py` copies the **existing real** Kconfig, `kernel.release`, generated ARM headers, `System.map`, actual recovered `Module.symvers`, and Kbuild's `scripts/basic` into an explicitly **non-Yocto** directory under this role's authorised worktree. It also derives `scripts/module.lds` from the pinned kernel `scripts/module.lds.S` using Debian GCC12 `cpp-12` and the real kernel config. Its manifest is named `OFFLINE_STAGE_NOT_OFFICIAL.json` and records the source paths and SHA-256 hashes. A staged bundle is small (about 3 MiB).

The committed offline staging generator and six fixture tests permit source-side reproducibility and highlight ABI mismatches without changing the pinned Yocto cache. The generated data is local-only at `.ci/exports-offline-untracked/offline-staged-7.2.13-c2a/` and intentionally gitignored.

## **Not yet completed**: authoritative Yocto staging and five external `.ko`

The separate original private build directory remains outside ISSUE-90's Rhizome write reservation. Do **not** run BitBake there, copy this preflight bundle over its contents, or present the offline replica as `${STAGING_KERNEL_BUILDDIR}`.

With an explicit new exclusive scratch-write resource, first run a guarded single-task `bitbake -c compile_kernelmodules linux-sunxi` (which depends on `do_shared_workdir`). Yocto is responsible for installing **all** real headers, `kernel-abiversion`, Kbuild-generated `scripts/module.lds`, and real `Module.symvers` including in-tree module dependencies. Then run the strict `check-v851se-kernel-module-exports.py --kernel-build-dir ... --staging-kernel-builddir ...`. This must fail until the real original build and staging paths contain their outputs.

Integration ISSUE-87 independently owns the build/install of five CatPlay gadget modules (`g_iphone`, `iap2_char`, `iap2_hid`, `iap2_usb_bulk`, `iap2_scan`) and actual ELF32 ARM/vermagic/package-split validation. None of those have been built or boot-tested by ISSUE-90. No LTS investigation or device flashing.

## 2026-11-23: three **real in-tree** ARM Kbuild modules, isolated from Yocto scratch

Kernel3's ISSUE-90 continued while Rhizome refused a private Yocto scratch write
lease. We copied only the **previously built 220 MiB kernel output directory**
into the **owned, gitignored** `.ci/exports-offline-untracked/isolated-kbuild-modules-7.2.13-c2a/`
under `/data/workspace/v851se-stream-kernel/`. The copy's generated `Makefile`
was edited to set `KBUILD_OUTPUT` to this own output path; its `source` symlink
points to the unchanged, pinned private original source tree **read-only**.
The original Image (`03c4c638...`), `.config` (`10f39d0d...`) and `vmlinux.o`
(`4707458c...`) were verified byte-identical both before and after.

Under an exclusive OS `kernel-bitbake.lock` opened **read-only**, a Python
supervisor imposed `-j2`, 850-second timeout, 1.5 GiB MemAvailable floor,
combined low RAM + swap and sustained memory-PSI cutoffs. This was **direct
Kbuild, not BitBake**. First attempt was blocked while Kbuild tried to rebuild
its host tools using native Clang without host C headers. To solve it without
changing the shared toolchain, we created a private host GCC12 sysroot in the
owned ignored directory: symlink headers/libc linker files from the previously
extracted Debian GCC12 and link `libc.so.6`, `libgcc_s.so.1`, `ld-linux` from
the existing Yocto uninative runtime. The host compiler's own runtime
`LD_LIBRARY_PATH` must NOT include the old uninative libc, which has
incompatible GLIBC_PRIVATE symbols. The self-contained host toolchain was
verified by compiling, linking and running a trivial program before the
kernel module compile.

A successful first `make -C OWN_OUTPUT -j2 ARCH=arm LLVM=1 LLVM_IAS=1
CROSS_COMPILE=arm-oe-linux-musleabi-
HOSTCC="PINNED_GCC12 --sysroot=OWN_HOST_SYSROOT -static-libgcc" modules`
completed in ~25 seconds. **Important ABI correction:** direct Kbuild without
`LOCALVERSION=''` appended an unwanted `+` to UTS release and module vermagic
(`7.2.13-c2a+`). The original authentic Yocto `run.do_compile` explicitly
exports `LOCALVERSION=''`. Re-running the standalone `make modules` with
**`LOCALVERSION=''`**, `KBUILD_BUILD_USER=oe-user`,
`KBUILD_BUILD_HOST=oe-host`, and `KBUILD_BUILD_VERSION=1` corrected the release
and relinked the modules in ~5 seconds. This is the accepted **offline-only**
module evidence:

| Actual ARM ELF32 ET_REL module | SHA-256 | Bytes | Vermagic |
|---|---|---:|---|
| `drivers/bluetooth/btrtl.ko` | `daf2a50ec0cf6a3be5be8f917211cb92f3e5b1725090895a0fab033d74eac946` | 26960 | `7.2.13-c2a ARMv7 p2v8` |
| `drivers/bluetooth/hci_uart.ko` | `87f652ae2049bdadd807fa634eb2cbe1f0519c10eab0d5bff9aeb20499f7c0e2` | 53772 | `7.2.13-c2a ARMv7 p2v8` |
| `lib/crc/crc-ccitt.ko` | `9f660e2b1a6923fd9c4ec4b8edffddaf69d3ee2dd82b147a495b7c40fccdda6e` | 3568 | `7.2.13-c2a ARMv7 p2v8` |

Real Kbuild `Module.symvers`: **7,852** distinct exports, SHA-256
`4b2ca735531767419dde992fdae3b70866e67734c7263a5f2d1b8e90bc0a9a48`;
7,838 pinned unchanged built-in exports plus exactly 14 expected exports
from the three in-tree modules (`btrtl` 8, `hci_uart` 4, `crc-ccitt` 2).
Kbuild generated `scripts/module.lds` SHA-256
`7876684ad54a70efb9d4bb4eadf6ccabbd84574449e72495036f04c2227f073a`.

Independent fail-closed checker `.ci/check-v851se-kernel-internal-modules.py`
checks all original Image/config/vmlinux.o SHA values, copied release headers,
ARM ELF class/architecture/relocatable type, each actual `vermagic`, real
export inclusion and exactly 14 new module exports. Its fixture tests include
wrong `+` release, missing exports and wrong architecture. No binaries are
committed to Git; generated files/logs remain under
`.ci/exports-offline-untracked/`. All final original private Yocto files remain
unchanged; **original Yocto `Module.symvers` and staged kernel-abiversion are
still absent**. The strict official checker
`check-v851se-kernel-module-exports.py` now explicitly rejects bundles
carrying `OFFLINE_STAGE_NOT_OFFICIAL.json` rather than accidentally reporting
an offline replica as authoritative.

**Still blocked:** Real `${STAGING_KERNEL_BUILDDIR}` under an authorised
Yocto `do_shared_workdir` / `do_compile_kernelmodules` task, then integration's
five actual out-of-tree CatPlay gadget `.ko` and package ABI/vermagic. Isolated
kernel modules and symbols are real Kbuild output, but **not official Yocto
proof and not proof of live device/module functionality**. Do not flash or
promote firmware on their basis.

**Regression proof at ~04:26 AEDT:** 114/114 unit tests PASS; actual
compiled Image+matching board DTB 64MiB artifact gate PASS; actual isolated
3-module ELF/vermagic/14-new-exports gate PASS. The official Yocto staging
checker deliberately returns `BLOCKED: offline replica is not official Yocto
staged kernel artifacts` on the old 3 MiB preflight bundle. This protects
against accidental acceptance based solely on file-copy lookalikes.

## 2026-11-23 04:30 AEDT: **Authoritative Yocto staging achieved**

The meta Rhizome queue coordinator registered the exact private build scratch
write path and heavy-host resource for a **fresh** ISSUE-90 attempt. Under
Rhizome guard and kernel-bitbake OS flock, kernel worker ran the actual
`bitbake -c compile_kernelmodules linux-sunxi` target, NOT a file-copy
simulation. Yocto reported **808/808 tasks successful** including authentic
`do_shared_workdir` and `do_compile_kernelmodules` (task log
`/data/workspace/v851se-kernel-target-trial-20261120/logs/kernel-modules-j2-2h-psi60-20261123-042858.log`).

The **authoritative kernel staging directory** is now:

`/data/workspace/v851se-kernel-target-trial-20261120/build/tmp/work-shared/v851se-yunlian/kernel-build-artifacts`

The real `.ci/check-v851se-kernel-module-exports.py` gate returns **PASS**:
original/staged `.config` SHA `10f39d0d...` identical, `kernel-abiversion`
and `kernel.release` exactly `7.2.13-c2a`, all 16 required kernel exports
and 4 USB/MUSB/role Kconfig flags present, and full 7,852-export
`Module.symvers` byte-identical in original B, official staging and the
independently compiled isolated Kbuild reference (SHA-256
`4b2ca735531767419dde992fdae3b70866e67734c7263a5f2d1b8e90bc0a9a48`).
Actual Kbuild linker scripts all SHA `7876684ad54a70efb9d4bb4eadf6ccabbd84574449e72495036f04c2227f073a`.

The genuine Yocto in-tree `.ko` have matching `7.2.13-c2a` vermagic:
`btrtl.ko` SHA `daf2a50e...`, `hci_uart.ko` SHA `cfb727e7...`,
`crc-ccitt.ko` SHA `9f660e2b...`. Original Image/DTB 64MiB static gate
still PASS. All build processes exited, OS lock FREE and private `local.conf`
restored to default `PARALLEL_MAKE=-j1`, `BB_NUMBER_THREADS=1`.

The earlier isolated/non-Yocto output still exists as **independent
reproducibility evidence**, but is no longer needed to approximate the staged
ABI. For the official kernel module dependencies, use only the new real
`${STAGING_KERNEL_BUILDDIR}`. The **five external CatPlay gadget modules**
remain separately unbuilt under integration ISSUE-87; runtime USB gadget,
FIT/root/UBI/CMA boot and flash approval remain unverified and prohibited.
