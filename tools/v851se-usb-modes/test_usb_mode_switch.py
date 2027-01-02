"""Host-only tests for the V851SE USB mode-switch policy.

Pure state-machine tests: no sysfs/configfs/USB/network/process access.
Run: python3 -m pytest -rs -q tools/v851se-usb-modes/test_usb_mode_switch.py
"""

from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from usb_mode_switch import (  # noqa: E402
    Mode,
    ModeConfig,
    Override,
    UsbModeController,
    UsbSignals,
    parse_override,
)


CONFIGURED = UsbSignals(vbus_present=True, udc_state="configured")
ATTACHED_DEFAULT = UsbSignals(vbus_present=True, udc_state="default")
DETACHED = UsbSignals()


def configured(**kwargs):
    return UsbSignals(vbus_present=True, udc_state="configured", **kwargs)


def test_boot_default_is_carplay_and_auto_is_off_by_default():
    controller = UsbModeController()
    assert controller.override is Override.CARPLAY

    # Even with a long silent enumeration and no iAP2, the default (off)
    # configuration never leaves CarPlayBridge.
    decision = controller.tick(0, CONFIGURED)
    assert decision.mode is Mode.CARPLAY
    assert decision.switch_to is None
    assert decision.reason == "override_active"

    decision = controller.tick(60_000, CONFIGURED)
    assert decision.mode is Mode.CARPLAY
    assert decision.switch_to is None
    assert decision.auto_switches_used == 0


def test_missing_or_invalid_override_fails_safe_to_carplay_off():
    for raw in (None, "", " ", "bogus", "AUTO ", "laptop_source"):
        parsed = parse_override(raw)
        if raw == "AUTO ":
            # Explicit valid value is normalized; anything unknown is off.
            assert parsed is Override.AUTO
        elif raw == "laptop_source":
            assert parsed is Override.LAPTOP_SOURCE
        else:
            assert parsed is Override.CARPLAY
    controller = UsbModeController(override="not-a-mode")
    assert controller.override is Override.CARPLAY
    controller.tick(0, CONFIGURED)
    assert controller.tick(60_000, CONFIGURED).switch_to is None


def test_auto_boot_waits_for_i2ap_timeout_before_falling_back():
    controller = UsbModeController(Override.AUTO)
    assert controller.current_mode is Mode.CARPLAY

    # Not enumerated yet, or configured only briefly: never switch early.
    assert controller.tick(0, DETACHED).switch_to is None
    assert controller.tick(1_000, ATTACHED_DEFAULT).switch_to is None
    d = controller.tick(2_000, CONFIGURED)
    assert d.switch_to is None and d.reason == "waiting_for_iap2"
    d = controller.tick(13_999, CONFIGURED)
    assert d.switch_to is None and d.reason == "waiting_for_iap2"
    assert d.auto_switches_used == 0

    # At timeout with AUTO armed, no iAP2 and stable configuration, fall back.
    d = controller.tick(14_000, CONFIGURED)
    assert d.switch_to is Mode.LAPTOP_SOURCE
    assert d.mode is Mode.LAPTOP_SOURCE
    assert d.reason == "auto_fallback_iap2_timeout"
    assert d.auto_switches_used == 1


def test_laptop_fallback_requires_auto_armed():
    controller = UsbModeController(Override.CARPLAY)
    controller.tick(0, CONFIGURED)
    d = controller.tick(120_000, CONFIGURED)
    assert d.mode is Mode.CARPLAY
    assert d.switch_to is None
    assert d.reason == "override_active"

    controller.set_override(Override.AUTO)
    d = controller.tick(120_000, CONFIGURED)
    # configured_since was tracked even while auto was off, so timeout is
    # already satisfied; AUTO is now armed and falls back.
    assert d.switch_to is Mode.LAPTOP_SOURCE


def test_ap2_handshake_latches_carplay_and_cancels_fallback():
    controller = UsbModeController(Override.AUTO)
    controller.tick(0, CONFIGURED)
    d = controller.tick(5_000, configured(iap2_handshake_seen=True))
    assert d.mode is Mode.CARPLAY
    assert d.switch_to is None
    assert d.latched_carplay is True

    # Transient handshake flag drops; timeout passes many times; no switch.
    for now in (10_000, 20_000, 200_000, 999_000):
        d = controller.tick(now, CONFIGURED)
        assert d.mode is Mode.CARPLAY
        assert d.switch_to is None
        assert d.reason == "car_handshake_latched"
        assert d.latched_carplay is True
        assert d.auto_switches_used == 0


