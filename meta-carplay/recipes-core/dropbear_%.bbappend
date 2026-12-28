# Production images must generate device-local SSH host keys.
# Legacy pre-generated keys require explicit opt-in.
C2A_DROPBEAR_KEY_PREGEN ?= "0"
PACKAGE_ARCH = "${MACHINE_ARCH}"

FILESEXTRAPATHS:prepend := "${THISDIR}/${PN}:"

SRC_URI += "${@'file://dropbear_rsa_host_key file://dropbear_rsa_host_key.pub' if d.getVar('C2A_DROPBEAR_KEY_PREGEN') == '1' else ''}"

PR = "r2"

do_install:append() {
    if [ "x${C2A_DROPBEAR_KEY_PREGEN}" = "x1" ]; then
        bbwarn "Adding ssh key pregen"
        install -Dm 0600 ${UNPACKDIR}/dropbear_rsa_host_key ${D}${sysconfdir}/dropbear/dropbear_rsa_host_key
    else
        bbwarn "Not adding ssh key pregen"
    fi
}

# do_compile[depends] += "openssh-keygen:do_populate_sysroot"
do_compile[vardeps] += "C2A_DROPBEAR_KEY_PREGEN"
do_install[vardeps] += "C2A_DROPBEAR_KEY_PREGEN"

# do_generate_host_key() {
#     ssh-keygen -t rsa -m PEM -f ${WORKDIR}/dropbear_rsa_host_key -N ""
# }

# addtask generate_host_key before do_configure after do_unpack

# V851SE uses enrolled persistent identity; no factory-shared key is allowed.
C2A_DROPBEAR_KEY_PREGEN:v851se-yunlian = "0"
SRC_URI:append:v851se-yunlian = " file://v851se-init file://0001-dropbear-fail-closed-interface-bind.patch"
RDEPENDS:${PN}:append:v851se-yunlian = " c2a-device-identity"
python __anonymous () {
    if d.getVar('MACHINE') == 'v851se-yunlian':
        if d.getVar('C2A_DROPBEAR_KEY_PREGEN') != '0':
            bb.fatal('V851SE rejects pre-generated Dropbear host keys')
        features = (d.getVar('DISTRO_FEATURES') or '').split()
        if 'systemd' in features or 'sysvinit' not in features:
            bb.fatal('V851SE persistent Dropbear requires guarded SysV startup')
}
# V851SE: only carlinkit_otalib owns Dropbear start (persisted ssh_enabled /
# verified recovery policy). Suppress update-rc.d autostart package hooks and
# remove any SysV rc links so rcS cannot start wlan0 blank-root SSH by default.
INITSCRIPT_PACKAGES:v851se-yunlian = ""
do_install:append:v851se-yunlian() {
    install -Dm 0755 ${UNPACKDIR}/v851se-init ${D}${sysconfdir}/init.d/dropbear
    rm -f ${D}${sysconfdir}/rcS.d/[SK][0-9][0-9]dropbear \
          ${D}${sysconfdir}/rc[0-9].d/[SK][0-9][0-9]dropbear
    # Do not ship alternate key-generating systemd entrypoints on this board.
    rm -f ${D}${systemd_system_unitdir}/dropbearkey.service \
          ${D}${systemd_system_unitdir}/dropbear@.service \
          ${D}${systemd_system_unitdir}/dropbear.socket
}
