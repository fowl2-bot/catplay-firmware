"""Target-rootfs symlink/provenance fixtures; never execute network tools."""
from pathlib import Path
import tempfile
import unittest

from check_radio_applets import (
    AppletError, REQUIRED_BUSYBOX_CONFIG, inspect_applets, resolve_in_rootfs,
)


class RadioAppletsTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        binary = self.root / "bin/busybox"
        binary.parent.mkdir(parents=True)
        binary.write_bytes(b"synthetic executable BusyBox fixture")
        binary.chmod(0o755)
        for name in ("sbin/ip", "usr/sbin/udhcpd"):
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            # Both absolute and relative target-namespace links are common.
            path.symlink_to("/bin/busybox" if name == "sbin/ip" else "../../bin/busybox")
        hostapd = self.root / "usr/sbin/hostapd"
        hostapd.write_bytes(b"synthetic independent hostapd")
        hostapd.chmod(0o755)
        service = self.root / "etc/init.d/hostapd"
        service.parent.mkdir(parents=True)
        service.write_text("#!/bin/sh\nexit 0\n")
        service.chmod(0o755)

    def test_realistic_busybox_and_hostapd_links(self):
        report = inspect_applets(self.root)
        self.assertEqual(4, len(report["helpers"]))
        self.assertEqual("/bin/busybox", report["helpers"][0]["target"])
        self.assertFalse(report["command_semantics_verified"])
        self.assertFalse(report["daemon_startup_verified"])

    def test_usrmerge_and_alternatives_chains(self):
        (self.root / "sbin/ip").unlink()
        (self.root / "sbin").rmdir()
        (self.root / "sbin").symlink_to("usr/sbin")
        ip = self.root / "usr/sbin/ip"
        ip.symlink_to("/etc/alternatives/ip")
        alt = self.root / "etc/alternatives/ip"
        alt.parent.mkdir(parents=True)
        alt.symlink_to("/bin/busybox")
        self.assertEqual("/bin/busybox", resolve_in_rootfs(self.root, "/sbin/ip")["target"])

    def test_effective_busybox_config_gates_ip_replace_ipv6_and_dhcpd(self):
        config = self.root / "generated-config"
        config.write_text("".join(f"{name}=y\n" for name in REQUIRED_BUSYBOX_CONFIG))
        report = inspect_applets(self.root, busybox_config=config)
        self.assertTrue(report["effective_busybox_config_verified"])
        self.assertFalse(report["command_semantics_verified"])
        for key in REQUIRED_BUSYBOX_CONFIG:
            config.write_text("".join(f"{name}=y\n" for name in REQUIRED_BUSYBOX_CONFIG if name != key))
            with self.subTest(key=key):
                with self.assertRaisesRegex(AppletError, "effective BusyBox config lacks"):
                    inspect_applets(self.root, busybox_config=config)

    def test_missing_effective_config_fails_closed_when_requested(self):
        with self.assertRaisesRegex(AppletError, "effective target BusyBox .config missing"):
            inspect_applets(self.root, busybox_config=self.root / "no-config")

    def test_missing_hostapd_sysv_service_fails_closed(self):
        (self.root / "etc/init.d/hostapd").unlink()
        with self.assertRaisesRegex(AppletError, "missing executable"):
            inspect_applets(self.root)

    def test_missing_dhcp_helper_fails_closed(self):
        (self.root / "usr/sbin/udhcpd").unlink()
        with self.assertRaisesRegex(AppletError, "missing executable"):
            inspect_applets(self.root)

    def test_helper_not_executable_fails_closed(self):
        (self.root / "bin/busybox").chmod(0o644)
        with self.assertRaisesRegex(AppletError, "not executable"):
            inspect_applets(self.root)

    def test_broken_absolute_host_link_not_followed(self):
        (self.root / "sbin/ip").unlink()
        (self.root / "sbin/ip").symlink_to("/usr/bin/no-such-applet")
        with self.assertRaisesRegex(AppletError, "missing executable"):
            inspect_applets(self.root)

    def test_cyclic_alternatives_rejected(self):
        (self.root / "sbin/ip").unlink()
        (self.root / "sbin/ip").symlink_to("/usr/sbin/udhcpd")
        (self.root / "usr/sbin/udhcpd").unlink()
        (self.root / "usr/sbin/udhcpd").symlink_to("/sbin/ip")
        with self.assertRaisesRegex(AppletError, "cycle or excessive"):
            inspect_applets(self.root)

    def test_invalid_target_path_rejected(self):
        with self.assertRaisesRegex(AppletError, "invalid absolute"):
            resolve_in_rootfs(self.root, "usr/sbin/udhcpd")

    def test_component_symlink_inside_root_stays_inside(self):
        (self.root / "usr/sbin/udhcpd").unlink()
        (self.root / "usr/sbin/udhcpd").symlink_to("/bin/busybox")
        self.assertEqual(4, len(inspect_applets(self.root)["helpers"]))


if __name__ == '__main__':
    unittest.main()