def test_active_carplay_session_never_auto_switches_mid_session():
    controller = UsbModeController(Override.AUTO)
    controller.tick(0, CONFIGURED)
    # Session active right at/after timeout boundary must still win.
    d = controller.tick(12_000, configured(iap2_session_active=True))
    assert d.mode is Mode.CARPLAY
    assert d.switch_to is None

    # Signals may drop after session ends; latch remains for this attachment.
    for now in (30_000, 60_000, 300_000):
        d = controller.tick(now, CONFIGURED)
        assert d.switch_to is None
        assert d.latched_carplay is True


def test_disconnect_resets_latch_and_replug_probes_carplay_again():
    controller = UsbModeController(Override.AUTO)
    controller.tick(0, configured(iap2_handshake_seen=True))
    assert controller.car_latched is True
    controller.tick(1_000, DETACHED)
    assert controller.car_latched is False

    # Next plug without handshake falls back again (within retry budget).
    controller.tick(2_000, CONFIGURED)
    d = controller.tick(14_000, CONFIGURED)
    assert d.switch_to is Mode.LAPTOP_SOURCE


def test_detach_restores_carplay_so_next_car_plug_is_not_locked_out():
    controller = UsbModeController(Override.AUTO)
    controller.tick(0, CONFIGURED)
    assert controller.tick(12_000, CONFIGURED).switch_to is Mode.LAPTOP_SOURCE

    # Mid-session time/ignored signals must not flip modes while attached.
    for now in (12_001, 12_500, 12_999):
        d = controller.tick(now, CONFIGURED)
        assert d.mode is Mode.LAPTOP_SOURCE
        assert d.switch_to is None
        assert d.reason == "non_car_session_active"

    # Unplugging immediately restores CarPlayBridge, even inside cooldown.
    d = controller.tick(13_000, DETACHED)
    assert d.switch_to is Mode.CARPLAY
    assert d.mode is Mode.CARPLAY
    assert d.reason == "disconnected_restore_carplay"
    # Restoration is a safety action, not an auto fallback attempt.
    assert d.auto_switches_used == 1

    # Replug: CarPlay is already the bound default; wait for iAP2 before any
    # further fallback.
    d = controller.tick(20_000, CONFIGURED)
    assert d.mode is Mode.CARPLAY
    assert d.switch_to is None
    d = controller.tick(31_999, CONFIGURED)
    assert d.switch_to is None
    d = controller.tick(32_000, CONFIGURED)
    assert d.switch_to is Mode.LAPTOP_SOURCE
    assert d.auto_switches_used == 2


def test_override_precedence_and_invalid_defaults():
    # Explicit non-auto override can be requested from boot and applies even
    # with no host attached (e.g. Service admin gadget).
    for override, expected in (
        (Override.CARPLAY, Mode.CARPLAY),
        (Override.LAPTOP_SOURCE, Mode.LAPTOP_SOURCE),
        (Override.BENCH_CAPTURE, Mode.BENCH_CAPTURE),
        (Override.SERVICE, Mode.SERVICE),
    ):
        controller = UsbModeController(override=Override.BENCH_CAPTURE)
        controller.set_override(override)
        d = controller.tick(0, DETACHED)
        if expected is Mode.CARPLAY:
            # Already in boot default CarPlayBridge.
            assert d.mode is Mode.CARPLAY and d.switch_to is None
        else:
            assert d.switch_to is expected
            assert d.mode is expected

    controller = UsbModeController(Override.AUTO)
    controller.tick(0, DETACHED)
    d = controller.tick(100, DETACHED)
    assert d.switch_to is None

    # Explicit override wins over an active/latched CarPlay session.
    controller2 = UsbModeController(Override.AUTO)
    controller2.tick(0, configured(iap2_session_active=True))
    controller2.tick(1_000, configured(iap2_session_active=True))
    controller2.set_override(Override.SERVICE)
    d = controller2.tick(2_000, configured(iap2_session_active=True))
    assert d.switch_to is Mode.SERVICE
    assert d.mode is Mode.SERVICE

    # Invalid override string fails safe to CarPlay/off, never AUTO.
    assert parse_override("garbage") is Override.CARPLAY


