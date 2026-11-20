# V851SE wireless → integration acceptance handoff (proposed, not transferred)

**Status:** complete technical handoff candidate at `work/v851se-wireless`; awaiting **user/coordinator decision** to consolidate. Writing this document does not freeze this branch, merge anything, authorise staging changes, transfer live-device responsibility, or change schedules. Coordinator's proposal: `port/v851se-i2c:docs/agents/v851se/COORDINATOR-STREAM-CONSOLIDATION-2026-11-21.md` (2026-11-21). The existing wireless source owner remains on-demand for actionable failed target checks or a reviewed RF/regulatory-policy question.

## Source of truth and established evidence

- **Git branch:** `dawnha/work/v851se-wireless` in `/data/workspace/git-remotes/catplay-firmware.git`; worker-only changes, no staging promotion. Private source path `/data/workspace/v851se-wireless-sources/aic8800` is a *local convenience*, **not** an integration Git artifact.
- **Exact public Radxa vendor source:** `6e076049b719ac2ff7ce5c92786a680407b11cdb`; product recipe `meta-carlinkit-mini/recipes-bsp/aic8800/aic8800_git.bb` preserves this pin. Locally replayed **25 vendor Debian + 13 product patches** in their effective order with recipe-equivalent CRLF normalization. **38/38 PASS**, **0 fuzzy hunks**, 92 line-offset adjustments. Output JSON `/tmp/v851se-wireless-patch-chain-20261120.json` is local only; run the reproducible script in a new builder instead of assuming its temporary-path persistence. Fully patched BSP `CONFIG_PREALLOC_TXQ ?= n`, top-level TXQ and RX preallocation `n`, FDRV retains inherited overrideable TXQ config. Static BSP/FDRV source producer/consumer checks PASS; this is **not Kbuild**.
- **Host suite:** with pinned AIC source, separate official BusyBox 1.37.0 source and extracted genuine GNU ARM binutils, `141/141 PASS` (details below). Portable no-source mode: **138 tests executed, 11 expected skips**, no failures. Regression fixtures include real ARM ET_REL assembly, legitimate debug stripping and mutated loadable code/relocations, without any Linux kernel/AIC module compilation.
- **Historical target compilation, not current source:** prior BitBake text-only AIC ABI report from run #44455261373 at old `34ae7f2` proves *three ELF32 ARM relocatable* AIC modules with `7.2.13 ARMv7 p2v8` vermagic, FDRV `depends=aic8800_bsp`. The earlier reported package-split failure was the `aic8800-dbg/.debug` duplicate-copy false positive, fixed later on this branch. Do **not** mark later source patches, exclusive-owner split, ELF allocated-content comparison or generated pkgdata as target-validated based on this earlier build.
- **Historical rootfs package names only:** local read-only `run-44428782779/open/c2a-initrd-image-v851se-yunlian.manifest` verified **14/14 radio entries among 51 package rows**, manifest SHA-256 `65b3e1d5a73ffaed44b016acfd43761916b8741ff2acede3cfaf0294b4b30d64`. This does not prove actual executable links, readiness, module loading or current-source image assembly.

## Ready-to-run acceptance matrix on a reviewed, private, same-head local build

Before interpreting outcomes, require actual BitBake `MACHINE=v851se-yunlian`, target Linux 7.2.13 `kernel.release` plus effective `.config`, and the *same reviewed firmware/engine source heads*. Ensure actual AIC and NVRAM `do_install` and `do_package` have run (warm sstate-only output can leave missing recipe workdirs); preserve `RM_WORK_EXCLUDE` for both. Retain outputs privately: no binary `.ko`, stock NAND, regulatory secret, D80 firmware or NVRAM may be published. Pass only minimal text JSON summaries to coordination.

