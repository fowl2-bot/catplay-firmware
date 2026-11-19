"""Host-only synthetic fixtures. No stock firmware or device needed."""
import gzip
import importlib.util
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
from unittest import mock
import unittest

SOURCE = Path(__file__).resolve().parents[1] / "stock_usb_offline.py"
spec = importlib.util.spec_from_file_location("stock_usb_offline", SOURCE)
usb = importlib.util.module_from_spec(spec)
spec.loader.exec_module(usb)


CONFIG = (b"CONFIG_IKCONFIG=y\nCONFIG_USB_GADGET=y\nCONFIG_USB_CONFIGFS=m\n"
          b"CONFIG_USB_CONFIGFS_ACM=y\n# CONFIG_USB_CONFIGFS_RNDIS is not set\n")


def make_image(config=CONFIG, release="4.9.191"):
    inner = (b"Linux version " + release.encode() + b" test-builder\x00" + b"x" * 32
             + b"IKCFG_ST" + gzip.compress(config, mtime=0) + b"IKCFG_ED" + b"z" * 2000)
    zimage = b"ARMzIMAGE" + b"\x00" * 80 + gzip.compress(inner, mtime=0)
    boot = bytearray(4096)
    boot[:8] = b"ANDROID!"
    struct.pack_into("<I", boot, 8, len(zimage))
    struct.pack_into("<I", boot, 36, 4096)
    return bytes(boot) + zimage


def cpio_newc(entries):
    archive = bytearray()
    for name, contents in [*entries, ("TRAILER!!!", b"")]:
        fields = [0, 0o100644, 0, 0, 1, 0, len(contents), 0, 0, 0, 0, len(name)+1, 0]
        fields[12] = sum(contents) & 0xffffffff
        archive.extend(b"070702" + b"".join(("%08x" % n).encode() for n in fields))
        archive.extend(name.encode() + b"\x00")
        archive.extend(b"\x00" * ((-len(archive)) % 4))
        archive.extend(contents)
        archive.extend(b"\x00" * ((-len(archive)) % 4))
    return bytes(archive)


