#!/usr/bin/env python3
"""ISSUE-230: isolated cache migration regression, never touches live caches."""
import importlib.util
from pathlib import Path
import tempfile
import unittest

SCRIPT = Path(__file__).with_name('v851se-share-yocto-cache.py')
spec = importlib.util.spec_from_file_location('v851se_cache_migration', SCRIPT)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

class CacheMigrationTests(unittest.TestCase):
    def setUp(self):
        self.scratch = tempfile.TemporaryDirectory(prefix='v851se-test-cache-')
        root = Path(self.scratch.name)
        self.original = (m.ROOT, m.PRODUCER, m.CONSUMER, m.SHARED, m.CONF_PATHS, m.check_idle)
        m.ROOT = root
        m.PRODUCER = root / 'producer'
        m.CONSUMER = root / 'integration'
        m.SHARED = root / 'shared'
        m.CONF_PATHS = {'kernel': m.PRODUCER/'build/conf/local.conf',
                        'integration': m.CONSUMER/'build/conf/local.conf'}
        m.check_idle = lambda: None
        for r in (m.PRODUCER, m.CONSUMER):
            (r/'sstate/aa').mkdir(parents=True)
            (r/'dl').mkdir()
            (r/'build/conf').mkdir(parents=True)
            c = m.CONF_PATHS['kernel' if r == m.PRODUCER else 'integration']
            c.write_text(f'DL_DIR = "{r}/dl"\nSSTATE_DIR = "{r}/sstate"\n'
                         f'TMPDIR = "{r}/build/tmp"\nBB_HASHSERVE_DB_DIR = "${{SSTATE_DIR}}"\n')
        (m.PRODUCER/'sstate/aa/existing').write_bytes(b'old')
        (m.CONSUMER/'sstate/aa/existing').write_bytes(b'old')
        (m.CONSUMER/'sstate/aa/additional').write_bytes(b'unique')
        (m.PRODUCER/'sstate/hashserv.db').write_bytes(b'producer-db')
        (m.CONSUMER/'sstate/hashserv.db').write_bytes(b'consumer-db')
        (m.PRODUCER/'dl/tar.gz').write_bytes(b'archive')
        (m.CONSUMER/'dl/tar.gz').write_bytes(b'archive')
    def tearDown(self):
        (m.ROOT, m.PRODUCER, m.CONSUMER, m.SHARED, m.CONF_PATHS, m.check_idle) = self.original
        self.scratch.cleanup()
    def test_consolidate_does_not_delete_source_or_merge_hashdb(self):
        result = m.apply()
        self.assertEqual(result['merged']['sstate']['copied_files'], 1)
        self.assertTrue((m.PRODUCER/'sstate').is_symlink())
        self.assertEqual((m.SHARED/'sstate-cache/aa/additional').read_bytes(), b'unique')
        self.assertEqual((m.SHARED/'sstate-cache/hashserv.db').read_bytes(), b'producer-db')
        self.assertEqual((m.CONSUMER/'sstate/hashserv.db').read_bytes(), b'consumer-db')
        self.assertIn(f'BB_HASHSERVE_DB_DIR = "{m.CONSUMER}/sstate"',m.CONF_PATHS['integration'].read_text())
        self.assertTrue(result['kernel_config']['dl_shared'])
        self.assertTrue(result['integration_config']['sstate_shared'])
        self.assertEqual(m.apply()['merged']['sstate']['copied_files'], 0)
        for label in ('kernel','integration'):
            self.assertTrue((m.SHARED/'config-backups'/f'{label}-local.conf.pre-shared').exists())
    def test_collision_fails_before_source_move(self):
        (m.CONSUMER/'sstate/aa/existing').write_bytes(b'other')
        with self.assertRaisesRegex(RuntimeError, 'conflicts'):
            m.apply()
        self.assertFalse((m.PRODUCER/'sstate').is_symlink())
        self.assertFalse(m.SHARED.exists())

if __name__ == '__main__':
    unittest.main()
