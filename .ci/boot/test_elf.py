"""Negative and positive PT_LOAD fixtures; not a replacement for real GNU readelf."""
from __future__ import annotations

import importlib.util
from pathlib import Path
import unittest

SCRIPT = Path(__file__).with_name('check-v851se-elf.py')
spec = importlib.util.spec_from_file_location('v851se_elf', SCRIPT)
assert spec and spec.loader
v = importlib.util.module_from_spec(spec)
spec.loader.exec_module(v)
CONFIG = (Path(__file__).resolve().parents[2] /
          'meta-sunxi/recipes-bsp/u-boot/files/v851s3/v851se_yunlian_defconfig').read_text()
ELF_HEADER = '''ELF Header:
  Class:                             ELF32
  Data:                              2's complement, little endian
  Type:                              EXEC (Executable file)
  Machine:                           ARM
'''
SPL_HEADERS = '''Elf file type is EXEC (Executable file)
Entry point 0x20060
  LOAD 0x001060 0x00020060 0x00020060 0x0c850 0x0c850 RWE 0x1000
  LOAD 0x000000 0x43e00000 0x43e00000 0x00000 0x09000 RW  0x4000
'''
UBOOT_HEADERS = '''Elf file type is EXEC (Executable file)
Entry point 0x42000000
  LOAD 0x001000 0x42000000 0x42000000 0x29138 0x29138 R E 0x1000
  LOAD 0x02b000 0x4202a000 0x4202a000 0x00620 0x03000 RWE 0x1000
  LOAD 0x02c000 0x4202d000 0x4202d000 0x17ca0 0x17ca0 RW 0x1000
'''


