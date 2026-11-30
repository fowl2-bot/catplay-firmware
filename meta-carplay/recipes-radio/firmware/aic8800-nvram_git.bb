SUMMARY = "AIC8800 firmware configuration and calibration"
DESCRIPTION = "Firmware and configuration for AIC8800 tuned for short-range transmission in an in-car environment"
LICENSE = "MIT"
LIC_FILES_CHKSUM = "file://${COREBASE}/meta/files/common-licenses/MIT;md5=0835ade698e0bcf8506ecda2f7b4f302"

FILESEXTRAPATHS:prepend := "${THISDIR}/aic8800-nvram:"

SRC_URI += " \
    file://aic_userconfig_8800d80.txt \
    file://aic_rf_calib.bin \
"

S = "${UNPACKDIR}"

inherit allarch

# Limit this package to the two CatPlay runtime configuration inputs.
# Other *.bin and regional example config files in files/ are not installed.
# The radio driver/firmware recipe owns the six runtime firmware blobs.
AIC_D80_CONFIG_FILES = "aic_userconfig_8800d80.txt aic_rf_calib.bin"

do_install() {
    for config in ${AIC_D80_CONFIG_FILES}; do
        install -Dm 0644 "${S}/${config}" \
            "${D}${nonarch_base_libdir}/firmware/aic8800_fw/SDIO/aic8800D80/${config}" || exit 1
    done
}

FILES:${PN} = " \
    ${nonarch_base_libdir}/firmware/aic8800_fw/SDIO/aic8800D80/aic_userconfig_8800d80.txt \
    ${nonarch_base_libdir}/firmware/aic8800_fw/SDIO/aic8800D80/aic_rf_calib.bin \
"
