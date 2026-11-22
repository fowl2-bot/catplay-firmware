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
