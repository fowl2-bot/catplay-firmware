# Reject contradictory effective settings before any task can mutate the
# shared full-LTO kernel build directory. Only the exact production board
# and the four Kbuild recipes are covered; host tools may still use GCC.
python __anonymous () {
    import shlex
    pn = d.getVar('PN')
    if d.getVar('MACHINE') != 'v851se-yunlian' or pn not in (
            'linux-sunxi', 'make-mod-scripts', 'aic8800', 'catplay-g-iphone'):
        return
    def require(condition, name):
        if not condition:
            bb.fatal('V851SE Kbuild ABI: %s has incompatible %s; require Clang/LLD' % (pn, name))
    require(d.getVar('TOOLCHAIN') == 'clang', 'TOOLCHAIN')
    require(d.getVar('TCOVERRIDE') == 'toolchain-clang', 'TCOVERRIDE')
    if pn == 'linux-sunxi':
        for name in ('C2A_KERNEL_CLANG', 'C2A_KERNEL_CLANG_LLD'):
            require(d.getVar(name) == '1', name)
    prefix = d.getVar('TARGET_PREFIX')
    for name, tool in (('KERNEL_CC', 'clang'), ('KERNEL_LD', 'ld.lld'),
                       ('KERNEL_AR', 'llvm-ar'), ('KERNEL_OBJCOPY', 'llvm-objcopy')):
        words = shlex.split(d.getVar(name) or '')
        if words and words[0] == 'ccache':
            words.pop(0)
        require(bool(words) and words[0] == prefix + tool, name)
    require('-mno-thumb-interwork' not in (d.getVar('TARGET_CC_KERNEL_ARCH') or '').split(),
            'TARGET_CC_KERNEL_ARCH')
}
