SUMMARY = "Explicit V851SE persistent device identity enrollment and admission"
LICENSE = "MIT"
LIC_FILES_CHKSUM = "file://${COMMON_LICENSE_DIR}/MIT;md5=0835ade698e0bcf8506ecda2f7b4f302"
COMPATIBLE_MACHINE = "^v851se-yunlian$"
PACKAGE_ARCH = "${MACHINE_ARCH}"
FILESEXTRAPATHS:prepend := "${THISDIR}/c2a-device-identity:"
SRC_URI = "file://c2a-device-identity"
S = "${UNPACKDIR}"
RDEPENDS:${PN} = "busybox"
do_install() {
    install -Dm 0755 ${UNPACKDIR}/c2a-device-identity ${D}${sbindir}/c2a-device-identity
}
