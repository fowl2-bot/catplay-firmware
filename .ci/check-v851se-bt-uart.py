#!/usr/bin/env python3
"""Offline V851SE Yunlian Bluetooth UART baud, console, and provenance checker.

Performs static source-level cross-checks only. Never boots hardware, loads
drivers, reads private stock FDTs, or claims runtime behavior:

* Host Bluetooth HCI UART speed & flow control: parsed from the ``aic,aic-bt``
  serdev child node (``max-speed`` / ``speed`` / ``uart-has-rtscts``) and the
  kernel ``0002-bluetooth-add-basic-HCI-driver-for-AIC8800.patch`` driver
  (default 1500000 bps).
* Controller chip UART baud & flow control: parsed from ``c2a,uart_baud`` (and
  ``c2a,uart_flowctrl``) on the enabled SDIO host controller node (``&mmc1`` /
  ``mmc@4021000``) read by ``ax1800.patch``, kept distinct from misplaced
  properties on other nodes and from vendor-driver fallback defaults.
* Driver revision provenance: distinguishes an explicitly verified vendor
  driver tree matching ``aic8800_git.bb`` ``SRCREV`` from an unverified audit
  copy hint, a mismatched revision, or an unresolved offline ``SRCREV``.
* Boot console & serial aliases: cross-checks ``C2A_APPEND``/``C2A_BOOTARGS``,
  ``chosen`` (``bootargs`` and ``stdout-path``), ``aliases`` (``serial*``),
  enabled 8250 UARTs across DTSI + board DTS, and ``CONFIG_SERIAL_8250_CONSOLE``
  to flag source-level BT UART console conflicts without claiming live
  attachment or radio failure.
"""
from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass, field
import json
from pathlib import Path
import re
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[1]

DEFAULT_BOARD_DTS = ROOT / "meta-sunxi/recipes-kernel/v851s3-dtb/files/v851se-yunlian.dts"
DEFAULT_BASE_DTSI = (
    ROOT / "meta-sunxi/recipes-kernel/linux-sunxi/files/arch/arm/boot/dts/allwinner/sun8i-v853.dtsi"
)
DEFAULT_MACHINE_CONF = ROOT / "meta-sunxi/conf/machine/v851se-yunlian.conf"
DEFAULT_DEFCONFIG = ROOT / "meta-sunxi/recipes-kernel/linux-sunxi/files/v851s_defconfig"
DEFAULT_HCI_PATCH = (
    ROOT
    / "meta-sunxi/recipes-kernel/linux-sunxi/files/drivers/bluetooth/"
    "0002-bluetooth-add-basic-HCI-driver-for-AIC8800.patch"
)
DEFAULT_AIC_RECIPE = ROOT / "meta-carplay/recipes-radio/drivers/aic8800_git.bb"
DEFAULT_AX1800_PATCH = ROOT / "meta-carplay/recipes-radio/drivers/aic8800/ax1800.patch"

STATUS_PASS = "PASS_SOURCE_CONSISTENT_NOT_RUNTIME_PROVED"
STATUS_FAIL = "FAIL_SOURCE_BT_UART_INCONSISTENT_OR_UNPROVED"

RUNTIME_NON_CLAIM = (
    "Static source-evidence check only: does not prove runtime boot, live "
    "console attachment, or Bluetooth radio/HCI failure."
)

PROVENANCE_UNRESOLVED = "unresolved_offline"
PROVENANCE_AUDIT_HINT = "unverified_audit_fallback"
PROVENANCE_VERIFIED_SRCREV = "verified_srcrev"
PROVENANCE_SRCREV_MISMATCH = "srcrev_mismatch"

VALID_PROVENANCE_MODES = (
    PROVENANCE_UNRESOLVED,
    PROVENANCE_AUDIT_HINT,
    PROVENANCE_VERIFIED_SRCREV,
    PROVENANCE_SRCREV_MISMATCH,
)

UART_COMPATIBLE_TOKENS = ("dw-apb-uart", "ns16550", "serial")


@dataclass(frozen=True)
class Finding:
    code: str
    severity: str  # "error" or "note"
    category: str  # "host" | "controller" | "baud" | "console" | "provenance" | "flowctrl"
    message: str


@dataclass(frozen=True)
class VendorDriverEvidence:
    """Optional offline evidence about the external pinned aic8800 source."""

    provenance: str = PROVENANCE_UNRESOLVED
    revision: str | None = None
    header_text: str | None = None
    fallback_baud: int | None = None
    source_note: str | None = None


@dataclass(frozen=True)
class CheckInputs:
    board_dts: str
    base_dtsi: str
    machine_conf: str
    defconfig: str
    hci_patch: str
    aic_recipe: str
    ax1800_patch: str
    vendor_evidence: VendorDriverEvidence = field(default_factory=VendorDriverEvidence)
    allow_verified_fallback: bool = False


@dataclass
class DtsNode:
    name: str
    path: str
    label: str | None = None
    properties: dict[str, str] = field(default_factory=dict)
    children: dict[str, "DtsNode"] = field(default_factory=dict)

    def effective_status(self) -> str:
        raw = self.properties.get("status")
        if raw is None:
            return "okay"
        parsed = _parse_dts_strings(raw)
        return parsed[0] if parsed else "okay"

    def is_enabled(self) -> bool:
        return self.effective_status() in ("okay", "ok")


# ---------------------------------------------------------------------------
# Minimal comment-stripping, brace-balanced DTS parser (stdlib only)
# ---------------------------------------------------------------------------


def _strip_c_comments(text: str) -> str:
    """Remove /* ... */ and // ... comments while preserving string literals."""
    out: list[str] = []
    i = 0
    n = len(text)
    in_str = False
    while i < n:
        ch = text[i]
        if in_str:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if ch == '"':
                in_str = False
            i += 1
            continue
        if ch == '"':
            in_str = True
            out.append(ch)
            i += 1
        elif ch == "/" and i + 1 < n and text[i + 1] == "*":
            end = text.find("*/", i + 2)
            if end == -1:
                break
            out.append(" ")
            i = end + 2
        elif ch == "/" and i + 1 < n and text[i + 1] == "/":
            end = text.find("\n", i + 2)
            if end == -1:
                break
            out.append("\n")
            i = end + 1
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def _strip_preprocessor_lines(text: str) -> str:
    """Drop C preprocessor directive lines (e.g. #include, #ifdef, #endif)."""
    lines = []
    for line in text.splitlines():
        if line.lstrip().startswith("#"):
            lines.append("")
        else:
            lines.append(line)
    return "\n".join(lines)


def _parse_dts_strings(raw: str) -> list[str]:
    return re.findall(r'"([^"]*)"', raw)


