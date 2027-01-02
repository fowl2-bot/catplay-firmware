SUMMARY = "Kernel driver for CatPlay"
DESCRIPTION = "Kernel driver for CatPlay"
LICENSE = "GPL-2.0-only"
LIC_FILES_CHKSUM = "file://${COMMON_LICENSE_DIR}/GPL-2.0-only;md5=801f80980d171dd6425610833a22dbe6"

# Rust application changes must not invalidate this kernel module's sstate.
CATPLAY_SRC_BUNDLE_NAME = "catplay-g-iphone.tar.gz"
inherit catplay-src-bundle-local

inherit module

# Correct pinned CatPlay source declarations for Clang 22 strict prototypes.
# Scope to this gadget recipe; no global compiler warning relaxation.
SRC_URI:append = " file://0001-v851se-clang22-strict-prototypes.patch"

MODULE_NAME = "g_iphone"
# Kernel headers are compiled from the shared ${TMPDIR} work-shared tree.
# Map ${TMPDIR} out of file/debug strings (WARN/BUG/__FILE__) so the module
# passes do_package_qa [buildpaths] without skipping that QA check.
EXTRA_OEMAKE += "-C ${STAGING_KERNEL_DIR} M=${S} KCFLAGS='-O2 -ffile-prefix-map=${TMPDIR}='"

FILESEXTRAPATHS:prepend := "${THISDIR}/src:"

S = "${UNPACKDIR}/usb/catplay_iap2_usb_host/g_iphone"

# Experimental, explicit opt-in for an independently pinned offline kernel
# output and prebuilt Clang toolchain. The normal recipe remains unchanged.
# `module-base`'s make-mod-scripts dependency would launch another full kernel
# task graph even if the verified kernel output is already available.
# This opt-in is guarded by a real on-disk artifact preflight below; it is NOT
# an approval to execute BitBake without a protected heavy-build lease.
CATPLAY_OFFLINE_VERIFIED_KBUILD ?= "0"
python __anonymous () {
    if d.getVar('CATPLAY_OFFLINE_VERIFIED_KBUILD') == '1':
        original = d.getVarFlag('do_configure', 'depends') or ''
        tokens = original.split()
        target = 'make-mod-scripts:do_compile'
        if tokens.count(target) != 1:
            bb.fatal('catplay offline pinned Kbuild: unexpected module-base task dependency')
        d.setVarFlag('do_configure', 'depends', ' '.join(x for x in tokens if x != target))
        d.appendVarFlag('do_configure', 'prefuncs', ' catplay_verify_offline_kernel')
}

python catplay_verify_offline_kernel () {
    if d.getVar('CATPLAY_OFFLINE_VERIFIED_KBUILD') != '1':
        return
    import hashlib
    from pathlib import Path
    source = Path(d.getVar('STAGING_KERNEL_DIR')).resolve()
    output = Path(d.getVar('STAGING_KERNEL_BUILDDIR')).resolve()
    private_prefix = d.getVar('CATPLAY_OFFLINE_KBUILD_PRIVATE_ROOT') or ''
    if not private_prefix or not output.is_relative_to(Path(private_prefix).resolve()):
        bb.fatal('catplay offline Kbuild output must be confined to verified own scratch')
    if not source.is_dir() or not (source / 'Makefile').is_file():
        bb.fatal('catplay offline pinned kernel source unavailable')
    compiler_dir = Path(d.getVar('CATPLAY_OFFLINE_LLVM_BIN') or '').resolve()
    if not compiler_dir.is_dir():
        bb.fatal('catplay offline pinned Clang22 toolchain directory unavailable')
    for tool in ('clang', 'ld.lld', 'llvm-ar', 'llvm-objcopy', 'llvm-strip'):
        if not (compiler_dir / tool).is_file():
            bb.fatal('catplay offline required LLVM tool unavailable: ' + tool)
    import subprocess
    version = subprocess.run([str(compiler_dir / 'clang'), '--version'],
                             capture_output=True, text=True, timeout=10, check=False)
    if version.returncode or not version.stdout.startswith('clang version 22.1.3'):
        bb.fatal('catplay offline Clang compiler version differs from verified 22.1.3')
    pins = {
        '.config': '10f39d0d1d1c16775042d23fab2960338ec3b7599bd9493498532d96c12baa10',
        'Module.symvers': '4b2ca735531767419dde992fdae3b70866e67734c7263a5f2d1b8e90bc0a9a48',
        'arch/arm/boot/Image': '03c4c638a12b8cc629a5fdb6fb933e957816facd67fbc6f451437af6a2f99668',
    }
    if (output / 'include/config/kernel.release').read_text().strip() != '7.2.13-c2a':
        bb.fatal('catplay offline Kbuild kernel.release does not match verified 7.2.13-c2a')
    if (output / 'kernel-abiversion').read_text().strip() != '7.2.13-c2a':
        bb.fatal('catplay offline Kbuild kernel-abiversion missing or incorrect')
    if (output / 'kernel-localversion').read_bytes() not in (b'\n', b''):
        bb.fatal('catplay offline Kbuild localversion must match empty vendor staging')
    for relpath, expected_sha in pins.items():
        actual = hashlib.sha256((output / relpath).read_bytes()).hexdigest()
        if actual != expected_sha:
            bb.fatal('catplay offline Kbuild hash mismatch: ' + relpath)
    bb.note('catplay offline pinned Clang22/7.2.13-c2a kernel verified; no new kernel build')
}

# The above conditional anonymous function attaches the Python prefunc only
# when explicitly opted in; normal module task signatures remain unchanged.
