"""Tamper, identity, and publication-boundary tests for build report links."""
from __future__ import annotations

import copy
import hashlib
import importlib.util
from pathlib import Path
import unittest

SCRIPT = Path(__file__).with_name('check-v851se-provenance.py')
spec = importlib.util.spec_from_file_location('v851se_provenance', SCRIPT)
assert spec and spec.loader
checker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(checker)

HEAD = 'f8ff8b1e63f5183dc579c4d0b8b5bdb6487e9f3e'
SPL = b'open-uboot-main-fixture'
DTB = b'board-dtb-fixture'


def manifest():
    return {
        'status': 'BUILD VALIDATED (NOT HARDWARE TESTED)',
        'build_exit_code': 0,
        'problems': [],
        'provenance': {'machine': 'v851se-yunlian', 'firmware_git_revision': HEAD},
        'artifacts': [
            {'path': 'tmp/deploy/images/v851se-yunlian/v851se-yunlian-u-boot-spl.egon.bin',
             'bytes': len(SPL), 'sha256': hashlib.sha256(SPL).hexdigest()},
            {'path': 'tmp/deploy/images/v851se-yunlian/devicetree/v851se-yunlian.dtb',
             'bytes': len(DTB), 'sha256': hashlib.sha256(DTB).hexdigest()},
            {'path': 'tmp/deploy/images/v851se-yunlian/fitImage',
             'bytes': 3_733_855, 'sha256': 'a' * 64},
        ]
    }


class ProvenanceTests(unittest.TestCase):
    def test_passes_and_disclaims_unavailable_fit_and_hardware(self):
        result = checker.validate(manifest(), {'spl': SPL, 'dtb': DTB}, HEAD)
        self.assertTrue(result['public_components_match_report'])
        self.assertTrue(result['build_report_lists_fit'])
        self.assertEqual(result['fit_manifest_bytes'], 3_733_855)
        self.assertFalse(result['fit_payload_hashes_reverified'])
        self.assertFalse(result['bootrom_or_hardware_verified'])
        self.assertFalse(result['flashable'])

    def test_modified_binary_fails_hash(self):
        with self.assertRaisesRegex(ValueError, 'SHA256 mismatch'):
            checker.validate(manifest(), {'spl': SPL[:-1] + b'X'})

    def test_wrong_size_fails(self):
        bad = manifest()
        bad['artifacts'][0]['bytes'] += 1
        with self.assertRaisesRegex(ValueError, 'size mismatch'):
            checker.validate(bad, {'spl': SPL})

    def test_fit_larger_than_16mb_is_rejected_from_text_only_report(self):
        bad = manifest()
        bad['artifacts'][2]['bytes'] = 0x1000001
        with self.assertRaisesRegex(ValueError, 'FIT reported size exceeds'):
            checker.validate(bad, {'spl': SPL})

    def test_fit_copy_disagreement_rejected(self):
        bad = manifest()
        bad['artifacts'].append({
            'path': 'tmp-c2a/v851se-yunlian/v851se-yunlian.fitImage',
            'bytes': 3_733_854, 'sha256': 'a' * 64,
        })
        with self.assertRaisesRegex(ValueError, 'FIT copy and deployed'):
            checker.validate(bad, {'spl': SPL})

    def test_fit_copy_match_is_only_report_consistency(self):
        bad = manifest()
        bad['artifacts'].append({
            'path': 'tmp-c2a/v851se-yunlian/v851se-yunlian.fitImage',
            'bytes': 3_733_855, 'sha256': 'a' * 64,
        })
        result = checker.validate(bad, {'spl': SPL})
        self.assertTrue(result['reported_fit_fits_16m_staging'])
        self.assertFalse(result['fit_payload_hashes_reverified'])

    def test_wrong_source_commit_fails(self):
        with self.assertRaisesRegex(ValueError, 'source SHA'):
            checker.validate(manifest(), {'spl': SPL}, '0' * 40)

    def test_incomplete_build_report_fails(self):
        for field, value in [('status', 'FAILED'), ('build_exit_code', 1),
                             ('problems', ['missing artifacts'])]:
            with self.subTest(field=field):
                bad = manifest()
                bad[field] = value
                with self.assertRaises(ValueError):
                    checker.validate(bad, {'spl': SPL})

    def test_unrelated_machine_fails(self):
        bad = manifest()
        bad['provenance']['machine'] = 'v851s3-reference'
        with self.assertRaisesRegex(ValueError, 'not a V851SE'):
            checker.validate(bad, {'spl': SPL})

    def test_opaque_fit_never_allowed_as_component(self):
        with self.assertRaisesRegex(ValueError, 'not approved'):
            checker.validate(manifest(), {'fit': b'private'})

    def test_duplicate_or_missing_manifest_record_fails(self):
        bad = manifest()
        bad['artifacts'].append(copy.deepcopy(bad['artifacts'][0]))
        with self.assertRaisesRegex(ValueError, 'exactly one'):
            checker.validate(bad, {'spl': SPL})
        bad = manifest()
        bad['artifacts'].pop(0)
        with self.assertRaisesRegex(ValueError, 'exactly one'):
            checker.validate(bad, {'spl': SPL})

    def test_wrong_dtb_manifest_location_fails(self):
        bad = manifest()
        bad['artifacts'][1]['path'] = 'tmp/deploy/images/v851se-yunlian/v851se-yunlian.dtb'
        with self.assertRaisesRegex(ValueError, 'wrong dtb artifact provenance path'):
            checker.validate(bad, {'dtb': DTB})


if __name__ == '__main__':
    unittest.main()
