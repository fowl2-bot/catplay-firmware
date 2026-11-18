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
        bypass = self.patch.replace(
            "+\t} else if (image_get_magic(header) == IH_MAGIC) {",
            "+\t} else {", 1,
        )
        with self.assertRaisesRegex(AssertionError, "unknown payload"):
            contract.check_contract(bypass, self.defconfig)

    def test_patch_hunk_count_regression(self) -> None:
        with self.assertRaisesRegex(AssertionError, "bad hunk counts"):
            contract.verify_patch_hunks(self.patch.replace(
                "@@ -411,3 +492,270 @@", "@@ -411,3 +492,271 @@", 1
            ))

    def test_unreviewed_raw_geometry_regression(self) -> None:
        changed = self.defconfig.replace(
            "CONFIG_SPL_SUNXI_SPI_NAND_PAGE_SIZE=4096",
            "CONFIG_SPL_SUNXI_SPI_NAND_PAGE_SIZE=8192",
        )
        with self.assertRaisesRegex(AssertionError, "unreviewed NAND geometry"):
            contract.check_contract(self.patch, changed)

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
