"""ISSUE173 independent tests of *real* ARM initramfs and pinned U-Boot FIT.

Tests do not boot, contact a device, flash, or claim stable SPL runtime memory.
"""
from pathlib import Path
import ctypes
import gzip
import importlib.util
import json
import struct
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[2]
OUT=ROOT/'build/issue173-private'
def load(name,path):
    spec=importlib.util.spec_from_file_location(name,path)
    m=importlib.util.module_from_spec(spec)
    import sys
    sys.modules[name]=m
    spec.loader.exec_module(m)
    return m
BUILDER=load('real_v851se_ram_diag_build',ROOT/'tools/v851se-ram-diag/build.py')
FITCHECK=load('real_v851se_fit_checker',ROOT/'.ci/boot/check-v851se-fit.py')


class RamDiagnosticBuildTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not (OUT/'proof.json').is_file():
            raise unittest.SkipTest('true private offline package absent')
        cls.report=json.loads((OUT/'proof.json').read_text())
        cls.fit=(OUT/'diag.fit').read_bytes()
        cls.config=BUILDER.MAIN_CONFIG.read_text()

    def test_actual_static_arm_elf_no_interpreter(self):
        actual=BUILDER.verify_static_arm_elf(OUT/'init')
        self.assertTrue(actual['init_elf32_arm_static'])
        self.assertEqual(actual['init_elf_bytes'],1436)
        self.assertEqual(actual['init_sha256'],self.report['init_sha256'])

    def test_actual_newc_contains_only_virtual_dirs_console_and_arm_init(self):
        raw=gzip.decompress((OUT/'initramfs.cpio.gz').read_bytes())
        self.assertEqual(raw,(OUT/'initramfs.cpio').read_bytes())
        parsed=BUILDER.inspect_cpio(raw)
        self.assertEqual(parsed['newc_entry_count'],6)
        self.assertEqual(parsed['init_payload'],(OUT/'init').read_bytes())

    def test_cpio_invalid_magic_truncation_and_unexpected_contents_fail_closed(self):
        raw=(OUT/'initramfs.cpio').read_bytes()
        for bad in (b'foo'+raw[3:],
                    raw[:130],
                    raw.replace(b'dev/console\x00',b'dev/mtd0\x00xxxxxx',1)):
            with self.subTest(size=len(bad)),self.assertRaises(ValueError):
                BUILDER.inspect_cpio(bad)

    def test_wrong_arm_architecture_and_interpreter_rejected(self):
        data=bytearray((OUT/'init').read_bytes())
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'false-init'
            for field,payload in ((18,b'\x3e\x00'),(16,b'\x03\x00'),
                                  (data[28],b'\x03\x00\x00\x00')):
                mutated=bytearray(data)
                mutated[field:field+len(payload)]=payload
                path.write_bytes(mutated)
                with self.subTest(field=field),self.assertRaises(ValueError):
                    BUILDER.verify_static_arm_elf(path)

    def test_actual_pinned_kernel_dtb_and_three_fit_hashes(self):
        self.assertEqual(BUILDER.sha(BUILDER.IMAGE),BUILDER.REQUIRED_IMAGE_HASH)
        self.assertEqual(BUILDER.sha(BUILDER.SOURCE_DTB),BUILDER.REQUIRED_DTB_HASH)
        proof=FITCHECK.verify_fit(self.fit,self.config,str(BUILDER.LIBFDT))
        self.assertEqual(proof['image_count'],3)
        self.assertEqual(proof['hash_count'],3)
        self.assertEqual(proof['memory']['explicit_load_ranges_checked'],3)
        self.assertFalse(proof['bootrom_or_spl_execution_verified'])
        self.assertFalse(proof['signed_or_authenticated'])

    def test_signed_and_physical_gates_stay_false(self):
        self.assertFalse(self.report['ram_boot_verified'])
        self.assertFalse(self.report['rom_fel_verified'])
        self.assertFalse(self.report['actual_cma_placement_verified'])
        self.assertFalse(self.report['spl_u_boot_runtime_relocation_verified'])
        self.assertFalse(self.report['public_firmware_artifact'])
        self.assertFalse(self.report['flashed'])
        self.assertLess(self.report['private_new_output_bytes'],512*1024*1024)

    def test_genuine_payload_refs_and_rdinit(self):
        tree=FITCHECK.Fdt(self.fit,str(BUILDER.LIBFDT))
        config=tree.path('/configurations/conf-1')
        for label,name,source in (('kernel','kernel-1','Image'),
                                  ('fdt','fdt-1','board-ram-only.dtb'),
                                  ('ramdisk','ramdisk-1','initramfs.cpio.gz')):
            with self.subTest(label=label):
                self.assertEqual(FITCHECK.textprop(tree.prop(config,label),label),name)
                self.assertEqual(FITCHECK.image_bytes(tree,tree.path('/images/'+name)),
                                 (OUT/source).read_bytes())
        dt=FITCHECK.Fdt((OUT/'board-ram-only.dtb').read_bytes(),str(BUILDER.LIBFDT))
        self.assertEqual(FITCHECK.textprop(dt.prop(dt.path('/chosen'),'bootargs'),'bootargs'),'rdinit=/init')

    def test_truncated_fit_rejected(self):
        with self.assertRaises(ValueError):
            FITCHECK.verify_fit(self.fit[:-200],self.config,str(BUILDER.LIBFDT))

    def test_malformed_fit_ramdisk_overlap_rejected_by_real_checker(self):
        tree=FITCHECK.Fdt(self.fit,str(BUILDER.LIBFDT))
        tree.lib.fdt_setprop_inplace.argtypes=[
            ctypes.c_void_p,ctypes.c_int,ctypes.c_char_p,ctypes.c_void_p,ctypes.c_int]
        tree.lib.fdt_setprop_inplace.restype=ctypes.c_int
        altered=ctypes.create_string_buffer(struct.pack('>I',0x41000000))
        rc=tree.lib.fdt_setprop_inplace(tree._ptr,tree.path('/images/ramdisk-1'),
                                        b'load',ctypes.cast(altered,ctypes.c_void_p),4)
        self.assertEqual(rc,0)
        bad=ctypes.string_at(tree._ptr,len(self.fit))
        with self.assertRaisesRegex(ValueError,'overlap|staged'):
            FITCHECK.verify_fit(bad,self.config,str(BUILDER.LIBFDT))

    def test_runtime_memory_caveats_not_marked_verified(self):
        m=self.report['fit_proof']['memory']
        self.assertTrue(m['fit_header_exceeds_spl_malloc_simple_budget'])
        self.assertFalse(m['fit_header_runtime_allocation_verified'])
        self.assertFalse(m['actual_cma_placement_verified'])
        self.assertFalse(m['spl_stack_extent_verified'])
        self.assertEqual(m['overlap_with_hypothetical_top_16m_cma'],1)

    def test_rebuild_is_byte_deterministic(self):
        original={n:BUILDER.sha(OUT/n) for n in ('init','initramfs.cpio','initramfs.cpio.gz',
                                                'board-ram-only.dtb','diag.fit')}
        result=BUILDER.build(OUT)
        self.assertEqual(result['fit_sha256'],original['diag.fit'])
        self.assertEqual(original,{n:BUILDER.sha(OUT/n) for n in original})


if __name__=='__main__':
    unittest.main()
