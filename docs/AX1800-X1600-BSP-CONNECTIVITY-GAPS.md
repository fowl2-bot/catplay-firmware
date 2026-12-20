# AX1800 / X1600 BSP, connectivity and CatPlay cross-build gaps

Scope: offline source and toolchain analysis for Orch issue #739. No hardware was accessed, nothing was flashed, and no network source was fetched. Items marked **unverified** need upstream source, a build, or a device to settle.

Related work, not duplicated here:

- #71: closed Android Auto research on the Pi 5 with an AX1800 dongle. This document links to it as history only.
- #737: consolidated firmware status and provenance. Firmware hashes below are cited for the gap analysis only.
- #738: boot chain and NAND A/B recovery. The storage-layout question in section 4 is handed to #738.

Repo state analysed: `catplay-firmware` at `69b926b5d96cc613c6a19aa3011e6c85527e9ef1`.

## 1. Kernel and BSP

| Item | Source | Value |
| --- | --- | --- |
| Kernel recipe | `meta-carlinkit-mini/recipes-letux/linux-letux/linux-letux_6.18.bb` | `LINUX_VERSION = "6.18.36"`, `KBRANCH = "letux-6.18.y"`, `SRCREV = a3d00c045d89b4944df82a7648c382c3a9cb1d3c`, `LOCALVERSION = "-letux"` |
| Machine kernel settings | `meta-carlinkit-mini/conf/machine/include/clk-mini-ultra/kernel.conf` | `KERNEL_DEVICETREE = "ingenic/carlinkit-mini-ultra-nor.dtb"`, `KERNEL_IMAGETYPE = "uzImage.bin"` |
| Stock image | same file, comment at line 15 | uImage `Linux-4.4.94`, 3088384 bytes, created 2025-07-31 |
| Reference packages | `/data/workspace/catplay-reference`, HEAD `ae51f5c` | `vendor/firmware/ax1800/ax_202510270944.swu` (15,274,048 bytes; SHA-256 `300a6b2048270c0bd8ffd9ff58d7f125407f117188ef4125151433ceff4fb89f`), `vendor/firmware/ax1800/ax_202603120932.swu` (15,593,536 bytes; SHA-256 `ecf63d9e6d878a020fb7e204d9407c213d379eebee661816ae09de2ae9eac22e`), and `vendor/firmware/v851se/se_202507291728.swu` (22,881,280 bytes; SHA-256 `f85bf6c8630376fe52619d6de5dc9a31c7b1a046dd8873bb60c6837e3b085c60`). uImage headers: the two ax1800 files have a uImage header at offset 131072 whose name field (`Linux-4.4.94`) begins at 131104; the v851se file has a uImage header at offset 3108 whose name field (`ARM OpenWrt Linux-4.9.191`) begins at 3140 (header offset + 32). |

These are private vendor reference packages, not CatPlay releases or raw device backups. The SHA-256 values are provenance identifiers only, not evidence that the extracted components are compatible with the X1600 target or that integration works.

Checks done offline:

- The patch inventory is bidirectional: every patch named in `SRC_URI` of `linux-letux_6.18.bb` exists in `recipes-letux/linux-letux/files/`, and every patch file in that directory is named in `SRC_URI` except `0006-Change-Os-to-more-aggressive-Oz-for-CONFIG_CC_OPTIMIZE_FOR_SIZE.patch`, which is only referenced from a comment in the recipe (line 15). Patch `0032` is in neither `SRC_URI` nor the directory. Whether the comment-only `0006` file and the absent `0032` are intentional omissions is **unverified**.
- `do_kernel_configcheck` is disabled (`[noexec]`) because of a known kconfiglib and `transitional` Kconfig problem. The defconfig is therefore not checked against Kconfig in the build.
- Defconfig `meta-carlinkit-mini/recipes-bsp/carlinkit-mini-defconfig/files/clk-mini-ultra-nor_defconfig` enables `CONFIG_BT_HCIUART_AIC`, `CONFIG_BT_HCIUART_SERDEV`, `CONFIG_SERIAL_DEV_BUS`, `CONFIG_USB_DWC2_DUAL_ROLE`, `CONFIG_USB_CONFIGFS_NCM`, and `CONFIG_CRYPTO_DEV_INGENIC_AES`.

