"""Synthetic actual-format pkgdata fixtures; no Yocto runner or radios."""
from pathlib import Path
import tempfile
import unittest

from check_runtime_pkgdata import (
    FIRMWARE_PKG, KERNEL_VERSION, MODULE_PKG_NAMES, NVRAM_PKG,
    REQUIRED_USERSPACE, PkgdataError, inspect_pkgdata, inspect_component_pkgdata,
)


class RuntimePkgdataTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.runtime = self.root / "tmp-c2a/pkgdata/v851se-yunlian/runtime"
        self.runtime.mkdir(parents=True)
        packages = ("aic8800", FIRMWARE_PKG, NVRAM_PKG) + MODULE_PKG_NAMES + REQUIRED_USERSPACE
        for pkg in packages:
            self.add(pkg, "PKG: " + pkg)
        self.add("aic8800", "RDEPENDS:aic8800: " + " ".join(MODULE_PKG_NAMES))
        for name in MODULE_PKG_NAMES:
            deps = f"kernel-{KERNEL_VERSION}"
            if name == MODULE_PKG_NAMES[1]:
                deps += f" {MODULE_PKG_NAMES[0]} (>= 1.0)"
            self.add(name, f"RDEPENDS:{name}: {deps}")
        hci = tuple(f"kernel-module-{name}-{KERNEL_VERSION}" for name in ("hci-uart", "btrtl", "crc-ccitt"))
        for name in hci:
            deps = f"kernel-{KERNEL_VERSION}"
            if name == hci[0]:
                deps += " " + " ".join(hci[1:])
            self.add(name, f"RDEPENDS:{name}: {deps}")

    def add(self, package, line):
        path = self.runtime / package
        path.write_text(path.read_text() + line + "\n" if path.exists() else line + "\n")

    def test_real_dependency_shape_passes(self):
        result = inspect_pkgdata(self.root)
        self.assertEqual(len(("aic8800", FIRMWARE_PKG, NVRAM_PKG) + MODULE_PKG_NAMES + REQUIRED_USERSPACE), len(result["present_packages"]))
        self.assertEqual(3, len(result["verified_dependencies"]["aic8800"]))

    def test_real_oe_runtime_reverse_names(self):
        reverse = self.runtime.parent / "runtime-reverse"
        reverse.mkdir()
        for final, internal in (("dbus-1", "dbus"), ("libdbus-1-3", "dbus-lib"), ("kernel-7.2.13", "kernel-base")):
            (self.runtime / final).unlink()
            self.add(internal, f"PKG:{internal}: {final}")
            (reverse / final).symlink_to(Path("..") / "runtime" / internal)
        inspect_pkgdata(self.root)
        (self.runtime / "dbus").write_text("PKG:dbus: wrong-name\n")
        with self.assertRaisesRegex(PkgdataError, "PKG mismatch"):
            inspect_pkgdata(self.root)

    def test_runtime_reverse_cannot_escape_or_chain(self):
        reverse = self.runtime.parent / "runtime-reverse"
        reverse.mkdir()
        (self.runtime / "dbus-1").unlink()
        outside = self.runtime.parent / "fake"
        outside.write_text("PKG: dbus-1\n")
        alias = reverse / "dbus-1"
        alias.symlink_to(outside)
        with self.assertRaisesRegex(PkgdataError, "escapes runtime"):
            inspect_pkgdata(self.root)
        alias.unlink()
        self.add("dbus", "PKG:dbus: dbus-1")
        (self.runtime / "indirect").symlink_to("dbus")
        alias.symlink_to("../runtime/indirect")
        with self.assertRaisesRegex(PkgdataError, "invalid runtime-reverse alias"):
            inspect_pkgdata(self.root)

    def test_hci_transitive_module_closure(self):
        for name in ("btrtl", "crc-ccitt"):
            path = self.runtime / f"kernel-module-{name}-{KERNEL_VERSION}"
            data = path.read_text()
            path.unlink()
            with self.assertRaisesRegex(PkgdataError, "missing generated runtime pkgdata"):
                inspect_pkgdata(self.root)
            path.write_text(data)
        stale = self.runtime / "kernel-module-btrtl-7.2.13-wrong"
        stale.write_text("PKG: stale\n")
        with self.assertRaisesRegex(PkgdataError, "unexpected radio module kernel version"):
            inspect_pkgdata(self.root)
        stale.unlink()
        hci = self.runtime / f"kernel-module-hci-uart-{KERNEL_VERSION}"
        hci.write_text(f"PKG: {hci.name}\nRDEPENDS: kernel-{KERNEL_VERSION}\n")
        with self.assertRaisesRegex(PkgdataError, "RDEPENDS missing required"):
            inspect_pkgdata(self.root)

    def test_generic_rdepends_metadata_is_accepted(self):
        fdrv = self.runtime / f"kernel-module-aic8800-fdrv-{KERNEL_VERSION}"
        fdrv.write_text("PKG: " + fdrv.name + "\nRDEPENDS: kernel-7.2.13 kernel-module-aic8800-bsp-7.2.13\n")
        self.assertEqual(len(("aic8800", FIRMWARE_PKG, NVRAM_PKG) + MODULE_PKG_NAMES + REQUIRED_USERSPACE), len(inspect_pkgdata(self.root)["present_packages"]))

    def test_package_qualified_rdepends_not_confused_with_wrong_package(self):
        self.add("aic8800", "RDEPENDS:some-other-package: nonsense")
        result = inspect_pkgdata(self.root)
        self.assertEqual(3, len(result["verified_dependencies"]["aic8800"]))

    def test_missing_module_pkg_fails(self):
        (self.runtime / MODULE_PKG_NAMES[0]).unlink()
        with self.assertRaisesRegex(PkgdataError, "missing generated runtime pkgdata"):
            inspect_pkgdata(self.root)

    def test_missing_firmware_package_fails(self):
        (self.runtime / FIRMWARE_PKG).unlink()
        with self.assertRaisesRegex(PkgdataError, "missing generated runtime pkgdata"):
            inspect_pkgdata(self.root)

    def test_missing_real_dbus_daemon_or_hci_uart_fails(self):
        for required in ("dbus-1", "libdbus-1-3", "kernel-module-hci-uart-7.2.13", "wireless-regdb-static"):
            with self.subTest(required=required):
                path = self.runtime / required
                content = path.read_bytes()
                path.unlink()
                with self.assertRaisesRegex(PkgdataError, "missing generated runtime pkgdata"):
                    inspect_pkgdata(self.root)
                path.write_bytes(content)

    def test_missing_blue_z_package_fails(self):
        (self.runtime / "bluez5").unlink()
        with self.assertRaisesRegex(PkgdataError, "missing generated runtime pkgdata"):
            inspect_pkgdata(self.root)

    def test_missing_meta_module_dependency_fails(self):
        self.add("aic8800", "RECOMMENDS: " + MODULE_PKG_NAMES[0])
        (self.runtime / "aic8800").write_text("PKG: aic8800\nRDEPENDS: " + " ".join(MODULE_PKG_NAMES[1:]) + "\n")
        with self.assertRaisesRegex(PkgdataError, "RDEPENDS missing required"):
            inspect_pkgdata(self.root)

    def test_wrong_fdrv_dependency_fails(self):
        fdrv = self.runtime / f"kernel-module-aic8800-fdrv-{KERNEL_VERSION}"
        fdrv.write_text("PKG: " + fdrv.name + "\nRDEPENDS: kernel-module-aic8800-btlpm-7.2.13\n")
        with self.assertRaisesRegex(PkgdataError, "RDEPENDS missing required"):
            inspect_pkgdata(self.root)

    def test_no_false_positive_for_prefix_collision(self):
        (self.runtime / "aic8800").write_text("PKG: aic8800\nRDEPENDS: " + " ".join(MODULE_PKG_NAMES[1:]) + "-bad " + MODULE_PKG_NAMES[0] + "\n")
        with self.assertRaisesRegex(PkgdataError, "RDEPENDS missing required"):
            inspect_pkgdata(self.root)

    def test_duplicate_metadata_keys_fail(self):
        self.add("aic8800", "RDEPENDS:aic8800: duplicate")
        with self.assertRaisesRegex(PkgdataError, "duplicate RDEPENDS"):
            inspect_pkgdata(self.root)

    def test_wrong_machine_directory_fails(self):
        self.runtime.rename(self.runtime.parent / "other-runtime")
        with self.assertRaisesRegex(PkgdataError, "expected one v851se-yunlian"):
            inspect_pkgdata(self.root)

    def test_actual_kernel_release_and_mixed_rejection(self):
        release = "7.2.13-c2a"
        for path in list(self.runtime.iterdir()):
            content = path.read_text().replace("7.2.13", release)
            new = path.with_name(path.name.replace("7.2.13", release))
            path.unlink()
            new.write_text(content)
        self.assertEqual(release, inspect_pkgdata(self.root, release)["kernel_version"])
        with self.assertRaises(PkgdataError):
            inspect_pkgdata(self.root)
        stale = self.runtime / MODULE_PKG_NAMES[0]
        stale.write_text("PKG: stale\n")
        with self.assertRaisesRegex(PkgdataError, "unexpected radio module kernel version"):
            inspect_pkgdata(self.root, release)
        stale.unlink()
        fdrv = self.runtime / MODULE_PKG_NAMES[1].replace("7.2.13", release)
        original = fdrv.read_text()
        for bad in ("kernel-7.2.13", "kernel-7.2.13-c2a kernel-7.2.13"):
            fdrv.write_text(original.replace("kernel-7.2.13-c2a ", bad + " "))
            with self.assertRaises(PkgdataError):
                inspect_pkgdata(self.root, release)
            with self.assertRaises(PkgdataError):
                inspect_component_pkgdata(self.runtime, self.runtime, release)
        fdrv.write_text(original)
        (self.runtime / ("kernel-module-hci-uart-" + release)).unlink()
        self.assertTrue(inspect_component_pkgdata(self.runtime, self.runtime, release)["not_target_wide"])

    def test_staged_kernel_release_discovery(self):
        from radio_kernel_release import discover_release, read_release
        path = self.root / "tmp-c2a/work-shared/v851se-yunlian/kernel-build-artifacts/include/config/kernel.release"
        path.parent.mkdir(parents=True)
        path.write_text("7.2.13-c2a\n")
        self.assertEqual(discover_release(self.root), "7.2.13-c2a")
        for invalid in ("7.2.130", "7.2.13/../bad", "7.2.13-c2a\nother"):
            path.write_text(invalid)
            with self.assertRaises(ValueError):
                read_release(path)


if __name__ == '__main__':
    unittest.main()
