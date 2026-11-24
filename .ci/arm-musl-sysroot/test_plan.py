import unittest
from plan import parse_indices, closure, gunzip_member
import gzip


def package(name, version, deps='', provides='', arch='armv7'):
    return f'P:{name}\nV:{version}\nA:{arch}\nD:{deps}\np:{provides}\n\n'


class PlanTests(unittest.TestCase):
    def test_exact_and_soname_closure(self):
        db = parse_indices({'main': package('a', '1', 'b=2 so:c') + package('b', '1') + package('b', '2') + package('c', '1', provides='so:c=1')})
        self.assertEqual([(p['P'], p['V']) for p in closure(*db, ['a'])], [('a', '1'), ('b', '2'), ('c', '1')])
        with self.assertRaises(ValueError):
            closure(*db, ['b=1', 'b=2'])
        for dep in ['b', 'b=3', 'b>=1', '!b', 'unknown']:
            with self.assertRaises(ValueError):
                closure(*db, [dep])

    def test_wrong_arch_and_duplicate(self):
        for data in [package('a', '1', arch='x86_64'), package('a', '1') * 2]:
            with self.assertRaises(ValueError):
                parse_indices({'main': data})

    def test_bounded_gzip_member(self):
        a, b = gzip.compress(b'a' * 20), gzip.compress(b'b')
        self.assertEqual(gunzip_member(a + b, 20), (b'a' * 20, b))
        for data, limit in [(a, 19), (a[:-1], 20)]:
            with self.assertRaises(ValueError):
                gunzip_member(data, limit)


if __name__ == '__main__':
    unittest.main()
