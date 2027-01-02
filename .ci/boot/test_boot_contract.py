"""Offline source-contract regression checks; synthetic inputs only."""
from __future__ import annotations

import importlib.util
from pathlib import Path
import unittest

CHECKER = Path(__file__).with_name("check-v851se-boot.py")
spec = importlib.util.spec_from_file_location("v851se_boot_contract", CHECKER)
assert spec and spec.loader
contract = importlib.util.module_from_spec(spec)
spec.loader.exec_module(contract)


class ContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.patch = contract.SPL_PATCH.read_text()
        cls.defconfig = contract.DEFCONFIG.read_text()
        cls.hash_patch = contract.FIT_HASH_PATCH.read_text()
        cls.reader_patch = contract.NAND_READER_PATCH.read_text()
        cls.recipe = contract.RECIPE.read_text()

    def test_repository_contract(self) -> None:
        result = contract.check_contract(self.patch, self.defconfig)
        self.assertEqual(result["source_contract"].split()[0], "PASS")
        self.assertFalse(result["flashable"])
        self.assertFalse(result["stock_sunxi_package_supported_by_spl"])

    def test_fail_open_id_regression(self) -> None:
        bypass = self.patch.replace("+\t\tret = -ENODEV;", "+\t\t/* ret = -ENODEV;", 1).replace(
            "+\t\tgoto out;\n+\t}\n\n+\tif (IS_ENABLED(CONFIG_SPL_SUNXI_SPI_NAND_QUAD))",
            "+\t\tgoto out; */\n+\t}\n\n+\tif (IS_ENABLED(CONFIG_SPL_SUNXI_SPI_NAND_QUAD))", 1,
        )
        with self.assertRaisesRegex(AssertionError, "chip ID mismatch"):
            contract.check_contract(bypass, self.defconfig)

    def test_raw_fallback_regression(self) -> None:
        guard = (
            "+\t} else if (IS_ENABLED(CONFIG_SPL_LEGACY_IMAGE_FORMAT) &&\n"
            "+\t\t   image_get_magic(header) == IH_MAGIC) {"
        )
        self.assertIn(guard, self.patch)
        bypass = self.patch.replace(guard, "+\t} else {\n+\t\t/* bypass */", 1)
        with self.assertRaisesRegex(AssertionError, "unknown payload"):
            contract.check_contract(bypass, self.defconfig)

    def test_patch_hunk_count_regression(self) -> None:
        with self.assertRaisesRegex(AssertionError, "bad hunk counts"):
            contract.verify_patch_hunks(self.patch.replace(
                "@@ -411,3 +492,273 @@", "@@ -411,3 +492,274 @@", 1
            ))

    def test_disabled_benchmark_has_no_early_timer_read(self) -> None:
        contract.check_optional_benchmark_timer(self.patch)
        no_guard = self.patch.replace(
            '+#ifdef CONFIG_SPL_SUNXI_SPI_NAND_BENCH_RTC\n'
            '+\tulong start_ms = get_timer(0);\n',
            '+#if 1\n+\tulong start_ms = get_timer(0);\n', 1,
        )
        self.assertNotEqual(no_guard, self.patch)
        with self.assertRaisesRegex(AssertionError, 'timer must be conditional'):
            contract.check_optional_benchmark_timer(no_guard)

    def test_raw_images_disabled_regression(self) -> None:
        config = self.defconfig.replace(
            "# CONFIG_SPL_RAW_IMAGE_SUPPORT is not set",
            "CONFIG_SPL_RAW_IMAGE_SUPPORT=y",
        )
        self.assertNotEqual(config, self.defconfig)
        with self.assertRaisesRegex(AssertionError, "raw-image fallback"):
            contract.check_contract(self.patch, config)

    def test_legacy_images_disabled_regression(self) -> None:
        config = self.defconfig.replace(
            "# CONFIG_SPL_LEGACY_IMAGE_FORMAT is not set",
            "CONFIG_SPL_LEGACY_IMAGE_FORMAT=y",
        )
        self.assertNotEqual(config, self.defconfig)
        with self.assertRaisesRegex(AssertionError, "FIT-only"):
            contract.check_contract(self.patch, config)

    def test_loader_legacy_gate_regression(self) -> None:
        with_gate = "+\t} else if (IS_ENABLED(CONFIG_SPL_LEGACY_IMAGE_FORMAT) &&\n"
        self.assertIn(with_gate, self.patch)
        without_gate = self.patch.replace(with_gate, "+\t} else if (\n", 1)
        with self.assertRaisesRegex(AssertionError, "unknown payload"):
            contract.check_contract(without_gate, self.defconfig)

    def test_fit_hash_presence_guard(self) -> None:
        contract.check_hash_guard_patch(self.hash_patch, self.recipe)

    def test_fit_hash_guard_rejects_missing_hash_bypass(self) -> None:
        mutate = self.hash_patch.replace(
            "+\t\tif (!found_hash) {",
            "+\t\tif (0 && !found_hash) {", 1,
        )
        with self.assertRaisesRegex(AssertionError, "missing/ignored FIT hash"):
            contract.check_hash_guard_patch(mutate, self.recipe)

    def test_fit_hash_guard_rejects_ignore_bypass(self) -> None:
        mutate = self.hash_patch.replace(
            '+\t\t\tif (fdt_getprop(fit, subnode, "ignore", NULL)) {',
            '+\t\t\tif (false && fdt_getprop(fit, subnode, "ignore", NULL)) {', 1,
        )
        # A source-level assertion must see a harmless error-ignoring branch.
        # The mutation preserves the number of lines in the hunk.
        with self.assertRaisesRegex(AssertionError, "missing/ignored FIT hash"):
            contract.check_hash_guard_patch(mutate, self.recipe)

    def test_fit_hash_guard_required_in_defconfig(self) -> None:
        mutate = self.defconfig.replace(
            "CONFIG_SPL_FIT_REQUIRE_IMAGE_HASHES=y",
            "# CONFIG_SPL_FIT_REQUIRE_IMAGE_HASHES is not set",
        )
        with self.assertRaisesRegex(AssertionError, "FITs without image hash"):
            contract.check_contract(self.patch, mutate)

    def test_fit_hash_guard_recipe_presence(self) -> None:
        mutate = self.recipe.replace(
            "    file://spl/0061-v851s-spl-require-fit-image-hashes.patch \\\n",
            "", 1,
        )
        self.assertNotEqual(mutate, self.recipe)
        with self.assertRaisesRegex(AssertionError, "missing from V851S build recipe"):
            contract.check_hash_guard_patch(self.hash_patch, mutate)

    def test_spinand_reader_source_contract(self) -> None:
        contract.check_nand_reader(self.reader_patch)

    def test_spinand_ecc_uncorrectable_regression(self) -> None:
        changed = self.reader_patch.replace(
            '+\t\t\t\tnand->ecc_uncorrectable ? -EBADMSG : 0;',
            '+\t\t\t\tnand->ecc_uncorrectable ? 0 : 0;', 1,
        )
        self.assertNotEqual(changed, self.reader_patch)
        with self.assertRaisesRegex(AssertionError, 'NAND ECC uncorrectable'):
            contract.check_nand_reader(changed)

    def test_spinand_bad_block_exhaustion_regression(self) -> None:
        changed = self.reader_patch.replace('+\treturn -ENOSPC;', '+\treturn 0;', 1)
        self.assertNotEqual(changed, self.reader_patch)
        with self.assertRaisesRegex(AssertionError, 'bad-block skipping'):
            contract.check_nand_reader(changed)

    def test_spinand_raw_oob_marker_regression(self) -> None:
        changed = self.reader_patch.replace(
            'marker[0] != 0xff || marker[1] != 0xff',
            'marker[0] != 0xff && marker[1] != 0xff', 1,
        )
        self.assertNotEqual(changed, self.reader_patch)
        with self.assertRaisesRegex(AssertionError, 'raw OOB marker'):
            contract.check_nand_reader(changed)

    def test_spinand_address_bounds_regression(self) -> None:
        changed = self.reader_patch.replace(
            'if (offset > capacity || len > capacity - offset)',
            'if (offset > capacity && len > capacity - offset)', 1,
        )
        self.assertNotEqual(changed, self.reader_patch)
        with self.assertRaisesRegex(AssertionError, 'logical offset'):
            contract.check_nand_reader(changed)

    def test_spinand_feature_restore_regression(self) -> None:
        changed = self.reader_patch.replace(
            '+\t\t\t\t\t\t saved_cfg);',
            '+\t\t\t\t\t\t 0);', 1,
        )
        self.assertNotEqual(changed, self.reader_patch)
        with self.assertRaisesRegex(AssertionError, 'original feature state'):
            contract.check_nand_reader(changed)

    def test_unreviewed_raw_geometry_regression(self) -> None:
        changed = self.defconfig.replace(
            "CONFIG_SPL_SUNXI_SPI_NAND_PAGE_SIZE=2048",
            "CONFIG_SPL_SUNXI_SPI_NAND_PAGE_SIZE=8192",
        )
        self.assertNotEqual(changed, self.defconfig)
        with self.assertRaisesRegex(AssertionError, "unreviewed NAND geometry"):
            contract.check_contract(self.patch, changed)

    def test_unreviewed_read_window_regression(self) -> None:
        changed = self.defconfig.replace(
            "CONFIG_SPL_SUNXI_SPI_NAND_BLOCK_COUNT=24",
            "CONFIG_SPL_SUNXI_SPI_NAND_BLOCK_COUNT=128",
        )
        self.assertNotEqual(changed, self.defconfig)
        with self.assertRaisesRegex(AssertionError, "unreviewed NAND read window"):
            contract.check_contract(self.patch, changed)

    def test_resolved_config_synthetic(self) -> None:
        contract.check_resolved_config(self.defconfig, self.defconfig)

    def test_resolved_config_rejects_enabled_raw(self) -> None:
        corrupted = self.defconfig.replace(
            "# CONFIG_SPL_RAW_IMAGE_SUPPORT is not set",
            "CONFIG_SPL_RAW_IMAGE_SUPPORT=y",
        )
        with self.assertRaisesRegex(AssertionError, "resolved U-Boot config"):
            contract.check_resolved_config(corrupted, self.defconfig)

    def test_resolved_config_rejects_fit_hash_disabled(self) -> None:
        corrupted = self.defconfig.replace(
            "CONFIG_SPL_FIT_HASH_VERIFY=y",
            "# CONFIG_SPL_FIT_HASH_VERIFY is not set",
        )
        with self.assertRaisesRegex(AssertionError, "resolved U-Boot config"):
            contract.check_resolved_config(corrupted, self.defconfig)

    def test_resolved_config_rejects_nand_id_drift(self) -> None:
        corrupted = self.defconfig.replace(
            "CONFIG_SPL_SUNXI_SPI_NAND_DEVID=0x71",
            "CONFIG_SPL_SUNXI_SPI_NAND_DEVID=0x81",
        )
        self.assertNotEqual(corrupted, self.defconfig)
        with self.assertRaisesRegex(AssertionError, "resolved NAND config differs"):
            contract.check_resolved_config(corrupted, self.defconfig)

    def test_resolved_config_rejects_spl_sram_drift(self) -> None:
        corrupted = self.defconfig.replace(
            "CONFIG_SPL_TEXT_BASE=0x20060",
            "CONFIG_SPL_TEXT_BASE=0x28060",
        )
        with self.assertRaisesRegex(AssertionError, "resolved boot memory config"):
            contract.check_resolved_config(corrupted, self.defconfig)

    def test_resolved_config_rejects_wrong_board(self) -> None:
        corrupted = self.defconfig.replace(
            'CONFIG_DEFAULT_DEVICE_TREE="sun8i-v851s-yunlian"',
            'CONFIG_DEFAULT_DEVICE_TREE="sun8i-v851s-wooboobox-t2"',
        )
        with self.assertRaisesRegex(AssertionError, "resolved U-Boot tree"):
            contract.check_resolved_config(corrupted, self.defconfig)

    def test_physical_mapping_is_not_virtual_mapping(self) -> None:
        p = contract.PHYSICAL_HYPOTHESIS
        v = contract.STOCK_LOGICAL
        self.assertEqual(p[0] * p[2] * p[3] // p[2], 128 * 1024 * 1024)
        self.assertEqual(v[0] * v[3], 128 * 1024 * 1024)
        self.assertEqual(p[0] * p[2] * p[4], 0x100000)
        self.assertEqual(v[0] * v[2] * v[4], 0x100000)
        self.assertEqual(p[0] * p[2] * p[5], 0x300000)
        self.assertEqual(v[0] * v[2] * v[5], 0x300000)
        self.assertNotEqual(p, v)


if __name__ == "__main__":
    unittest.main()
