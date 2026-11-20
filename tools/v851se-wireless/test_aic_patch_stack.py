"""Fast static tests; the complete source replay runs as a separate CLI."""
from pathlib import Path
import tempfile
import unittest

from check_aic_patch_stack import (
    StackError, normalize_crlf, pinned_rev, product_patch_names,
    run_patch, validate_bsp_symbol_contract,
)


class AicPatchStackTests(unittest.TestCase):
    def test_pinned_source_sha_is_exact(self):
        self.assertEqual('6e076049b719ac2ff7ce5c92786a680407b11cdb',
                         pinned_rev('SRCREV = "6e076049b719ac2ff7ce5c92786a680407b11cdb"'))
        with self.assertRaisesRegex(StackError, 'exact pinned'):
            pinned_rev('SRCREV = "floating"')

    def test_parse_patch_series_source_order(self):
        recipe = 'SRC_URI = " \\\n  ${AIC_SRC};branch=main \\\n  file://a.patch \\\n  file://second.patch \\\n  "'
        self.assertEqual(['a.patch', 'second.patch'], product_patch_names(recipe))
        with self.assertRaisesRegex(StackError, 'duplicated'):
            product_patch_names('SRC_URI = "file://a.patch file://a.patch"')

    def test_fuzzy_patch_matches_are_rejected_even_when_patch_exits_zero(self):
        # Fake patch executable models a GNU successful-but-fuzzy response.
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            patch = root / 'sample.patch'
            patch.write_text('synthetic fixture only')
            fake_patch = root / 'fake-patch'
            fake_patch.write_text('#!/bin/sh\necho "Hunk #1 succeeded at 20 with fuzz 1 (offset 3 lines)."\nexit 0\n')
            fake_patch.chmod(0o755)
            with self.assertRaisesRegex(StackError, 'ambiguous fuzzy context'):
                run_patch(fake_patch, patch, root)

    def test_bsp_export_contract_rejects_missing_provider_or_consumer(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bsp = root / 'aic8800_bsp'
            fdrv = root / 'aic8800_fdrv'
            bsp.mkdir()
            fdrv.mkdir()
            (bsp / 'Makefile').write_text('aicsdio.o \\\n')
            source = bsp / 'aicsdio.c'
            source.write_text('EXPORT_SYMBOL(get_sdio_func);\nEXPORT_SYMBOL_GPL(aicbsp_set_subsys);\n')
            (fdrv / 'rwnx_main.c').write_text('aicbsp_set_subsys(AIC_WIFI, AIC_PWR_ON);')
            (fdrv / 'aicwf_sdio.c').write_text('aicwf_sdio_probe_(get_sdio_func(), NULL);')
            validate_bsp_symbol_contract(root)
            source.write_text('EXPORT_SYMBOL(get_sdio_func);\n')
            with self.assertRaisesRegex(StackError, 'required BSP symbol export'):
                validate_bsp_symbol_contract(root)
            source.write_text('EXPORT_SYMBOL(get_sdio_func);\nEXPORT_SYMBOL_GPL(aicbsp_set_subsys);\n')
            (fdrv / 'aicwf_sdio.c').write_text('no more SDIO probe')
            with self.assertRaisesRegex(StackError, 'lost BSP SDIO provider'):
                validate_bsp_symbol_contract(root)

    def test_crlf_normalization_skips_private_binary_and_lf(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            first = root / 'src.c'
            first.write_bytes(b'a\r\nb\r\n')
            binary = root / 'fw.bin'
            binary.write_bytes(b'\x00\r\n\xff')
            good = root / 'good.c'
            good.write_bytes(b'unchanged\n')
            self.assertEqual(1, normalize_crlf(root))
            self.assertEqual(b'a\nb\n', first.read_bytes())
            self.assertEqual(b'\x00\r\n\xff', binary.read_bytes())
            self.assertEqual(b'unchanged\n', good.read_bytes())


if __name__ == '__main__':
    unittest.main()
