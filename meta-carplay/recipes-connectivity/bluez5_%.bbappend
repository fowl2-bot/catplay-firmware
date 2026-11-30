FILESEXTRAPATHS:prepend := "${THISDIR}/${PN}:"
PACKAGECONFIG = ""
PACKAGES:remove = "${PN}-testtools ${PN}-obex"
#SRC_URI:append = " file://0001-src-log-h-disable-logging-macros.patch"
#SRC_URI:append = " file://0002-bluez5-stop-using-debug-section-in-bluetoothd.patch"
#SRC_URI:append = " file://0003-no-op-shared-log-macros.patch"
#SRC_URI:append = " file://0004-no-op-shared-att-verbose.patch"
SRC_URI:append = " file://0005-storage-use-atomic-no-op-writes.patch"
SRC_URI:append = " file://bluetoothd-logged"
SRC_URI:append = " file://bluez-overlay-verify.sh"
SRC_URI:append = " file://SHA256SUMS"

#DEPENDS:remove = "glib-2.0"

do_install:append() {
    rm -rf ${D}${libdir}/bluez/test
    rmdir --ignore-fail-on-non-empty ${D}${libdir}/bluez || true
    install -d ${D}${libexecdir}/bluetooth
    install -m 0755 ${UNPACKDIR}/bluetoothd-logged ${D}${libexecdir}/bluetooth/bluetoothd-logged
    install -m 0755 ${UNPACKDIR}/bluez-overlay-verify.sh ${D}${libexecdir}/bluetooth/bluez-overlay-verify.sh
    install -m 0644 ${UNPACKDIR}/SHA256SUMS ${D}${libexecdir}/bluetooth/SHA256SUMS
    sed -i -e "s#^DAEMON=.*#DAEMON=${libexecdir}/bluetooth/bluetoothd-logged#" ${D}${sysconfdir}/init.d/bluetooth
}
