# ISSUE-347 — Reviewed V851SE radio source repin (27 November 2026)

**Scope:** Source-only repin of AIC8800/NVRAM recipes and exactly three reviewed patches. No Yocto task, original shared `TMPDIR` mutation, live USB, radio, NAND or firmware action. Executed only while no BitBake/worker process was active and `/data/workspace/v851se-kernel-target-trial-20261120/locks/kernel-bitbake.lock` was unlocked. Integration ISSUE-256 currently owns the original `TMPDIR` resource; ISSUE-280 intentionally blocked. Do not run any competing build.

The kernel-owned `meta-carlinkit-mini` overlay was still at the old recipe revision while integration had compiled and independently reviewed the actual module/package split. Copied the following five exact blobs from **integration-published reviewed CatPlay commit `d17a3bbbc8e885e4ab505ea18cdbd22c4efa72ab`** into the kernel branch, verifying source with both `git show` pinned blobs and the integration checkout. These were the *only* source changes.

| Relative path (within `meta-carlinkit-mini/recipes-bsp/`) | SHA-256 |
|---|---|
| `aic8800/aic8800_git.bb` | `b680c964ab18bbb92dcd4ae68160f55c62c24f7f0191c41d0bcc5e699993c3ff` |
| `carlinkit-mini-nvram/carlinkit-mini-nvram_git.bb` | `6172f9a6985491366ef594f3904b50e5eea7b9d3a0b4785cffb5fd744cf3b014` |
| `aic8800/files/bsp-prealloc-txq-off.patch` | `dd3f869b6f98fabc7c0b5c81992d98d6505918e6ef4661b893e28e1d7a03cb2e` |
| `aic8800/files/he-radiotap-zero-init.patch` | `82731f158c938333069955069758f1ada53c4b380edb13a8ab694ee547312d08` |
| `aic8800/files/logger-ring-name-safety.patch` | `430da388efac168748258d0f9c25590a95c51d9146f0b3222eba1af229768b45` |

The exact reviewed recipe sets `B = "${S}"` for actual out-of-tree Kbuild output, includes each patch once in SRC_URI (netlink logger bounded name/zero init, HE radiotap zero init, 64 MiB BSP prealloc override), removes the broad installed-vs-shipped QA exemption, installs precisely six D80 U02 firmware blobs and retains existing other family splits. The NVRAM recipe installs **only** `aic_userconfig_8800d80.txt` and `aic_rf_calib.bin`; the six D80 firmware blobs belong to AIC, not NVRAM. Reviewed integration ISSUE-238 already compiled real AIC/NVRAM package outputs with this recipe/patch contract; this change does *not* rerun those builds.

**Do not blindly repin the whole integration branch:** The kernel owner's `meta-sunxi/recipes-kernel/linux-sunxi/linux-sunxi_git.bb` retains the necessary quoted `C2A_KERNEL_EXTRA_CONFIG[CONFIG_LOCALVERSION] = '"-c2a"'` override matching the genuine compiled Linux 7.2.13-c2a ABI. The separate integration branch has removed this line; copying it would risk the previously demonstrated `7.2.13` vs `7.2.13-c2a` mismatch. The original kernel machine config, compiler sysroots and stamps are unchanged.

**Follow-up integration task:** BitBake must discover the new radio recipe signatures normally; **do not force old stamps, copy pkgdata, or assert hash equivalence**. Original `TMPDIR` belongs to integration until a reviewed handoff. The sole remaining ISSUE-256 runtime closure gap at this checkpoint is `kernel-7.2.13-c2a`: standard `kernel.bbclass` creates it from `kernel-base` (`PKG:kernel-base = kernel-${KERNEL_VERSION}`, `ALLOW_EMPTY`); the original kernel `do_compile`/`do_shared_workdir` stamps exist, but `linux-sunxi:do_install`, `do_package` and `do_packagedata` stamps and target kernel-base pkgdata have **not been produced**. Run genuine `bitbake -c packagedata linux-sunxi` under integration's original-build lease and pressure/child-cleanup guards; verify generated base provider and original AIC module runtime dependency closure. This has not been executed by this kernel role and may trigger real additional prerequisite work; no success claim until verified. A complete firmware image and device boot remain separate gates.

The fail-closed, offline, repeatable source manifest check is `python3 -B tools/check-v851se-radio-repin.py`. It verifies five approved SHA-256 blobs and the kernel version override, and **does not** claim ARM compile, pkgdata or hardware pass. Any future radio source change must update this manifest through normal independent review.
