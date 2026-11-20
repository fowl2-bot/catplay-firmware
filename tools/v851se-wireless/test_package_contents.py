"""Host-only fixtures for exact BitBake install/package split verification."""
from pathlib import Path
import tempfile
import unittest

from check_package_contents import D80_FIRMWARE, D80_CONFIG, KERNEL_MODULES, PackageError, inspect_packages
from test_elf32_allocated_sections import make_elf


class PackageContentsTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        for recipe, package, names in (
            ("aic8800", "aic8800-fw-aic8800d80", D80_FIRMWARE),
            ("carlinkit-mini-nvram", "carlinkit-mini-nvram", D80_CONFIG),
        ):
            for name in names:
                for stage in ("image", f"packages-split/{package}"):
                    file = self.root / f"tmp/work/v851se-linux/{recipe}/git/{stage}/lib/firmware/aic8800_fw/SDIO/aic8800D80/{name}"
                    file.parent.mkdir(parents=True, exist_ok=True)
                    file.write_bytes(b"synthetic-" + name.encode())
                    file.chmod(0o644)
        for name in KERNEL_MODULES:
            package = "kernel-module-" + name[:-3].replace("_", "-") + "-7.2.13"
            for stage in ("image", f"packages-split/{package}"):
                file = self.root / f"tmp/work/v851se-linux/aic8800/git/{stage}/lib/modules/7.2.13/extra/{name}"
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_bytes(b"synthetic-" + name.encode())
                file.chmod(0o644)

    def test_all_recipe_workdirs_removed_by_rm_work_is_diagnosed(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(PackageError, "RM_WORK_EXCLUDE"):
                inspect_packages(Path(directory))

    def test_exact_split_and_install_images(self):
        report = inspect_packages(self.root)
        self.assertEqual(6, len(report["firmware"]))
        self.assertEqual(2, len(report["nvram"]))
        self.assertEqual(3, len(report["kernel_modules"]))
        self.assertFalse(report["flashable"])

    def test_usrmerge_package_paths_are_accepted(self):
        for source in list(self.root.glob("tmp*/work/*/*/*/image/lib")) + list(self.root.glob("tmp*/work/*/*/*/packages-split/*/lib")):
            target = source.parent / "usr/lib"
            target.parent.mkdir(exist_ok=True)
            source.rename(target)
        report = inspect_packages(self.root)
        self.assertEqual(6, len(report["firmware"]))
        self.assertEqual(3, len(report["kernel_modules"]))

    def test_both_usrmerge_and_lib_fails_duplicate(self):
        source = self.root / "tmp/work/v851se-linux/aic8800/git/image/lib/firmware/aic8800_fw/SDIO/aic8800D80/fmacfw_8800d80_u02.bin"
        duplicate = source.parent.parent.parent.parent.parent.parent / "usr/lib/firmware/aic8800_fw/SDIO/aic8800D80/fmacfw_8800d80_u02.bin"
        duplicate.parent.mkdir(parents=True)
        duplicate.write_bytes(source.read_bytes())
        with self.assertRaisesRegex(PackageError, "duplicate exported package file"):
            inspect_packages(self.root)

    def test_sstate_only_nvram_without_install_workdir_is_diagnosed(self):
        import shutil
        nvram = self.root / "tmp/work/v851se-linux/carlinkit-mini-nvram"
        shutil.rmtree(nvram)
        with self.assertRaisesRegex(PackageError, "sstate-only task reuse"):
            inspect_packages(self.root)

    def test_packaged_nvram_matches_exact_tracked_source(self):
        source = self.root / "reference"
        source.mkdir()
        for name in D80_CONFIG:
            (source / name).write_bytes(b"synthetic-" + name.encode())
        report = inspect_packages(self.root, nvram_reference=source)
        self.assertEqual(2, len(report["nvram"]))

    def test_wrong_nvram_source_or_missing_input_fails(self):
        source = self.root / "reference"
        source.mkdir()
        for name in D80_CONFIG:
            (source / name).write_bytes(b"synthetic-" + name.encode())
        (source / "aic_rf_calib.bin").write_bytes(b"different source")
        with self.assertRaisesRegex(PackageError, "packaged bytes differ from tracked source"):
            inspect_packages(self.root, nvram_reference=source)
        (source / "aic_rf_calib.bin").unlink()
        with self.assertRaisesRegex(PackageError, "tracked input missing"):
            inspect_packages(self.root, nvram_reference=source)

    def test_missing_firmware_fails(self):
        file = self.root / "tmp/work/v851se-linux/aic8800/git/packages-split/aic8800-fw-aic8800d80/lib/firmware/aic8800_fw/SDIO/aic8800D80/fmacfw_8800d80_u02.bin"
        file.unlink()
        with self.assertRaisesRegex(PackageError, "installed .* split"):
            inspect_packages(self.root)

    def test_unexpected_d80_firmware_fails(self):
        extra = self.root / "tmp/work/v851se-linux/aic8800/git/image/lib/firmware/aic8800_fw/SDIO/aic8800D80/unused-image.bin"
        extra.write_bytes(b"not allowed")
        with self.assertRaisesRegex(PackageError, "installed .* split"):
            inspect_packages(self.root)

    def test_firmware_copied_into_main_package_fails_ownership(self):
        duplicate = self.root / "tmp/work/v851se-linux/aic8800/git/packages-split/aic8800/lib/firmware/aic8800_fw/SDIO/aic8800D80/fmacfw_8800d80_u02.bin"
        duplicate.parent.mkdir(parents=True)
        duplicate.write_bytes(b"synthetic-duplicate-private-firmware")
        with self.assertRaisesRegex(PackageError, "D80 firmware/config in wrong split package aic8800"):
            inspect_packages(self.root)

    def test_nvram_copied_into_unexpected_package_fails_ownership(self):
        duplicate = self.root / "tmp/work/v851se-linux/carlinkit-mini-nvram/git/packages-split/carlinkit-mini-nvram-extra/lib/firmware/aic8800_fw/SDIO/aic8800D80/aic_rf_calib.bin"
        duplicate.parent.mkdir(parents=True)
        duplicate.write_bytes(b"synthetic-duplicate-private-calibration")
        with self.assertRaisesRegex(PackageError, "D80 firmware/config in wrong split package"):
            inspect_packages(self.root)

    def test_extra_d80_payload_in_other_split_package_fails(self):
        extra = self.root / "tmp/work/v851se-linux/aic8800/git/packages-split/aic8800-dbg/lib/firmware/aic8800_fw/SDIO/aic8800D80/extra-unlisted.bin"
        extra.parent.mkdir(parents=True)
        extra.write_bytes(b"synthetic-unexpected-opaque-payload")
        with self.assertRaisesRegex(PackageError, "wrong split package"):
            inspect_packages(self.root)

    def test_extra_d80_payload_in_expected_split_fails(self):
        extra = self.root / "tmp/work/v851se-linux/aic8800/git/packages-split/aic8800-fw-aic8800d80/lib/firmware/aic8800_fw/SDIO/aic8800D80/extra-unlisted.bin"
        extra.write_bytes(b"synthetic-unexpected-opaque-payload")
        with self.assertRaisesRegex(PackageError, "unexpected D80 payload"):
            inspect_packages(self.root)

    def test_mutated_packaged_calibration_fails(self):
        file = self.root / "tmp/work/v851se-linux/carlinkit-mini-nvram/git/packages-split/carlinkit-mini-nvram/lib/firmware/aic8800_fw/SDIO/aic8800D80/aic_rf_calib.bin"
        file.write_bytes(b"tampered synthetic bytes")
        with self.assertRaisesRegex(PackageError, "package content changed"):
            inspect_packages(self.root)

    def test_wrong_file_permissions_fail(self):
        file = self.root / "tmp/work/v851se-linux/aic8800/git/image/lib/firmware/aic8800_fw/SDIO/aic8800D80/fmacfw_8800d80_u02.bin"
        file.chmod(0o666)
        with self.assertRaisesRegex(PackageError, "permission must be 0644"):
            inspect_packages(self.root)

    def test_debug_split_ko_is_not_a_second_runtime_module(self):
        # Real CI #44455261373 encountered aic8800-dbg/.debug/*.ko when
        # the three genuine kernel-module-* packages were present.
        for name in KERNEL_MODULES:
            debug = self.root / f"tmp/work/v851se-linux/aic8800/git/packages-split/aic8800-dbg/lib/modules/7.2.13/extra/.debug/{name}"
            debug.parent.mkdir(parents=True, exist_ok=True)
            debug.write_bytes(b"synthetic separate debugging symbols: " + name.encode())
            debug.chmod(0o644)
        report = inspect_packages(self.root)
        self.assertEqual(3, len(report["kernel_modules"]))
        self.assertTrue(all(row["name"] in KERNEL_MODULES for row in report["kernel_modules"]))

    def test_debug_ko_under_usrmerge_is_allowed(self):
        debug = self.root / "tmp/work/v851se-linux/aic8800/git/packages-split/aic8800-dbg/usr/lib/modules/7.2.13/extra/.debug/aic8800_bsp.ko"
        debug.parent.mkdir(parents=True, exist_ok=True)
        debug.write_bytes(b"synthetic separate debug ELF")
        self.assertEqual(3, len(inspect_packages(self.root)["kernel_modules"]))

    def test_bsp_loadable_module_in_debug_package_must_fail(self):
        debug = self.root / "tmp/work/v851se-linux/aic8800/git/packages-split/aic8800-dbg/lib/modules/7.2.13/extra/aic8800_bsp.ko"
        debug.parent.mkdir(parents=True, exist_ok=True)
        debug.write_bytes(b"incorrect runtime module in debug package")
        with self.assertRaisesRegex(PackageError, "wrong split module package"):
            inspect_packages(self.root)

    def test_debug_marked_module_in_wrong_package_must_fail(self):
        debug = self.root / "tmp/work/v851se-linux/aic8800/git/packages-split/aic8800/lib/modules/7.2.13/extra/.debug/aic8800_bsp.ko"
        debug.parent.mkdir(parents=True, exist_ok=True)
        debug.write_bytes(b"incorrect package owns debug symbols")
        with self.assertRaisesRegex(PackageError, "wrong split module package"):
            inspect_packages(self.root)

    def test_module_debug_stripping_allows_matching_elf_identity(self):
        target = self.root / "tmp/work/v851se-linux/aic8800/git/packages-split/kernel-module-aic8800-bsp-7.2.13/lib/modules/7.2.13/extra/aic8800_bsp.ko"
        target.write_bytes(b"synthetic-stripped-module")
        observed = []
        def inspector(path):
            observed.append(path)
            return "7.2.13 ARMv7 p2v8", ""
        report = inspect_packages(self.root, module_reader=inspector,
                                  fingerprint_reader=lambda _: (("identical-loadable-sections",), ()))
        self.assertEqual(2, len(observed))
        bsp = next(row for row in report["kernel_modules"] if row["name"] == "aic8800_bsp.ko")
        self.assertTrue(bsp["stripped_or_changed"])
        self.assertTrue(bsp["abi_compared"])
        self.assertTrue(bsp["loadable_sections_compared"])
        self.assertNotEqual(bsp["sha256"], bsp["installed_sha256"])

    def test_module_debug_stripping_rejects_changed_modinfo(self):
        target = self.root / "tmp/work/v851se-linux/aic8800/git/packages-split/kernel-module-aic8800-bsp-7.2.13/lib/modules/7.2.13/extra/aic8800_bsp.ko"
        target.write_bytes(b"synthetic-wrong-ABI")
        def inspector(path):
            return ("7.2.13 ARMv7 p2v8", "") if path.name == "aic8800_bsp.ko" and "image" in path.parts else ("7.2.12 ARMv7 p2v8", "")
        with self.assertRaisesRegex(PackageError, "packaged ELF ABI differs"):
            inspect_packages(self.root, module_reader=inspector)

    def test_module_debug_stripping_rejects_modified_code_or_relocations(self):
        target = self.root / "tmp/work/v851se-linux/aic8800/git/packages-split/kernel-module-aic8800-bsp-7.2.13/lib/modules/7.2.13/extra/aic8800_bsp.ko"
        target.write_bytes(b"synthetic-stripped-module")
        with self.assertRaisesRegex(PackageError, "allocated sections or runtime relocations"):
            inspect_packages(
                self.root,
                module_reader=lambda _: ("7.2.13 ARMv7 p2v8", ""),
                fingerprint_reader=lambda p: (("modified",), ()) if p == target else (("original",), ()),
            )

    def test_actual_elf32_strip_debug_change_passes_section_identity(self):
        base = self.root / "tmp/work/v851se-linux/aic8800/git"
        original = base / "image/lib/modules/7.2.13/extra/aic8800_bsp.ko"
        packaged = base / "packages-split/kernel-module-aic8800-bsp-7.2.13/lib/modules/7.2.13/extra/aic8800_bsp.ko"
        original.write_bytes(make_elf(debug=b"realistic fake dwarf"))
        packaged.write_bytes(make_elf(debug=None))
        report = inspect_packages(self.root, module_reader=lambda _: ("7.2.13 ARMv7 p2v8", ""))
        bsp = next(row for row in report["kernel_modules"] if row["name"] == "aic8800_bsp.ko")
        self.assertTrue(bsp["stripped_or_changed"])
        self.assertTrue(bsp["loadable_sections_compared"])

    def test_actual_elf32_strip_debug_with_modified_code_fails(self):
        base = self.root / "tmp/work/v851se-linux/aic8800/git"
        original = base / "image/lib/modules/7.2.13/extra/aic8800_bsp.ko"
        packaged = base / "packages-split/kernel-module-aic8800-bsp-7.2.13/lib/modules/7.2.13/extra/aic8800_bsp.ko"
        original.write_bytes(make_elf(debug=b"private dwarf"))
        packaged.write_bytes(make_elf(debug=None, text=b"ABCD"))
        with self.assertRaisesRegex(PackageError, "allocated sections or runtime relocations"):
            inspect_packages(self.root, module_reader=lambda _: ("7.2.13 ARMv7 p2v8", ""))

    def test_actual_elf32_strip_debug_with_changed_relocation_fails(self):
        base = self.root / "tmp/work/v851se-linux/aic8800/git"
        original = base / "image/lib/modules/7.2.13/extra/aic8800_bsp.ko"
        packaged = base / "packages-split/kernel-module-aic8800-bsp-7.2.13/lib/modules/7.2.13/extra/aic8800_bsp.ko"
        original.write_bytes(make_elf(debug=b"private dwarf"))
        packaged.write_bytes(make_elf(debug=None, symbol="different_symbol"))
        with self.assertRaisesRegex(PackageError, "allocated sections or runtime relocations"):
            inspect_packages(self.root, module_reader=lambda _: ("7.2.13 ARMv7 p2v8", ""))

    def test_module_debug_stripping_rejects_invalid_elf(self):
        target = self.root / "tmp/work/v851se-linux/aic8800/git/packages-split/kernel-module-aic8800-bsp-7.2.13/lib/modules/7.2.13/extra/aic8800_bsp.ko"
        target.write_bytes(b"not-ELF")
        with self.assertRaisesRegex(PackageError, "invalid packaged ELF"):
            inspect_packages(self.root)

    def test_missing_split_module_fails(self):
        file = self.root / "tmp/work/v851se-linux/aic8800/git/packages-split/kernel-module-aic8800-bsp-7.2.13/lib/modules/7.2.13/extra/aic8800_bsp.ko"
        file.unlink()
        with self.assertRaisesRegex(PackageError, "module package split incomplete"):
            inspect_packages(self.root)

    def test_wrong_module_package_fails(self):
        file = self.root / "tmp/work/v851se-linux/aic8800/git/packages-split/kernel-module-aic8800-fdrv-7.2.13/lib/modules/7.2.13/extra/aic8800_fdrv.ko"
        misplaced = Path(str(file).replace("-fdrv-", "-bsp-"))
        file.rename(misplaced)
        with self.assertRaisesRegex(PackageError, "wrong split module package"):
            inspect_packages(self.root)

    def test_mixed_aic_workdirs_rejected_even_with_matching_payloads(self):
        source = self.root / "tmp/work/v851se-linux/aic8800/git/image/lib/modules/7.2.13/extra/aic8800_fdrv.ko"
        second = self.root / "tmp-alt/work/v851se-linux/aic8800/other/image/lib/modules/7.2.13/extra/aic8800_fdrv.ko"
        second.parent.mkdir(parents=True)
        source.rename(second)
        with self.assertRaisesRegex(PackageError, "mixed aic8800 BitBake workdirs"):
            inspect_packages(self.root)

    def test_mixed_nvram_install_and_split_workdirs_rejected(self):
        source = self.root / "tmp/work/v851se-linux/carlinkit-mini-nvram/git/image/lib/firmware/aic8800_fw/SDIO/aic8800D80/aic_rf_calib.bin"
        second = self.root / "tmp-alt/work/v851se-linux/carlinkit-mini-nvram/other/image/lib/firmware/aic8800_fw/SDIO/aic8800D80/aic_rf_calib.bin"
        second.parent.mkdir(parents=True)
        source.rename(second)
        with self.assertRaisesRegex(PackageError, "mixed carlinkit-mini-nvram BitBake workdirs"):
            inspect_packages(self.root)

    def test_duplicate_install_files_fail(self):
        src = self.root / "tmp/work/v851se-linux/aic8800/git/image/lib/firmware/aic8800_fw/SDIO/aic8800D80/fmacfw_8800d80_u02.bin"
        duplicate = self.root / "tmp-copy/work/v851se-linux/aic8800/git/image/lib/firmware/aic8800_fw/SDIO/aic8800D80/fmacfw_8800d80_u02.bin"
        duplicate.parent.mkdir(parents=True)
        duplicate.write_bytes(src.read_bytes())
        with self.assertRaisesRegex(PackageError, "duplicate exported package file"):
            inspect_packages(self.root)


if __name__ == "__main__":
    unittest.main()
