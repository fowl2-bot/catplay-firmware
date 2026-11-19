"""Hand-built, tiny FIT fixtures: no private images, no mkimage dependency."""
from pathlib import Path
import hashlib
import importlib.util
import struct
import unittest
import zlib

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / '.ci/v851se-fit-hashes.py'
spec = importlib.util.spec_from_file_location('v851se_fit_hashes', SOURCE)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


def make_fit(*, corrupt=False, no_hash=False):
    names = ['data', 'algo', 'value']
    strings = b''.join(name.encode() + b'\0' for name in names)
    offsets = {name: strings.index(name.encode()+b'\0') for name in names}
    def align(raw): return raw + b'\0' * ((-len(raw)) % 4)
    def token(n): return struct.pack('>I', n)
    def start(name): return token(1) + align(name.encode()+b'\0')
    def prop(name, value): return token(3) + struct.pack('>II', len(value), offsets[name]) + align(value)
    def image(name, payload, algo):
        checksum = struct.pack('>I', zlib.crc32(payload)) if algo=='crc32' else hashlib.sha256(payload).digest()
        out = start(name) + prop('data', payload)
        if not no_hash:
            out += start('hash@1') + prop('algo', algo.encode()+b'\0') + prop('value', checksum) + token(2)
        return out + token(2)
    structure = (start('') + start('images') + image('kernel-1', b'original kernel bytes', 'crc32')
                 + image('fdt-1', b'original fdt bytes', 'sha256') + token(2)
                 + start('configurations') + start('conf-1') + token(2) + token(2)
                 + token(2) + token(9))
    rsv = b'\0'*16
    off_struct = 40 + len(rsv)
    off_strings = off_struct + len(structure)
    total = off_strings + len(strings)
    header = struct.pack('>10I', 0xd00dfeed, total, off_struct, off_strings, 40,
                         17, 16, 0, len(strings), len(structure))
    blob = header + rsv + structure + strings
    if corrupt:
        blob = blob.replace(b'original kernel bytes', b'uriginal kernel bytes')
    return blob


class FitHashTests(unittest.TestCase):
    def test_embedded_crc32_and_sha256(self):
        result = mod.verify(make_fit())
        self.assertEqual(result['hash_node_count'], 2)
        self.assertEqual(result['configuration_count'], 1)
        self.assertEqual([x['image'] for x in result['images']], ['kernel-1','fdt-1'])
        self.assertFalse(result['fit_signature_verified'])

    def test_tampered_payload_rejected(self):
        with self.assertRaisesRegex(ValueError, 'hash mismatch'):
            mod.verify(make_fit(corrupt=True))

    def test_missing_hash_rejected(self):
        with self.assertRaisesRegex(ValueError, 'missing required hash'):
            mod.verify(make_fit(no_hash=True))

    def test_no_payload_and_bad_bounds_rejected(self):
        with self.assertRaisesRegex(ValueError, 'no inline or external data'):
            mod.extract_payload(b'abc', {}, 3)
        with self.assertRaisesRegex(ValueError, 'beyond file bounds'):
            mod.extract_payload(b'abc', {'data-position':struct.pack('>I',2),
                                          'data-size':struct.pack('>I',12)},3)

    def test_exact_hash_algorithm_matching(self):
        with self.assertRaisesRegex(ValueError, 'ambiguous inline/external'):
            mod.extract_payload(b'abc', {'data': b'abc', 'data-size': b'xxxx'}, 3)


if __name__ == '__main__':
    unittest.main()
