#!/usr/bin/env python3
"""Offline parity check: packaged V851SE BT UART/console vs NAND success evidence.

This is a static cross-check only. It never boots hardware, flashes NAND, reads
private stock FDTs, or claims runtime behavior.

Inputs:
* Packaged Yunlian sources evaluated by ``.ci/check-v851se-bt-uart.py``.
* Recorded successful NAND-fix evidence from commit
  ``88ef195b8f865d588e0a5801e2191610cba30f63``:
  - ``tools/v851se-nand-bringup/nand-image/out/board-nand-mtd.dts``
  - ``tools/v851se-nand-bringup/phase3-flasher/out/evidence/btfix-nand-flash-and-boot.txt``
  - optionally ``tools/v851se-nand-bringup/nand-image/nand_init.c`` for the
    diagnostic ACM/ttyGS console-creator note.

The committed NAND evidence is not on the packaged branch, so the default
reader uses ``git show <ref>:<path>``. For a shallow clone or exported tree,
extract those files from the reference commit and pass explicit ``--nand-*``
paths (or use ``--nand-dir`` with the same relative layout). Missing evidence
fails closed rather than assuming reference-board values.
"""
from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
import importlib.util
import json
from pathlib import Path
import re
import subprocess
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
CHECKER_PATH = ROOT / ".ci/check-v851se-bt-uart.py"

NAND_REF = "88ef195b8f865d588e0a5801e2191610cba30f63"
NAND_DTS_REL = "tools/v851se-nand-bringup/nand-image/out/board-nand-mtd.dts"
NAND_BOOT_EVIDENCE_REL = (
    "tools/v851se-nand-bringup/phase3-flasher/out/evidence/btfix-nand-flash-and-boot.txt"
)
NAND_INIT_REL = "tools/v851se-nand-bringup/nand-image/nand_init.c"

STATUS_MATCH = "MATCH_SOURCE_PARITY_NOT_RUNTIME_PROVED"
STATUS_MISMATCH = "FAIL_SOURCE_NAND_PARITY_MISMATCH"
STATUS_UNAVAILABLE = "ERROR_NAND_EVIDENCE_UNAVAILABLE"

RUNTIME_NON_CLAIM = (
    "Static source/evidence comparison only: does not prove runtime boot, "
    "live console attachment, AIC patch-table loading, or Bluetooth HCI operation."
)

FIRST_MISSING_PROOF = (
    "On-target packaged Yunlian boot (operator/hardware gate): boot a packaged "
    "image with the reviewed BT/console delta and capture /proc/cmdline, "
    "/proc/consoles, /dev/ttyGS*, configfs USB gadget state, the AIC BT patch-table "
    "baud line (bt uart_baud), 'AIC UART speed', and hci0 attach/reset with no "
    "Frame reassembly or 0x0c03 timeout. Source checks cannot prove ttyGS0 exists "
    "at normal-boot time."
)

HCI_FAILURE_RE = re.compile(
    r"^\s*Bluetooth:\s+hci0:\s+"
    r"(?:Frame reassembly failed|Opcode 0x0c03 failed|hardware error)",
    re.M,
)


class EvidenceError(RuntimeError):
    """Raised when required NAND evidence cannot be read or parsed."""


@dataclass(frozen=True)
class Finding:
    code: str
    severity: str  # "error" or "note"
    category: str  # "host" | "controller" | "baud" | "flowctrl" | "console" | "evidence"
    message: str


@dataclass(frozen=True)
class NandSources:
    ref: str
    dts: dict[str, Any]
    boot: dict[str, Any]
    init: dict[str, Any] | None
    inputs: dict[str, str]


