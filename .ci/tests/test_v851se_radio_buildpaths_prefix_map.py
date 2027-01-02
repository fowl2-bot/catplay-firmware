"""Source-policy regression for out-of-tree module do_package_qa [buildpaths]."""
from pathlib import Path
import re
import shlex
import unittest

ROOT = Path(__file__).resolve().parents[2]
CARPLAY = ROOT / 'meta-carplay'
CATPLAY = ROOT / 'meta-catplay'
CARLINKIT = ROOT / 'meta-carlinkit'
AIC8800 = CARPLAY / 'recipes-radio/drivers/aic8800_git.bb'
BCMDHD = CARPLAY / 'recipes-radio/drivers/bcmdhd_git.bb'
FLAG = '-ffile-prefix-map=${TMPDIR}='


def _kcflags(text):
    tokens = []
    for line in re.findall(r'^EXTRA_OEMAKE\s*\+?=\s*"([^"]*)"', text, re.M):
        if 'KCFLAGS=' not in line:
            continue
        tokens.extend(shlex.split(line))
    return [token.split('=', 1)[1] for token in tokens
            if token.startswith('KCFLAGS=')]


def _recipe_with_includes(path):
    text = path.read_text()
    extra = []
    for inc in re.findall(r'^\s*require\s+([\w./-]+\.inc)\s*$', text, re.M):
        included = path.parent / inc
        if included.exists():
            extra.append(included.read_text())
    return text + '\n' + '\n'.join(extra)


class RadioBuildpathsTests(unittest.TestCase):
    def test_aic8800_kcflags_maps_tmpdir_out_of_compiled_module_strings(self):
        kcflags = _kcflags(AIC8800.read_text())
        self.assertEqual(len(kcflags), 1, 'exactly one KCFLAGS assignment expected')
        self.assertIn(FLAG, kcflags[0].split())

    def test_aic8800_buildpaths_qa_is_not_masked_by_insane_skip(self):
        self.assertNotRegex(AIC8800.read_text(), r'INSANE_SKIP[^\n]*\bbuildpaths\b')

    def test_bcmdhd_buildpaths_qa_is_not_masked_by_insane_skip(self):
        self.assertNotRegex(BCMDHD.read_text(), r'INSANE_SKIP[^\n]*\bbuildpaths\b')

    def test_all_out_of_tree_module_recipes_map_tmpdir(self):
        module_recipes = []
        for base in (CARPLAY, CATPLAY, CARLINKIT):
            for path in sorted(base.rglob('*.bb')):
                text = path.read_text()
                if (re.search(r'^\s*inherit\s+[^\n]*\bmodule\b', text, re.M)
                        or re.search(r'^\s*require\s+[\w./-]*realtek\.inc\s*$', text, re.M)):
                    module_recipes.append(path)
        self.assertTrue(module_recipes)
        for recipe in module_recipes:
            with self.subTest(recipe=str(recipe.relative_to(ROOT))):
                kcflags = _kcflags(_recipe_with_includes(recipe))
                self.assertEqual(
                    len(kcflags), 1, f'{recipe}: expected one KCFLAGS assignment')
                self.assertIn(FLAG, kcflags[0].split())


if __name__ == '__main__':
    unittest.main()