def _parse_dts_u32_first(raw: str | None) -> int | None:
    if raw is None:
        return None
    m = re.search(r"<\s*(0x[0-9a-fA-F]+|\d+)\b", raw)
    if not m:
        return None
    return int(m.group(1), 0)


def _parse_dts_ref(raw: str | None) -> str | None:
    if raw is None:
        return None
    m = re.search(r"&([A-Za-z_][A-Za-z0-9_]*)", raw)
    return m.group(1) if m else None


def _parse_block_body(
    body: str,
    node: DtsNode,
    labels: dict[str, DtsNode],
) -> None:
    """Parse statements inside a DTS node body into node.properties/children."""
    i = 0
    n = len(body)
    while i < n:
        while i < n and body[i] in " \t\r\n;":
            i += 1
        if i >= n:
            break
        # Find next unquoted ';' or '{'
        start = i
        in_str = False
        delim = ""
        while i < n:
            ch = body[i]
            if in_str:
                if ch == "\\" and i + 1 < n:
                    i += 2
                    continue
                if ch == '"':
                    in_str = False
                i += 1
                continue
            if ch == '"':
                in_str = True
                i += 1
                continue
            if ch in ";{":
                delim = ch
                break
            i += 1
        header = body[start:i].strip()
        if not delim:
            break
        if delim == ";":
            i += 1
            if not header or header.startswith("/"):
                continue
            if "=" in header:
                key, val = header.split("=", 1)
                node.properties[key.strip()] = val.strip()
            else:
                node.properties[header.strip()] = ""
        else:
            # Find matching '}'
            depth = 1
            body_start = i + 1
            i += 1
            in_str = False
            while i < n and depth > 0:
                ch = body[i]
                if in_str:
                    if ch == "\\" and i + 1 < n:
                        i += 2
                        continue
                    if ch == '"':
                        in_str = False
                    i += 1
                    continue
                if ch == '"':
                    in_str = True
                elif ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                i += 1
            sub_body = body[body_start : i - 1]
            # Optional trailing ';'
            while i < n and body[i] in " \t\r\n":
                i += 1
            if i < n and body[i] == ";":
                i += 1

            child_label: str | None = None
            child_name = header
            if ":" in header:
                parts = [p.strip() for p in header.split(":")]
                child_label = parts[0]
                child_name = parts[-1]
            child_path = (
                f"/{child_name}" if node.path == "/" else f"{node.path}/{child_name}"
            )
            child = node.children.get(child_name)
            if child is None:
                child = DtsNode(name=child_name, path=child_path, label=child_label)
                node.children[child_name] = child
            elif child_label and not child.label:
                child.label = child_label
            if child_label:
                labels[child_label] = child
            _parse_block_body(sub_body, child, labels)


def parse_dts_tree(base_dtsi: str, board_dts: str) -> tuple[DtsNode, dict[str, DtsNode]]:
    """Parse base DTSI and apply board DTS root and &label overlays."""
    root = DtsNode(name="/", path="/")
    labels: dict[str, DtsNode] = {}

    for text in (base_dtsi, board_dts):
        cleaned = _strip_preprocessor_lines(_strip_c_comments(text))
        i = 0
        n = len(cleaned)
        while i < n:
            while i < n and cleaned[i] in " \t\r\n;":
                i += 1
            if i >= n:
                break
            start = i
            in_str = False
            delim = ""
            while i < n:
                ch = cleaned[i]
                if in_str:
                    if ch == "\\" and i + 1 < n:
                        i += 2
                        continue
                    if ch == '"':
                        in_str = False
                    i += 1
                    continue
                if ch == '"':
                    in_str = True
                    i += 1
                    continue
                if ch in ";{":
                    delim = ch
                    break
                i += 1
            header = cleaned[start:i].strip()
            if not delim:
                break
            if delim == ";":
                i += 1
                continue
            depth = 1
            body_start = i + 1
            i += 1
            in_str = False
            while i < n and depth > 0:
                ch = cleaned[i]
                if in_str:
                    if ch == "\\" and i + 1 < n:
                        i += 2
                        continue
                    if ch == '"':
                        in_str = False
                    i += 1
                    continue
                if ch == '"':
                    in_str = True
                elif ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                i += 1
            sub_body = cleaned[body_start : i - 1]
            if header == "/":
                _parse_block_body(sub_body, root, labels)
            elif header.startswith("&"):
                ref = header[1:].strip()
                target = labels.get(ref)
                if target is None:
                    # Preserve overlay even if label was not in base DTSI
                    target = DtsNode(name=ref, path=f"/&{ref}", label=ref)
                    root.children[f"&{ref}"] = target
                    labels[ref] = target
                _parse_block_body(sub_body, target, labels)
    return root, labels


def _walk_nodes(node: DtsNode, parent: DtsNode | None = None):
    yield node, parent
    for child in node.children.values():
        yield from _walk_nodes(child, node)


# ---------------------------------------------------------------------------
# Source extractors (patches, recipe, machine conf, defconfig, vendor header)
# ---------------------------------------------------------------------------


def _added_lines(patch_text: str) -> str:
    return "\n".join(
        line[1:]
        for line in patch_text.splitlines()
        if line.startswith("+") and not line.startswith("+++")
    )


def parse_hci_aic_patch(patch_text: str) -> dict[str, Any]:
    added = _added_lines(patch_text)
    default_match = re.search(r"\bu32\s+speed\s*=\s*(0x[0-9a-fA-F]+|\d+)\s*;", added)
    reads_max_speed = bool(
        re.search(r'of_property_read_u32\s*\(\s*np\s*,\s*"max-speed"\s*,\s*&speed\s*\)', added)
    )
    reads_speed = bool(
        re.search(r'of_property_read_u32\s*\(\s*np\s*,\s*"speed"\s*,\s*&speed\s*\)', added)
    )
    sets_speeds = bool(re.search(r"hci_uart_set_speeds\s*\(\s*hu\s*,\s*speed\s*,\s*speed\s*\)", added))
    compat_match = re.search(r'\.compatible\s*=\s*"([^"]+)"', added)
    reads_flowctrl_np = bool(
        re.search(r'of_property_read_bool\s*\(\s*np\s*,\s*"uart-has-rtscts"\s*\)', added)
    )
    reads_flowctrl_parent = bool(
        re.search(r'of_property_read_bool\s*\(\s*parent_np\s*,\s*"uart-has-rtscts"\s*\)', added)
    )
    reads_flow_control_prop = bool(
        re.search(r'of_property_read_bool\s*\(\s*np\s*,\s*"flow-control"\s*\)', added)
    )
    return {
        "compatible": compat_match.group(1) if compat_match else None,
        "default_speed": int(default_match.group(1), 0) if default_match else None,
        "reads_max_speed_on_child": reads_max_speed,
        "reads_speed_override_on_child": reads_speed,
        "sets_hci_uart_speeds": sets_speeds,
        "reads_flowctrl_on_child": reads_flowctrl_np or reads_flow_control_prop,
        "reads_flowctrl_on_parent": reads_flowctrl_parent,
    }


