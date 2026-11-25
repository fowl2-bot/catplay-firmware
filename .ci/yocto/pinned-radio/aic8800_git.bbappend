# Private trial only. Reuse exact reviewed gadget preflight, never deployed.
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