def test_override_changes_respect_cooldown_and_never_flap():
    controller = UsbModeController(Override.AUTO)
    controller.tick(0, CONFIGURED)
    assert controller.tick(12_000, CONFIGURED).switch_to is Mode.LAPTOP_SOURCE

    # Explicit override immediately after a switch is held until cooldown.
    controller.set_override(Override.SERVICE)
    d = controller.tick(12_100, CONFIGURED)
    assert d.switch_to is None
    assert d.mode is Mode.LAPTOP_SOURCE
    assert d.reason == "switch_cooldown_active"

    d = controller.tick(26_999, CONFIGURED)
    assert d.switch_to is None
    d = controller.tick(27_000, CONFIGURED)
    assert d.switch_to is Mode.SERVICE
    assert d.mode is Mode.SERVICE


def test_enumeration_glitch_resets_timeout_without_false_switch():
    controller = UsbModeController(Override.AUTO)
    controller.tick(0, CONFIGURED)
    controller.tick(6_000, ATTACHED_DEFAULT)  # brief unconfigured blip
    controller.tick(7_000, CONFIGURED)
    d = controller.tick(18_999, CONFIGURED)  # < 7s + 12s
    assert d.switch_to is None
    d = controller.tick(19_000, CONFIGURED)
    assert d.switch_to is Mode.LAPTOP_SOURCE


def test_auto_switch_retry_budget_bounds_per_boot():
    controller = UsbModeController(
        Override.AUTO,
        ModeConfig(
            iap2_timeout_ms=5_000,
            switch_cooldown_ms=2_000,
            max_auto_switches_per_boot=2,
        ),
    )
    t = 0
    for attempt in (1, 2):
        controller.tick(t, CONFIGURED)
        d = controller.tick(t + 5_000, CONFIGURED)
        assert d.switch_to is Mode.LAPTOP_SOURCE
        assert d.auto_switches_used == attempt
        t += 6_000
        d = controller.tick(t, DETACHED)
        assert d.switch_to is Mode.CARPLAY
        t += 1_000

    # Third attachment: budget exhausted, stays CarPlay for the rest of boot.
    controller.tick(t, CONFIGURED)
    d = controller.tick(t + 5_000, CONFIGURED)
    assert d.switch_to is None
    assert d.mode is Mode.CARPLAY
    assert d.reason == "auto_switch_budget_exhausted"
    assert d.auto_switches_used == 2
    d = controller.tick(t + 500_000, CONFIGURED)
    assert d.switch_to is None


def test_failed_switch_reverts_and_retries_are_cooldown_bounded():
    controller = UsbModeController(
        Override.AUTO,
        ModeConfig(
            iap2_timeout_ms=1_000,
            switch_cooldown_ms=10_000,
            max_auto_switches_per_boot=2,
        ),
    )
    controller.tick(0, CONFIGURED)
    d = controller.tick(1_000, CONFIGURED)
    assert d.switch_to is Mode.LAPTOP_SOURCE
    assert d.auto_switches_used == 1

    d = controller.note_switch_failed(1_100)
    assert d.mode is Mode.CARPLAY
    assert d.switch_to is Mode.CARPLAY
    assert d.reason == "switch_failed_reverted"

    # Failed attempt was counted; cooldown must expire before the retry.
    d = controller.tick(5_000, CONFIGURED)
    assert d.switch_to is None
    assert d.reason == "switch_cooldown_active"
    d = controller.tick(11_100, CONFIGURED)
    assert d.switch_to is Mode.LAPTOP_SOURCE
    assert d.auto_switches_used == 2


def test_no_false_switches_mid_session_when_host_signals_flap():
    controller = UsbModeController(Override.AUTO)
    controller.tick(0, CONFIGURED)
    assert controller.tick(12_000, CONFIGURED).switch_to is Mode.LAPTOP_SOURCE

    # Once in LaptopSource, arbitrary host/UDC blips and long time do not
    # trigger automatic mode changes mid-session.
    flapping = [
        (13_000, CONFIGURED),
        (14_000, ATTACHED_DEFAULT),
        (15_000, configured(iap2_handshake_seen=True)),
        (16_000, configured(iap2_session_active=True)),
        (100_000, CONFIGURED),
        (500_000, CONFIGURED),
    ]
    for now, signals in flapping:
        d = controller.tick(now, signals)
        assert d.mode is Mode.LAPTOP_SOURCE
        assert d.switch_to is None, (now, d)
        assert d.reason == "non_car_session_active"


def test_non_monotonic_time_rejected():
    controller = UsbModeController(Override.AUTO)
    controller.tick(10, DETACHED)
    with pytest.raises(ValueError):
        controller.tick(9, DETACHED)
