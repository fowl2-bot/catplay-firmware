import re
import tempfile
import unittest
from pathlib import Path
from check_radio_closure import walk, PkgdataError


def parse(text):
    return {name: [constraint] if constraint else [] for name, constraint in re.findall(r'([\w.+-]+)(?:\s+\(([^)]+)\))?', text)}


def compare(actual, expected, op):
    # Deliberately test dispatch; production uses BitBake's real version comparator.
    return op == '>=' and actual == '2-r0' and expected == '2'


class ClosureTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.runtime = self.root / 'runtime'
        self.runtime.mkdir()
        (self.root / 'runtime-reverse').mkdir()
        (self.root / 'runtime-rprovides').mkdir()
        self.package('root', 'renamed (>= 2) virtual-dep')
        self.package('lib', 'leaf', final='renamed', version='2')
        self.package('leaf', '')
        self.package('provider', 'leaf', provides='virtual-dep')
        (self.root / 'runtime-reverse/renamed').symlink_to('../runtime/lib')
        (self.root / 'runtime-rprovides/virtual-dep').mkdir()
        (self.root / 'runtime-rprovides/virtual-dep/provider').symlink_to('../../runtime/provider')

    def package(self, name, depends, final=None, version='1', provides=''):
        (self.runtime / name).write_text(f'PKG:{name}: {final or name}\nPKGV: {version}\nPKGR: r0\nRDEPENDS:{name}: {depends}\nRPROVIDES:{name}: {provides}\n')
        (self.runtime / (name + '.packaged')).touch()

    def check(self):
        return walk(self.runtime, ['root'], parse, compare)

    def test_transitive(self):
        self.assertEqual(set(self.check()['packages']), {'root', 'lib', 'leaf', 'provider'})

    def test_missing_transitive(self):
        (self.runtime / 'leaf').unlink()
        with self.assertRaisesRegex(PkgdataError, 'missing runtime provider: leaf'):
            self.check()

    def test_missing_marker(self):
        (self.runtime / 'leaf.packaged').unlink()
        with self.assertRaisesRegex(PkgdataError, 'missing .packaged marker'):
            self.check()

    def test_version(self):
        self.package('lib', 'leaf', final='renamed', version='1')
        with self.assertRaisesRegex(PkgdataError, 'unsatisfied version'):
            self.check()

    def test_ambiguous_provider(self):
        self.package('second', '', provides='virtual-dep')
        (self.root / 'runtime-rprovides/virtual-dep/second').symlink_to('../../runtime/second')
        with self.assertRaisesRegex(PkgdataError, 'ambiguous runtime provider'):
            self.check()

    def test_wrong_provider_metadata(self):
        self.package('provider', '')
        with self.assertRaisesRegex(PkgdataError, 'does not declare'):
            self.check()

    def test_reverse_escape(self):
        alias = self.root / 'runtime-reverse/renamed'
        alias.unlink()
        alias.symlink_to('../../lib')
        with self.assertRaisesRegex(PkgdataError, 'unsafe reverse alias'):
            self.check()


if __name__ == '__main__':
    unittest.main()
