"""Pure, offline USB gadget mode-switch policy for V851SE.

This module is intentionally side-effect free: it does not read sysfs, write
configfs, touch a UDC, run commands, or sleep.  Callers feed timestamped
observations into ``UsbModeController.tick`` and receive a ``Decision`` that
says whether a gadget-mode transition should be attempted, then report the
platform outcome with ``note_switch_complete()`` or ``note_switch_failed()``.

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

    Linux USB gadget UDC state names (``drivers/usb/common/common.c``):
    ``not attached``, ``attached``, ``powered``, ``default``, ``addressed``,
    ``configured``, ``suspended``.  A blank or ``unknown`` reading is treated
    as an unreadable sample, never as a confirmed physical detach.

    Future live integration maps:
    - ``vbus_present`` from host attach/role state.
    - ``udc_state`` from ``/sys/class/udc/<udc>/state``.
    - ``iap2_handshake_seen`` from the CarPlayBridge/iAP2 USB runtime seeing
      link-control START/identification from a head unit.
    - ``iap2_session_active`` from an active iAP2/CarPlay session.
    """

    vbus_present: bool = False
    udc_state: str = "not attached"
    iap2_handshake_seen: bool = False
    iap2_session_active: bool = False

    @property
    def detached(self) -> bool:
        """True only for a confirmed physical detach."""
        return (not self.vbus_present) or self.udc_state == "not attached"

    @property
    def attached(self) -> bool:
        return not self.detached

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
        override: Optional[Override | str] = Override.CARPLAY,
        config: Optional[ModeConfig] = None,
    ) -> None:
        if override is None or isinstance(override, str):
            override = parse_override(override)
        if not isinstance(override, Override):
            raise TypeError("override must be Override, str, or None")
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
        # While a switch is in flight the old gadget is unbound and the UDC
        # briefly reports "not attached" even though VBUS is still present.
        # Detach detection is suppressed until note_switch_complete()/failure.
        self.switching = False
        self.last_switch_failed = False
        self._prev_iap2_evidence = False
        self._last_now_ms: Optional[int] = None

    @property
    def switch_in_flight(self) -> bool:
        return self.switching

    def set_override(self, override: Optional[Override | str]) -> None:
        """Apply a WebUI/runtime override; the next tick decides any switch."""

        if override is None or isinstance(override, str):
            override = parse_override(override)
        if not isinstance(override, Override):
            raise TypeError("override must be Override, str, or None")
        self.override = override

    def tick(self, now_ms: int, signals: UsbSignals) -> Decision:
        """Advance policy to ``now_ms`` using one sample of USB signals."""

        self._check_time(now_ms)
        self._last_now_ms = now_ms

        iap2_evidence = signals.iap2_handshake_seen or signals.iap2_session_active
        evidence_new = iap2_evidence and not self._prev_iap2_evidence
        self._prev_iap2_evidence = iap2_evidence
        if iap2_evidence:
            # Car evidence always latches immediately and clears any pending
            # restore failure hold so the next decision can return to CarPlay.
            self.car_latched = True
            if evidence_new:
                self.last_switch_failed = False

        # An in-flight switch unbinds the old gadget; ignore transient UDC
        # "not attached" samples until completion/failure is reported.
        if self.switching:
            if (
                self.car_latched
                and self.override is Override.AUTO
                and self.current_mode is not Mode.CARPLAY
            ):
                # A real iAP2 signal arrived mid-switch: abandon the optimistic
                # non-car target and restore CarPlayBridge immediately.
                self.switching = False
                self.last_switch_from = None
                return self._attempt_switch(
                    Mode.CARPLAY,
                    now_ms,
                    "car_handshake_latch_restore",
                    bypass_cooldown=not self.last_switch_failed,
                )
            return self._decision(None, "switch_in_progress")

        # Confirmed physical detach: this is the ONLY path (outside an in-flight
        # switch) that clears the iAP2 latch.
        if signals.detached:
            self.car_latched = False
            self.configured_since_ms = None
            self._prev_iap2_evidence = False
            if self.override is Override.AUTO:
                if self.current_mode is not Mode.CARPLAY:
                    # First detach restore jumps cooldown for safety, but after
                    # a failed restore the shared cooldown must be respected.
                    return self._attempt_switch(
                        Mode.CARPLAY,
                        now_ms,
                        "disconnected_restore_carplay",
                        bypass_cooldown=not self.last_switch_failed,
                    )
                return self._decision(None, "idle")
        else:
            if signals.configured:
                if self.configured_since_ms is None:
                    self.configured_since_ms = now_ms
            else:
                # Enumeration glitch/unreadable UDC state resets timeout, but
                # never clears the car latch or triggers a fallback.
                self.configured_since_ms = None

        # 1. Explicit override always wins over automatic inference.
        if self.override is not Override.AUTO:
            target = _OVERRIDE_TO_MODE[self.override]
            if target is self.current_mode:
                return self._decision(None, "override_active")
            return self._attempt_switch(target, now_ms, f"override_{target.value}")

        # 2. AUTO armed and not detached (detached handled above).
        # 3. Already in an auto-selected non-car mode: stay unless a car latch
        # demands an immediate restore.  No mid-session re-evaluation/flapping.
        if self.current_mode is not Mode.CARPLAY:
            if self.car_latched:
                return self._attempt_switch(
                    Mode.CARPLAY,
                    now_ms,
                    "car_handshake_latch_restore",
                    bypass_cooldown=not self.last_switch_failed,
                )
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

    def note_switch_complete(self, now_ms: Optional[int] = None) -> Decision:
        """Report that the requested gadget switch finished successfully."""

        if now_ms is not None:
            self._check_time(now_ms)
            self._last_now_ms = now_ms
        self.switching = False
        self.last_switch_from = None
        self.last_switch_failed = False
        if self.current_mode is Mode.CARPLAY:
            # Start a fresh iAP2 probe window on the newly bound gadget.
            self.configured_since_ms = None
        return self._decision(None, "switch_complete")

    def note_switch_failed(self, now_ms: int) -> Decision:
        """Roll back an accepted switch that the platform failed to complete.

        The failed attempt stays counted for AUTO budget, reverts the intended
        mode to the previous mode, and starts a cooldown before another try.
        """

        self._check_time(now_ms)
        self._last_now_ms = now_ms
        self.switching = False
        if self.last_switch_from is None:
            return self._decision(None, "no_pending_switch")
        restore = self.last_switch_from
        self.current_mode = restore
        self.last_switch_from = None
        self.last_switch_ms = now_ms
        self.last_switch_failed = True
        if restore is Mode.CARPLAY:
            # Never let time spent on another gadget shorten the next probe.
            self.configured_since_ms = None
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
        self.switching = True
        self.last_switch_failed = False
        # Any gadget transition invalidates the old probe window; a fresh
        # CarPlay timeout only starts once the new gadget is configured.
        self.configured_since_ms = None
        if count_auto:
            self.auto_switches_used += 1
        return self._decision(target, reason)