Gap 1.1: ABI jump from the stock kernel. Stock firmware runs Linux 4.4.94. The recipe builds 6.18.36. Nothing offline shows the 6.18 image boots on the device or that its DTB matches the stock bootloader's expectations. **Unverified.**

## 2. Device tree

File: `meta-carlinkit-mini/recipes-bsp/carlinkit-mini-defconfig/files/arch/mips/boot/dts/ingenic/carlinkit-mini-ultra-nor.dts` (502 lines).

- Includes `x1600.dtsi`. That file is not in this repo. It comes from the upstream letux kernel, so every label used here (`&uart0`, `&mmc1`, `&aic`, `&efuse`, `&sfc`, `&otg`, `&otg_phy`, `&i2c0`, `&i2c1`, `&gpa`) is checked only against the repo, not the include. **Unverified.**
- `compatible = "carlinkit,mini-ultra", "ingenic,x1600"`, `model = "Carlinkit Mini Ultra (AX1800M)"`.
- `&uart0` has `status = "okay"` and a `bluetooth` child with `compatible = "aic,aic-bt"`, `max-speed = <1500000>`, and `uart-has-rtscts`.
- `&mmc1` is the WiFi SDIO host, with `bus-width = <4>`, `broken-cd`, `vmmc-supply = <&reg_vcc_wifi>`, `mmc-pwrseq = <&wifi_pwrseq>`, and the `c2a,*` properties described in section 3. `&mmc0` is disabled.
- `wifi_pwrseq` drives `reset-gpios = <&gpa 30 GPIO_ACTIVE_LOW>` (WL_REG_ON). `reg_vcc_wifi` uses `gpio = <&gpa 29>`.
- `&otg` uses `dr_mode = "otg"` and `usb-role-switch`. `&otg_phy` uses `usb_phy_vcc`.
- `&sfc` uses a `jedec,spi-nor` device with NOR partitions. This matches the NOR machine name.

Gap 2.1: `&efuse { status = "enabled"; }` at lines 500-502. `"enabled"` is not a standard devicetree status value. The Linux OF helper `of_device_is_available()` treats only `"okay"` and `"ok"` as available, so this node is treated as disabled. Whether anything depends on the efuse driver is **unverified**. The fix is either `"okay"` or removal of the override, and the choice depends on what the stock DTB does.

Gap 2.2: Serdev binding for Bluetooth. The DTS puts the AIC Bluetooth node under `&uart0`. Patch `0014-bluetooth-add-basic-HCI-driver-for-AIC8800.patch` adds `hci_aic.c`, which matches `compatible = "aic,aic-bt"` and needs `BT_HCIUART_SERDEV`. Serdev child devices are created only when the UART controller registers itself as a serdev controller. A search of the committed kernel patches and `meta-sunxi` found no Ingenic UART serdev registration. So the `bluetooth` child may never probe on X1600. **Unverified.** Checking this needs the letux `drivers/tty/serial` source at `a3d00c04`.

Gap 2.3: MFi device node. `i2c0` is enabled with pinctrl `i2c0_pb`. The DTS has no child node at address `0x10` on bus 0, although `boot_platform.rs` expects an MFi device there (section 5). **Confirmed absent in the repo DTS.**

Note: The DTS has 8 `disabled`, 1 `enabled`, and 10 `okay` status values. Only the `enabled` value is malformed.

## 3. Connectivity (WiFi and Bluetooth, AIC8800)