class ElfTests(unittest.TestCase):
    def spl(self, text: str = SPL_HEADERS, config: str = CONFIG,
            variant: str = 'main', header: str = ELF_HEADER):
        return v.validate(header, text, config, variant=variant, kind='spl')

    def test_realistic_main_spl_phdr(self):
        result = self.spl()
        self.assertEqual(result['entry'], '0x20060')
        self.assertEqual(result['linked_bss_bytes'], 36864)
        self.assertFalse(result['runtime_dram_verified'])
        self.assertFalse(result['flashable'])

    def test_realistic_fel_and_staging_linked_addresses(self):
        config = CONFIG.replace('CONFIG_SPL_TEXT_BASE=0x20060',
                                'CONFIG_SPL_TEXT_BASE=0x28060').replace(
            'CONFIG_EGON_MAX_SIZE=0x1e000', 'CONFIG_EGON_MAX_SIZE=0x18000')
        phdr = SPL_HEADERS.replace('0x20060', '0x28060').replace(
            '0x00020060', '0x00028060')
        for variant in ('fel', 'staging'):
            with self.subTest(variant=variant):
                result = self.spl(phdr, config, variant)
                self.assertEqual(result['entry'], '0x28060')
                self.assertEqual(result['sram_budget_bytes'], 98304)

    def test_realistic_main_and_staging_proper(self):
        for variant in ('main', 'staging-proper'):
            with self.subTest(variant=variant):
                result = v.validate(ELF_HEADER, UBOOT_HEADERS, CONFIG,
                                    variant=variant, kind='u-boot')
                self.assertEqual(result['entry'], '0x42000000')
                self.assertEqual(result['load_segments'], 3)

    def test_wrong_elf_architecture_rejected(self):
        for replacement, error in [('AArch64', 'ARM machine'),
                                   ('RISC-V', 'ARM machine')]:
            with self.subTest(replacement=replacement):
                with self.assertRaisesRegex(ValueError, error):
                    self.spl(header=ELF_HEADER.replace('ARM', replacement))

    def test_elf64_rejected(self):
        with self.assertRaisesRegex(ValueError, '32-bit ELF'):
            self.spl(header=ELF_HEADER.replace('ELF32', 'ELF64'))

    def test_wrong_spl_entry_rejected(self):
        with self.assertRaisesRegex(ValueError, 'SPL entry'):
            self.spl(SPL_HEADERS.replace('Entry point 0x20060',
                                         'Entry point 0x20000'))

    def test_missing_bss_load_rejected(self):
        first = '\n'.join(SPL_HEADERS.splitlines()[:-1])
        with self.assertRaisesRegex(ValueError, 'one SRAM and one DDR BSS'):
            self.spl(first)

    def test_sram_link_exceeds_sram_budget(self):
        phdr = SPL_HEADERS.replace('0x0c850 0x0c850', '0x1e000 0x1e000')
        with self.assertRaisesRegex(ValueError, 'SRAM load exceeds'):
            self.spl(phdr)

    def test_bss_link_exceeds_configured_limit(self):
        phdr = SPL_HEADERS.replace('0x09000', '0x90000')
        with self.assertRaisesRegex(ValueError, 'BSS PT_LOAD'):
            self.spl(phdr)

    def test_bss_must_be_uninitialized(self):
        phdr = SPL_HEADERS.replace('0x00000 0x09000', '0x00004 0x09000')
        with self.assertRaisesRegex(ValueError, 'BSS PT_LOAD'):
            self.spl(phdr)

    def test_spl_bss_and_stack_pointer_collision(self):
        conf = CONFIG.replace('CONFIG_SPL_STACK_R_ADDR=0x43c00000',
                              'CONFIG_SPL_STACK_R_ADDR=0x43e01000')
        with self.assertRaisesRegex(ValueError, 'BSS overlaps declared stack'):
            self.spl(config=conf)

    def test_ptload_address_wrap_rejected(self):
        phdr = SPL_HEADERS.replace('0x43e00000 0x43e00000 0x00000 0x09000',
                                   '0xfffffff0 0xfffffff0 0x00000 0x09000')
        with self.assertRaisesRegex(ValueError, 'wraps 32-bit'):
            self.spl(phdr)

    def test_mismatched_vma_lma_rejected(self):
        phdr = SPL_HEADERS.replace('0x00020060 0x00020060',
                                   '0x00020060 0x00028060')
        with self.assertRaisesRegex(ValueError, 'VMA/LMA'):
            self.spl(phdr)

    def test_invalid_segment_file_size(self):
        phdr = SPL_HEADERS.replace('0x0c850 0x0c850', '0x0d000 0x0c850')
        with self.assertRaisesRegex(ValueError, 'file length exceeds'):
            self.spl(phdr)

    def test_uboot_entry_at_wrong_base(self):
        phdr = UBOOT_HEADERS.replace('Entry point 0x42000000',
                                    'Entry point 0x42100000')
        with self.assertRaisesRegex(ValueError, 'U-Boot linked entry'):
            v.validate(ELF_HEADER, phdr, CONFIG, variant='main', kind='u-boot')

    def test_uboot_link_exceeds_64mb(self):
        phdr = UBOOT_HEADERS.replace('0x4202d000 0x4202d000',
                                     '0x43fff000 0x43fff000')
        with self.assertRaisesRegex(ValueError, 'outside 64 MiB'):
            v.validate(ELF_HEADER, phdr, CONFIG, variant='main', kind='u-boot')

    def test_uboot_in_fit_stage_rejected(self):
        phdr = UBOOT_HEADERS.replace('0x4202d000 0x4202d000',
                                     '0x4102d000 0x4102d000')
        with self.assertRaisesRegex(ValueError, 'outside 64 MiB'):
            v.validate(ELF_HEADER, phdr, CONFIG, variant='main', kind='u-boot')

    def test_kind_variant_mismatch(self):
        with self.assertRaisesRegex(ValueError, 'does not match build variant'):
            v.validate(ELF_HEADER, SPL_HEADERS, CONFIG,
                       variant='staging-proper', kind='spl')


if __name__ == '__main__':
    unittest.main()
