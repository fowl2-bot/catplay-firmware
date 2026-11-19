#!/usr/bin/env python3
"""Offline check that a *built* rootfs contains executable AP helper applets.

Inspect only local rootfs files and symlinks. An applet link, package manifest,
and executable mode do not establish command semantics, daemon health or RF.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path, PurePosixPath
import posixpath
import sys

# BootRadio calls /sbin/ip and /usr/sbin/udhcpd; Hostapd::start calls
# /etc/init.d/hostapd start, which in turn requires a hostapd executable.
AP_HELPERS = ("/sbin/ip", "/usr/sbin/udhcpd", "/usr/sbin/hostapd", "/etc/init.d/hostapd")
REQUIRED_BUSYBOX_CONFIG = (
    "CONFIG_IP", "CONFIG_FEATURE_IP_ADDRESS", "CONFIG_FEATURE_IP_LINK",
    "CONFIG_FEATURE_IPV6", "CONFIG_UDHCPD",
)


class AppletError(ValueError):
    pass


def resolve_in_rootfs(root: Path, target: str) -> dict[str, str]:
    if not target.startswith("/") or target == "/":
        raise AppletError(f"invalid absolute target path: {target}")
    root = root.resolve()
    current = PurePosixPath(target)
    hops = 0
    while True:
        # Resolve symlinks component by component, including /usr -> /bin
        # and /etc/alternatives chains, without following host / absolute
        # links beyond the rootfs. posixpath.normpath models target /.
        parts = current.parts[1:]
        prefix = PurePosixPath("/")
        restarted = False
        for i, part in enumerate(parts):
            prefix = prefix / part
            path = root / str(prefix).lstrip("/")
            if path.is_symlink():
                hops += 1
                if hops > 24:
                    raise AppletError(f"{target}: symlink cycle or excessive indirection")
                link = os.readlink(path)
                if link.startswith("/"):
                    combined = link
                else:
                    combined = str(prefix.parent / link)
                if i + 1 < len(parts):
                    combined = posixpath.join(combined, *parts[i+1:])
                current = PurePosixPath(posixpath.normpath(combined))
                restarted = True
                break
        if restarted:
            continue
        resolved = root / str(current).lstrip("/")
        if not resolved.is_file() or resolved.is_symlink():
            raise AppletError(f"{target}: missing executable in target rootfs")
        if not resolved.stat().st_mode & 0o111:
            raise AppletError(f"{target}: rootfs helper is not executable")
        if not resolved.resolve().is_relative_to(root):
            raise AppletError(f"{target}: helper escapes target rootfs")
        return {"entry": target, "target": str(current), "via_symlinks": hops > 0,
                "executable": True}


def inspect_applets(root: Path, busybox_config: Path | None = None) -> dict:
    if not root.is_dir():
        raise AppletError("target rootfs tree not present")
    helpers = [resolve_in_rootfs(root, path) for path in AP_HELPERS]
    config_verified = False
    if busybox_config is not None:
        # Check BitBake's *effective*, post-merge BusyBox .config; a distro
        # fragment or upstream defconfig alone cannot establish installed
        # applets or IPv6 support on the actual target build.
        if not busybox_config.is_file():
            raise AppletError("effective target BusyBox .config missing")
        lines = set(busybox_config.read_text().splitlines())
        for key in REQUIRED_BUSYBOX_CONFIG:
            if f"{key}=y" not in lines:
                raise AppletError(f"effective BusyBox config lacks {key}=y")
        config_verified = True
    return {"inspection": "target rootfs helper paths and optional effective BusyBox config",
            "helpers": helpers, "effective_busybox_config_verified": config_verified,
            "not_hardware_tested": True, "command_semantics_verified": False,
            "daemon_startup_verified": False}


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--rootfs", type=Path, required=True)
    p.add_argument("--busybox-config", type=Path,
                   help="effective generated target BusyBox .config, not recipe defconfig")
    p.add_argument("--report", type=Path, required=True)
    args = p.parse_args()
    try:
        report = inspect_applets(args.rootfs, busybox_config=args.busybox_config)
    except (AppletError, OSError) as exc:
        print(f"V851SE rootfs AP helpers FAILED: {exc}", file=sys.stderr)
        return 1
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, sort_keys=True, indent=2) + "\n")
    print(f"Checked {len(report['helpers'])} AP helper paths; command behavior not tested")
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
