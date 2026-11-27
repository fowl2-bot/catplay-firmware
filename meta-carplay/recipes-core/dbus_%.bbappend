DEPENDS:remove = "glib-2.0"

# D-Bus 1.16 no longer builds the daemon unless message-bus is selected.
# Keep the C2A build minimal (no user session, systemd, X11 or tests), while
# retaining the system bus and the service activation supported before the
# Meson-based recipe made these features explicit.
PACKAGECONFIG = "message-bus traditional-activation"

EXTRA_OECONF:append = " \
    --disable-tests \
    --disable-asserts \
    --disable-verbose-mode \
    --disable-xml-docs \
    --disable-selinux \
    --disable-libaudit \
    --without-x \
    --without-systemdsystemunitdir \
    --disable-static \
"

C2A_DBUS_LEGACY_ID ?= "1"
C2A_DBUS_LEGACY_ID:v851se-yunlian:class-target = "0"

do_install:append() {
    install -d ${D}${localstatedir}/lib/dbus
    if [ "${C2A_DBUS_LEGACY_ID}" = "1" ]; then
        printf "6199d9c6103b6e0629d80d4500000000" > ${D}${localstatedir}/lib/dbus/machine-id
    fi
}

FILES:${PN}:append = " ${localstatedir}/lib/dbus/machine-id"

# Exact board only: both libdbus lookup paths resolve to the same enrolled ID.
FILESEXTRAPATHS:prepend := "${THISDIR}/dbus:"
SRC_URI:append:v851se-yunlian:class-target = " file://v851se-init"
PACKAGE_ARCH:v851se-yunlian:class-target = "${MACHINE_ARCH}"
RDEPENDS:${PN}:append:v851se-yunlian:class-target = " c2a-device-identity"
do_install:append:v851se-yunlian:class-target() {
    install -d ${D}${sysconfdir}/init.d ${D}${localstatedir}/lib/dbus
    sed 's:@bindir@:${bindir}:' ${UNPACKDIR}/v851se-init > ${D}${sysconfdir}/init.d/dbus-1
    chmod 0755 ${D}${sysconfdir}/init.d/dbus-1
    chown root:root ${D}${localstatedir}/lib/dbus
    chmod 0755 ${D}${localstatedir}/lib/dbus
    rm -f ${D}${localstatedir}/lib/dbus/machine-id
    ln -s /persist/c2a_identity_v1/machine-id ${D}${localstatedir}/lib/dbus/machine-id
    ln -s /persist/c2a_identity_v1/machine-id ${D}${sysconfdir}/machine-id
}

python __anonymous () {
    if d.getVar('MACHINE') == 'v851se-yunlian' and bb.data.inherits_class('native', d) is False and bb.data.inherits_class('nativesdk', d) is False:
        features = (d.getVar('DISTRO_FEATURES') or '').split()
        if 'systemd' in features or 'sysvinit' not in features:
            bb.fatal('V851SE persistent D-Bus requires guarded SysV startup')
        if d.getVar('C2A_DBUS_LEGACY_ID') != '0':
            bb.fatal('V851SE rejects baked D-Bus machine IDs')
}