def parse_aic_recipe(recipe_text: str) -> dict[str, Any]:
    srcrev_m = re.search(r'^SRCREV\s*=\s*"([^"]+)"', recipe_text, re.M)
    src_m = re.search(r'^AIC_SRC\s*=\s*"([^"]+)"', recipe_text, re.M)
    applies_ax1800 = "file://ax1800.patch" in recipe_text
    return {
        "srcrev": srcrev_m.group(1) if srcrev_m else None,
        "aic_src": src_m.group(1) if src_m else None,
        "applies_ax1800_patch": applies_ax1800,
    }


def parse_ax1800_patch(patch_text: str) -> dict[str, Any]:
    added = _added_lines(patch_text)
    reads_sdio_host_parent = bool(
        re.search(r"host->parent->of_node", added)
    )
    reads_uart_baud = bool(
        re.search(r'of_property_read_u32\s*\(\s*np\s*,\s*"c2a,uart_baud"\s*,', added)
        and re.search(r"aicbt_info\[[^\]]+\]\.uart_baud\s*=", added)
    )
    reads_uart_flowctrl = bool(
        re.search(r'of_property_read_u32\s*\(\s*np\s*,\s*"c2a,uart_flowctrl"\s*,', added)
        and re.search(r"aicbt_info\[[^\]]+\]\.uart_flowctrl\s*=", added)
    )
    return {
        "reads_sdio_host_parent_of_node": reads_sdio_host_parent,
        "reads_c2a_uart_baud": reads_uart_baud,
        "reads_c2a_uart_flowctrl": reads_uart_flowctrl,
    }


_C_INT_LITERAL_RE = re.compile(r"(?:0[xX][0-9a-fA-F]+|\d+)[uUlL]*")
_C_IDENTIFIER_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def _resolve_constant_token(
    token: str,
    macros: dict[str, str],
    enum_members: dict[str, int | None],
    seen: set[str] | None = None,
) -> int | None:
    """Resolve one C constant token through #define and enum chains.

    Only integer literals and single-identifier references are followed;
    expressions, unknown names and cycles stay unresolved (fail closed).
    """
    seen = set() if seen is None else seen
    tok = token.strip("() \t")
    if _C_INT_LITERAL_RE.fullmatch(tok):
        return int(tok.rstrip("uUlL"), 0)
    if not _C_IDENTIFIER_RE.fullmatch(tok) or tok in seen:
        return None
    seen.add(tok)
    if tok in macros:
        return _resolve_constant_token(macros[tok], macros, enum_members, seen)
    if tok in enum_members:
        return enum_members[tok]
    return None


def _parse_enum_members(
    cleaned: str, macros: dict[str, str]
) -> dict[str, int | None]:
    """Collect C enum member values, including implicit increments.

    Explicit initializers resolve only through literals or known constants;
    anything else (arithmetic, unknown names) is recorded as unresolved so
    callers fail closed. Conflicting duplicate members are unresolved too.
    """
    members: dict[str, int | None] = {}
    for enum_match in re.finditer(r"\benum\b[^{;]*\{([^}]*)\}", cleaned, re.S):
        next_value: int | None = 0
        for raw_item in enum_match.group(1).split(","):
            item = raw_item.strip()
            if not item or item.startswith("#"):
                continue
            name, sep, expr = item.partition("=")
            name = name.strip()
            if not _C_IDENTIFIER_RE.fullmatch(name):
                next_value = None
                continue
            value = (
                _resolve_constant_token(expr, macros, members)
                if sep
                else next_value
            )
            if name in members and members[name] != value:
                members[name] = None
            else:
                members[name] = value
            next_value = value + 1 if value is not None else None
    return members


def parse_vendor_header_default_baud(header_text: str) -> int | None:
    """Resolve #define AICBT_UART_BAUD_DEFAULT via macro or enum indirection."""
    cleaned = _strip_c_comments(header_text)
    macros: dict[str, str] = {}
    for m in re.finditer(r"^\s*#\s*define\s+(AICBT_UART_BAUD_[A-Za-z0-9_]+)\s+([^\r\n]+)", cleaned, re.M):
        macros[m.group(1)] = m.group(2).strip()
    enum_members = _parse_enum_members(cleaned, macros)
    return _resolve_constant_token("AICBT_UART_BAUD_DEFAULT", macros, enum_members)


def parse_machine_bootargs(machine_conf: str) -> dict[str, Any]:
    """Parse C2A_APPEND and C2A_BOOTARGS (including :append lines) from machine conf."""
    c2a_append: str | None = None
    c2a_bootargs: str | None = None
    for raw_line in machine_conf.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        m_assign = re.match(r'^C2A_APPEND\s*=\s*"([^"]*)"$', line)
        if m_assign:
            c2a_append = m_assign.group(1)
            continue
        m_app = re.match(r'^C2A_APPEND:append\s*=\s*"([^"]*)"$', line)
        if m_app:
            c2a_append = (c2a_append or "") + m_app.group(1)
            continue
        m_ba = re.match(r'^C2A_BOOTARGS\s*=\s*"([^"]*)"$', line)
        if m_ba:
            c2a_bootargs = m_ba.group(1)
            continue
        m_ba_app = re.match(r'^C2A_BOOTARGS:append\s*=\s*"([^"]*)"$', line)
        if m_ba_app:
            c2a_bootargs = (c2a_bootargs or "") + m_ba_app.group(1)
            continue

    expanded: str | None = c2a_bootargs
    if expanded is not None and "${C2A_APPEND}" in expanded:
        if c2a_append is not None:
            expanded = expanded.replace("${C2A_APPEND}", c2a_append)
    return {
        "c2a_append": c2a_append,
        "c2a_bootargs_raw": c2a_bootargs,
        "c2a_bootargs_expanded": expanded.strip() if expanded is not None else None,
    }


def parse_defconfig_flags(defconfig_text: str) -> dict[str, str | None]:
    flags: dict[str, str | None] = {
        "CONFIG_BT_HCIUART_AIC": None,
        "CONFIG_SERIAL_DEV_BUS": None,
        "CONFIG_SERIAL_8250": None,
        "CONFIG_SERIAL_8250_CONSOLE": None,
    }
    for line in defconfig_text.splitlines():
        s = line.strip()
        for key in flags:
            if s.startswith(f"{key}="):
                flags[key] = s.split("=", 1)[1].strip()
            elif s == f"# {key} is not set":
                flags[key] = "n"
    return flags