def _load_checker():
    sys.dont_write_bytecode = True
    spec = importlib.util.spec_from_file_location(
        "check_v851se_bt_uart_for_nand_parity", CHECKER_PATH
    )
    if spec is None or spec.loader is None:
        raise EvidenceError(f"cannot load packaged checker {CHECKER_PATH}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _read_git_file(git_root: Path, ref: str, rel_path: str) -> str:
    try:
        proc = subprocess.run(
            ["git", "-C", str(git_root), "show", f"{ref}:{rel_path}"],
            check=False,
            capture_output=True,
            text=True,
        )
    except FileNotFoundError as exc:
        raise EvidenceError(f"git executable not available: {exc}") from exc
    if proc.returncode != 0:
        detail = proc.stderr.strip() or f"exit {proc.returncode}"
        raise EvidenceError(
            f"NAND evidence unavailable from git {ref}:{rel_path} ({detail}). "
            "Extract the evidence files and pass --nand-dts/--nand-boot-evidence"
            "/--nand-init (or --nand-dir)."
        )
    return proc.stdout


def _resolve_nand_path(
    *,
    name: str,
    rel_path: str,
    explicit: Path | None,
    nand_dir: Path | None,
    git_root: Path,
    git_ref: str,
) -> tuple[str, str]:
    if explicit is not None:
        if not explicit.is_file():
            raise EvidenceError(f"{name} path does not exist: {explicit}")
        return explicit.read_text(encoding="utf-8"), f"file:{explicit}"
    if nand_dir is not None:
        candidate = nand_dir / rel_path
        if not candidate.is_file():
            # Also accept a flat directory containing just the basename.
            flat = nand_dir / Path(rel_path).name
            candidate = flat if flat.is_file() else candidate
        if not candidate.is_file():
            raise EvidenceError(
                f"{name} not found under --nand-dir {nand_dir}: tried "
                f"{nand_dir / rel_path} and {nand_dir / Path(rel_path).name}"
            )
        return candidate.read_text(encoding="utf-8"), f"file:{candidate}"
    return _read_git_file(git_root, git_ref, rel_path), f"git:{git_ref}:{rel_path}"


def _parse_nand_dts(checker, dts_text: str) -> dict[str, Any]:
    tree, _labels = checker.parse_dts_tree(dts_text, "")
    bt_node = None
    bt_uart = None
    for node, parent in checker._walk_nodes(tree):
        compats = checker._parse_dts_strings(node.properties.get("compatible", ""))
        if "aic,aic-bt" in compats:
            bt_node = node
            bt_uart = parent
            break

    sdio_host = None
    for node, _parent in checker._walk_nodes(tree):
        if node.label == "mmc1" or node.name == "mmc@4021000":
            sdio_host = node
            break
    if sdio_host is None:
        # Fall back to the unique node carrying c2a,uart_baud, if any.
        candidates = [
            node
            for node, _parent in checker._walk_nodes(tree)
            if "c2a,uart_baud" in node.properties
        ]
        if len(candidates) == 1:
            sdio_host = candidates[0]

    host_max_speed = None
    host_flow_control = None
    if bt_node is not None:
        host_max_speed = checker._parse_dts_u32_first(
            bt_node.properties.get("max-speed")
        )
        host_flow_control = (
            ("uart-has-rtscts" in bt_node.properties)
            or (
                bt_uart is not None
                and "uart-has-rtscts" in bt_uart.properties
            )
        )

    controller_baud = None
    controller_flowctrl = None
    if sdio_host is not None:
        controller_baud = checker._parse_dts_u32_first(
            sdio_host.properties.get("c2a,uart_baud")
        )
        controller_flowctrl = checker._parse_dts_u32_first(
            sdio_host.properties.get("c2a,uart_flowctrl")
        )

    return {
        "bt_node_node": bt_node.path if bt_node is not None else None,
        "uart_node": bt_uart.path if bt_uart is not None else None,
        "host_max_speed": host_max_speed,
        "host_flow_control": host_flow_control,
        "sdio_host_node": sdio_host.path if sdio_host is not None else None,
        "controller_c2a_uart_baud": controller_baud,
        "controller_c2a_uart_flowctrl": controller_flowctrl,
        "missing": [
            name
            for name, value in (
                ("serial@2500800/bluetooth max-speed", host_max_speed),
                ("mmc@4021000 c2a,uart_baud", controller_baud),
            )
            if value is None
        ],
    }


def _console_args_from_cmdline(cmdline: str) -> list[str]:
    args: list[str] = []
    for token in cmdline.split():
        if token.startswith("console="):
            args.append(token.split("=", 1)[1])
    return args


def _parse_nand_boot_evidence(text: str) -> dict[str, Any]:
    cmdline_m = re.search(r"^\s*/proc/cmdline\s*=\s*(.+?)\s*$", text, re.M)
    consoles_m = re.search(r"^\s*/proc/consoles\s*=\s*(\S+)", text, re.M)
    controller_m = re.search(r"\bbt\s+uart_baud\[\d+\]\s*:\s*(\d+)", text)
    host_m = re.search(r"\bAIC UART speed\s*:\s*(\d+)", text)
    hci0_present = bool(re.search(r"/sys/class/bluetooth/hci0\s+present", text))
    failure_lines = HCI_FAILURE_RE.findall(text)
    clean_claim = bool(
        re.search(
            r'NO "Frame reassembly failed".*NO "Opcode 0x0c03 failed".*NO "hardware error"',
            text,
        )
    )
    ttyS0_gone = bool(re.search(r"ttyS0\s+GONE", text))

    cmdline = cmdline_m.group(1).strip() if cmdline_m else None
    console_args = _console_args_from_cmdline(cmdline) if cmdline else []
    console_devices = [
        arg.split(",", 1)[0] for arg in console_args
    ]

    return {
        "proc_cmdline": cmdline,
        "console_args": console_args,
        "console_devices": console_devices,
        "proc_consoles_first_device": consoles_m.group(1) if consoles_m else None,
        "ttyS0_gone_claimed": ttyS0_gone,
        "controller_live_bt_uart_baud": (
            int(controller_m.group(1)) if controller_m else None
        ),
        "host_live_aic_uart_speed": int(host_m.group(1)) if host_m else None,
        "hci0_present": hci0_present,
        "clean_hci_no_failure_lines": not failure_lines,
        "clean_hci_no_failure_claim": clean_claim,
        "missing": [
            name
            for name, present in (
                ("/proc/cmdline console=", bool(console_args)),
                ("/proc/consoles", consoles_m is not None),
                ("bt uart_baud", controller_m is not None),
                ("AIC UART speed", host_m is not None),
                ("hci0 present", hci0_present),
            )
            if not present
        ],
    }


def _parse_nand_init(text: str | None) -> dict[str, Any] | None:
    if text is None:
        return None
    return {
        "mentions_acm_usb0_function": "functions/acm.usb0" in text,
        "mentions_acm_usb0_config_link": "acm.usb0" in text and "sys_symlink" in text,
    }


def load_nand_sources(
    *,
    git_root: Path = ROOT,
    git_ref: str = NAND_REF,
    nand_dts: Path | None = None,
    nand_boot_evidence: Path | None = None,
    nand_init: Path | None = None,
    nand_dir: Path | None = None,
) -> NandSources:
    checker = _load_checker()
    dts_text, dts_source = _resolve_nand_path(
        name="NAND DTS",
        rel_path=NAND_DTS_REL,
        explicit=nand_dts,
        nand_dir=nand_dir,
        git_root=git_root,
        git_ref=git_ref,
    )
    boot_text, boot_source = _resolve_nand_path(
        name="NAND boot evidence",
        rel_path=NAND_BOOT_EVIDENCE_REL,
        explicit=nand_boot_evidence,
        nand_dir=nand_dir,
        git_root=git_root,
        git_ref=git_ref,
    )

    init_text: str | None = None
    init_source = "not_supplied"
    if nand_init is not None or nand_dir is not None:
        try:
            init_text, init_source = _resolve_nand_path(
                name="NAND init evidence",
                rel_path=NAND_INIT_REL,
                explicit=nand_init,
                nand_dir=nand_dir,
                git_root=git_root,
                git_ref=git_ref,
            )
        except EvidenceError:
            # Diagnostic init evidence is supporting context for the console
            # caveat, not a prerequisite for the DTS/runtime parity check.
            init_text = None
            init_source = "unavailable"
    else:
        try:
            init_text = _read_git_file(git_root, git_ref, NAND_INIT_REL)
            init_source = f"git:{git_ref}:{NAND_INIT_REL}"
        except EvidenceError:
            init_text = None
            init_source = "unavailable"

    return NandSources(
        ref=git_ref,
        dts=_parse_nand_dts(checker, dts_text),
        boot=_parse_nand_boot_evidence(boot_text),
        init=_parse_nand_init(init_text),
        inputs={
            "nand_dts": dts_source,
            "nand_boot_evidence": boot_source,
            "nand_init": init_source,
        },
    )


def _parity_row(packaged: Any, nand: Any, *, match_requires_value: bool = False) -> dict[str, Any]:
    match = packaged == nand
    if match_requires_value and packaged is None:
        match = False
    return {"packaged": packaged, "nand": nand, "match": match}


def compare_packaged_to_nand(
    packaged: dict[str, Any], nand: NandSources
) -> dict[str, Any]:
    findings: list[Finding] = []
    dts = nand.dts
    boot = nand.boot

    # NAND evidence must be complete and internally consistent.
    if dts["missing"]:
        findings.append(
            Finding(
                code="NAND_EVIDENCE_INCOMPLETE",
                severity="error",
                category="evidence",
                message="NAND DTS evidence is missing required values: "
                + ", ".join(dts["missing"]),
            )
        )
    if boot["missing"]:
        findings.append(
            Finding(
                code="NAND_EVIDENCE_INCOMPLETE",
                severity="error",
                category="evidence",
                message="NAND boot evidence is missing required values: "
                + ", ".join(boot["missing"]),
            )
        )
    if not boot["clean_hci_no_failure_lines"]:
        findings.append(
            Finding(
                code="NAND_EVIDENCE_REPORTS_HCI_FAILURE",
                severity="error",
                category="evidence",
                message="NAND boot evidence contains a Bluetooth HCI failure line.",
            )
        )
    if not boot["clean_hci_no_failure_claim"]:
        findings.append(
            Finding(
                code="NAND_EVIDENCE_CLEAN_HCI_NOT_RECORDED",
                severity="note",
                category="evidence",
                message=(
                    "NAND boot evidence does not explicitly record the absence of "
                    "Frame reassembly / Opcode 0x0c03 / hardware error lines."
                ),
            )
        )

    # Internal NAND consistency: DT values vs live boot evidence.
    if (
        dts["host_max_speed"] is not None
        and boot["host_live_aic_uart_speed"] is not None
        and dts["host_max_speed"] != boot["host_live_aic_uart_speed"]
    ):
        findings.append(
            Finding(
                code="NAND_EVIDENCE_INTERNAL_MISMATCH",
                severity="error",
                category="evidence",
                message=(
                    "NAND DT host max-speed "
                    f"{dts['host_max_speed']} != live AIC UART speed "
                    f"{boot['host_live_aic_uart_speed']}."
                ),
            )
        )
    if (
        dts["controller_c2a_uart_baud"] is not None
        and boot["controller_live_bt_uart_baud"] is not None
        and dts["controller_c2a_uart_baud"] != boot["controller_live_bt_uart_baud"]
    ):
        findings.append(
            Finding(
                code="NAND_EVIDENCE_INTERNAL_MISMATCH",
                severity="error",
                category="evidence",
                message=(
                    "NAND DT c2a,uart_baud "
                    f"{dts['controller_c2a_uart_baud']} != live bt uart_baud "
                    f"{boot['controller_live_bt_uart_baud']}."
                ),
            )
        )
    if (
        boot["console_devices"]
        and boot["proc_consoles_first_device"]
        and boot["console_devices"][0] != boot["proc_consoles_first_device"]
    ):
        findings.append(
            Finding(
                code="NAND_EVIDENCE_INTERNAL_MISMATCH",
                severity="error",
                category="evidence",
                message=(
                    "NAND /proc/cmdline console device "
                    f"{boot['console_devices'][0]} != /proc/consoles "
                    f"{boot['proc_consoles_first_device']}."
                ),
            )
        )

    p_host = packaged["host"]
    p_ctrl = packaged["controller"]
    p_console = packaged["console"]

    host_baud = _parity_row(
        p_host.get("effective_baud"), boot["host_live_aic_uart_speed"]
    )
    host_dt_max_speed = _parity_row(
        p_host.get("dt_max_speed"), dts["host_max_speed"]
    )
    host_flow_control = _parity_row(
        p_host.get("flow_control"), dts["host_flow_control"]
    )
    controller_baud = _parity_row(
        p_ctrl.get("dt_c2a_uart_baud"),
        dts["controller_c2a_uart_baud"],
        match_requires_value=True,
    )
    if dts["controller_c2a_uart_flowctrl"] is None:
        controller_flowctrl = {
            "packaged": p_ctrl.get("dt_c2a_uart_flowctrl"),
            "nand": None,
            "match": None,
        }
    else:
        controller_flowctrl = _parity_row(
            p_ctrl.get("dt_c2a_uart_flowctrl"),
            dts["controller_c2a_uart_flowctrl"],
        )
    console_args = _parity_row(
        p_console.get("explicit_console_args"), boot["console_args"]
    )

    if not host_baud["match"]:
        findings.append(
            Finding(
                code="HOST_BAUD_NAND_PARITY_MISMATCH",
                severity="error",
                category="host",
                message=(
                    f"Packaged host effective baud {p_host.get('effective_baud')} != "
                    f"NAND live AIC UART speed {boot['host_live_aic_uart_speed']}."
                ),
            )
        )
    if not host_dt_max_speed["match"]:
        findings.append(
            Finding(
                code="HOST_DT_MAX_SPEED_NAND_PARITY_MISMATCH",
                severity="error",
                category="host",
                message=(
                    f"Packaged host DT max-speed {p_host.get('dt_max_speed')} != "
                    f"NAND DT max-speed {dts['host_max_speed']}."
                ),
            )
        )
    if not host_flow_control["match"]:
        findings.append(
            Finding(
                code="HOST_FLOWCTRL_NAND_PARITY_MISMATCH",
                severity="error",
                category="flowctrl",
                message=(
                    f"Packaged host RTS/CTS {p_host.get('flow_control')} != "
                    f"NAND DT RTS/CTS {dts['host_flow_control']}."
                ),
            )
        )
    if not controller_baud["match"]:
        findings.append(
            Finding(
                code="CONTROLLER_BAUD_NAND_PARITY_MISMATCH",
                severity="error",
                category="controller",
                message=(
                    f"Packaged &mmc1 c2a,uart_baud {p_ctrl.get('dt_c2a_uart_baud')} != "
                    f"NAND mmc@4021000 c2a,uart_baud {dts['controller_c2a_uart_baud']}; "
                    "controller programming is distinct from host max-speed."
                ),
            )
        )
    if dts["controller_c2a_uart_flowctrl"] is None:
        findings.append(
            Finding(
                code="CONTROLLER_FLOWCTRL_UNPROVED_BY_NAND_EVIDENCE",
                severity="note",
                category="flowctrl",
                message=(
                    "NAND board DTS omits c2a,uart_flowctrl, so successful NAND "
                    "evidence does not prove controller-side flow-control parity; "
                    "the packaged DTS now sets an explicit value, which the "
                    "packaged source checker validates against host flow control."
                ),
            )
        )
    elif not controller_flowctrl["match"]:
        findings.append(
            Finding(
                code="CONTROLLER_FLOWCTRL_NAND_PARITY_MISMATCH",
                severity="error",
                category="flowctrl",
                message=(
                    f"Packaged c2a,uart_flowctrl {p_ctrl.get('dt_c2a_uart_flowctrl')} != "
                    f"NAND DT value {dts['controller_c2a_uart_flowctrl']}."
                ),
            )
        )
    if not console_args["match"]:
        # The packaged kernel console is UART0 (serial0, ttyS0), not the BT
        # UART2; NAND needed ttyGS0 only because its diagnostic DTB lacked the
        # non-BT UART0 console. Accept a source-checked explicit non-BT UART
        # console as parity-safe while keeping literal differences visible.
        packaged_console_non_bt = p_console.get("console_mode") in (
            "explicit_non_bt",
            "explicit_stdout_path_non_bt",
        )
        if packaged_console_non_bt:
            findings.append(
                Finding(
                    code="CONSOLE_NAND_PARITY_SAFE_NON_BT",
                    severity="note",
                    category="console",
                    message=(
                        f"Packaged console arguments {p_console.get('explicit_console_args')} "
                        f"differ from NAND {boot['console_args']}, but the packaged "
                        f"console_mode={p_console.get('console_mode')} targets a "
                        "non-BT UART (serial0/uart0), so it does not collide with "
                        "the BT UART2."
                    ),
                )
            )
        else:
            findings.append(
                Finding(
                    code="CONSOLE_NAND_PARITY_MISMATCH",
                    severity="error",
                    category="console",
                    message=(
                        f"Packaged console arguments {p_console.get('explicit_console_args')} "
                        f"!= NAND /proc/cmdline console arguments {boot['console_args']}."
                    ),
                )
            )

    nand_created_acm = bool(
        nand.init
        and nand.init.get("mentions_acm_usb0_function")
        and nand.init.get("mentions_acm_usb0_config_link")
    )
    if boot["console_devices"] and boot["console_devices"][0].startswith("ttyGS"):
        findings.append(
            Finding(
                code="CONSOLE_USB_GADGET_TARGET_RUNTIME_UNPROVED",
                severity="note",
                category="console",
                message=(
                    f"console={boot['console_args'][0]} targets USB gadget serial "
                    f"{boot['console_devices'][0]}; ttyGS* exists only after a "
                    "userspace ACM/gserial function is allocated and bound to a UDC. "
                    + (
                        "The successful NAND image created acm.usb0 in its diagnostic "
                        "init, but packaged normal-boot creation is not proved here."
                        if nand_created_acm
                        else "This check found no creator evidence for the packaged "
                        "normal-boot chain."
                    )
                ),
            )
        )
    findings.append(
        Finding(
            code="ON_TARGET_PACKAGED_BOOT_PROOF_REQUIRED",
            severity="note",
            category="evidence",
            message=FIRST_MISSING_PROOF,
        )
    )

    has_errors = any(f.severity == "error" for f in findings)
    return {
        "status": STATUS_MISMATCH if has_errors else STATUS_MATCH,
        "ok": not has_errors,
        "runtime_proved": False,
        "runtime_non_claim": RUNTIME_NON_CLAIM,
        "parity": {
            "host_baud": host_baud,
            "host_dt_max_speed": host_dt_max_speed,
            "host_flow_control": host_flow_control,
            "controller_explicit_baud": controller_baud,
            "controller_dt_flow_control": controller_flowctrl,
            "console_args": console_args,
        },
        "packaged_checker": packaged,
        "nand_reference": {
            "commit": nand.ref,
            "inputs": nand.inputs,
            "dts": nand.dts,
            "boot_evidence": nand.boot,
            "console_creator_evidence": nand.init,
        },
        "first_missing_proof": FIRST_MISSING_PROOF,
        "findings": [asdict(f) for f in findings],
    }


def evaluate(nand: NandSources, *,
             checker_module=None) -> dict[str, Any]:
    checker = checker_module or _load_checker()
    packaged = checker.evaluate(checker.load_repo_inputs())
    return compare_packaged_to_nand(packaged, nand)


def _fmt_match(row: dict[str, Any]) -> str:
    if row["match"] is None:
        return "UNPROVED"
    return "MATCH" if row["match"] else "MISMATCH"


def format_text_report(result: dict[str, Any]) -> str:
    lines = [
        f"status: {result['status']}",
        f"runtime_proved: {result['runtime_proved']} ({result['runtime_non_claim']})",
        f"nand_ref: {result['nand_reference']['commit']}",
    ]
    parity = result.get("parity")
    if parity is not None:
        lines.extend(
            [
                (
                    "host baud: "
                    f"{_fmt_match(parity['host_baud'])} "
                    f"packaged={parity['host_baud']['packaged']} "
                    f"nand={parity['host_baud']['nand']}"
                ),
                (
                    "host DT max-speed: "
                    f"{_fmt_match(parity['host_dt_max_speed'])} "
                    f"packaged={parity['host_dt_max_speed']['packaged']} "
                    f"nand={parity['host_dt_max_speed']['nand']}"
                ),
                (
                    "host flow control: "
                    f"{_fmt_match(parity['host_flow_control'])} "
                    f"packaged={parity['host_flow_control']['packaged']} "
                    f"nand={parity['host_flow_control']['nand']}"
                ),
                (
                    "controller explicit baud (c2a,uart_baud): "
                    f"{_fmt_match(parity['controller_explicit_baud'])} "
                    f"packaged={parity['controller_explicit_baud']['packaged']} "
                    f"nand={parity['controller_explicit_baud']['nand']}"
                ),
                (
                    "controller flow control (c2a,uart_flowctrl): "
                    f"{_fmt_match(parity['controller_dt_flow_control'])} "
                    f"packaged={parity['controller_dt_flow_control']['packaged']} "
                    f"nand={parity['controller_dt_flow_control']['nand']}"
                ),
                (
                    "console args: "
                    f"{_fmt_match(parity['console_args'])} "
                    f"packaged={parity['console_args']['packaged']} "
                    f"nand={parity['console_args']['nand']}"
                ),
            ]
        )
    lines.extend(
        [
            f"first_missing_proof: {result['first_missing_proof']}",
            f"findings ({len(result['findings'])}):",
        ]
    )
    for finding in result["findings"]:
        lines.append(
            f"  - [{finding['severity']}] {finding['code']} ({finding['category']}): "
            f"{finding['message']}"
        )
    return "\n".join(lines)


def unavailable_result(
    message: str,
    inputs: dict[str, str] | None = None,
    ref: str = NAND_REF,
) -> dict[str, Any]:
    return {
        "status": STATUS_UNAVAILABLE,
        "ok": False,
        "runtime_proved": False,
        "runtime_non_claim": RUNTIME_NON_CLAIM,
        "nand_reference": {
            "commit": ref,
            "inputs": inputs or {},
        },
        "first_missing_proof": FIRST_MISSING_PROOF,
        "findings": [
            asdict(
                Finding(
                    code="NAND_EVIDENCE_UNAVAILABLE",
                    severity="error",
                    category="evidence",
                    message=message,
                )
            )
        ],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Offline V851SE packaged BT UART/console vs successful NAND evidence "
            "parity check (never proves runtime behavior)."
        )
    )
    parser.add_argument("--nand-ref", default=NAND_REF)
    parser.add_argument("--nand-dir", type=Path, default=None)
    parser.add_argument("--nand-dts", type=Path, default=None)
    parser.add_argument("--nand-boot-evidence", type=Path, default=None)
    parser.add_argument("--nand-init", type=Path, default=None)
    parser.add_argument("--json", action="store_true", help="Emit JSON report.")
    args = parser.parse_args(argv)

    try:
        nand = load_nand_sources(
            git_ref=args.nand_ref,
            nand_dir=args.nand_dir,
            nand_dts=args.nand_dts,
            nand_boot_evidence=args.nand_boot_evidence,
            nand_init=args.nand_init,
        )
        result = evaluate(nand)
    except EvidenceError as exc:
        result = unavailable_result(str(exc), ref=args.nand_ref)
        if args.json:
            print(json.dumps(result, indent=2, sort_keys=True))
        else:
            print(format_text_report(result))
        return 2

    if args.json:
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        print(format_text_report(result))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
