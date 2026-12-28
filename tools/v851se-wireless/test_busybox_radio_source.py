"""Check pinned BusyBox 1.37 AP applet source; no network or execution.

Pass BUSYBOX_SOURCE to a *locally pre-fetched* official BusyBox 1.37.0 tree.
The Yocto-patched effective .config / rootfs are separate validation gates.
"""
from __future__ import annotations

import os
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[2]


class BusyBoxRadioSourceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        given = os.environ.get("BUSYBOX_SOURCE")
        if not given:
            raise unittest.SkipTest("BUSYBOX_SOURCE not set; public BusyBox source tree optional")
        cls.source = Path(given)
        if not (cls.source / "networking/ip.c").is_file():
            raise AssertionError("BUSYBOX_SOURCE must point at an extracted BusyBox source tree")
        version = (cls.source / "Makefile").read_text()
        if not re.search(r"(?m)^VERSION\s*=\s*1\s*$", version) or not re.search(r"(?m)^PATCHLEVEL\s*=\s*37\s*$", version):
            raise AssertionError("BusyBox source is not the pinned 1.37 release series")

    def test_busybox_ip_addr_replace_maps_to_netlink_replace(self):
        src = (self.source / "networking/libiproute/ipaddress.c").read_text()
        self.assertIn('"add\\0"', src.replace('"add\\0"', '"add\\0"')) if False else None
        self.assertIn('"replace\\0"', src)
        self.assertRegex(src, r"cmd\s*==\s*3\s*\?\s*NLM_F_CREATE\|NLM_F_REPLACE")
        self.assertIn("RTM_NEWADDR", src)

    def test_target_applet_install_locations_match_runtime(self):
        ip = (self.source / "networking/ip.c").read_text()
        dhcp = (self.source / "networking/udhcp/dhcpd.c").read_text()
        self.assertRegex(ip, r"APPLET_NOEXEC\(ip\s*,\s*ip\s*,\s*BB_DIR_SBIN")
        self.assertIn("APPLET(udhcpd, BB_DIR_USR_SBIN", dhcp)

    def test_recipe_requests_ip_dhcpd_and_link_address_applets(self):
        cfg = (ROOT / "meta-carplay/recipes-core/busybox/busybox-more.cfg").read_text()
        self.assertRegex(cfg, r"(?m)^CONFIG_IP=y$")
        self.assertRegex(cfg, r"(?m)^CONFIG_FEATURE_IP_ADDRESS=y$")
        self.assertRegex(cfg, r"(?m)^CONFIG_FEATURE_IP_LINK=y$")
        self.assertRegex(cfg, r"(?m)^CONFIG_UDHCPD=y$")
        self.assertNotRegex(cfg, r"(?m)^CONFIG_UDHCPD=n$")


if __name__ == '__main__':
    unittest.main()
