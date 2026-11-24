"""ISSUE173 review correction: a valid FIT is not a delivered initramfs."""
from pathlib import Path
import importlib.util
import sys
import unittest

ROOT=Path(__file__).resolve().parents[2]
OUT=ROOT/'build/issue173-private'
def load(name,path):
    spec=importlib.util.spec_from_file_location(name,path)
    m=importlib.util.module_from_spec(spec)
    sys.modules[name]=m
    spec.loader.exec_module(m)
    return m

B=load('diag_handoff_builder',ROOT/'tools/v851se-ram-diag/build.py')
F=load('diag_handoff_fit',ROOT/'.ci/boot/check-v851se-fit.py')

class DirectSplHandoffTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not (OUT/'diag.fit').is_file() or not B.MAIN_SOURCE.is_dir():
            raise unittest.SkipTest('private real FIT or original SPL source absent')
        cls.config=B.MAIN_CONFIG.read_text()
        cls.sources={n:(B.MAIN_SOURCE/n).read_bytes() for n in B.HANDOFF_SOURCE_SHA256}
        cls.tree=F.Fdt((OUT/'diag.fit').read_bytes(),str(B.LIBFDT))
        cls.fdt=F.Fdt(F.image_bytes(cls.tree,cls.tree.path('/images/fdt-1')),str(B.LIBFDT))

    def audit(self,config=None,sources=None):
        return B.audit_direct_spl_handoff(
            self.config if config is None else config,
            self.sources if sources is None else sources,
            self.tree,self.fdt,F)

    def test_real_valid_fit_does_not_imply_ramdisk_delivery(self):
        self.assertEqual(F.verify_fit((OUT/'diag.fit').read_bytes(),
                         self.config,str(B.LIBFDT))['image_count'],3)
        r=self.audit()
        self.assertEqual(r['status'],'BLOCKED_DIRECT_SPL_INITRD_HANDOFF_ABSENT')
        self.assertTrue(r['fit_ramdisk_reference_present'])
        for name in ('spl_ramdisk_lookup_present','chosen_initrd_bounds_present',
                     'direct_spl_external_initramfs_delivered',
                     'uboot_proper_bootm_handoff_verified','ram_boot_verified'):
            self.assertFalse(r[name],name)

    def test_full_fit_or_disabled_os_boot_requires_new_review(self):
        for old,new in (('# CONFIG_SPL_LOAD_FIT_FULL is not set','CONFIG_SPL_LOAD_FIT_FULL=y'),
                        ('CONFIG_SPL_OS_BOOT=y','# CONFIG_SPL_OS_BOOT is not set')):
            with self.subTest(old=old),self.assertRaisesRegex(ValueError,'configuration drift'):
                self.audit(config=self.config.replace(old,new))

    def test_changed_loader_or_arm_handoff_requires_new_review(self):
        for n in self.sources:
            changed=dict(self.sources)
            changed[n]+=b'\n/* changed handoff */\n'
            with self.subTest(source=n),self.assertRaisesRegex(ValueError,'source drift'):
                self.audit(sources=changed)

    def test_existing_artifact_audit_is_read_only(self):
        before=B.sha(OUT/'diag.fit')
        self.assertEqual(B.audit_existing_handoff(OUT)['status'],
                         'BLOCKED_DIRECT_SPL_INITRD_HANDOFF_ABSENT')
        self.assertEqual(B.sha(OUT/'diag.fit'),before)

if __name__=='__main__': unittest.main()
