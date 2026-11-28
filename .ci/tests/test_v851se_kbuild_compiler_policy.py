"""Source-policy regressions; real BitBake parse evidence is recorded separately."""
import re
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[2]
CONF = ROOT / 'meta-sunxi/conf/machine/include/v851se/kernel-modules-clang.conf'
CLASS = ROOT / 'meta-sunxi/classes/v851se-kbuild-abi.bbclass'
BOARD = 'v851se-yunlian'
MODULES = ('make-mod-scripts', 'aic8800', 'catplay-g-iphone')
PREFIX = 'arm-oe-linux-musleabi-'

class Fatal(Exception):
    pass

class BB:
    @staticmethod
    def fatal(message):
        raise Fatal(message)

class Data(dict):
    getVar = dict.get


def guard(data):
    # Exercise the actual anonymous Python body, not a duplicate validator.
    source = CLASS.read_text().split('python __anonymous () {\n', 1)[1].rsplit('\n}', 1)[0]
    namespace = {'bb': BB()}
    exec(compile('def check(d):\n' + source + '\n', str(CLASS), 'exec'), namespace)
    namespace['check'](Data(data))


def valid(pn):
    return dict(MACHINE=BOARD, PN=pn, TOOLCHAIN='clang', TCOVERRIDE='toolchain-clang',
                C2A_KERNEL_CLANG='1', C2A_KERNEL_CLANG_LLD='1', TARGET_PREFIX=PREFIX,
                KERNEL_CC=PREFIX+'clang -marm -fno-integrated-as',
                KERNEL_LD=PREFIX+'ld.lld', KERNEL_AR=PREFIX+'llvm-ar',
                KERNEL_OBJCOPY=PREFIX+'llvm-objcopy', TARGET_CC_KERNEL_ARCH='-marm')


class CompilerPolicyTests(unittest.TestCase):
    def test_exact_machine_and_recipes(self):
        for file in (ROOT/'meta-sunxi/conf/machine').glob('*.conf'):
            included = 'require conf/machine/include/v851se/kernel-modules-clang.conf' in file.read_text()
            self.assertEqual(included, file.stem == BOARD, file.name)
        for line in CONF.read_text().splitlines():
            if not line or line.startswith('#') or line.startswith('INHERIT '):
                continue
            self.assertRegex(line, r':pn-(?:linux-sunxi|make-mod-scripts|aic8800|catplay-g-iphone):v851se-yunlian\s*=')

    def test_proven_postread_and_gadget_policy(self):
        proof = (ROOT/'.ci/yocto/v851se-radio-kernel-clang.conf').read_text().splitlines()
        conf = CONF.read_text().splitlines()
        for line in proof:
            if not line or line.startswith('#'):
                continue
            scoped = re.sub(r'(:pn-(?:make-mod-scripts|aic8800))(?=\s*=)', r'\1:v851se-yunlian', line)
            self.assertIn(scoped, conf)
            if ':pn-aic8800' in scoped:
                self.assertIn(scoped.replace(':pn-aic8800', ':pn-catplay-g-iphone'), conf)

    def test_preserve_kernel_compiler_signature_expressions(self):
        # Do not replace the kernel class defaults with equivalent literals:
        # BitBake hashes the dependency expressions as well as values.
        for line in CONF.read_text().splitlines():
            self.assertNotRegex(line, r'^C2A_KERNEL_CLANG(?:_LLD)?(?:[:\s]|$)')

    def test_guard_accepts_all_four_recipes(self):
        for pn in ('linux-sunxi', *MODULES):
            with self.subTest(pn=pn):
                guard(valid(pn))
        d = valid('linux-sunxi')
        d['KERNEL_CC'] = 'ccache ' + d['KERNEL_CC']
        guard(d)

    def test_guard_rejects_inconsistent_effective_tools(self):
        for pn in ('linux-sunxi', *MODULES):
            for key, bad in [('TOOLCHAIN', 'gcc'), ('TCOVERRIDE', 'toolchain-gcc'),
                             ('KERNEL_CC', PREFIX+'gcc'), ('KERNEL_LD', PREFIX+'ld.bfd'),
                             ('KERNEL_AR', PREFIX+'ar'), ('KERNEL_OBJCOPY', PREFIX+'objcopy'),
                             ('TARGET_CC_KERNEL_ARCH', '-marm -mno-thumb-interwork')]:
                with self.subTest(pn=pn, key=key):
                    d = valid(pn); d[key] = bad
                    with self.assertRaisesRegex(Fatal, key):
                        guard(d)
        for key in ('C2A_KERNEL_CLANG', 'C2A_KERNEL_CLANG_LLD'):
            d = valid('linux-sunxi'); d[key] = '0'
            with self.assertRaisesRegex(Fatal, key):
                guard(d)

    def test_guard_leaves_sibling_and_userspace_alone(self):
        guard(dict(MACHINE='v851s3-aic8800d80', PN='aic8800', TOOLCHAIN='gcc'))
        guard(dict(MACHINE=BOARD, PN='busybox', TOOLCHAIN='gcc'))

if __name__ == '__main__':
    unittest.main()