class StockUSBTests(unittest.TestCase):
    def test_android_boot_nested_ikconfig_is_stock_kernel(self):
        report = usb.inspect_kernel(make_image())
        self.assertTrue(report["expected_release_confirmed"])
        self.assertTrue(report["ikconfig_found"])
        self.assertEqual(report["ikconfig_symbol_count"], 5)
        self.assertEqual(report["usb_config"]["CONFIG_USB_GADGET"], "y")
        self.assertEqual(report["usb_config"]["CONFIG_USB_CONFIGFS"], "m")
        self.assertEqual(report["usb_config"]["CONFIG_USB_CONFIGFS_RNDIS"], "n")
        self.assertEqual(report["usb_config"]["CONFIG_USB_F_FS"], "unknown")
        self.assertFalse(report["static_kernel_markers"]["gadget_configfs_source"])

    def test_static_string_markers_are_not_config_values(self):
        raw = b"Linux version 4.9.191\x00drivers/usb/gadget/configfs.c\x00"
        r = usb.inspect_kernel(raw)
        self.assertTrue(r["static_kernel_markers"]["gadget_configfs_source"])
        self.assertFalse(r["ikconfig_found"])
        self.assertEqual(r["usb_config"]["CONFIG_USB_CONFIGFS"], "unknown")

    def test_cannot_attribute_different_kernel(self):
        report = usb.inspect_kernel(make_image(release="7.2.0"))
        self.assertTrue(report["ikconfig_found"])
        self.assertFalse(report["expected_release_confirmed"])
        self.assertEqual(report["usb_config"]["CONFIG_USB_GADGET"], "unverified")

    def test_missing_ikconfig_is_not_no_gadget(self):
        report = usb.inspect_kernel(b"Linux version 4.9.191\x00" + b"no-ikconfig")
        self.assertFalse(report["ikconfig_found"])
        self.assertEqual(report["usb_config"]["CONFIG_USB_GADGET"], "unknown")

    def test_cpio_preserves_exact_component_bytes(self):
        data = make_image()
        archive = cpio_newc([("sw-description", b"hello"), ("kernel", data),
                             ("rootfs", b"fake-rootfs")])
        entries = usb.parse_newc(archive)
        self.assertEqual(entries["kernel"], data)
        self.assertEqual(entries["rootfs"], b"fake-rootfs")
        with self.assertRaises(ValueError):
            usb.parse_newc(archive[:-124])
        damaged = bytearray(archive)
        damaged[128] ^= 1
        with self.assertRaises(ValueError):
            usb.parse_newc(damaged)

    def test_unprivileged_squashfs_special_node_is_allowed_only_if_known(self):
        warning = b"create_inode: could not create character device /tmp/X/dev/console, because you're not superuser!\n"
        response = subprocess.CompletedProcess([], 2, stderr=warning)
        with mock.patch.object(usb.shutil, "which", return_value="unsquashfs"), \
             mock.patch.object(usb.subprocess, "run", return_value=response):
            result = usb.inspect_rootfs_blob(b"hsqs")
            self.assertIn("extraction_warning", result)
        error = subprocess.CompletedProcess([], 2, stderr=b"file corruption!\n")
        with mock.patch.object(usb.shutil, "which", return_value="unsquashfs"), \
             mock.patch.object(usb.subprocess, "run", return_value=error):
            result = usb.inspect_rootfs_blob(b"hsqs")
            self.assertIn("error", result)

    def test_directory_inventory_hides_script_contents_and_secrets(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "etc/init.d").mkdir(parents=True)
            (root / "usr/bin").mkdir(parents=True)
            (root / "lib/modules/4.9.191").mkdir(parents=True)
            (root / "etc/init.d/S11carplay_init").write_text(
                "insmod g_iphone.ko\npassword=SECRET_SENSITIVE_TEST\n")
            (root / "usr/bin/adbd").write_bytes(b"\x7fELF" + b"a" * 50)
            (root / "lib/modules/4.9.191/g_iphone.ko").write_bytes(b"\x7fELF")
            report = usb.inspect_rootfs_dir(root)
            self.assertIn("lib/modules/4.9.191/g_iphone.ko", report["module_files"])
            self.assertIn("usr/bin/adbd", report["tool_files"])
            self.assertIn("g_iphone", report["script_keyword_hits"][0]["matched_keywords"])
            self.assertNotIn("SECRET_SENSITIVE_TEST", str(report))

    def test_static_rootfs_evidence_only_allowlists_boolean_results(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "etc/init.d").mkdir(parents=True)
            (root / "etc/rc.d").mkdir(parents=True)
            (root / "bin").mkdir()
            (root / "etc/init.d/adbd").write_bytes(
                b"[ -d /sys/kernel/config/usb_gadget ] ||\n"
                b"mkdir /sys/kernel/config/usb_gadget/g1\n"
                b"mkdir functions/ffs.adb\n"
                b"ln -s /sys/kernel/config/usb_gadget/g1/functions/ffs.adb\n"
                b"mount -t functionfs adb /dev/usb-ffs/adb\n"
                b"SERIAL=SECRET_NEVER_PRINT\n")
            (root / "etc/rc.d/S80adbd").symlink_to("../init.d/adbd")
            (root / "bin/adbd").write_bytes(
                b"/dev/usb-ffs/adb/ep0\x00/dev/usb-ffs/adb/ep1\x00"
                b"/dev/usb-ffs/adb/ep2\x00/sys/class/udc\x00"
                b"/sys/kernel/config/usb_gadget/g1/UDC\x00")
            evidence = usb.inspect_rootfs_usb_evidence(root)
            self.assertTrue(evidence["init_adbd_creates_ffs_g1"])
            self.assertTrue(evidence["init_adbd_parent_guard_not_g1_guard"])
            self.assertTrue(evidence["adbd_binary_contains_udc_bind_path"])
            self.assertTrue(evidence["adbd_binary_has_ffs_endpoint_paths"])
            self.assertTrue(evidence["adbd_init_boot_symlink_present"])
            self.assertFalse(evidence["apple_script_binds_4100000_udc"])
            self.assertNotIn("SECRET_NEVER_PRINT", str(evidence))
            self.assertTrue(all(isinstance(v, bool) for v in evidence.values()))

    def test_cli_does_not_leak_input_path_or_firmware_bytes(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "super-private-firmware-with-token.swu"
            path.write_bytes(cpio_newc([("kernel", make_image()), ("rootfs", b"not-squashfs")]))
            result = subprocess.run([sys.executable, str(SOURCE), "--swu", str(path)],
                                    text=True, capture_output=True, check=True)
            self.assertNotIn("super-private", result.stdout)
            self.assertNotIn("not-squashfs", result.stdout)
            self.assertIn('"expected_release_confirmed": true', result.stdout)


if __name__ == "__main__":
    unittest.main()
