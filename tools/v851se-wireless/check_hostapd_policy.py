#!/usr/bin/env python3
"""Offline fail-closed hostapd AP configuration preflight for Yunlian.

Reads a generated config only. Does not select a country, transmit RF, run
hostapd, or establish regulatory compliance. JSON output excludes SSID/PSK.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys


class HostapdPolicyError(ValueError):
    pass


def inspect_p2p_country(path: Path, ap_country: str) -> bool:
    # The P2P template declares a default country (operator candidate AU for
    # V851SE issue #991) and can be overridden by config generation. Inspect
    # the resulting config, not the template. Fail closed if it conflicts with
    # the AP's explicit country, without guessing a region.
    if not path.is_file() or path.is_symlink():
        raise HostapdPolicyError("generated P2P config is missing or symlinked")
    data = path.read_bytes()
    if not data or len(data) > 16384:
        raise HostapdPolicyError("generated P2P config is empty or too large")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise HostapdPolicyError("generated P2P config is not UTF-8") from exc
    countries = [row.split("=", 1)[1].strip() for row in text.splitlines()
                 if row.strip().startswith("country=")]
    if len(countries) != 1 or re.fullmatch(r"[A-Z]{2}", countries[0]) is None:
        raise HostapdPolicyError("P2P configuration requires exactly one two-letter country")
    if countries[0] != ap_country:
        raise HostapdPolicyError("P2P regulatory country differs from hostapd AP country")
    return True


def inspect_hostapd(path: Path, expected_country: str | None = None,
                    p2p_config: Path | None = None) -> dict:
    if not path.is_file() or path.is_symlink():
        raise HostapdPolicyError("actual generated hostapd config is missing or symlinked")
    data = path.read_bytes()
    if not data or len(data) > 16384:
        raise HostapdPolicyError("generated hostapd config is empty or unexpectedly large")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise HostapdPolicyError("generated hostapd config is not UTF-8") from exc

    options: dict[str, str] = {}
    for row in text.splitlines():
        row = row.strip()
        if not row or row.startswith("#"):
            continue
        if "=" not in row:
            raise HostapdPolicyError("hostapd config contains malformed directive")
        key, value = row.split("=", 1)
        key = key.strip()
        if not re.fullmatch(r"[A-Za-z0-9_]+", key):
            raise HostapdPolicyError("hostapd config has invalid directive name")
        if key in options:
            # Duplicate country/channel/PSK assignments can silently change
            # operation and are generally ambiguous even if values match.
            raise HostapdPolicyError(f"hostapd duplicate directive: {key}")
        options[key] = value.strip()

    for key, wanted in (("interface", "wlan0"), ("driver", "nl80211"), ("wpa", "2")):
        if options.get(key) != wanted:
            raise HostapdPolicyError(f"hostapd expected {key}={wanted}")
    if "CCMP" not in options.get("rsn_pairwise", "").split():
        raise HostapdPolicyError("hostapd requires RSN CCMP pairwise cipher")
    if "TKIP" in (options.get("rsn_pairwise", "") + " " + options.get("wpa_pairwise", "")).split():
        raise HostapdPolicyError("hostapd TKIP is not allowed for Yunlian WPA2 AP")
    if "wpa_key_mgmt" in options and "WPA-PSK" not in options["wpa_key_mgmt"].split():
        raise HostapdPolicyError("hostapd WPA-PSK key management unavailable")
    ssid = options.get("ssid", "")
    if not ssid or not 1 <= len(ssid.encode("utf-8")) <= 32:
        raise HostapdPolicyError("hostapd missing/invalid SSID length")
    secret = options.get("wpa_passphrase")
    psk = options.get("wpa_psk")
    if (secret is None) == (psk is None):
        raise HostapdPolicyError("hostapd requires exactly one WPA2 credential form")
    if secret is not None and not 8 <= len(secret) <= 63:
        raise HostapdPolicyError("hostapd WPA2 passphrase must be 8-63 characters")
    if psk is not None and re.fullmatch(r"[0-9A-Fa-f]{64}", psk) is None:
        raise HostapdPolicyError("hostapd pre-shared key must be exactly 64 hex chars")

    country = options.get("country_code", "")
    if re.fullmatch(r"[A-Z]{2}", country) is None or country in ("00", "ZZ"):
        raise HostapdPolicyError("hostapd missing explicit two-letter regulatory country_code")
    if expected_country is not None:
        if re.fullmatch(r"[A-Z]{2}", expected_country) is None:
            raise HostapdPolicyError("expected-country must be two uppercase letters")
        if country != expected_country:
            raise HostapdPolicyError("hostapd country differs from explicitly supplied policy")
    try:
        channel = int(options.get("channel", ""))
    except ValueError as exc:
        raise HostapdPolicyError("hostapd fixed channel is missing or invalid") from exc
    hw_mode = options.get("hw_mode")
    if hw_mode == "a" and channel not in range(36, 178):
        raise HostapdPolicyError("hostapd 5 GHz radio channel/hw_mode mismatch")
    if hw_mode == "g" and channel not in range(1, 15):
        raise HostapdPolicyError("hostapd 2.4 GHz radio channel/hw_mode mismatch")
    if hw_mode not in ("a", "g"):
        raise HostapdPolicyError("hostapd unsupported or missing hw_mode")

    p2p_verified = inspect_p2p_country(p2p_config, country) if p2p_config is not None else False
    return {
        "interface": "wlan0", "driver": "nl80211", "hw_mode": hw_mode,
        "channel": channel, "country_code": country,
        "explicit_country_verified": True,
        "policy_country_matched": expected_country is not None,
        "p2p_country_consistency_verified": p2p_verified,
        "wpa2_ccmp": True, "credential_form_present": True,
        "ssid_or_credential_in_report": False,
        "regulatory_compliance_verified": False,
        "rf_hardware_tested": False,
        "description": "Source/generated config gate only, not regdb/wiphy approval",
    }


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--config", required=True, type=Path)
    p.add_argument("--expected-country", help="explicit external regulatory policy; no inferred country")
    p.add_argument("--p2p-config", type=Path,
                   help="optional generated wpa_supplicant P2P config to compare its country")
    p.add_argument("--report", required=True, type=Path)
    args = p.parse_args()
    try:
        report = inspect_hostapd(args.config, args.expected_country, args.p2p_config)
    except (OSError, HostapdPolicyError) as exc:
        print(f"V851SE hostapd config preflight FAILED: {exc}", file=sys.stderr)
        return 1
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print("V851SE hostapd static policy check PASS (not regulatory or RF approval)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
