"""Host-only fixtures for exact BitBake install/package split verification."""
from pathlib import Path
import tempfile
import unittest

from check_package_contents import D80_FIRMWARE, D80_CONFIG, KERNEL_MODULES, PackageError, inspect_packages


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

    def test_duplicate_install_files_fail(self):
        src = self.root / "tmp/work/v851se-linux/aic8800/git/image/lib/firmware/aic8800_fw/SDIO/aic8800D80/fmacfw_8800d80_u02.bin"
        duplicate = self.root / "tmp-copy/work/v851se-linux/aic8800/git/image/lib/firmware/aic8800_fw/SDIO/aic8800D80/fmacfw_8800d80_u02.bin"
        duplicate.parent.mkdir(parents=True)
        duplicate.write_bytes(src.read_bytes())
        with self.assertRaisesRegex(PackageError, "duplicate exported package file"):
            inspect_packages(self.root)


if __name__ == "__main__":
    unittest.main()
