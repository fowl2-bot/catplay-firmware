"""Source-policy regression for catplay-g-iphone do_package_qa [buildpaths]."""
from pathlib import Path
import re
import shlex
import unittest

ROOT = Path(__file__).resolve().parents[2]
RECIPE = ROOT / 'meta-catplay/recipes-apps/catplay-g-iphone_git.bb'


class GadgetBuildpathsTests(unittest.TestCase):
    def setUp(self):
        self.recipe = RECIPE.read_text()

    def test_kcflags_maps_tmpdir_out_of_compiled_module_strings(self):
        assignments = re.findall(
            r'^EXTRA_OEMAKE\s*\+?=\s*"([^"]*)"', self.recipe, re.M)
        self.assertTrue(assignments, 'recipe must define EXTRA_OEMAKE')
        tokens = []
        for value in assignments:
            tokens.extend(shlex.split(value))
        kcflags = [token.split('=', 1)[1] for token in tokens
                   if token.startswith('KCFLAGS=')]
        self.assertEqual(len(kcflags), 1, 'exactly one KCFLAGS assignment expected')
        flags = kcflags[0].split()
        self.assertIn('-O2', flags)
        self.assertIn('-ffile-prefix-map=${TMPDIR}=', flags)

    def test_buildpaths_qa_is_not_masked_by_insane_skip(self):
        self.assertNotRegex(self.recipe, r'INSANE_SKIP[^\n]*\bbuildpaths\b')


if __name__ == '__main__':
    unittest.main()
