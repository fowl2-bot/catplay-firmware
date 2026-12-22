# Local build fix: require a strlcpy declaration before HAVE_STRLCPY is set.
# The native build mixes host glibc headers with the uninative libc; the
# headerless meson probe would otherwise enable HAVE_STRLCPY and break the
# build under -Werror=implicit-function-declaration.
FILESEXTRAPATHS:prepend := "${THISDIR}/files:"

SRC_URI += "file://0001-meson-require-strlcpy-declaration.patch"
SRC_URI += "file://0002-meson-require-declaration-for-free_sized.patch"