# ---------------------------------------------------------------------------
# Core evaluation
# ---------------------------------------------------------------------------


def _is_uart_node(node: DtsNode) -> bool:
    compat = node.properties.get("compatible", "")
    if any(tok in compat for tok in UART_COMPATIBLE_TOKENS):
        return True
    if node.name.startswith("serial@"):
        return True
    return False


def _is_mmc_node(node: DtsNode) -> bool:
    compat = node.properties.get("compatible", "")
    return "mmc" in compat or node.name.startswith("mmc@") or (node.label or "").startswith("mmc")


def _is_sdio_wifi_host(node: DtsNode) -> bool:
    if not _is_mmc_node(node) or not node.is_enabled():
        return False
    if "no-sdio" in node.properties:
        return False
    return any(
        prop in node.properties
        for prop in ("cap-sdio-irq", "mmc-pwrseq", "vmmc-supply", "c2a,uart_baud")
    )


def _node_display(node: DtsNode) -> str:
    return f"&{node.label} ({node.path})" if node.label else node.path


def evaluate(inputs: CheckInputs) -> dict[str, Any]:
    findings: list[Finding] = []

    root, labels = parse_dts_tree(inputs.base_dtsi, inputs.board_dts)
    hci_info = parse_hci_aic_patch(inputs.hci_patch)
    recipe_info = parse_aic_recipe(inputs.aic_recipe)
    ax1800_info = parse_ax1800_patch(inputs.ax1800_patch)
    bootargs_conf = parse_machine_bootargs(inputs.machine_conf)
    defconfig = parse_defconfig_flags(inputs.defconfig)

    # 1. Host Bluetooth HCI UART
    bt_node: DtsNode | None = None
    bt_uart: DtsNode | None = None
    for node, parent in _walk_nodes(root):
        compats = _parse_dts_strings(node.properties.get("compatible", ""))
        if "aic,aic-bt" in compats:
            bt_node = node
            bt_uart = parent
            break

    host_max_speed: int | None = None
    host_speed_override: int | None = None
    host_effective_baud: int | None = None
    host_baud_source: str = "missing"
    host_flow_control: bool | None = None
    wrong_host_speed_nodes: list[str] = []

    if defconfig.get("CONFIG_BT_HCIUART_AIC") != "y":
        findings.append(
            Finding(
                code="HOST_HCI_AIC_DISABLED",
                severity="error",
                category="host",
                message="CONFIG_BT_HCIUART_AIC is not enabled (=y) in kernel defconfig.",
            )
        )
    if defconfig.get("CONFIG_SERIAL_DEV_BUS") != "y":
        findings.append(
            Finding(
                code="HOST_SERDEV_DISABLED",
                severity="error",
                category="host",
                message="CONFIG_SERIAL_DEV_BUS is not enabled (=y) in kernel defconfig.",
            )
        )

    if bt_node is None or bt_uart is None:
        findings.append(
            Finding(
                code="HOST_BT_NODE_MISSING",
                severity="error",
                category="host",
                message='No DT child node with compatible = "aic,aic-bt" was found under a UART.',
            )
        )
    else:
        if not bt_uart.is_enabled():
            findings.append(
                Finding(
                    code="HOST_BT_UART_DISABLED",
                    severity="error",
                    category="host",
                    message=f"Parent UART {_node_display(bt_uart)} for aic,aic-bt is disabled.",
                )
            )
        if not bt_node.is_enabled():
            findings.append(
                Finding(
                    code="HOST_BT_NODE_DISABLED",
                    severity="error",
                    category="host",
                    message=f"Bluetooth node {_node_display(bt_node)} is disabled.",
                )
            )

        # Check wrong-node max-speed / speed placed on parent UART instead of aic,aic-bt child
        if "max-speed" in bt_uart.properties or "speed" in bt_uart.properties:
            wrong_host_speed_nodes.append(_node_display(bt_uart))
            findings.append(
                Finding(
                    code="HOST_SPEED_WRONG_NODE",
                    severity="error",
                    category="host",
                    message=(
                        f"Host BT UART speed property placed on parent {_node_display(bt_uart)} "
                        f"instead of child {_node_display(bt_node)}; hci_aic_serdev_probe reads "
                        "max-speed/speed from serdev->dev.of_node."
                    ),
                )
            )

        host_max_speed = _parse_dts_u32_first(bt_node.properties.get("max-speed"))
        host_speed_override = _parse_dts_u32_first(bt_node.properties.get("speed"))
        if host_speed_override is not None and hci_info["reads_speed_override_on_child"]:
            host_effective_baud = host_speed_override
            host_baud_source = "explicit_dt:speed"
        elif host_max_speed is not None and hci_info["reads_max_speed_on_child"]:
            host_effective_baud = host_max_speed
            host_baud_source = "explicit_dt:max-speed"
        elif hci_info["default_speed"] is not None:
            host_effective_baud = hci_info["default_speed"]
            host_baud_source = "hci_aic_driver_default"
        else:
            findings.append(
                Finding(
                    code="HOST_SPEED_UNRESOLVED",
                    severity="error",
                    category="host",
                    message="Could not determine host HCI UART baud from DT or hci_aic patch.",
                )
            )

        host_flow_control = (
            ("flow-control" in bt_node.properties)
            or ("uart-has-rtscts" in bt_node.properties)
            or ("uart-has-rtscts" in bt_uart.properties)
        )

    # 2. Controller chip UART programming (ax1800.patch + SDIO host node + provenance)
    if not recipe_info["applies_ax1800_patch"]:
        findings.append(
            Finding(
                code="CONTROLLER_AX1800_PATCH_NOT_IN_RECIPE",
                severity="error",
                category="controller",
                message="aic8800_git.bb does not include file://ax1800.patch in SRC_URI.",
            )
        )
    if not (ax1800_info["reads_sdio_host_parent_of_node"] and ax1800_info["reads_c2a_uart_baud"]):
        findings.append(
            Finding(
                code="CONTROLLER_PATCH_MISSING_BAUD_READER",
                severity="error",
                category="controller",
                message=(
                    "ax1800.patch does not read c2a,uart_baud from SDIO host parent "
                    "(host->parent->of_node) into aicbt_info[chipid].uart_baud."
                ),
            )
        )
    if not ax1800_info["reads_c2a_uart_flowctrl"]:
        findings.append(
            Finding(
                code="CONTROLLER_FLOWCTRL_PATCH_MISSING_READER",
                severity="error",
                category="flowctrl",
                message=(
                    "ax1800.patch does not read c2a,uart_flowctrl from SDIO host parent "
                    "(host->parent->of_node) into aicbt_info[chipid].uart_flowctrl; "
                    "controller flow-control falls back to the vendor driver default."
                ),
            )
        )

    sdio_hosts = [node for node, _ in _walk_nodes(root) if _is_sdio_wifi_host(node)]
    sdio_host: DtsNode | None = None
    for candidate in sdio_hosts:
        if candidate.label == "mmc1" or candidate.name == "mmc@4021000":
            sdio_host = candidate
            break
    if sdio_host is None and sdio_hosts:
        sdio_host = sdio_hosts[0]

    if sdio_host is None:
        findings.append(
            Finding(
                code="CONTROLLER_SDIO_HOST_MISSING",
                severity="error",
                category="controller",
                message="No enabled SDIO Wi-Fi/BT host MMC node (e.g. &mmc1) found in DT.",
            )
        )

    # Scan ALL DT nodes for misplaced c2a,uart_baud or c2a,uart_flowctrl
    wrong_controller_baud_nodes: list[str] = []
    wrong_controller_flowctrl_nodes: list[str] = []
    for node, _ in _walk_nodes(root):
        if "c2a,uart_baud" in node.properties and node is not sdio_host:
            wrong_controller_baud_nodes.append(_node_display(node))
            findings.append(
                Finding(
                    code="CONTROLLER_BAUD_WRONG_NODE",
                    severity="error",
                    category="controller",
                    message=(
                        f"c2a,uart_baud is placed on {_node_display(node)}, but ax1800.patch "
                        f"reads it from the SDIO host node "
                        f"{_node_display(sdio_host) if sdio_host else '(missing SDIO host)'}."
                    ),
                )
            )
        if "c2a,uart_flowctrl" in node.properties and node is not sdio_host:
            wrong_controller_flowctrl_nodes.append(_node_display(node))
            findings.append(
                Finding(
                    code="CONTROLLER_FLOWCTRL_WRONG_NODE",
                    severity="error",
                    category="flowctrl",
                    message=(
                        f"c2a,uart_flowctrl is placed on {_node_display(node)} instead of "
                        f"the SDIO host node "
                        f"{_node_display(sdio_host) if sdio_host else '(missing SDIO host)'}."
                    ),
                )
            )

    dt_controller_baud: int | None = (
        _parse_dts_u32_first(sdio_host.properties.get("c2a,uart_baud")) if sdio_host else None
    )
    dt_controller_flowctrl: int | None = (
        _parse_dts_u32_first(sdio_host.properties.get("c2a,uart_flowctrl")) if sdio_host else None
    )

    # 3. Vendor driver revision provenance & known fallback resolution
    ev = inputs.vendor_evidence
    pinned_srcrev = recipe_info["srcrev"]
    provenance = ev.provenance
    parsed_header_default: int | None = (
        parse_vendor_header_default_baud(ev.header_text) if ev.header_text else None
    )
    known_fallback_baud: int | None = (
        parsed_header_default if parsed_header_default is not None else ev.fallback_baud
    )

    if provenance not in VALID_PROVENANCE_MODES:
        findings.append(
            Finding(
                code="DRIVER_PROVENANCE_INVALID",
                severity="error",
                category="provenance",
                message=f"Unknown vendor provenance mode: {provenance!r}.",
            )
        )
    elif provenance == PROVENANCE_VERIFIED_SRCREV:
        if not pinned_srcrev or ev.revision != pinned_srcrev:
            provenance = PROVENANCE_SRCREV_MISMATCH
            findings.append(
                Finding(
                    code="DRIVER_PROVENANCE_SRCREV_MISMATCH",
                    severity="error",
                    category="provenance",
                    message=(
                        f"Supplied vendor revision {ev.revision!r} does not match "
                        f"aic8800_git.bb pinned SRCREV {pinned_srcrev!r}."
                    ),
                )
            )
        elif parsed_header_default is None:
            findings.append(
                Finding(
                    code="DRIVER_PROVENANCE_HEADER_DEFAULT_MISSING",
                    severity="error",
                    category="provenance",
                    message=(
                        "Verified SRCREV vendor header did not resolve "
                        "AICBT_UART_BAUD_DEFAULT."
                    ),
                )
            )
    elif provenance == PROVENANCE_SRCREV_MISMATCH:
        findings.append(
            Finding(
                code="DRIVER_PROVENANCE_SRCREV_MISMATCH",
                severity="error",
                category="provenance",
                message=(
                    f"Vendor driver revision {ev.revision!r} does not match "
                    f"aic8800_git.bb pinned SRCREV {pinned_srcrev!r}."
                ),
            )
        )
    elif provenance == PROVENANCE_AUDIT_HINT:
        findings.append(
            Finding(
                code="DRIVER_PROVENANCE_UNVERIFIED_AUDIT_HINT",
                severity="error",
                category="provenance",
                message=(
                    f"Vendor driver default ({known_fallback_baud} bps) is only an "
                    f"unverified audit hint; pinned SRCREV {pinned_srcrev!r} is not "
                    "verified offline."
                ),
            )
        )
    else:  # PROVENANCE_UNRESOLVED
        findings.append(
            Finding(
                code="DRIVER_PROVENANCE_UNRESOLVED",
                severity="error",
                category="provenance",
                message=(
                    f"Pinned aic8800 driver SRCREV {pinned_srcrev!r} is not present "
                    "offline; cannot verify driver default or patch-table consumption "
                    "against the exact pinned revision."
                ),
            )
        )

    # Resolve controller effective baud (keeping explicit DT distinct from fallback)
    controller_effective_baud: int | None = None
    controller_baud_source: str = "unresolved"
    if dt_controller_baud is not None and ax1800_info["reads_c2a_uart_baud"]:
        controller_effective_baud = dt_controller_baud
        controller_baud_source = "explicit_dt:c2a,uart_baud"
    else:
        if sdio_host is not None:
            if not (
                inputs.allow_verified_fallback
                and provenance == PROVENANCE_VERIFIED_SRCREV
                and known_fallback_baud is not None
            ):
                findings.append(
                    Finding(
                        code="CONTROLLER_BAUD_MISSING_ON_SDIO_HOST",
                        severity="error",
                        category="controller",
                        message=(
                            f"SDIO host node {_node_display(sdio_host)} omits c2a,uart_baud; "
                            "controller falls back to the vendor driver default."
                        ),
                    )
                )
        if known_fallback_baud is not None:
            controller_effective_baud = known_fallback_baud
            controller_baud_source = (
                "verified_srcrev_fallback"
                if provenance == PROVENANCE_VERIFIED_SRCREV
                else "unverified_audit_fallback"
            )
        else:
            controller_effective_baud = None
            controller_baud_source = "unresolved_fallback"
            findings.append(
                Finding(
                    code="CONTROLLER_BAUD_UNRESOLVED",
                    severity="error",
                    category="baud",
                    message=(
                        "Controller UART baud is unresolved: c2a,uart_baud is absent on "
                        "the SDIO host node and pinned SRCREV default is unavailable offline."
                    ),
                )
            )

    # 4. Host vs controller baud comparison (and flow control comparison)
    baud_match: bool | None = None
    if host_effective_baud is not None and controller_effective_baud is not None:
        baud_match = host_effective_baud == controller_effective_baud
        if not baud_match:
            findings.append(
                Finding(
                    code="BAUD_MISMATCH",
                    severity="error",
                    category="baud",
                    message=(
                        f"Source-level BT UART baud mismatch: host={host_effective_baud} bps "
                        f"({host_baud_source}) vs controller={controller_effective_baud} bps "
                        f"({controller_baud_source})."
                    ),
                )
            )

    flowctrl_match: bool | None = None
    if dt_controller_flowctrl is None:
        # Fail closed like baud: ax1800.patch assigns uart_flowctrl only when
        # the c2a,uart_flowctrl DT read succeeds, so absence on the SDIO host
        # falls back to the unverified vendor driver default. Absence must
        # not be treated as consistent merely because there is nothing to
        # compare against the host side.
        flowctrl_match = False
        if sdio_host is not None:
            findings.append(
                Finding(
                    code="CONTROLLER_FLOWCTRL_MISSING_ON_SDIO_HOST",
                    severity="error",
                    category="flowctrl",
                    message=(
                        f"SDIO host node {_node_display(sdio_host)} omits c2a,uart_flowctrl; "
                        "controller falls back to the vendor driver default, so "
                        "host/controller flow-control consistency is unproved."
                    ),
                )
            )
    elif not ax1800_info["reads_c2a_uart_flowctrl"]:
        # DT value is present but the patch never consumes it (reader finding
        # emitted above); the vendor default applies instead.
        flowctrl_match = False
    elif host_flow_control is None:
        flowctrl_match = False
    else:
        ctrl_fc_bool = dt_controller_flowctrl != 0
        flowctrl_match = host_flow_control == ctrl_fc_bool
        if not flowctrl_match:
            findings.append(
                Finding(
                    code="FLOWCTRL_MISMATCH",
                    severity="error",
                    category="flowctrl",
                    message=(
                        f"Source-level BT UART flow-control mismatch: host RTS/CTS="
                        f"{host_flow_control} vs controller c2a,uart_flowctrl={dt_controller_flowctrl}."
                    ),
                )
            )

    # 5. Boot console, chosen, aliases, and enabled UARTs
    aliases_node = root.children.get("aliases")
    serial_aliases: dict[str, dict[str, Any]] = {}
    if aliases_node is not None:
        for prop_key, prop_val in sorted(aliases_node.properties.items()):
            if not re.fullmatch(r"serial\d+", prop_key):
                continue
            ref = _parse_dts_ref(prop_val)
            target_node = labels.get(ref) if ref else None
            if target_node is None:
                strs = _parse_dts_strings(prop_val)
                if strs:
                    for n, _ in _walk_nodes(root):
                        if n.path == strs[0]:
                            target_node = n
                            break
            serial_aliases[prop_key] = {
                "raw": prop_val,
                "label": target_node.label if target_node else ref,
                "path": target_node.path if target_node else None,
                "status": target_node.effective_status() if target_node else "unknown",
                "enabled": target_node.is_enabled() if target_node else False,
            }

    uart_nodes = [node for node, _ in _walk_nodes(root) if _is_uart_node(node)]
    enabled_uarts = [node for node in uart_nodes if node.is_enabled()]

    # Source-level Linux 8250 line index model (of_alias_get_id + first free slot)
    alias_by_node_path: dict[str, int] = {}
    used_indices: set[int] = set()
    for alias_name, info in serial_aliases.items():
        if info["enabled"] and info["path"]:
            idx = int(alias_name[len("serial") :])
            alias_by_node_path[info["path"]] = idx
            used_indices.add(idx)

    uart_tty_model: dict[str, str] = {}
    next_free = 0
    for u in enabled_uarts:
        if u.path in alias_by_node_path:
            idx = alias_by_node_path[u.path]
        else:
            while next_free in used_indices:
                next_free += 1
            idx = next_free
            used_indices.add(idx)
        uart_tty_model[u.label or u.path] = f"ttyS{idx}"

    bt_uart_key = (bt_uart.label or bt_uart.path) if bt_uart else None
    bt_tty_candidate = uart_tty_model.get(bt_uart_key) if bt_uart_key else None

    chosen_node = root.children.get("chosen")
    chosen_bootargs_raw = chosen_node.properties.get("bootargs") if chosen_node else None
    chosen_stdout_raw = chosen_node.properties.get("stdout-path") if chosen_node else None
    chosen_stdout = _parse_dts_strings(chosen_stdout_raw)[0] if chosen_stdout_raw else None

    effective_bootargs: str | None = None
    bootargs_source = "absent"
    if chosen_bootargs_raw is not None:
        if chosen_bootargs_raw.strip() == "C2A_BOOTARGS":
            effective_bootargs = bootargs_conf["c2a_bootargs_expanded"]
            bootargs_source = "machine_conf:C2A_BOOTARGS"
        else:
            strs = _parse_dts_strings(chosen_bootargs_raw)
            effective_bootargs = strs[0] if strs else chosen_bootargs_raw.strip()
            bootargs_source = "dts:chosen.bootargs"
    elif bootargs_conf["c2a_bootargs_expanded"] is not None:
        effective_bootargs = bootargs_conf["c2a_bootargs_expanded"]
        bootargs_source = "machine_conf_only"

    console_args: list[str] = []
    if effective_bootargs:
        for tok in effective_bootargs.split():
            if tok.startswith("console="):
                console_args.append(tok.split("=", 1)[1])

    serial_8250_console_y = defconfig.get("CONFIG_SERIAL_8250_CONSOLE") == "y"
    console_mode = "unknown"

    if console_args:
        # Check whether any explicit console= device maps to the BT UART in the source model
        bt_console_hits: list[str] = []
        for carg in console_args:
            dev = carg.split(",", 1)[0]
            if bt_tty_candidate and dev == bt_tty_candidate:
                bt_console_hits.append(carg)
        if bt_console_hits:
            console_mode = "explicit_bt_uart_conflict"
            findings.append(
                Finding(
                    code="CONSOLE_EXPLICIT_BT_UART_CONFLICT",
                    severity="error",
                    category="console",
                    message=(
                        f"Explicit bootargs console={bt_console_hits[0]} targets source-modeled "
                        f"BT UART {bt_tty_candidate} ({_node_display(bt_uart) if bt_uart else '?'}); "
                        f"serial aliases={serial_aliases}."
                    ),
                )
            )
        else:
            console_mode = "explicit_non_bt"

    # chosen.stdout-path is evaluated independently of any explicit
    # console= argument: a stdout-path targeting the BT UART (or a
    # disabled/unresolved UART) is a source-level conflict even when an
    # explicit non-BT console= is also present. This does not infer or
    # claim live console attachment.
    if chosen_stdout:
        target_alias = chosen_stdout.split(":", 1)[0]
        alias_info = serial_aliases.get(target_alias)
        if alias_info is not None:
            if not alias_info["enabled"]:
                console_mode = "stdout_path_disabled_uart"
                findings.append(
                    Finding(
                        code="CONSOLE_STDOUT_PATH_DISABLED_UART",
                        severity="error",
                        category="console",
                        message=(
                            f"chosen.stdout-path={chosen_stdout!r} points to disabled "
                            f"alias {target_alias} ({alias_info['label']})."
                        ),
                    )
                )
            elif bt_uart and alias_info["path"] == bt_uart.path:
                console_mode = "stdout_path_bt_uart_conflict"
                findings.append(
                    Finding(
                        code="CONSOLE_STDOUT_PATH_BT_UART_CONFLICT",
                        severity="error",
                        category="console",
                        message=(
                            f"chosen.stdout-path={chosen_stdout!r} targets BT UART "
                            f"{_node_display(bt_uart)}."
                        ),
                    )
                )
            else:
                if not console_args:
                    console_mode = "explicit_stdout_path_non_bt"
        elif bt_uart and target_alias == bt_uart.path:
            console_mode = "stdout_path_bt_uart_conflict"
            findings.append(
                Finding(
                    code="CONSOLE_STDOUT_PATH_BT_UART_CONFLICT",
                    severity="error",
                    category="console",
                    message=(
                        f"chosen.stdout-path={chosen_stdout!r} directly targets BT UART "
                        f"{_node_display(bt_uart)}."
                    ),
                )
            )
        else:
            console_mode = "stdout_path_unresolved"
            findings.append(
                Finding(
                    code="CONSOLE_STDOUT_PATH_UNRESOLVED",
                    severity="error",
                    category="console",
                    message=f"chosen.stdout-path={chosen_stdout!r} does not resolve to an enabled UART.",
                )
            )
    elif not console_args:
        # No explicit console= and no stdout-path
        if serial_8250_console_y:
            if bt_uart and bt_uart.is_enabled() and len(enabled_uarts) == 1 and enabled_uarts[0] is bt_uart:
                console_mode = "default_8250_only_bt_uart"
                alias_summary = {
                    k: f"{v['label']}({v['status']})" for k, v in serial_aliases.items()
                }
                findings.append(
                    Finding(
                        code="CONSOLE_DEFAULT_BT_UART_CONFLICT_RISK",
                        severity="error",
                        category="console",
                        message=(
                            f"No explicit console= in bootargs ({effective_bootargs!r}) and no "
                            f"stdout-path while CONFIG_SERIAL_8250_CONSOLE=y; only enabled UART "
                            f"is BT UART {_node_display(bt_uart)} (source model: {bt_tty_candidate}; "
                            f"serial aliases={alias_summary}). "
                            "Source-level console collision risk (does not claim live attachment)."
                        ),
                    )
                )
            elif bt_uart and bt_uart.is_enabled():
                # Another UART is enabled, but without explicit console= or stdout-path it is still implicit.
                first_tty_node = next(
                    (k for k, v in uart_tty_model.items() if v == "ttyS0"),
                    None,
                )
                if first_tty_node == bt_uart_key:
                    console_mode = "default_8250_first_is_bt_uart"
                    findings.append(
                        Finding(
                            code="CONSOLE_DEFAULT_BT_UART_CONFLICT_RISK",
                            severity="error",
                            category="console",
                            message=(
                                "No explicit console= while CONFIG_SERIAL_8250_CONSOLE=y and "
                                f"BT UART {_node_display(bt_uart)} maps to ttyS0."
                            ),
                        )
                    )
                else:
                    console_mode = "default_8250_implicit_non_bt"
                    findings.append(
                        Finding(
                            code="CONSOLE_IMPLICIT_DEFAULT",
                            severity="error",
                            category="console",
                            message=(
                                "No explicit console= or stdout-path while "
                                "CONFIG_SERIAL_8250_CONSOLE=y; explicit console selection "
                                "is required to guarantee BT UART isolation."
                            ),
                        )
                    )
            else:
                console_mode = "default_8250_no_bt_uart"
        else:
            console_mode = "no_8250_console_compiled"

    has_errors = any(f.severity == "error" for f in findings)
    return {
        "status": STATUS_FAIL if has_errors else STATUS_PASS,
        "ok": not has_errors,
        "runtime_proved": False,
        "runtime_non_claim": RUNTIME_NON_CLAIM,
        "host": {
            "bt_node": _node_display(bt_node) if bt_node else None,
            "uart_node": _node_display(bt_uart) if bt_uart else None,
            "dt_max_speed": host_max_speed,
            "dt_speed_override": host_speed_override,
            "hci_aic_default_speed": hci_info["default_speed"],
            "effective_baud": host_effective_baud,
            "baud_source": host_baud_source,
            "flow_control": host_flow_control,
            "wrong_speed_nodes": wrong_host_speed_nodes,
            "defconfig_hci_aic": defconfig.get("CONFIG_BT_HCIUART_AIC"),
            "defconfig_serdev": defconfig.get("CONFIG_SERIAL_DEV_BUS"),
        },
        "controller": {
            "sdio_host_node": _node_display(sdio_host) if sdio_host else None,
            "dt_c2a_uart_baud": dt_controller_baud,
            "dt_c2a_uart_flowctrl": dt_controller_flowctrl,
            "known_fallback_baud": known_fallback_baud,
            "effective_baud": controller_effective_baud,
            "baud_source": controller_baud_source,
            "wrong_baud_nodes": wrong_controller_baud_nodes,
            "wrong_flowctrl_nodes": wrong_controller_flowctrl_nodes,
            "ax1800_patch": ax1800_info,
        },
        "comparison": {
            "baud_match": baud_match,
            "flowctrl_match": flowctrl_match,
        },
        "driver_provenance": {
            "recipe_srcrev": pinned_srcrev,
            "recipe_aic_src": recipe_info["aic_src"],
            "applies_ax1800_patch": recipe_info["applies_ax1800_patch"],
            "provenance": provenance,
            "supplied_revision": ev.revision,
            "parsed_header_default_baud": parsed_header_default,
            "source_note": ev.source_note,
        },
        "console": {
            "bootargs_source": bootargs_source,
            "effective_bootargs": effective_bootargs,
            "explicit_console_args": console_args,
            "chosen_stdout_path": chosen_stdout,
            "config_serial_8250_console": defconfig.get("CONFIG_SERIAL_8250_CONSOLE"),
            "serial_aliases": serial_aliases,
            "enabled_uarts": [u.label or u.path for u in enabled_uarts],
            "source_model_uart_ttys": uart_tty_model,
            "source_model_bt_tty_candidate": bt_tty_candidate,
            "console_mode": console_mode,
        },
        "findings": [asdict(f) for f in findings],
    }


