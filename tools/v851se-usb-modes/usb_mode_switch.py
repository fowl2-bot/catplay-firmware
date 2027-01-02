"""Pure, offline USB gadget mode-switch policy for V851SE.

This module is intentionally side-effect free: it does not read sysfs, write
configfs, touch a UDC, run commands, or sleep.  Callers feed timestamped
observations into ``UsbModeController.tick`` and receive a ``Decision`` that
says whether a gadget-mode transition should be attempted.

Default-off safety:
- The controller boots in ``Mode.CARPLAY`` (CarPlayBridge / g_iphone).
- The default override is ``Override.CARPLAY``, which disables automatic
  switching completely.  Automatic fallback only happens when the persisted or
  WebUI override is explicitly ``Override.AUTO``.
- Any iAP2/CarPlay handshake latches CarPlayBridge for the whole attachment.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Optional


class Mode(str, Enum):
    """Physical USB gadget composition to bind."""

    CARPLAY = "carplay"              # CarPlayBridge: existing g_iphone iAP2+NCM
    LAPTOP_SOURCE = "laptop_source"  # LaptopSource: NCM/RNDIS + WebUI
    BENCH_CAPTURE = "bench_capture"  # BenchCapture: UVC H.264/MJPEG camera
    SERVICE = "service"              # Service/UsbNetAdmin: NCM+ACM admin/OTA


MODE_DISPLAY_NAMES = {
    Mode.CARPLAY: "CarPlayBridge",
    Mode.LAPTOP_SOURCE: "LaptopSource",
    Mode.BENCH_CAPTURE: "BenchCapture",
    Mode.SERVICE: "Service",
}


class Override(str, Enum):
    """Persisted prop or runtime WebUI override."""

    AUTO = "auto"
    CARPLAY = "carplay"
    LAPTOP_SOURCE = "laptop_source"
    BENCH_CAPTURE = "bench_capture"
    SERVICE = "service"


_OVERRIDE_TO_MODE = {
    Override.CARPLAY: Mode.CARPLAY,
    Override.LAPTOP_SOURCE: Mode.LAPTOP_SOURCE,
    Override.BENCH_CAPTURE: Mode.BENCH_CAPTURE,
    Override.SERVICE: Mode.SERVICE,
}


def parse_override(raw: Optional[str]) -> Override:
    """Resolve a persisted prop/WebUI string, failing safe to CarPlay/off.

    Missing, empty, malformed or unknown values must never arm automatic
    switching.  In particular, ambiguity defaults to ``carplay`` (feature off).
    """

    if not isinstance(raw, str):
        return Override.CARPLAY
    value = raw.strip().lower()
    try:
        return Override(value)
    except ValueError:
        return Override.CARPLAY


@dataclass(frozen=True)
class ModeConfig:
    """Bounded timing and retry policy for one boot."""

    # Time the host may spend configured on CarPlayBridge without any iAP2
    # handshake before auto mode falls back to LaptopSource.
    iap2_timeout_ms: int = 12_000
    # Minimum time between any two requested mode switches.
    switch_cooldown_ms: int = 15_000
    # Maximum automatic CarPlay -> LaptopSource fallback attempts per boot.
    # Safety restores back to CarPlay do not consume this budget.
    max_auto_switches_per_boot: int = 2

    def __post_init__(self) -> None:
        if self.iap2_timeout_ms <= 0:
            raise ValueError("iap2_timeout_ms must be positive")
        if self.switch_cooldown_ms < 0:
            raise ValueError("switch_cooldown_ms must be non-negative")
        if self.max_auto_switches_per_boot < 0:
            raise ValueError("max_auto_switches_per_boot must be non-negative")


@dataclass(frozen=True)
class UsbSignals:
    """Inputs sampled from the live system (kept abstract for host tests).

    Future live integration maps:
    - ``vbus_present`` from host attach/role state.
    - ``udc_state`` from ``/sys/class/udc/<udc>/state``.
    - ``iap2_handshake_seen`` from the CarPlayBridge/iAP2 USB runtime seeing
      link-control START/identification from a head unit.
    - ``iap2_session_active`` from an active iAP2/CarPlay session.
    """

    vbus_present: bool = False
    udc_state: str = "not_attached"
    iap2_handshake_seen: bool = False
    iap2_session_active: bool = False

    @property
    def attached(self) -> bool:
        return self.vbus_present and self.udc_state not in (
            "",
            "not_attached",
            "unknown",
        )

    @property
    def configured(self) -> bool:
        return self.attached and self.udc_state == "configured"


@dataclass(frozen=True)
class Decision:
    """Result of one policy tick."""

    mode: Mode
    switch_to: Optional[Mode]
    reason: str
    latched_carplay: bool
    auto_switches_used: int

    @property
    def switch_required(self) -> bool:
        return self.switch_to is not None


class UsbModeController:
    """Deterministic mode-selection state machine (one instance per boot)."""

    def __init__(
        self,
        override: Override = Override.CARPLAY,
        config: Optional[ModeConfig] = None,
    ) -> None:
        if isinstance(override, str):
            override = parse_override(override)
        if not isinstance(override, Override):
            raise TypeError("override must be Override or str")
        self.override = override
        self.config = config or ModeConfig()
        # Boot default and safe fallback: never start with anything but the
        # existing CarPlayBridge gadget.
        self.current_mode = Mode.CARPLAY
        self.car_latched = False
        self.auto_switches_used = 0
        self.configured_since_ms: Optional[int] = None
        self.last_switch_ms: Optional[int] = None
        self.last_switch_from: Optional[Mode] = None
        self._last_now_ms: Optional[int] = None

    def set_override(self, override: Override | str) -> None:
        """Apply a WebUI/runtime override; the next tick decides any switch."""

        if isinstance(override, str):
            override = parse_override(override)
        if not isinstance(override, Override):
            raise TypeError("override must be Override or str")
        self.override = override

    def tick(self, now_ms: int, signals: UsbSignals) -> Decision:
        """Advance policy to ``now_ms`` using one sample of USB signals."""

        self._check_time(now_ms)
        self._last_now_ms = now_ms

        attached = signals.attached
        if not attached:
            # A new attachment is a fresh decision epoch.  Forgetting the
            # latch lets a car be recognized again after replugging.
            self.car_latched = False
            self.configured_since_ms = None
        else:
            if signals.iap2_handshake_seen or signals.iap2_session_active:
                # Sticky for this attachment even if the transient flag drops.
                self.car_latched = True
            if signals.configured:
                if self.configured_since_ms is None:
                    self.configured_since_ms = now_ms
            else:
                # Enumeration glitch/transient reset: do not consume timeout.
                self.configured_since_ms = None

        # 1. Explicit override always wins over automatic inference.
        if self.override is not Override.AUTO:
            target = _OVERRIDE_TO_MODE[self.override]
            if target is self.current_mode:
                return self._decision(None, "override_active")
            return self._attempt_switch(target, now_ms, f"override_{target.value}")

        # 2. AUTO armed.  Never leave an explicit/non-auto state on detach in a
        # way that could lock out the next car plug: restore CarPlayBridge first.
        if not attached:
            if self.current_mode is not Mode.CARPLAY:
                return self._attempt_switch(
                    Mode.CARPLAY,
                    now_ms,
                    "disconnected_restore_carplay",
                    bypass_cooldown=True,
                )
            return self._decision(None, "idle")

        # 3. Already in an auto-selected non-car mode: stay for this whole
        # attachment.  No mid-session re-evaluation or flapping.
        if self.current_mode is not Mode.CARPLAY:
            return self._decision(None, "non_car_session_active")

        # 4. CarPlayBridge signals win on every ambiguous/boot case.
        if self.car_latched:
            return self._decision(None, "car_handshake_latched")
        if not signals.configured or self.configured_since_ms is None:
            return self._decision(None, "waiting_for_enumeration")

        elapsed = now_ms - self.configured_since_ms
        if elapsed < self.config.iap2_timeout_ms:
            return self._decision(None, "waiting_for_iap2")

        if self.auto_switches_used >= self.config.max_auto_switches_per_boot:
            return self._decision(None, "auto_switch_budget_exhausted")

        # 5. Only with AUTO armed, stable enumeration, no iAP2 handshake,
        # available retry budget, and satisfied cooldown do we fall back.
        return self._attempt_switch(
            Mode.LAPTOP_SOURCE,
            now_ms,
            "auto_fallback_iap2_timeout",
            count_auto=True,
        )

    def note_switch_failed(self, now_ms: int) -> Decision:
        """Roll back an accepted switch that the platform failed to complete.

        The failed attempt stays counted for AUTO budget, reverts the intended
        mode to the previous mode, and starts a cooldown before another try.
        """

        self._check_time(now_ms)
        self._last_now_ms = now_ms
        if self.last_switch_from is None:
            return self._decision(None, "no_pending_switch")
        restore = self.last_switch_from
        self.current_mode = restore
        self.last_switch_from = None
        self.last_switch_ms = now_ms
        return self._decision(restore, "switch_failed_reverted")

    def _check_time(self, now_ms: int) -> None:
        if not isinstance(now_ms, int):
            raise TypeError("now_ms must be int milliseconds")
        if self._last_now_ms is not None and now_ms < self._last_now_ms:
            raise ValueError("now_ms must be monotonic")

    def _cooldown_active(self, now_ms: int) -> bool:
        return (
            self.last_switch_ms is not None
            and now_ms - self.last_switch_ms < self.config.switch_cooldown_ms
        )

    def _decision(
        self,
        switch_to: Optional[Mode],
        reason: str,
    ) -> Decision:
        return Decision(
            mode=self.current_mode,
            switch_to=switch_to,
            reason=reason,
            latched_carplay=self.car_latched,
            auto_switches_used=self.auto_switches_used,
        )

    def _attempt_switch(
        self,
        target: Mode,
        now_ms: int,
        reason: str,
        *,
        bypass_cooldown: bool = False,
        count_auto: bool = False,
    ) -> Decision:
        if target is self.current_mode:
            return self._decision(None, "already_in_mode")
        if not bypass_cooldown and self._cooldown_active(now_ms):
            return self._decision(None, "switch_cooldown_active")
        previous = self.current_mode
        self.current_mode = target
        self.last_switch_ms = now_ms
        self.last_switch_from = previous
        if count_auto:
            self.auto_switches_used += 1
        return self._decision(target, reason)
