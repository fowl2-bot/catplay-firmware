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