- Recipe: `meta-carplay/recipes-radio/drivers/aic8800_git.bb`. `AIC_SRC = git://github.com/radxa-pkg/aic8800`, `SRCREV = 6e076049b719ac2ff7ce5c92786a680407b11cdb`, `inherit module`.
- The recipe sets no `COMPATIBLE_MACHINE` in the file read. Whether the module builds against 6.18 for MIPS X1600 is **unverified**. The patch set includes `fix-linux-7.2-sdio-build.patch` and `mips-pc-macro-fix.patch`, which suggest partial MIPS work but do not prove a build.
- The `c2a,*` properties are consumed. Patch `meta-carplay/recipes-radio/drivers/aic8800/ax1800.patch` reads `c2a,iopad_tune`, `c2a,iopad_ctrl`, `c2a,iopad_delay1`, `c2a,iopad_delay2`, `c2a,btmode_pin`, `c2a,btmode`, `c2a,uart_baud`, and `c2a,uart_flowctrl` from the SDIO host's parent node, which is `mmc1` in the DTS. These are not dead properties. Whether the values match the stock device is **unverified**.
- Firmware and calibration: `meta-carplay/recipes-radio/firmware/aic8800-nvram/` ships `aic_rf_calib.bin` and `aic_userconfig_8800d80.txt`. Packaging of `aic8800-fw-aic8800d80` is in the machine `MACHINE_FIRMWARE` list.
- Two Bluetooth drivers exist for AIC8800. The kernel patch `0014` (Ingenic tree) and `meta-sunxi/recipes-kernel/linux-sunxi/files/drivers/bluetooth/0002-bluetooth-add-basic-HCI-driver-for-AIC8800.patch` are both present. Both files are byte-identical (same SHA-256), so they describe the same driver. The Ingenic build should use only one. Which one the X1600 image needs is **unverified**.
- Patch `0004` has the subject `cdc-ncm: fix linking with generic CarPlay Headunits` (file `0004-cdc-ncm-fix-linking-with-generic-CarPlay-Headunits.patch`). It concerns USB NCM networking, not an MFi specification.
- Patch `0013` (`jz4740_mmc: fix broken compat with aic8800`) and patch `0022` (dwc2 quirks for X1600) are the other vendor-specific kernel changes in this area.

Gap 3.1: Two AIC8800 Bluetooth paths (kernel HCI driver and vendor module) with no recorded choice.

## 4. Storage and boot

- The machine `clk-mini-ultra-nor` and the DTS `sfc` node describe a 16 MiB NOR device. The existing document `docs/Carlinkit Mini Ultra.md` (102 lines) says AX1800M is X1600EN plus AIC8800 on 16 MiB NOR, and that an older AX1800 revision uses NAND that the flashing package does not support.
- Issues #737 and #738 describe NAND A/B layouts.

Gap 4.1: NOR and NAND conflict across repo docs and issues. This document does not resolve it. The boot chain and NAND A/B scope belongs to #738. **Needs an owner decision in #738.**

## 5. MFi and USB identity

- `meta-carlinkit/recipes-bsp/carlinkit-otalib/src/boot/boot_platform.rs` no longer hardcodes USB/MFi wiring per platform: `BootParams` reads it from the DT `boot-params` node (`main-udc`, `main-role-switch`, `main-rs-name`, `extra-udc`, `extra-role-switch`, `mfi-bus`, `mfi-addr`) and fails closed when required properties are missing or invalid. The Ingenic mini DTS declares bus `0`/address `0x10`; the i.MX DTS declares bus `1`/`0x11`; the V821 DTS declares bus `1`/`0x11`; the V851S3/V553 DTS declares bus `3`/`0x10`. `carplay_io()` returns these values as `(main_udc, mfi_bus, mfi_dev_addr)`.
- The DTS has no node for this device (Gap 2.3).
- `meta-carlinkit-mini/recipes-bsp/carlinkit-mini-flasher/files/reboot2recovery.py` defines the USB identity constants: `USB_VID = 0xA108`, `USB_PID = 0xEAEF`, `USB_VENDOR_REQ_VID = 0x05AC`, `USB_VENDOR_REQ_PID = 0x12A8`, `USB_VENDOR_REQ_TYPE = 0x40`, `USB_VENDOR_REQ_CODE = 0x88`, `USB_VENDOR_REQ_WINDEX = 0x0000`, and `USB_VENDOR_REQ_WVALUE = 0x0001`.

Gap 5.1: The bus 0 address `0x10` is taken from the Rust code. Nothing in the DTS or kernel config confirms that address on the X1600 I2C bus. **Unverified.**

## 6. CatPlay

