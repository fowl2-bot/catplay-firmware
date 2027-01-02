"""Offline AP/BT startup-order contracts; no radio or device operations.

The firmware runtime stream owns boot_radio/hostapd/udhcpd implementations.
These tests only protect observable cross-stream interfaces and sequencing.
They do not establish SDIO enumeration, HCI probe, AP association or mDNS.
"""

from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[2]
BOOT = ROOT / "meta-carlinkit/recipes-bsp/carlinkit-otalib/src/boot"


class RadioStartupContract(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.radio = (BOOT / "boot_radio.rs").read_text()
        cls.ultra = (BOOT / "boot_ultra.rs").read_text()
        cls.dhcp = (BOOT / "udhcpd/udhcpd_boot.rs").read_text()
        cls.hostapd = (BOOT / "hostapd/hostapd_templates.rs").read_text()
        cls.cfg = (ROOT / "meta-sunxi/recipes-kernel/linux-sunxi/files/v851s_defconfig").read_text()

    def test_aic_fdrv_precedes_uart_hci_probe(self):
        radio = self.radio.split("    pub fn boot_radio(", 1)[1].split("    pub fn boot_radio_p2p()", 1)[0]
        # AIC BSP downloads the BT patch over SDIO. Only after the WLAN
        # device is available should the separate UART HCI serdev bind.
        self.assertRegex(radio, r"Radio::AIC8800D80\s*=>\s*\{[^}]*modprobe\(\"aic8800_fdrv\"\)")
        self.assertLess(radio.index('modprobe("aic8800_fdrv")'),
                        radio.index('wait_file("/sys/class/net/wlan0/address"'))
        self.assertLess(radio.index('wait_file("/sys/class/net/wlan0/address"'),
                        radio.rindex('modprobe_with_params("hci_uart"'))
        # For AIC, allow_early_bt_patching = false (the earlier hci_uart
        # branch applies only to other radios); avoid claiming hci0 active.
        self.assertIn('Radio::AIC8800D80', radio)
        self.assertIn('let allow_early_bt_patching = match radio', radio)
        self.assertIn('_ => false,', radio)

    def test_wlan_link_precedes_dhcp_and_hostapd(self):
        radio = self.radio.split("    pub fn boot_radio(", 1)[1].split("    pub fn boot_radio_p2p()", 1)[0]
        self.assertLess(radio.index('Self::setup_wlan()'), radio.index('Udhcpd::start(UdhcpdMode::Wlan)'))
        setup = self.radio.split("    fn setup_wlan()", 1)[1].split("    fn setup_p2p()", 1)[0]
        # Runtime now centralises IPv4/IPv6 setup and the final link-up in
        # setup_ap_addresses(), so verify the call chain, not a stale inline
        # SystemUtil::exec expression. The helper must fail closed for Yunlian.
        self.assertIn('setup_ap_addresses("wlan0",', setup)
        helper = self.radio.split('fn setup_ap_addresses(', 1)[1].split('#[cfg(test)]', 1)[0]
        self.assertIn('exec("/sbin/ip", &["link", "set", iface, "up"])', helper)
        self.assertIn('"failed to bring AP interface up"', helper)
        self.assertLess(helper.index('ipv4_result.map_err'), helper.index('ipv6_result.map_err'))
        self.assertLess(helper.index('ipv6_result.map_err'), helper.index('"link", "set", iface, "up"'))
        ultra = self.ultra.split('match BootRadio::boot_radio(', 1)[1]
        self.assertIn('if radio_started', ultra)
        self.assertLess(ultra.index('match BootRadio::boot_radio_p2p()'), ultra.index('Hostapd::start('))
        self.assertIn('&& let Some(radio) = radio', ultra)
        self.assertIn('radio_started = false', ultra)

    def test_ssid_psk_ap_interface_and_dhcp_pool_contract(self):
        template = self.hostapd.split('pub const HOSTAPD_ULTRA:', 1)[1].split('pub const HOSTAPD_IMX:', 1)[0]
        for required in ('"interface=wlan0"', '"driver=nl80211"', '"wpa=2"', '"rsn_pairwise=CCMP"'):
            self.assertIn(required, template)
        pool = self.dhcp.split('UdhcpdMode::Wlan => UdhcpdConfigParams', 1)[1].split('UdhcpdMode::Recovery', 1)[0]
        self.assertIn('interface: "wlan0"', pool)
        start = re.search(r'start:\s*"(192\.168\.50\.\d+)"', pool)
        end = re.search(r'end:\s*"(192\.168\.50\.\d+)"', pool)
        self.assertIsNotNone(start)
        self.assertIsNotNone(end)
        self.assertLess(int(start.group(1).split('.')[-1]), int(end.group(1).split('.')[-1]))
        self.assertIn('wpa_passphrase: pass', self.ultra)
        self.assertIn('ssid: ssid.as_str()', self.ultra)

    def test_kernel_hci_uart_and_cfg80211_declared(self):
        for line in ('CONFIG_BT_HCIUART=m', 'CONFIG_BT_HCIUART_SERDEV=y',
                     'CONFIG_BT_HCIUART_AIC=y', 'CONFIG_CFG80211=y'):
            self.assertIn(line, self.cfg)
        # The separate kernel stream has the V851SE MMC_SUNXI=y fix; this
        # reference defconfig alone is not proof the full image resolves it.
        self.assertRegex(self.cfg, r'(?m)^CONFIG_MMC_SUNXI=[ym]$')

    def test_udhcpd_launch_retries_with_liveness_and_fails_closed(self):
        # Issue #992: udhcpd used to start once, before hostapd, with an
        # exec-exit0 check only -- a transient exec failure aborted the
        # whole radio start, and a daemonized child dying after exit-0
        # left an associated AP with no DHCP lease. The bounded retry +
        # liveness probe now live in Udhcpd::start (all modes); exhausting
        # them still returns Err, so boot_radio fails and boot_ultra's
        # existing radio_started gate keeps hostapd off (fail-closed).
        self.assertIn('launch_udhcpd_with_retries(', self.dhcp)
        self.assertIn('UDHCPD_START_ATTEMPTS', self.dhcp)
        self.assertIn('fn launch_udhcpd_with_retries(', self.dhcp)
        self.assertIn('fn udhcpd_is_alive(', self.dhcp)
        self.assertIn("ps | grep -F 'udhcpd {}", self.dhcp)
        # Config is written before any launch attempt.
        self.assertLess(self.dhcp.index('SystemUtil::write_file(&path, cfg.as_str())'),
                        self.dhcp.index('launch_udhcpd_with_retries('))
        self.assertIn('Err("failed to start udhcpd")', self.dhcp)
        # Retry stays at the udhcpd layer: each supported boot path
        # (legacy boot_early and the V851SE SystemBootFlowActions) calls
        # boot_radio once and gates hostapd on its result, rather than
        # re-running the whole (modprobe) radio sequence.
        self.assertEqual(self.ultra.count('BootRadio::boot_radio('), 2)
        self.assertIn('Udhcpd::start(UdhcpdMode::Wlan)', self.radio)

    def test_bluetooth_and_ap_readiness_remain_distinct(self):
        # A running `wlan0` and successful daemon exec do not guarantee
        # Bluetooth adapter registration, mDNS, association or DHCP leases.
        # The runtime engine owns retries; the boot process advertises
        # no verified hci0 readiness or tested regulatory country here.
        self.assertIn('Self::fork_bluez(bluetooth_name);', self.radio)
        self.assertIn('wait_file("/sys/class/net/wlan0/address", 10)', self.radio)
        self.assertIn('ModprobeUtil::modprobe_with_params("hci_uart"', self.radio)


if __name__ == '__main__':
    unittest.main()
