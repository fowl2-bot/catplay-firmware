"""Synthetic Yocto package-manifest regression cases (no built image needed)."""
from pathlib import Path
import tempfile
import unittest

from check_rootfs_radio_manifest import ARCH_MACHINE, ManifestError, RADIO_REQUIRED, inspect_manifest


class RadioManifestTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.path = self.root / "c2a-initrd-image-v851se-yunlian.manifest"
        self.packages = {name: (ARCH_MACHINE if name.startswith("kernel-module-") else "cortexa7t2hf-neon", "git-r0") for name in RADIO_REQUIRED}
        self.packages["carlinkit-mini-nvram"] = ("all", "git-r0")
        self.packages["wireless-regdb-static"] = ("all", "2026.05.30-r0")
        self.write()

    def write(self):
        self.path.write_text("".join(f"{name} {arch} {version}\n" for name, (arch, version) in sorted(self.packages.items())))

    def test_exact_source_contract(self):
        report = inspect_manifest(self.path)
        self.assertEqual(len(RADIO_REQUIRED), report["required_radio_package_count"])
        self.assertEqual(len(RADIO_REQUIRED), report["package_count"])
        self.assertTrue(report["not_hardware_tested"])

    def test_missing_nvram_fails(self):
        self.packages.pop("carlinkit-mini-nvram")
        self.write()
        with self.assertRaisesRegex(ManifestError, "rootfs missing radio packages"):
            inspect_manifest(self.path)

    def test_missing_hci_uart_fails(self):
        self.packages.pop("kernel-module-hci-uart-7.2.13")
        self.write()
        with self.assertRaisesRegex(ManifestError, "rootfs missing radio packages"):
            inspect_manifest(self.path)

    def test_wrong_kernel_release_fails(self):
        package = self.packages.pop("kernel-module-aic8800-fdrv-7.2.13")
        self.packages["kernel-module-aic8800-fdrv-7.2.12"] = package
        self.write()
        with self.assertRaisesRegex(ManifestError, "rootfs missing radio packages"):
            inspect_manifest(self.path)

    def test_mixed_kernel_release_with_correct_version_also_fails(self):
        self.packages["kernel-module-aic8800-fdrv-7.2.12"] = (ARCH_MACHINE, "git-r0")
        self.write()
        with self.assertRaisesRegex(ManifestError, "unexpected radio module kernel version"):
            inspect_manifest(self.path)

    def test_foreign_architecture_module_fails(self):
        self.packages["kernel-module-aic8800-bsp-7.2.13"] = ("aarch64", "git-r0")
        self.write()
        with self.assertRaisesRegex(ManifestError, "wrong architecture"):
            inspect_manifest(self.path)

    def test_duplicate_or_malformed_line_fails(self):
        with self.path.open("a") as out:
            out.write("aic8800 v851se_yunlian git-r0\n")
        with self.assertRaisesRegex(ManifestError, "duplicate rootfs package"):
            inspect_manifest(self.path)
        self.write()  # Remove the duplicate before testing malformed syntax.
        with self.path.open("a") as out:
            out.write("bad-row\n")
        with self.assertRaisesRegex(ManifestError, "line .* expected"):
            inspect_manifest(self.path)

    def test_corrupt_binary_manifest_fails(self):
        self.path.write_bytes(b"\xff\x00\xff")
        with self.assertRaisesRegex(ManifestError, "UTF-8 text"):
            inspect_manifest(self.path)

    def test_nonexistent_manifest_fails(self):
        self.path.unlink()
        with self.assertRaisesRegex(ManifestError, "no regular rootfs"):
            inspect_manifest(self.path)

    def test_actual_release_and_mixed_rejection(self):
        self.packages = {k.replace("7.2.13", "7.2.13-c2a"): v for k,v in self.packages.items()}
        self.write()
        self.assertEqual("7.2.13-c2a", inspect_manifest(self.path, "7.2.13-c2a")["kernel_release"])
        with self.assertRaises(ManifestError):
            inspect_manifest(self.path)
        self.packages["kernel-module-aic8800-bsp-7.2.13"] = (ARCH_MACHINE, "git-r0")
        self.write()
        with self.assertRaisesRegex(ManifestError, "unexpected radio module kernel version"):
            inspect_manifest(self.path, "7.2.13-c2a")


if __name__ == "__main__":
    unittest.main()