- `meta-catplay/recipes-apps/catplay_git.bb`: `inherit catplay-src-bundle-local`, `CARGO_SRC_DIR = "c2a/catplay_c2a"`, `RDEPENDS` on `catplay-g-iphone`. It adds `RUSTFLAGS` for mipsel with `relocation-model=static -no-pie` and `-latomic` (via `-Wl,-Bstatic,-latomic,-Bdynamic`), and `LDFLAGS` with `-fuse-ld=bfd`.
- `meta-catplay/recipes-apps/catplay-g-iphone_git.bb`: an out-of-tree `g_iphone` gadget module built against `${STAGING_KERNEL_DIR}` with `KCFLAGS=-O2`. An optional `CATPLAY_OFFLINE_VERIFIED_KBUILD` path needs `CATPLAY_OFFLINE_LLVM_BIN` with clang (verified version 22.1.3), ld.lld, llvm-ar, llvm-objcopy, and llvm-strip, plus the pinned `7.2.13-c2a` kernel output (pinned SHA-256 hashes for `.config`, `Module.symvers`, and `arch/arm/boot/Image`).
- `meta-catplay/classes/catplay-src-bundle-local.bbclass` reads the sources from `meta-catplay/recipes-apps/files/catplay.tar.gz` and `catplay-g-iphone.tar.gz`. Both are git-ignored, and neither is present on disk.
- `meta-catplay/recipes-apps/reviewed-source-pin.json` pins runtime commit `dd09da9c9d62a86a7de8578ae0cb061682827ffa`. Expected values:
  - `catplay-g-iphone.tar.gz`: size 66217, SHA-256 `6835662ae32d9157a4f5aff2c3fbae4eca2b730fb00c25f65c0b9ce8caaa28da`.
  - `catplay.tar.gz`: size 3251032, SHA-256 `82ff26fd8ba96c29fcf1865881dde038969f902806fb08c83a7da1b7d8e55713`.
- The bundles are created by `meta-catplay/scripts/create-src-bundle.sh`, which exists in this repo, from the private runtime commit.
- `meta-carplay/recipes-multimedia/ffmpeg-mini/0003-ingenic-x1600-flags.patch` adds X1600 CPU flags to ffmpeg.

Gap 6.1: No CatPlay source bundle is on disk, so the cross-build cannot run offline. The bundle hashes can only be checked after `dd09da9` is reachable. **Blocked on access to the private runtime commit.**

Gap 6.2: The `g_iphone` module links against the 6.18 staging kernel, which is not built offline. Whether the module compiles for the X1600 kernel is **unverified**.

## 7. Proposed offline candidate

One bounded, read-only check that catches the gaps above that can be checked without a build. It runs on the host and needs no device:

1. The patch inventory is bidirectional: every `SRC_URI` patch in `linux-letux_6.18.bb` exists under `files/`, and every patch file under `files/` is either named in `SRC_URI` or is the comment-only `0006-Change-Os-to-more-aggressive-Oz-for-CONFIG_CC_OPTIMIZE_FOR_SIZE.patch` (`0032` is in neither).
2. Every `status` value in the DTS is `okay` or `disabled`. This would flag Gap 2.1.
3. The CatPlay bundle SHA-256 and size match `reviewed-source-pin.json`, when the bundles are present. It skips with a message when they are absent.
4. Each reference `.swu` must match its expected uImage name and offset. The three offsets below are uImage header start offsets, not name-field offsets. The name string begins 32 bytes after the header start, so the name field is at header offset + 32. The two `vendor/firmware/ax1800/ax_202510270944.swu` and `vendor/firmware/ax1800/ax_202603120932.swu` files have a uImage header at offset 131072 and name field `Linux-4.4.94` at offset 131104. The `vendor/firmware/v851se/se_202507291728.swu` file has a uImage header at offset 3108 and name field `ARM OpenWrt Linux-4.9.191` at offset 3140. A check that reads the name must search at header offset + 32 (131104, 131104, 3140), not at the header offsets themselves. The check is bidirectional: it fails if a `.swu` has the wrong name or offset, and also if the set of observed uImage names differs from {`Linux-4.4.94`, `ARM OpenWrt Linux-4.9.191`}.

This is a proposal only. It is not implemented here, and it does not decide the kernel ABI or the NOR/NAND question.

## 8. Open questions

1. Does the letux 6.18 Ingenic UART register a serdev controller? (Gap 2.2)
2. Does `aic8800` build for X1600 MIPS on kernel 6.18? (Section 3)
3. Do the `x1600.dtsi` labels match the DTS? (Section 2)
4. Are kernel patch `0006` (file present but comment-only) and patch `0032` (absent from recipe and files) intentionally omitted? (Section 1)
5. Is the NOR or NAND layout correct for the current hardware? (Section 4, handed to #738)
6. Is `&efuse status = "enabled"` a typo for `"okay"`? (Gap 2.1)
7. Which AIC8800 Bluetooth driver should the X1600 image use? (Gap 3.1)
8. Can `dd09da9` be reached to rebuild the CatPlay bundles and check their hashes? (Gap 6.1)