def load_repo_inputs(
    *,
    board_dts: Path = DEFAULT_BOARD_DTS,
    base_dtsi: Path = DEFAULT_BASE_DTSI,
    machine_conf: Path = DEFAULT_MACHINE_CONF,
    defconfig: Path = DEFAULT_DEFCONFIG,
    hci_patch: Path = DEFAULT_HCI_PATCH,
    aic_recipe: Path = DEFAULT_AIC_RECIPE,
    ax1800_patch: Path = DEFAULT_AX1800_PATCH,
    vendor_evidence: VendorDriverEvidence | None = None,
    allow_verified_fallback: bool = False,
) -> CheckInputs:
    return CheckInputs(
        board_dts=board_dts.read_text(encoding="utf-8"),
        base_dtsi=base_dtsi.read_text(encoding="utf-8"),
        machine_conf=machine_conf.read_text(encoding="utf-8"),
        defconfig=defconfig.read_text(encoding="utf-8"),
        hci_patch=hci_patch.read_text(encoding="utf-8"),
        aic_recipe=aic_recipe.read_text(encoding="utf-8"),
        ax1800_patch=ax1800_patch.read_text(encoding="utf-8"),
        vendor_evidence=vendor_evidence or VendorDriverEvidence(),
        allow_verified_fallback=allow_verified_fallback,
    )


