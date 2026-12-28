#!/usr/bin/env python3
"""Parse Phase 2B/2C runner logs into structured JSON verdicts.

The WSL and host runners emit evidence tags of the form

    PHASE2B_PROBE_DEFAULT rc=0 exec_rc=0 transitions=2 transition_times=6.12,7.31

possibly prefixed by an ISO-8601 transcript timestamp. Values with spaces
are double-quoted. This module turns those tags into the structured verdict
files written to C:\\ProgramData\\CatPlay\\phase2-ro\\phase2*-verdict.json.

Usage:
    parse_phase2_results.py {phase2b,phase2c} --log LOG [--out OUT.json]

Exit status: 0 when the verdict is conclusive, 3 when it is not.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Dict, Iterable, List

TS_RE = re.compile(r'^\d{4}-\d{2}-\d{2}T[0-9:.]+(?:Z|[+-]\d{2}:\d{2})?\s+')
TAG_RE = re.compile(r'^(PHASE2[BC]_[A-Z0-9_]+)\s*(.*)$')
KV_RE = re.compile(r'([A-Za-z_][A-Za-z0-9_]*)=("(?:[^"]*)"|[^\s]+)')

REQUIRED_2B = (
    'PHASE2B_XFEL_VERSION_OK', 'PHASE2B_GP3_INITIAL',
    'PHASE2B_SPINAND_PROBE', 'PHASE2B_SPINAND_PROBE_OK', 'PHASE2B_GP3_CLEARED',
    'PHASE2B_PROBE_DEFAULT', 'PHASE2B_GP3_AFTER_DEFAULT',
    'PHASE2B_PROBE_ENTRY_0X20', 'PHASE2B_GP3_AFTER_ENTRY_0X20',
    'PHASE2B_DISARM_TRIAL', 'PHASE2B_GP3_FINAL', 'PHASE2B_FEL_ALIVE_FINAL',
    'PHASE2B_DONE',
)

REQUIRED_2C = (
    'PHASE2C_ARTIFACTS_OK', 'PHASE2C_XFEL_VERSION_OK', 'PHASE2C_SRAM_MEDIA',
    'PHASE2C_SPL_HELPER_RETURNED', 'PHASE2C_HANDOFF_OK',
    'PHASE2C_BOOT_DISPATCHED', 'PHASE2C_GADGET_ADAPTER',
    'PHASE2C_LOCAL_ADDR', 'PHASE2C_COM4_PORT', 'PHASE2C_PING',
    'PHASE2C_STATUS', 'PHASE2C_WDT', 'PHASE2C_MEM', 'PHASE2C_SH_LS_MTD',
    'PHASE2C_TCP_REACHABLE', 'PHASE2C_DONE',
)


def parse_value(value: str) -> str:
    if len(value) >= 2 and value.startswith('"') and value.endswith('"'):
        return value[1:-1]
    return value


def load_events(paths: Iterable) -> Dict[str, Dict[str, str]]:
    events: Dict[str, Dict[str, str]] = {}
    for path in paths:
        text = Path(path).read_text(encoding='utf-8-sig', errors='replace')
        for raw in text.splitlines():
            line = TS_RE.sub('', raw).strip()
            m = TAG_RE.match(line)
            if not m:
                continue
            tag, rest = m.group(1), m.group(2)
            events[tag] = {k: parse_value(v) for k, v in KV_RE.findall(rest)}
    return events


def _int(kv: Dict[str, str], key: str, default: int = -1) -> int:
    try:
        return int(kv.get(key, str(default)), 10)
    except (TypeError, ValueError):
        return default


def _transition_times(kv: Dict[str, str]) -> List[float]:
    out: List[float] = []
    for tok in kv.get('transition_times', '').split(','):
        try:
            out.append(float(tok))
        except ValueError:
            pass
    return out


def _near_six(kv: Dict[str, str]) -> bool:
    # A USB transition in the 4.5..11.95 s observation window is the
    # six-second watchdog expiry signature. Timing alone does not identify
    # the reset cause; the fresh GP3 marker is the corroborating evidence.
    return any(4.5 <= t <= 11.95 for t in _transition_times(kv))


def build_phase2b(e: Dict[str, Dict[str, str]]) -> Dict[str, object]:
    pd = e.get('PHASE2B_PROBE_DEFAULT', {})
    pe = e.get('PHASE2B_PROBE_ENTRY_0X20', {})
    gd = e.get('PHASE2B_GP3_AFTER_DEFAULT', {})
    ge = e.get('PHASE2B_GP3_AFTER_ENTRY_0X20', {})
    dt = e.get('PHASE2B_DISARM_TRIAL', {})
    cleared = e.get('PHASE2B_GP3_CLEARED', {})
    spinand = e.get('PHASE2B_SPINAND_PROBE', {})
    brom = e.get('PHASE2B_BROM_DUMP_OK', {})

    spinand_match = (
        spinand.get('status') == '0'
        and spinand.get('rdid_dummy0') == 'cd7171cd'
        and spinand.get('rdid_no_dummy') == 'ffcd7171'
        and spinand.get('feat_a0') == '0x00'
        and spinand.get('feat_b0') == '0x10'
    )
    spinand_ok = e.get('PHASE2B_SPINAND_PROBE_OK', {}).get('ok') == '1' and spinand_match
    brom_ok = brom.get('ok') == '1' and brom.get('bytes') == '65536'

    gp3_d = gd.get('fel_wait') == '1' and gd.get('retained') == '1'
    gp3_e = ge.get('fel_wait') == '1' and ge.get('retained') == '1'
    reset_d = _near_six(pd) and gp3_d
    reset_e = _near_six(pe) and gp3_e
    fel_alive = e.get('PHASE2B_FEL_ALIVE_FINAL', {}).get('ok') == '1'
    wdt_in_fel = reset_d and reset_e and fel_alive
    disarm_ok = _int(dt, 'rc') == 0 and dt.get('usb_identity_match') == '1'
    fel_disarm = disarm_ok and fel_alive

    missing = [t for t in REQUIRED_2B if t not in e]
    conclusive = (not missing) and spinand_ok and cleared.get('ok') == '1'
    if conclusive:
        recommended = '5sfel' if (wdt_in_fel and gp3_d and gp3_e and fel_disarm) else 'gp2only'
    else:
        recommended = None
    return {
        'phase': 'phase2b',
        'conclusive': conclusive,
        'missing_tags': missing,
        'abort_reason': e.get('PHASE2B_ABORT', {}).get('reason'),
        'xfel_version_ok': e.get('PHASE2B_XFEL_VERSION_OK', {}).get('ok') == '1',
        'brom_dump_ok': brom_ok,
        'brom_dump_skipped': 'PHASE2B_BROM_DUMP_SKIPPED' in e,
        'spinand_probe': spinand,
        'spinand_probe_ok': spinand_ok,
        'probe_default': pd,
        'probe_entry_0x20': pe,
        'wdt_reset_observed_default': reset_d,
        'wdt_reset_observed_entry_0x20': reset_e,
        'wdt_in_fel_proven': wdt_in_fel,
        'gp3_retained': gp3_d and gp3_e,
        'gp3_retained_default': gp3_d,
        'gp3_retained_entry_0x20': gp3_e,
        'fel_disarm_proven': fel_disarm,
        'disarm_trial': dt,
        'recommended_spl': recommended,
    }


def build_phase2c(e: Dict[str, Dict[str, str]]) -> Dict[str, object]:
    def ok(tag: str) -> bool:
        return e.get(tag, {}).get('ok') == '1'

    ping = e.get('PHASE2C_PING', {})
    status = e.get('PHASE2C_STATUS', {})
    sh = e.get('PHASE2C_SH_LS_MTD', {})

    ping_ok = ok('PHASE2C_PING') and ping.get('ncm') == '1'
    status_ok = ok('PHASE2C_STATUS') and status.get('ncm') == '1' and status.get('zero_nand') == '1'
    mtd_absent = ok('PHASE2C_SH_LS_MTD') and sh.get('mtd_listed') == '0'
    artifacts = ok('PHASE2C_ARTIFACTS_OK')
    helper = ok('PHASE2C_SPL_HELPER_RETURNED')
    handoff = ok('PHASE2C_HANDOFF_OK')
    dispatched = ok('PHASE2C_BOOT_DISPATCHED')
    gadget = ok('PHASE2C_GADGET_ADAPTER')
    local_addr = ok('PHASE2C_LOCAL_ADDR')
    com4 = ok('PHASE2C_COM4_PORT')
    wdt_report = ok('PHASE2C_WDT')
    mem_report = ok('PHASE2C_MEM')
    tcp = ok('PHASE2C_TCP_REACHABLE')

    fel_dispatch_ok = artifacts and ok('PHASE2C_XFEL_VERSION_OK') and helper and handoff and dispatched
    ncm_up = gadget and local_addr and ping_ok and status_ok and tcp
    zero_nand = status_ok and mtd_absent

    missing = [t for t in REQUIRED_2C if t not in e]
    conclusive = not missing
    proven = conclusive and fel_dispatch_ok and ncm_up and wdt_report and mem_report and mtd_absent and com4
    return {
        'phase': 'phase2c',
        'conclusive': conclusive,
        'missing_tags': missing,
        'abort_reason': e.get('PHASE2C_ABORT', {}).get('reason'),
        'artifacts_pinned': artifacts,
        'sram_media': e.get('PHASE2C_SRAM_MEDIA', {}).get('media'),
        'fel_dispatch_ok': fel_dispatch_ok,
        'gadget_enumerated': gadget,
        'local_addr_ok': local_addr,
        'com4_port': com4,
        'com4_diag_ok': ping_ok and status_ok,
        'ping_ok': ping_ok,
        'status_ok': status_ok,
        'zero_nand_confirmed': zero_nand,
        'wdt_report_ok': wdt_report,
        'mem_report_ok': mem_report,
        'mtd_absent': mtd_absent,
        'sh_ls_mtd': sh,
        'ncm_up': ncm_up,
        'tcp_reachable': tcp,
        'ram_preview_boot_proven': proven,
    }


BUILDERS = {
    'phase2b': build_phase2b,
    'phase2c': build_phase2c,
}


def main(argv: List[str] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('phase', choices=sorted(BUILDERS))
    ap.add_argument('--log', action='append', required=True,
                    help='runner transcript to parse; may be given more than once')
    ap.add_argument('--out', help='write the verdict JSON to this path')
    args = ap.parse_args(argv)

    events = load_events(args.log)
    verdict = BUILDERS[args.phase](events)
    text = json.dumps(verdict, indent=2)
    if args.out:
        Path(args.out).write_text(text + '\n', encoding='utf-8')
    print(text)
    return 0 if verdict['conclusive'] else 3


if __name__ == '__main__':
    sys.exit(main())
