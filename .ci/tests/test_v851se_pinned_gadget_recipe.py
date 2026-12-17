"""Offline regression of the *actual* conditional Yocto module preflight body.

No BitBake build, network, hardware access, kernel changes or fixture mutation.
On hosts lacking the independently built Linux 7.2/Clang22 products, the
positive integration check skips while all negative source assertions still run.
"""
from pathlib import Path
import re
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
RECIPE = ROOT / 'meta-catplay/recipes-apps/catplay-g-iphone_git.bb'
KERNEL = ROOT / 'build/issue87-private/kernel'
KERNEL_SOURCE = Path('/data/workspace/v851se-kernel-target-trial-20261120/build/tmp/work-shared/v851se-yunlian/kernel-source')
BIN = Path('/data/workspace/v851se-kernel-target-trial-20261120/build/tmp/work/v851se_yunlian-oe-linux-musleabi/linux-sunxi/7.2.13+git/recipe-sysroot-native/usr/bin')


class FakeData:
    def __init__(self, **vars):
        self.vars = vars

    def getVar(self, name):
        return self.vars.get(name)

    def getVarFlag(self, name, flag):
        return self.vars.get((name, flag))

    def setVarFlag(self, name, flag, value):
        self.vars[(name, flag)] = value

    def appendVarFlag(self, name, flag, value):
        self.vars[(name, flag)] = (self.vars.get((name, flag)) or '') + value


class FakeBB:
    def fatal(self, message):
        raise RuntimeError(message)

    def note(self, message):
        self.last_note = message


def run_recipe_function(name, data):
    raw = RECIPE.read_text()
    match = re.search(r'^python ' + re.escape(name) + r' \(\) \{\n(.*?)^\}\s*$', raw, re.M | re.S)
    assert match, 'actual Python function must be present in the recipe: ' + name
    code = 'def verify():\n' + match.group(1)
    context = {'d': data, 'bb': FakeBB()}
    exec(compile(code, str(RECIPE), 'exec'), context)
    return context['verify']()


def run_actual_preflight(data):
    return run_recipe_function('catplay_verify_offline_kernel', data)


class PinnedClangRecipeTests(unittest.TestCase):
    def setting(self, **overrides):
        vals = {
            'CATPLAY_OFFLINE_VERIFIED_KBUILD': '1',
            'CATPLAY_OFFLINE_KBUILD_PRIVATE_ROOT': str(ROOT/'build/issue87-private'),
            'CATPLAY_OFFLINE_LLVM_BIN': str(BIN),
            'STAGING_KERNEL_BUILDDIR': str(KERNEL),
            'STAGING_KERNEL_DIR': str(KERNEL_SOURCE),
        }
        vals.update(overrides)
        return FakeData(**vals)

    def test_normal_recipe_keeps_inherited_dependencies_untouched(self):
        d = self.setting(CATPLAY_OFFLINE_VERIFIED_KBUILD='0')
        d.setVarFlag('do_configure', 'depends', 'make-mod-scripts:do_compile other:do_thing')
        run_recipe_function('__anonymous', d)
        self.assertEqual(d.getVarFlag('do_configure', 'depends'),
                         'make-mod-scripts:do_compile other:do_thing')
        self.assertIsNone(d.getVarFlag('do_configure', 'prefuncs'))

    def test_opt_in_removes_single_kernel_build_dependency_only(self):
        d = self.setting()
        d.setVarFlag('do_configure', 'depends', 'pre:do_thing make-mod-scripts:do_compile post:do_thing')
        run_recipe_function('__anonymous', d)
        self.assertEqual(d.getVarFlag('do_configure', 'depends'), 'pre:do_thing post:do_thing')
        self.assertIn('catplay_verify_offline_kernel', d.getVarFlag('do_configure', 'prefuncs'))

    def test_opt_in_denies_unknown_or_duplicate_module_class_edges(self):
        for edges in ('', 'make-mod-scripts:do_compile make-mod-scripts:do_compile'):
            d = self.setting()
            d.setVarFlag('do_configure', 'depends', edges)
            with self.subTest(edges=edges), self.assertRaisesRegex(RuntimeError, 'unexpected module-base'):
                run_recipe_function('__anonymous', d)

    def test_default_off_has_no_build_preflight(self):
        self.assertIsNone(run_actual_preflight(self.setting(CATPLAY_OFFLINE_VERIFIED_KBUILD='0')))

    def test_missing_or_foreign_output_is_fail_closed(self):
        for root in ('', '/nonexistent/path'):
            with self.subTest(root=root), self.assertRaisesRegex(RuntimeError, 'own scratch'):
                run_actual_preflight(self.setting(CATPLAY_OFFLINE_KBUILD_PRIVATE_ROOT=root))

    def test_missing_compiler_path_is_fail_closed(self):
        # The negative check must not depend on an external kernel-source tree:
        # supply a minimal on-disk source so only the toolchain path is invalid.
        with tempfile.TemporaryDirectory() as source:
            (Path(source) / 'Makefile').write_text('')
            with self.assertRaisesRegex(RuntimeError, 'toolchain directory'):
                run_actual_preflight(self.setting(STAGING_KERNEL_DIR=source,
                                                  CATPLAY_OFFLINE_LLVM_BIN='/not/a/toolchain'))

    @unittest.skipUnless(KERNEL.is_dir() and BIN.is_dir() and KERNEL_SOURCE.is_dir(),
                         'real pinned Linux kernel and Clang22 artifacts not present')
    def test_actual_pinned_kernel_and_clang_preflight(self):
        self.assertIsNone(run_actual_preflight(self.setting()))


if __name__ == '__main__':
    unittest.main()
