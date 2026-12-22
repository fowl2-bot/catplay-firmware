"""Strict config preflight fixtures; do not run hostapd or print credentials."""
from pathlib import Path
import re
import tempfile
import unittest

from check_hostapd_policy import HostapdPolicyError, inspect_hostapd


GOOD = """interface=wlan0
driver=nl80211
channel=48
hw_mode=a
wpa=2
rsn_pairwise=CCMP
ssid=CarPlay-Test
wpa_passphrase=private-pair-key
country_code=AU
"""


class HostapdPolicyTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "hostapd.conf"
        self.path.write_text(GOOD)

    def inspect(self, config: str, country: str | None = None):
        self.path.write_text(config)
        return inspect_hostapd(self.path, country)

    def test_valid_config_does_not_expose_credentials(self):
        import json
        report = self.inspect(GOOD, "AU")
        output = json.dumps(report)
        self.assertNotIn("private-pair-key", output)
        self.assertNotIn("CarPlay-Test", output)
        self.assertTrue(report["policy_country_matched"])
        self.assertFalse(report["regulatory_compliance_verified"])

    def test_missing_regulatory_country_fails_for_5ghz(self):
        with self.assertRaisesRegex(HostapdPolicyError, "missing explicit .*country_code"):
            self.inspect(GOOD.replace("country_code=AU\n", ""))

    def test_unknown_or_mismatched_country_fails(self):
        for country in ("00", "zz", "ZZ", "Australia"):
            with self.subTest(country=country):
                with self.assertRaises(HostapdPolicyError):
                    self.inspect(GOOD.replace("country_code=AU", "country_code=" + country))
        with self.assertRaisesRegex(HostapdPolicyError, "differs"):
            self.inspect(GOOD, "NZ")

    def test_duplicate_country_or_channel_rejected(self):
        for line in ("country_code=CN\n", "channel=36\n", "wpa_passphrase=different\n"):
            with self.subTest(line=line):
                with self.assertRaisesRegex(HostapdPolicyError, "duplicate directive"):
                    self.inspect(GOOD + line)

    def test_missing_or_weak_crypto_fails(self):
        replacements = (
            ("wpa=2", "wpa=1"),
            ("rsn_pairwise=CCMP", "rsn_pairwise=TKIP"),
            ("wpa_passphrase=private-pair-key", "wpa_passphrase=short"),
            ("driver=nl80211", "driver=wext"),
            ("interface=wlan0", "interface=p2p0"),
        )
        for old, new in replacements:
            with self.subTest(new=new):
                with self.assertRaises(HostapdPolicyError):
                    self.inspect(GOOD.replace(old, new))

    def test_5ghz_channel_and_24ghz_mode_consistency(self):
        with self.assertRaisesRegex(HostapdPolicyError, "channel/hw_mode mismatch"):
            self.inspect(GOOD.replace("channel=48", "channel=6"))
        acceptable = GOOD.replace("channel=48", "channel=6").replace("hw_mode=a", "hw_mode=g")
        self.assertEqual("g", self.inspect(acceptable)["hw_mode"])

    def test_psk_hex_input_accepted_without_exporting_psk(self):
        config = GOOD.replace("wpa_passphrase=private-pair-key", "wpa_psk=" + "b"*64)
        result = self.inspect(config)
        self.assertTrue(result["credential_form_present"])
        self.assertNotIn("b"*64, str(result))

    def test_current_aic_hostapd_template_has_explicit_country_default(self):
        # Source template includes an explicit country_code default (operator
        # candidate AU, issue #991). The value is configurable via
        # HostapdConfigParams.regulatory_country; template default is a single
        # source. This is a config/policy gate, not RF/regulatory approval.
        source = (Path(__file__).resolve().parents[2] / "meta-carlinkit/recipes-bsp/carlinkit-otalib/src/boot/hostapd/hostapd_templates.rs").read_text()
        self.assertIn('pub const DEFAULT_REGULATORY_COUNTRY: &str = "AU";', source)
        body = source.split("pub const HOSTAPD_ULTRA:", 1)[1].split("pub const HOSTAPD_IMX:", 1)[0]
        lines = re.findall(r'^\s*"([^"\\]*)",?\s*$', body, re.MULTILINE)
        self.assertIn("channel=48", lines)
        self.assertIn("country_code=AU", lines)
        rendered = "\n".join(
            "ssid=CarPlay-Test" if line.startswith("ssid=") else
            "wpa_passphrase=private-pair-key" if line.startswith("wpa_passphrase=") else line
            for line in lines
        ) + "\n"
        report = self.inspect(rendered, "AU")
        self.assertTrue(report["explicit_country_verified"])
        self.assertFalse(report["regulatory_compliance_verified"])

    def test_p2p_regulatory_country_must_match_ap(self):
        p2p = self.path.parent / "wpa_supplicant.conf"
        p2p.write_text("country=CN\np2p_go_intent=15\nnetwork={\n ssid=private\n}\n")
        with self.assertRaisesRegex(HostapdPolicyError, "differs from hostapd"):
            inspect_hostapd(self.path, p2p_config=p2p)
        p2p.write_text("country=AU\np2p_go_intent=15\nnetwork={\n ssid=private\n}\n")
        self.assertTrue(inspect_hostapd(self.path, p2p_config=p2p)["p2p_country_consistency_verified"])

    def test_p2p_country_missing_or_ambiguous_fails(self):
        p2p = self.path.parent / "wpa_supplicant.conf"
        for content in ("p2p_go_intent=15\n", "country=AU\ncountry=AU\n", "country=ZZZ\n"):
            p2p.write_text(content)
            with self.subTest(content=content):
                with self.assertRaisesRegex(HostapdPolicyError, "exactly one two-letter country"):
                    inspect_hostapd(self.path, p2p_config=p2p)

    def test_p2p_source_country_uses_same_default_as_ap(self):
        # P2P and AP must share the same configured regulatory country.
        # Default is operator-candidate AU (#991); callers can override via
        # HostapdConfigParams.regulatory_country.
        src = (Path(__file__).resolve().parents[2] / "meta-carlinkit/recipes-bsp/carlinkit-otalib/src/boot/hostapd/hostapd_templates.rs").read_text()
        p2p = src.split("pub const P2P_ULTRA:", 1)[1].split("pub const ", 1)[0]
        self.assertIn('"country=AU"', p2p)
        self.assertNotIn('"country=CN"', p2p)

    def test_missing_file_or_symlink_is_rejected(self):
        self.path.unlink()
        with self.assertRaisesRegex(HostapdPolicyError, "missing or symlinked"):
            inspect_hostapd(self.path)
        self.path.symlink_to("/etc/hostapd.conf")
        with self.assertRaisesRegex(HostapdPolicyError, "missing or symlinked"):
            inspect_hostapd(self.path)


if __name__ == "__main__":
    unittest.main()
