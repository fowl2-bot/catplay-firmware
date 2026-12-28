"""Source-only recipe manifest checks; no upstream checkout required."""
from __future__ import annotations

import importlib.util
from pathlib import Path
import unittest

SCRIPT = Path(__file__).with_name("check-v851se-patchstack.py")
spec = importlib.util.spec_from_file_location("v851se_patchstack", SCRIPT)
assert spec and spec.loader
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class PatchstackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.recipe = module.RECIPE.read_text()

    def test_manifest_64_unique_paths(self) -> None:
        patches = module.recipe_patches(self.recipe)
        self.assertEqual(len(patches), 64)
        self.assertEqual(len(set(patches)), len(patches))
        self.assertEqual(patches[-15].name, "0061-v851s-spl-require-fit-image-hashes.patch")
        self.assertEqual(patches[0].name, "0043-spl-fit-verify-image-hashes.patch")
        self.assertEqual(patches[-14].name, "0062-v851s-conditional-mmc-new-mode.patch")

    def test_changed_pin_rejected(self) -> None:
        altered = self.recipe.replace(module.PIN, "0000000000000000000000000000000000000000")
        with self.assertRaisesRegex(AssertionError, "pinned U-Boot revision changed"):
            module.recipe_patches(altered)

    def test_removed_required_patch_rejected(self) -> None:
        altered = self.recipe.replace(
            "file://spl/0061-v851s-spl-require-fit-image-hashes.patch",
            "file://spl/not-existing.patch",
        )
        with self.assertRaisesRegex(AssertionError, "missing patch"):
            module.recipe_patches(altered)

    def test_duplicate_patch_rejected(self) -> None:
        needle = "file://spl/0061-v851s-spl-require-fit-image-hashes.patch"
        altered = self.recipe.replace(needle, needle + " " + needle, 1)
        with self.assertRaisesRegex(AssertionError, "duplicate patch"):
            module.recipe_patches(altered)

    def test_mmc_dependency_conditional_required(self) -> None:
        # Source-independent pure regression: actual patchstack check additionally
        # reads the pinned patched source and validates both symbols.
        fragment = ("config SUNXI_GEN_NCAT2\n\tbool\n"
                    "\tselect MMC_SUNXI_HAS_NEW_MODE if MMC_SUNXI\n"
                    "config MACH_SUN8I_V851S\n\tbool\n"
                    "\tselect MMC_SUNXI_HAS_NEW_MODE if MMC_SUNXI\n")
        module.check_mmc_selection(fragment)
        for index in (0, 1):
            with self.subTest(symbol=index):
                if index == 0:
                    broken = fragment.replace("if MMC_SUNXI", "", 1)
                else:
                    marker = 'config MACH_SUN8I_V851S'
                    i = fragment.index(marker)
                    broken = fragment[:i] + fragment[i:].replace('if MMC_SUNXI', '', 1)
                with self.assertRaisesRegex(AssertionError, 'disabled MMC'):
                    module.check_mmc_selection(broken)

    def test_u_boot_recipe_checks_generated_yunlian_config_only(self) -> None:
        recipe = self.recipe
        self.assertIn('if [ "${MACHINE}" = "v851se-yunlian" ]; then', recipe)
        checks = (
            'CONFIG_SPL_LOAD_FIT=y',
            'CONFIG_SPL_FIT_HASH_VERIFY=y',
            'CONFIG_SPL_FIT_REQUIRE_IMAGE_HASHES=y',
            '# CONFIG_SPL_RAW_IMAGE_SUPPORT is not set',
            '# CONFIG_SPL_LEGACY_IMAGE_FORMAT is not set',
            'CONFIG_DEFAULT_DEVICE_TREE=',
        )
        scoped = recipe.split('if [ "${MACHINE}" = "v851se-yunlian" ]; then', 1)[1].split('\n    fi', 1)[0]
        for line in checks:
            with self.subTest(line=line):
                self.assertIn(line, scoped)
        self.assertIn('"${B}/v851-main/.config"', scoped)

    def test_yunlian_proper_fit_is_built_and_deployed(self) -> None:
        recipe = self.recipe
        self.assertIn("file://its/uboot-proper-f35sqa001g.its", recipe)
        self.assertIn("mkimage -f uboot-proper-f35sqa001g.its", recipe)
        self.assertIn('"${B}/${MACHINE}-u-boot-proper-fit.itb"', recipe)
        self.assertIn('"${DEPLOYDIR}/${MACHINE}-u-boot-proper-fit.itb"', recipe)
        self.assertIn("u-boot-tools-native", recipe)

    def test_reordered_patch_lists_rejected(self) -> None:
        altered = self.recipe.replace(
            "${C2A_UBOOT_SHARED_FILES} ${C2A_UBOOT_V851_FILES} ${C2A_UBOOT_V821_FILES}",
            "${C2A_UBOOT_V851_FILES} ${C2A_UBOOT_SHARED_FILES} ${C2A_UBOOT_V821_FILES}",
            1,
        )
        with self.assertRaisesRegex(AssertionError, "patch ordering"):
            module.recipe_patches(altered)


if __name__ == "__main__":
    unittest.main()