| Gate | Executable | Required private input | Exact acceptance / remaining caveat |
|---|---|---|---|
| Vendor source and patch order | `tools/v851se-wireless/check_aic_patch_stack.py --source SOURCE --patch-bin PATCH --report REPORT` | pinned vendor checkout and real GNU patch | 25+13 replay PASS, zero fuzz, effective disabled TXQ/RX options and BSP/FDRV static symbol contract; **not compiled** |
| Kernel module ABI | `check_module_abi.py --root BUILD --kernel-release-file KERNEL_RELEASE --report REPORT` | retained `tmp*/work/*/aic8800/*/image/`, `Module.symvers`, target `kernel.release`; `readelf` | Three ELF32 little-endian ARM ET_REL `.ko`, identical `vermagic`, FDRV→BSP dependency, BSP owned `get_sdio_func`/`aicbsp_set_subsys`, exact full kernel-release match; NOT on-device modprobe |
| Split ownership and byte provenance | `check_package_contents.py --root BUILD --nvram-reference TRACKED_NVRAM_FILES --report REPORT` | same AIC/NVRAM `image` + `packages-split`, tracked NVRAM Git inputs; `readelf` | Exact six D80 firmware + two NVRAM bytes, no extra D80 payloads or duplicated wrong package owner, all three split `.ko`; debug stripping only if loadable sections and runtime relocations match, no mixed workdirs |
| Generated dependencies | `check_runtime_pkgdata.py --root BUILD --report REPORT` | generated `tmp*/pkgdata/v851se-yunlian/runtime` | `aic8800` depends on three split modules, FDRV depends on BSP; `hostapd`, `bluez5`, `busybox`, `dbus-1`, `libdbus-1-3`, HCI UART and static wireless regdb pkgdata present; rootfs inclusion is separate |
| Actual rootfs inventory | `check_rootfs_radio_manifest.py --manifest MANIFEST --report REPORT` | newly built target image package manifest | 14/14 required radio packages installed; exact revision-specific image manifest rather than historical baseline |
| AP helper paths | `check_radio_applets.py --rootfs ROOTFS --busybox-config EFFECTIVE_BUSYBOX_CONFIG --report REPORT` | private extracted rootfs, *generated* BusyBox `.config` | usable target-namespace `/sbin/ip`, `/usr/sbin/udhcpd`, `/usr/sbin/hostapd`, `/etc/init.d/hostapd` file links + configured IP/IPv6/DHCP applets; does NOT prove actual daemon runs |
| AP/P2P policy | `check_hostapd_policy.py --config RENDERED_AP --expected-country POLICY --p2p-config RENDERED_P2P --report REPORT` | actual rendered configs and **independently approved** board regulatory-country choice | Explicit matching AP/P2P country, WPA2/CCMP, channel/band sanity, no SSID/PSK leaks. Not evidence of wiphy/regdb permission, country legality or on-air operation |

Use script path `tools/v851se-wireless/<name>.py` for each abbreviated executable name above. The **rootfs, generated BusyBox config, actual rendered AP/P2P config, and current same-head target module ELF/pkgdata do not yet exist as verified local evidence**. Kernel owner's private cold BitBake currently covers Linux only, and explicitly masks three absent CatPlay app source recipes; do not treat that as complete wireless/app build capability or launch another competing builder.

## Regulatory/physical decisions reserved for coordinator and runtime

`HOSTAPD_ULTRA` presently selects 5 GHz channel 48 **without** explicit `country_code`. The separate `P2P_ULTRA` source includes `country=CN`. Do not infer `AU` from the developer's locale, copy `US` from a reference PCB, or silently retain `CN` as approved. Select legal region/channel only from actual V851SE device/driver/regdb capabilities and approved deployment policy, then inspect **rendered** AP/P2P configs. The static parser intentionally fails until this is resolved. It does not transmit RF.

`wlan0`, SDIO PE5 path, actual HCI UART/BlueZ interface, AP association, DBus service readiness, DHCP behaviour, roaming/reconnect, MFi/USB interplay and 64 MiB memory footprint remain hardware/combined-runtime gates. Runtime branch owns IPv4 `/24` and `ip addr replace`/daemon-error improvements; integration must preserve the **newer runtime** implementation rather than reverting to the older one embedded in the wireless branch. Only the dedicated stock-USB worker is authorised to contact the actual dongle, within its own bounded permissions. No firmware publishing, NAND/flash/FEL/recovery experiment or staging promotion follows from any wireless host test.

## Repeatable independent host validation

```sh
ARM_GNU_TOOLCHAIN_BIN=/data/workspace/v851se-boot-local-toolchain/extract/usr/bin \
LD_LIBRARY_PATH=/data/workspace/v851se-boot-local-toolchain/extract/usr/lib/x86_64-linux-gnu \
BUSYBOX_SOURCE=/data/workspace/v851se-wireless-sources/busybox-1.37.0 \
AIC8800_SOURCE=/data/workspace/v851se-wireless-sources/aic8800 \
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tools/v851se-wireless -p 'test_*.py' -q
python3 tools/v851se-wireless/check_aic_patch_stack.py \
  --source /data/workspace/v851se-wireless-sources/aic8800 \
  --patch-bin /data/workspace/v851se-boot-bin/usr/bin/patch \
  --report /tmp/v851se-wireless-patch-chain-20261120.json
```

Do not require private paths from the examples to exist on an integration builder; supply equivalent pinned-source and host-tool locations. All current private files stay off Git. This handoff is a **proposal only** until coordinator/user explicitly consolidates the streams.
