import io
import tarfile
import unittest
from extract import safe_name, safe_link, collect, validate_tree, verify_apk


class ExtractTests(unittest.TestCase):
    def test_safe_relative_names_and_links(self):
        for n in ('../x', '/x', 'x/../y', 'x//y', 'x/./y', 'x\x00y'):
            with self.assertRaises(ValueError):
                safe_name(n)
        self.assertEqual(safe_link('usr/lib/libc.so', '../../lib/ld-musl-armhf.so.1'), 'lib/ld-musl-armhf.so.1')
        for n in ('/etc/passwd', '../../../etc/passwd', 'x/../y', 'x//y', 'x/./y'):
            with self.assertRaises(ValueError):
                safe_link('usr/lib/libc.so', n)

    def test_leaf_ancestor_collision_and_link_cycles(self):
        for dirs, files, links in [({'a'}, {'a/b/c': (b'x', 0o600)}, {'a/b':'c'}), (set(), {}, {'a':'b','b':'a'}), (set(), {}, {'a':'missing'})]:
            with self.assertRaises(ValueError):
                validate_tree(dirs, files, links)
        validate_tree({'lib','usr','usr/lib'}, {'lib/ld.so':(b'x',0o600)}, {'usr/lib/libc.so':'../../lib/ld.so'})

    def test_reject_special_and_duplicate_members(self):
        for kinds in [(tarfile.CHRTYPE,), (tarfile.REGTYPE,tarfile.REGTYPE), (tarfile.LNKTYPE,)]:
            payload = io.BytesIO()
            with tarfile.open(fileobj=payload, mode='w') as t:
                for kind in kinds:
                    m = tarfile.TarInfo('test'); m.type = kind
                    t.addfile(m, io.BytesIO(b''))
            with self.assertRaises(ValueError):
                collect(payload.getvalue(),set(),{}, {})

    def test_bad_apk_size_rejected_before_parsing(self):
        with self.assertRaisesRegex(ValueError, 'wrong APK size'):
            verify_apk(b'x', {'S':'2'}, None)


if __name__ == '__main__':
    unittest.main()
