"""Actual external FIT and original U-Boot C relocation/fixup host tests."""
import ctypes as C
import importlib.util
from pathlib import Path
import struct
import sys
import unittest

ROOT=Path(__file__).resolve().parents[2]
spec=importlib.util.spec_from_file_location('proper_handoff',ROOT/'tools/v851se-ram-diag/proper_handoff.py')
P=importlib.util.module_from_spec(spec)
sys.modules[spec.name]=P
spec.loader.exec_module(P)

class ProperHandoffTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not (P.OUT/'proof.json').exists():
            raise unittest.SkipTest('private external FIT and native host harness absent')
        cls.config=(P.PROPER/'.config').read_text()
        cls.raw=(P.OUT/'external.fit').read_bytes()
        cls.proof,cls.payloads,cls.spans=P.selected_payload(cls.raw,cls.config)

    def test_real_external_fit_and_kernel_bss_ranges(self):
        self.assertEqual(self.proof['fdt_bytes'],1248)
        self.assertEqual(self.proof['hash_count'],3)
        self.assertEqual(self.spans['kernel_and_bss'][1],0x40856b14)
        self.assertEqual(self.payloads['ramdisk'],(P.OLD/'initramfs.cpio.gz').read_bytes())

    def test_original_native_relocation_preserves_actual_gzip_bytes(self):
        lo,hi,copy=P.relocate_host(self.payloads['ramdisk'])
        self.assertEqual((lo,hi),(P.HOST_RELOC,P.HOST_RELOC+888))
        self.assertEqual(copy,self.payloads['ramdisk'])
        with self.assertRaisesRegex(ValueError,'relocation failed'):
            P.relocate_host(copy,fail=True)

    def test_original_native_fixup_writes_real_exclusive_bounds_and_reservation(self):
        lo,hi,_=P.relocate_host(self.payloads['ramdisk'])
        dt=P.handoff(self.payloads['fdt'],lo,hi-lo)
        t=P.F.Fdt(dt,str(P.LIB/'libfdt.so.1'))
        chosen=t.path('/chosen')
        self.assertEqual(t.prop(chosen,'linux,initrd-start'),struct.pack('>I',lo))
        self.assertEqual(t.prop(chosen,'linux,initrd-end'),struct.pack('>I',hi))

    def test_bounds_reject_zero_overflow_and_conflicting_memory(self):
        for lo,n in ((P.RD_LOAD,0),(0x43ffffff,2),(0xffffffff,888),
                     (0x40850000,888),(0x41000000,888)):
            with self.subTest(lo=hex(lo),n=n),self.assertRaises(ValueError):
                P.handoff(self.payloads['fdt'],lo,n)

    def test_real_external_data_corruption_rejected(self):
        bad=bytearray(self.raw)
        pos=self.raw.find(self.payloads['ramdisk'])
        self.assertGreater(pos,1248)
        bad[pos+12]^=1
        with self.assertRaisesRegex(ValueError,'hash mismatch'):
            P.selected_payload(bytes(bad),self.config)
        with self.assertRaises(ValueError):
            P.selected_payload(self.raw[:-100],self.config)

    def test_missing_ramdisk_reference_rejected_even_if_hashes_intact(self):
        t=P.F.Fdt(self.raw,str(P.LIB/'libfdt.so.1'))
        t.lib.fdt_delprop.argtypes=[C.c_void_p,C.c_int,C.c_char_p]
        t.lib.fdt_delprop.restype=C.c_int
        self.assertEqual(t.lib.fdt_delprop(t._ptr,t.path('/configurations/conf-1'),b'ramdisk'),0)
        bad=C.string_at(t._ptr,len(self.raw))
        with self.assertRaises(ValueError):
            P.selected_payload(bad,self.config)

    def test_pinned_proper_sources_and_binary_not_a_target_execution(self):
        import json
        P.check_sources()
        r=json.loads((P.OUT/'proof.json').read_text())
        self.assertTrue(r['native_original_boot_ramdisk_high_executed_with_mock_lmb'])
        self.assertTrue(r['native_original_fdt_initrd_executed'])
        for k in ('proper_actual_entry_verified','proper_full_arm_bootm_executed',
                  'actual_lmb_allocation_verified','actual_cma_placement_verified',
                  'hardware_trial_authorized','candidate_environment_verified_on_target'):
            self.assertFalse(r[k])

if __name__=='__main__':unittest.main()
