"""Source-policy regressions for the opt-in offline Cargo compile wiring.

Real BitBake parse/build evidence is recorded separately (issue #991);
these tests exercise the actual anonymous Python body of
meta-carplay/classes/c2a-rust-app.bbclass, mirroring
test_v851se_kbuild_compiler_policy.py.
"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CLASS = ROOT / 'meta-carplay/classes/c2a-rust-app.bbclass'
DEFAULT_CARGO_HOME = '${UNPACKDIR}/cargo_home'
DEFAULT_FLAGS = '-v --target armv7-unknown-linux-musleabi --manifest-path=X/Cargo.toml'


class BB:
    notes = []

    @staticmethod
    def note(message):
        BB.notes.append(message)


class Data(dict):
    """Minimal stand-in for the BitBake datastore surface __anonymous uses."""

    def __init__(self, values=()):
        super().__init__(values)
        self.flags = {
            ('do_compile', 'network'): '1',
            ('CARGO_HOME', 'export'): '1',
        }

    def getVar(self, var):
        return self.get(var)

    def setVar(self, var, value):
        self[var] = value

    def appendVar(self, var, value):
        self[var] = (self.get(var) or '') + value

    def setVarFlag(self, var, flag, value):
        self.flags[(var, flag)] = value

    def getVarFlag(self, var, flag):
        return self.flags.get((var, flag))

    def delVarFlag(self, var, flag):
        self.flags.pop((var, flag), None)


def run_anonymous(data):
    # Exercise the actual anonymous Python body, not a duplicate.
    text = CLASS.read_text()
    match = re.search(r'python __anonymous\(\) \{\n(.*?)\n\}\n', text, re.S)
    if not match:
        raise AssertionError('no python __anonymous() block found')
    namespace = {'bb': BB}
    exec(compile('def check(d):\n' + match.group(1) + '\n', str(CLASS), 'exec'), namespace)
    namespace['check'](data)
    return data


def base_data(**extra):
    values = dict(DEBUG_BUILD='1', CARGO_HOME=DEFAULT_CARGO_HOME,
                  CARGO_BUILD_FLAGS=DEFAULT_FLAGS)
    values.update(extra)
    return Data(values)


class CargoOfflineTests(unittest.TestCase):
    def setUp(self):
        BB.notes = []

    def test_default_preserves_networked_compile(self):
        for extra in ({}, {'C2A_CARGO_OFFLINE': '0'}):
            with self.subTest(extra=extra):
                d = run_anonymous(base_data(**extra))
                self.assertEqual(d.getVarFlag('do_compile', 'network'), '1')
                self.assertIsNone(d.get('CARGO_NET_OFFLINE'))
                self.assertIsNone(d.getVarFlag('CARGO_NET_OFFLINE', 'export'))
                self.assertEqual(d['CARGO_BUILD_FLAGS'], DEFAULT_FLAGS)
                self.assertEqual(d['CARGO_HOME'], DEFAULT_CARGO_HOME)
                self.assertEqual(BB.notes, [])

    def test_offline_without_home_keeps_per_recipe_cargo_home(self):
        d = run_anonymous(base_data(C2A_CARGO_OFFLINE='1'))
        self.assertIsNone(d.getVarFlag('do_compile', 'network'))
        self.assertEqual(d['CARGO_NET_OFFLINE'], 'true')
        self.assertEqual(d.getVarFlag('CARGO_NET_OFFLINE', 'export'), '1')
        self.assertIn('--offline', d['CARGO_BUILD_FLAGS'].split())
        self.assertIn('--locked', d['CARGO_BUILD_FLAGS'].split())
        self.assertEqual(d['CARGO_HOME'], DEFAULT_CARGO_HOME)
        self.assertTrue(BB.notes)

    def test_offline_with_private_home_overrides_cargo_home(self):
        # The export flag set by cargo_common must survive setVar.
        d = run_anonymous(base_data(C2A_CARGO_OFFLINE='1',
                                     C2A_CARGO_HOME='/private/scratch/cargo-home'))
        self.assertEqual(d['CARGO_HOME'], '/private/scratch/cargo-home')
        self.assertEqual(d.getVarFlag('CARGO_HOME', 'export'), '1')
        self.assertIsNone(d.getVarFlag('do_compile', 'network'))

    def test_debug_build_rustflags_unchanged(self):
        d = run_anonymous(base_data(DEBUG_BUILD='0'))
        self.assertEqual(d.get('RUSTFLAGS'), ' -C codegen-units=1')
        self.assertEqual(d.getVarFlag('do_compile', 'network'), '1')

    def test_static_policy(self):
        text = CLASS.read_text()
        self.assertIn('C2A_CARGO_OFFLINE ??= "0"', text)
        self.assertIn('C2A_CARGO_HOME ??= ""', text)
        # Default networked behaviour and non-vendored path stay explicit.
        self.assertIn('do_compile[network] = "1"', text)
        self.assertIn('CARGO_DISABLE_BITBAKE_VENDORING = "1"', text)
        self.assertIn('CARGO_BUILD_FLAGS:remove = "--frozen"', text)
        # Never point at a shared host CARGO_HOME from the class itself.
        self.assertNotIn('.cargo', text)
        self.assertNotIn('/data/home', text)


if __name__ == '__main__':
    unittest.main()
