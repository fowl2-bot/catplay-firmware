"""Synthetic CLI library tests; CI's manual job inspects the real .ko files."""
from pathlib import Path
import tempfile
import unittest

from check_module_abi import AbiError, EXPECTED_MODULES, inspect_modules


class ModuleAbiTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.modules = self.root / "tmp/work/armv7a/aic8800/git/image/lib/modules/7.2.13-sunxi/extra"
        self.modules.mkdir(parents=True)
        for name in EXPECTED_MODULES:
            (self.modules / name).write_bytes(name.encode())
        self.meta = "String dump of section '.modinfo':\n  [ 0] vermagic=7.2.13-sunxi SMP mod_unload ARMv7\n  [32] depends=cfg80211,aic8800_bsp\n"
        self.header = "ELF Header:\n  Class: ELF32\n  Data: 2's complement, little endian\n  Type: REL (Relocatable file)\n  Machine: ARM\n"
        self.comment = "String dump of section '.comment':\n  [     0]  clang version 22.1.3\n"
        symvers = self.modules.parents[3] / "usr/include/aic8800/Module.symvers"
        symvers.parent.mkdir(parents=True)
        symvers.write_text(
            "0xaaaa\tget_sdio_func\taic8800_bsp\tEXPORT_SYMBOL\n"
            "0xbbbb\taicbsp_set_subsys\taic8800_bsp\tEXPORT_SYMBOL_GPL\n"
        )
        self.symvers = symvers

    def inspect(self, reader=None, header_reader=None, kernel_release=None,
                comment_reader=None, expected_compiler=None):
        return inspect_modules(self.root, reader=reader or (lambda _: self.meta),
                               header_reader=header_reader or (lambda _: self.header),
                               kernel_release=kernel_release,
                               comment_reader=comment_reader or (lambda _: self.comment),
                               expected_compiler=expected_compiler)

    def test_expected_module_set_and_vermagic(self) -> None:
        report = self.inspect()
        self.assertEqual(3, report["module_count"])
        self.assertEqual(EXPECTED_MODULES, {row["module"] for row in report["modules"]})
        self.assertTrue(all(row["vermagic"] == "7.2.13-sunxi SMP mod_unload ARMv7" for row in report["modules"]))
        self.assertTrue(report["not_flashable"])
        self.assertTrue(report["module_symvers"]["installed"])
        self.assertEqual(2, report["module_symvers"]["exported_symbol_count"])

    def test_usrmerge_module_path_is_accepted(self) -> None:
        libdir = self.modules.parents[2]
        migrated = self.modules.parents[3] / "usr/lib"
        migrated.parent.mkdir(parents=True, exist_ok=True)
        libdir.rename(migrated)
        report = self.inspect()
        self.assertEqual(3, report["module_count"])

    def test_missing_module_fails(self) -> None:
        (self.modules / "aic8800_bsp.ko").unlink()
        with self.assertRaisesRegex(AbiError, "missing AIC modules"):
            self.inspect()

    def test_actual_kernel_release_must_match_full_release(self) -> None:
        report = self.inspect(kernel_release="7.2.13-sunxi")
        self.assertTrue(report["matched_actual_kernel_release"])
        with self.assertRaisesRegex(AbiError, "differs from actual kernel.release"):
            self.inspect(kernel_release="7.2.13-other")

    def test_bsp_symbol_must_be_exported_by_bsp_not_fdrv(self) -> None:
        self.symvers.write_text(
            "0xaaaa\tget_sdio_func\taic8800_fdrv\tEXPORT_SYMBOL\n"
            "0xbbbb\taicbsp_set_subsys\taic8800_bsp\tEXPORT_SYMBOL_GPL\n"
        )
        with self.assertRaisesRegex(AbiError, "BSP export get_sdio_func owned by aic8800_fdrv"):
            self.inspect()

    def test_path_prefixed_bsp_symvers_owner_is_allowed(self) -> None:
        self.symvers.write_text(
            "0xaaaa\tget_sdio_func\t/path/to/aic8800_bsp\tEXPORT_SYMBOL\n"
            "0xbbbb\taicbsp_set_subsys\t/path/to/aic8800_bsp\tEXPORT_SYMBOL_GPL\n"
        )
        self.assertEqual(3, self.inspect()["module_count"])

    def test_wrong_module_kernel_version_fails(self) -> None:
        with self.assertRaisesRegex(AbiError, "vermagic/install kernel version mismatch"):
            self.inspect(reader=lambda _: self.meta.replace("7.2.13-sunxi SMP", "7.2.12-sunxi SMP"))

    def test_duplicate_vermagic_must_fail_even_when_values_match(self) -> None:
        doubled = self.meta + "  [ ff] vermagic=7.2.13-sunxi SMP mod_unload ARMv7\n"
        with self.assertRaisesRegex(AbiError, "duplicate vermagic"):
            self.inspect(reader=lambda _: doubled)

    def test_duplicate_dependencies_must_fail_even_when_values_match(self) -> None:
        doubled = self.meta + "  [ ff] depends=cfg80211,aic8800_bsp\n"
        with self.assertRaisesRegex(AbiError, "duplicate depends"):
            self.inspect(reader=lambda _: doubled)

    def test_repeated_noncritical_alias_is_allowed(self) -> None:
        aliased = self.meta + "  [ ff] alias=sdio:c00v1234d5678*\n  [ fa] alias=sdio:c00v1234d9999*\n"
        self.assertEqual(3, self.inspect(reader=lambda _: aliased)["module_count"])

    def test_absent_modinfo_fails(self) -> None:
        with self.assertRaisesRegex(AbiError, "missing ELF .modinfo vermagic"):
            self.inspect(reader=lambda _: "String dump of section '.modinfo':\n [ 0] license=GPL\n")

    def test_rejects_non_arm_elf_headers(self) -> None:
        for invalid in (
            self.header.replace("ELF32", "ELF64"),
            self.header.replace("little endian", "big endian"),
            self.header.replace("REL (Relocatable file)", "EXEC (Executable file)"),
            self.header.replace("Machine: ARM", "Machine: AArch64"),
        ):
            with self.subTest(header=invalid):
                with self.assertRaisesRegex(AbiError, "expected .* kernel module ELF header"):
                    self.inspect(header_reader=lambda _: invalid)

    def test_inconsistent_vermagic_fails(self) -> None:
        def reader(path: Path) -> str:
            return self.meta.replace("SMP mod_unload", "PREEMPT mod_unload") if path.name == "aic8800_fdrv.ko" else self.meta
        with self.assertRaisesRegex(AbiError, "vermagic differs"):
            self.inspect(reader=reader)

    def test_wrong_origin_fails(self) -> None:
        image_dir = self.modules.parents[3]
        image_dir.rename(image_dir.parent / "not-image")
        with self.assertRaisesRegex(AbiError, "missing AIC modules"):
            self.inspect()

    def test_wrong_recipe_fails(self) -> None:
        recipe_dir = self.modules.parents[5]
        recipe_dir.rename(recipe_dir.parent / "unrelated")
        with self.assertRaisesRegex(AbiError, "missing AIC modules"):
            self.inspect()

    def test_fdrv_requires_bsp_module_dependency(self) -> None:
        broken = self.meta.replace("depends=cfg80211,aic8800_bsp", "depends=cfg80211")
        with self.assertRaisesRegex(AbiError, "fdrv must declare.*aic8800_bsp"):
            self.inspect(reader=lambda _: broken)

    def test_bsp_must_not_require_fdrv_module(self) -> None:
        def metadata(path):
            if path.name == "aic8800_bsp.ko":
                return self.meta.replace("depends=cfg80211,aic8800_bsp", "depends=aic8800_fdrv")
            return self.meta
        with self.assertRaisesRegex(AbiError, "BSP must not depend"):
            self.inspect(reader=metadata)

    def test_missing_module_symvers_is_diagnosed(self) -> None:
        self.symvers.unlink()
        with self.assertRaisesRegex(AbiError, "Module.symvers missing"):
            self.inspect()

    def test_missing_export_from_module_symvers_fails(self) -> None:
        self.symvers.write_text("0xaaaa\tget_sdio_func\taic8800_bsp\tEXPORT_SYMBOL\n")
        with self.assertRaisesRegex(AbiError, "missing BSP exports"):
            self.inspect()

    def test_empty_module_symvers_fails(self) -> None:
        self.symvers.write_text("")
        with self.assertRaisesRegex(AbiError, "Module.symvers is empty"):
            self.inspect()

    def test_missing_rm_work_directory_has_actionable_diagnostic(self) -> None:
        image_dir = self.modules.parents[3]
        image_dir.rename(image_dir.parent / "removed-by-rm_work")
        with self.assertRaisesRegex(AbiError, "RM_WORK_EXCLUDE"):
            self.inspect()

    def test_mixed_aic_recipe_workdirs_rejected_despite_equal_vermagic(self) -> None:
        moved = self.modules / "aic8800_fdrv.ko"
        second = self.root / "tmp-other/work/armv7a/aic8800/other/image/lib/modules/7.2.13-sunxi/extra/aic8800_fdrv.ko"
        second.parent.mkdir(parents=True)
        moved.rename(second)
        with self.assertRaisesRegex(AbiError, "mixed AIC BitBake workdirs"):
            self.inspect()

    def test_symvers_from_other_workdir_cannot_validate_module_build(self) -> None:
        another = self.root / "tmp-other/work/armv7a/aic8800/other/image/usr/include/aic8800/Module.symvers"
        another.parent.mkdir(parents=True)
        self.symvers.rename(another)
        with self.assertRaisesRegex(AbiError, "same module build"):
            self.inspect()

    def test_duplicate_export_fails(self) -> None:
        duplicated = self.root / "tmp-c2a/work/arm/aic8800/git/image/lib/modules/7.2.13-sunxi/extra"
        duplicated.mkdir(parents=True)
        (duplicated / "aic8800_bsp.ko").write_bytes(b"duplicate")
        with self.assertRaisesRegex(AbiError, "duplicate module export"):
            self.inspect()

    def test_expected_compiler_accepted(self) -> None:
        report = self.inspect(expected_compiler="clang version 22.1.3")
        self.assertEqual(3, report["module_count"])

    def test_expected_compiler_rejects_gcc(self) -> None:
        comment = "String dump of section '.comment':\n  [     0]  GCC: (GNU) 15.3.0\n"
        with self.assertRaisesRegex(AbiError, "contains GCC when Clang expected|missing expected compiler"):
            self.inspect(comment_reader=lambda _: comment,
                         expected_compiler="clang version 22.1.3")

    def test_expected_compiler_rejects_missing_comment(self) -> None:
        with self.assertRaisesRegex(AbiError, "missing or empty ELF .comment"):
            self.inspect(comment_reader=lambda _: "String dump of section '.comment':\n",
                         expected_compiler="clang version 22.1.3")

    def test_expected_compiler_rejects_mixed_or_prefix_version(self) -> None:
        for comment in (self.comment + "  [ 40] GCC: (GNU) 15.3.0\n", self.comment.replace("22.1.3", "22.1.30")):
            with self.subTest(comment=comment), self.assertRaises(AbiError):
                self.inspect(comment_reader=lambda _: comment, expected_compiler="clang version 22.1.3")

    def test_expected_compiler_rejects_wrong_compiler(self) -> None:
        comment = "String dump of section '.comment':\n  [     0]  clang version 21.0.0\n"
        with self.assertRaisesRegex(AbiError, "missing expected compiler"):
            self.inspect(comment_reader=lambda _: comment,
                         expected_compiler="clang version 22.1.3")


if __name__ == "__main__":
    unittest.main()
