#!/usr/bin/env python3
"""Offline, privacy-preserving interpretation of one private Windows G1 trial log.

Does not contact Windows/WSL/target, open USB, send network requests, or execute
firmware. Prints only hardcoded allowlisted status names, never raw logs or paths.
A tunnel disconnection alone is not a USB ADB result.
"""
import argparse
import json
from pathlib import Path
import re
import sys

# Exact strings authored by the Windows host driver; do not infer missing
# events. The saved host log combines main + independent Wi-Fi guard messages.
EVENTS = {
    'host_validation': 'Validated home profile, dongle profile, target script and physical USB 1-2 attachment.',
    'host_validation_verified_descriptors': 'Validated home profile, dongle profile, target script and exact physical USB 1-2 identity/raw descriptors.',
    'home_wifi_guard_armed': 'Independent host Wi-Fi guard armed:',
    'dongle_wifi_associated': 'Dongle Wi-Fi associated',
    'tcp_adb_ready': 'TCP ADB device ready',
    'target_preflight_pass': 'Target preflight PASS:',
    'host_usbipd_gate_refused': 'EXPERIMENT_STOP: Exact physical USBIPD baseline missing:',
    'main_finished_without_launch': 'FINISHED launch_attempt=False target_preflight=True home_wifi_restored=True',
    'target_launch_attempt': 'Single target volatile trial launch attempted,',
    'stock_identity_positive': 'End-of-trial stock USBIPD identity=True',
    'tcp_adb_returned': 'TCP ADB returned after bounded trial',
    'home_wifi_restored_by_guard': 'Main process restored Wi-Fi',
    'home_wifi_restored_by_main': 'home_wifi_restored=True',
    'aborted_before_usb_trial': 'Aborted before USB trial:',
    'host_exception': 'EXPERIMENT_STOP:',
    'target_trace_begin': 'PRIVATE_TARGET_TRACE_BEGIN',
    'target_trace_end': 'PRIVATE_TARGET_TRACE_END',
    'stock_bound_log': 'STOCK_BOUND_OK',
    'stock_unbound_log': 'SUNXI_UNBOUND',
    'watchdog_fired_log': 'INDEPENDENT_TARGET_WATCHDOG_FIRED',
    'manual_replug_log': 'MANUAL_REPLUG_NEEDED',
}


def summarise(text):
    if not isinstance(text, str) or len(text) > 1048576:
        raise ValueError('invalid log')
    events = {key: marker in text for key, marker in EVENTS.items()}
    # These strings are authored by the host runner, but device-side behavior
    # may have occurred without its logs. Never equate non-observation with false.
    preflight_failures = re.findall(r'V851SE_G1_PREFLIGHT_FAIL_(\d{1,2})', text)
    if preflight_failures:
        code = preflight_failures[-1]
        if not events['target_preflight_pass'] and not events['target_launch_attempt']:
            stage = 'target_preflight_abort_observed'
        else:
            stage = 'inconsistent_log_requires_manual_review'
    elif events['target_launch_attempt']:
        stage = 'target_launch_attempt_reported_execution_unverified'
    elif (events['target_preflight_pass'] and events['host_usbipd_gate_refused']
          and events['main_finished_without_launch'] and not events['target_launch_attempt']):
        stage = 'host_usbipd_gate_abort_after_target_preflight'
    elif events['target_preflight_pass']:
        stage = 'target_preflight_passed_launch_not_observed'
    elif events['host_validation'] or events['host_validation_verified_descriptors']:
        stage = 'host_runner_entered_target_stage_unknown'
    else:
        stage = 'no_recognised_run_events'
    return {
        'classification': stage,
        'preflight_abort_code': code if preflight_failures else None,
        'events': events,
        'verified_usb_adb_success': False,
        'verified_stock_descriptor_restoration': False,
        'physical_power_cycle_occurred': 'unknown',
        'target_running_state': 'unknown_without_fresh_read_only_device_observation',
        'note': 'Host USBIPD identity and target log events are not host descriptor byte-equivalence',
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('private_host_log', type=Path)
    args = ap.parse_args(argv)
    try:
        raw=args.private_host_log.read_bytes()
        if len(raw) > 1048576:
            raise ValueError('oversized')
        print(json.dumps(summarise(raw.decode('utf-8-sig')),sort_keys=True,indent=2))
        return 0
    except (OSError, ValueError, UnicodeDecodeError):
        print('Private log unavailable or invalid (no contents disclosed)',file=sys.stderr)
        return 2


if __name__=='__main__':
    sys.exit(main())
