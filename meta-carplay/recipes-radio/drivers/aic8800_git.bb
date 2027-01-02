SUMMARY = "AIC8800 vendor driver"
LICENSE = "GPL-2.0-only"
LIC_FILES_CHKSUM = "file://${COMMON_LICENSE_DIR}/GPL-2.0-only;md5=801f80980d171dd6425610833a22dbe6"

SRCBRANCH = "main"
AIC_SRC = "git://github.com/radxa-pkg/aic8800;protocol=https"

# V851SE product patches stay after the upstream patch set and keep their
# reviewed relative order (ISSUE-419 Stage 3).
SRC_URI = " \
    ${AIC_SRC};branch=${SRCBRANCH} \
    file://fix-linux-7.2-sdio-build.patch \
    file://regulators.patch \
    file://ax1800.patch \
    file://rwnx_send_bcn.patch \
    file://set_mon_chan.patch \
    file://mips-pc-macro-fix.patch \
    file://rwnx-msg-tx-add-vmalloc-include.patch \
    file://config.patch \
    file://d80-rf-calib-file.patch \
    file://rwnx_cfg80211_init.patch \
    file://rx-ip-alignment.patch \
    file://tx-headroom-alignment.patch \
    file://logger-ring-name-safety.patch \
    file://he-radiotap-zero-init.patch \
    file://bsp-prealloc-txq-off.patch \
"

FILESEXTRAPATHS:prepend := "${THISDIR}/aic8800:"

SRCREV = "6e076049b719ac2ff7ce5c92786a680407b11cdb"

SRC_DIR = "${UNPACKDIR}/${BP}"
COMPILE_DIR = "${SRC_DIR}/src/SDIO/driver_fw/driver/aic8800"
FIRMWARE_DIR = "${SRC_DIR}/src/SDIO/driver_fw/fw/"

S = "${COMPILE_DIR}"
# Linux Kbuild with M=${S} emits Module.symvers and .ko in the vendor source
# tree, NOT in ${WORKDIR}/build. OE-Core module.bbclass also searches ${B}
# for Module.symvers during do_install; align B with the actual output dir.
# This preserves the existing Kbuild M=${S} compile/install target and lets
# module dependency metadata be staged instead of warning about a missing B.
B = "${S}"

PACKAGES =+ "\
    ${PN}-fw-aic8800 \
    ${PN}-fw-aic8800d80 \
    ${PN}-fw-aic8800d80x2 \
    ${PN}-fw-aic8800dc \
"

inherit module
do_patch[depends] += "dos2unix-native:do_populate_sysroot"

python do_patch:prepend() {
    bb.build.exec_func('do_patch_aic', d)
}

do_patch_aic() {
    # Retries can run do_patch on a partially patched tree.
    # Reset to pristine SRCREV to make patching deterministic.
    if [ -d ${SRC_DIR}/.git ] && command -v git >/dev/null 2>&1; then
        cd ${SRC_DIR}
        git reset --hard ${SRCREV} >/dev/null 2>&1 || git reset --hard >/dev/null 2>&1 || true
        git clean -fd >/dev/null 2>&1 || true
    fi

    # Normalize full source tree line endings before debian patch series.
    find ${SRC_DIR} -type f -exec dos2unix {} \; || true

    for i in $(cat ${SRC_DIR}/debian/patches/series); do
        cd ${SRC_DIR}/ && patch --batch -p1 < ${SRC_DIR}/debian/patches/$i || {
            echo "Failed to apply vendor patch: $i" >&2
            exit 1
        }
    done
}

# Kernel headers are compiled from the shared ${TMPDIR} work-shared tree.
# Map ${TMPDIR} out of file/debug strings (WARN/BUG/__FILE__) so the module
# passes do_package_qa [buildpaths] without skipping that QA check.
EXTRA_OEMAKE += "KERNELDIR=${STAGING_KERNEL_BUILDDIR} -C ${STAGING_KERNEL_BUILDDIR} M=${S} KCFLAGS='-ffile-prefix-map=${TMPDIR}='"

# Only install blobs actually consumed by the D80 U02 runtime. The vendor
# archive also ships older D80, RF test, IPC and SDIO-BT variants which this
# build neither selects nor packages. Keep the other family packages intact.
# D80's user config and calibration are installed by aic8800-nvram.
AIC_D80_RUNTIME_FIRMWARE = " \
    fw_patch_table_8800d80_u02.bin \
    fw_adid_8800d80_u02.bin \
    fw_patch_8800d80_u02.bin \
    fw_patch_8800d80_u02_ext0.bin \
    fmacfw_8800d80_h_u02.bin \
    fmacfw_8800d80_u02.bin \
"

do_install:append() {
    for family in aic8800 aic8800D80X2 aic8800DC; do
        for firmware in ${FIRMWARE_DIR}/${family}/*; do
            [ -f "${firmware}" ] || continue
            install -Dm 0644 "${firmware}" \
                "${D}${nonarch_base_libdir}/firmware/aic8800_fw/SDIO/${family}/$(basename "${firmware}")"
        done
    done

    for firmware in ${AIC_D80_RUNTIME_FIRMWARE}; do
        # Missing blobs must fail do_install rather than produce an incomplete
        # AP/BT package (particularly important if the vendor SRCREV changes).
        install -Dm 0644 "${FIRMWARE_DIR}/aic8800D80/${firmware}" \
            "${D}${nonarch_base_libdir}/firmware/aic8800_fw/SDIO/aic8800D80/${firmware}" || exit 1
    done
}

FILES:${PN}-fw-aic8800 = "\
    ${nonarch_base_libdir}/firmware/aic8800_fw/SDIO/aic8800/* \
"
FILES:${PN}-fw-aic8800d80 = "\
    ${nonarch_base_libdir}/firmware/aic8800_fw/SDIO/aic8800D80/fw_patch_table_8800d80_u02.bin \
    ${nonarch_base_libdir}/firmware/aic8800_fw/SDIO/aic8800D80/fw_adid_8800d80_u02.bin \
    ${nonarch_base_libdir}/firmware/aic8800_fw/SDIO/aic8800D80/fw_patch_8800d80_u02.bin \
    ${nonarch_base_libdir}/firmware/aic8800_fw/SDIO/aic8800D80/fw_patch_8800d80_u02_ext0.bin \
    ${nonarch_base_libdir}/firmware/aic8800_fw/SDIO/aic8800D80/fmacfw_8800d80_h_u02.bin \
    ${nonarch_base_libdir}/firmware/aic8800_fw/SDIO/aic8800D80/fmacfw_8800d80_u02.bin \
"
FILES:${PN}-fw-aic8800d80x2 = "\
    ${nonarch_base_libdir}/firmware/aic8800_fw/SDIO/aic8800D80X2/* \
"
FILES:${PN}-fw-aic8800dc = "\
    ${nonarch_base_libdir}/firmware/aic8800_fw/SDIO/aic8800DC/* \
"

# FILES:${PN} = ""
ALLOW_EMPTY:${PN} = "1"
