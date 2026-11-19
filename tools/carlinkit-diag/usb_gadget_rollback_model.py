#!/usr/bin/env python3
"""Pure-memory fault simulation for a *future*, separately authorised USB ADB test.

This module has NO sysfs/configfs/USB/ADB/shell/process/file/network access,
and cannot reconfigure a real device or implement a real watchdog. It models
what a detached, volatile watchdog would have to recover from and where manual
recovery would still be needed. Passing tests proves model behaviour only.
"""
from dataclasses import dataclass, field

STOCK_UDC = "4100000.udc-controller"
STOCK_FUNCS = ("ptp_sd", "audio_sd", "hid_sd", "mux_sd", "vsc_sd")


@dataclass
class MockUSB:
    # This is an invented fixture, NOT a read of the current device.
    udc: str = STOCK_UDC
    owner: str = "sunxi"
    wifi_alive: bool = True
    functions: tuple = STOCK_FUNCS
    ffs_ready: bool = False
    watchdog_armed: bool = False
    watchdog_deadline: int = 0
    time: int = 0
    outcome: str = "stock_unmodified"
    observations: list = field(default_factory=list)

    def record(self, event):
        self.observations.append(event)

    def arm(self, timeout=30):
        if not 1 <= timeout <= 300:
            raise ValueError("finite watchdog timeout required")
        if not (self.udc == STOCK_UDC and self.owner == "sunxi" and
                self.functions == STOCK_FUNCS and self.wifi_alive and
                not self.watchdog_armed):
            self.outcome = "preflight_refused"
            return False
        self.watchdog_armed = True
        self.watchdog_deadline = self.time + timeout
        self.outcome = "armed"
        self.record("watchdog_armed")
        return True

    def begin(self):
        if not self.watchdog_armed or self.time >= self.watchdog_deadline:
            self.outcome = "unarmed_or_expired"
            return False
        if not (self.owner == "sunxi" and self.wifi_alive and self.ffs_ready):
            self.outcome = "preflight_refused"
            return False
        self.owner = ""  # logical UDC unbind; no actual I/O
        self.record("stock_unbound")
        return True

    def bind_adb(self, daemon_autoclaimed=False, driver_bind_fails=False):
        if not self.watchdog_armed or self.owner != "" or not self.wifi_alive:
            self.outcome = "claim_conflict_or_wifi_lost"
            return False
        if daemon_autoclaimed:
            self.owner = "g1"  # external stock adbd may race a binder
            self.record("unverified_adbd_claim")
            self.outcome = "unexpected_binder_race"
            return False
        if driver_bind_fails:
            self.outcome = "usb_bind_failed"
            return False
        self.owner = "g1"
        self.outcome = "trial_adb"
        self.record("adb_gadget_bound")
        return True

    def rollback(self, fail_stock_rebind=False, reorder_stock=False):
        if not self.watchdog_armed:
            self.outcome = "no_watchdog_manual_recovery"
            return False
        if self.owner not in ("g1", "sunxi", ""):
            # Never unbind an unknown gadget, including vendor auto-rebind.
            self.outcome = "unknown_gadget_manual_recovery"
            return False
        if self.owner == "g1":
            self.owner = ""
            self.record("adb_unbound")
        if self.owner == "":
            if fail_stock_rebind:
                self.outcome = "stock_rebind_failed_manual_recovery"
                return False
            self.owner = "sunxi"
            self.record("stock_rebound")
        if reorder_stock:
            self.functions = ("hid_sd", "audio_sd", "ptp_sd", "mux_sd", "vsc_sd")
        if self.functions != STOCK_FUNCS:
            # Kernel 4.9 pre-backport failure can reorder USB function list.
            self.outcome = "stock_function_order_unknown_manual_recovery"
            return False
        self.outcome = "stock_binding_restored_unverified_on_host"
        self.watchdog_armed = False
        return True

    def elapse(self, seconds, **faults):
        if seconds < 0:
            raise ValueError("simulation clock cannot move backwards")
        self.time += seconds
        if self.watchdog_armed and self.time >= self.watchdog_deadline:
            self.record("timeout_rollback")
            return self.rollback(**faults)
        return None


def run_scenarios():
    """Model multiple faults deterministically; no clock sleep or real actions."""
    result = {}
    for name in ("normal", "usb_bind_failure", "adbd_claim_race", "tcp_adb_lost",
                 "host_crash_timeout", "stock_rebind_failure", "reordered_functions",
                 "unknown_owner", "watchdog_dies"):
        state = MockUSB(ffs_ready=True)
        assert state.arm()
        assert state.begin()
        if name == "usb_bind_failure":
            state.bind_adb(driver_bind_fails=True)
        elif name == "adbd_claim_race":
            state.bind_adb(daemon_autoclaimed=True)
        else:
            state.bind_adb()
        if name == "tcp_adb_lost":
            state.wifi_alive = False
        if name == "unknown_owner":
            state.owner = "vendor_unexpected_gadget"
        if name == "watchdog_dies":
            state.watchdog_armed = False  # mock watchdog was killed, no recovery guarantee
            state.outcome = "watchdog_died_manual_recovery"
            state.elapse(31)
        elif name == "host_crash_timeout":
            state.elapse(31)
        else:
            state.rollback(fail_stock_rebind=name == "stock_rebind_failure",
                           reorder_stock=name == "reordered_functions")
        result[name] = {
            "outcome": state.outcome,
            "owner": state.owner,
            "watchdog_armed": state.watchdog_armed,
            "wifi_alive": state.wifi_alive,
        }
    return result


if __name__ == "__main__":
    import json
    print(json.dumps({"mode": "pure_memory_simulation_no_device_access",
                      "hardware_safety_proven": False, "scenarios": run_scenarios()}, indent=2))