def format_text_report(result: dict[str, Any]) -> str:
    lines = [
        f"status: {result['status']}",
        f"runtime_proved: {result['runtime_proved']} ({result['runtime_non_claim']})",
        (
            "host: "
            f"uart={result['host']['uart_node']} "
            f"effective_baud={result['host']['effective_baud']} "
            f"source={result['host']['baud_source']} "
            f"flow_control={result['host']['flow_control']}"
        ),
        (
            "controller: "
            f"sdio_host={result['controller']['sdio_host_node']} "
            f"dt_c2a_uart_baud={result['controller']['dt_c2a_uart_baud']} "
            f"dt_c2a_uart_flowctrl={result['controller']['dt_c2a_uart_flowctrl']} "
            f"known_fallback={result['controller']['known_fallback_baud']} "
            f"effective_baud={result['controller']['effective_baud']} "
            f"source={result['controller']['baud_source']}"
        ),
        (
            "provenance: "
            f"mode={result['driver_provenance']['provenance']} "
            f"recipe_srcrev={result['driver_provenance']['recipe_srcrev']} "
            f"supplied_rev={result['driver_provenance']['supplied_revision']}"
        ),
        (
            "console: "
            f"mode={result['console']['console_mode']} "
            f"bootargs={result['console']['effective_bootargs']!r} "
            f"enabled_uarts={result['console']['enabled_uarts']} "
            f"bt_tty_model={result['console']['source_model_bt_tty_candidate']}"
        ),
        f"findings ({len(result['findings'])}):",
    ]
    for finding in result["findings"]:
        lines.append(
            f"  - [{finding['severity']}] {finding['code']} ({finding['category']}): "
            f"{finding['message']}"
        )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Offline V851SE Bluetooth UART baud, console, and driver-provenance "
            "source checker (never proves runtime behavior)."
        )
    )
    parser.add_argument("--board-dts", type=Path, default=DEFAULT_BOARD_DTS)
    parser.add_argument("--base-dtsi", type=Path, default=DEFAULT_BASE_DTSI)
    parser.add_argument("--machine-conf", type=Path, default=DEFAULT_MACHINE_CONF)
    parser.add_argument("--defconfig", type=Path, default=DEFAULT_DEFCONFIG)
    parser.add_argument("--hci-patch", type=Path, default=DEFAULT_HCI_PATCH)
    parser.add_argument("--aic-recipe", type=Path, default=DEFAULT_AIC_RECIPE)
    parser.add_argument("--ax1800-patch", type=Path, default=DEFAULT_AX1800_PATCH)
    parser.add_argument(
        "--vendor-provenance",
        choices=VALID_PROVENANCE_MODES,
        default=PROVENANCE_UNRESOLVED,
        help="Provenance state of external aic8800 vendor driver source.",
    )
    parser.add_argument(
        "--vendor-rev",
        default=None,
        help="Revision SHA of supplied vendor driver header/source.",
    )
    parser.add_argument(
        "--vendor-header",
        type=Path,
        default=None,
        help="Optional path to aic_bsp_driver.h for parsing AICBT_UART_BAUD_DEFAULT.",
    )
    parser.add_argument(
        "--known-fallback-baud",
        type=int,
        default=None,
        help="Optional fallback baud hint (e.g. 1500000) when no header file is given.",
    )
    parser.add_argument(
        "--allow-verified-fallback",
        action="store_true",
        help="Allow omitted c2a,uart_baud only when verified SRCREV fallback matches host.",
    )
    parser.add_argument("--json", action="store_true", help="Emit JSON report.")
    args = parser.parse_args(argv)

    vendor_evidence = VendorDriverEvidence(
        provenance=args.vendor_provenance,
        revision=args.vendor_rev,
        header_text=args.vendor_header.read_text(encoding="utf-8") if args.vendor_header else None,
        fallback_baud=args.known_fallback_baud,
    )
    inputs = load_repo_inputs(
        board_dts=args.board_dts,
        base_dtsi=args.base_dtsi,
        machine_conf=args.machine_conf,
        defconfig=args.defconfig,
        hci_patch=args.hci_patch,
        aic_recipe=args.aic_recipe,
        ax1800_patch=args.ax1800_patch,
        vendor_evidence=vendor_evidence,
        allow_verified_fallback=args.allow_verified_fallback,
    )
    result = evaluate(inputs)
    if args.json:
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        print(format_text_report(result))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
