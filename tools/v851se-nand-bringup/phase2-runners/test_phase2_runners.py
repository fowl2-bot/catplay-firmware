"""Offline verification for the Phase 2B/2C host and WSL runners.

Checks bash syntax, PowerShell sanity (balanced braces, no com1..com9 file
names, no xfel spinand, no raw 0xff / 0x1f SPI opcodes, the interactive
JLAP\\fowlt scheduled-task pattern, the COM4 protocol framing, the 10.42.0.1
TcpClient pattern), the pinned artifact SHA-256 assertions against the real
files under spl-fel-window/out/, spinand-reader/out/ and nand-image/out/,
and the verdict parser against mocked logs.
"""
import hashlib
import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import parse_phase2_results as p2r

RUNNERS = Path(__file__).resolve().parent
BRINGUP = RUNNERS.parent
SPL_OUT = BRINGUP / 'spl-fel-window' / 'out'
SPINAND_OUT = BRINGUP / 'spinand-reader' / 'out'
NAND_OUT = BRINGUP / 'nand-image' / 'out'
L3B_BOOT_SH = Path('/data/workspace/v851se-stock-usb-offline/tools/carlinkit-diag/l3b/bt-boot/l3b-boot.sh')

SHA_PROBE = 'bec7abd722c6bef701857ad56f93839670ff506288b6d1cb39f3fb5c48ef697a'
SHA_PROBE_ENTRY = '8d903b906c665dd23628ad7980005bafd722b94bece02c6ea9242578aae2822d'
SHA_SPINAND = '7d485acceeed69c918ec508a890f2542eb97383b5acda35c5f48f703d6e6d313'
SHA_SPL = '7555b3b7a1204218d4146ae15a4ee400ebf4adabfc488360e0e431110f7cae0d'
SHA_PROPER = 'c96ff38f2542a35c3a9a16244ddd79abd25c19501e7c841f5005bdce8e4907ec'
SHA_FIT = '4fa237fc82250c793231d8adadb0880e2e861f351f7fd03eb9d41669e6cff197'

SH_FILES = ['phase2b-wsl.sh', 'phase2c-wsl.sh']
PS1_FILES = ['phase2b-wdt-fel.ps1', 'phase2c-ram-preview.ps1']
RUNNER_FILES = SH_FILES + PS1_FILES + ['parse_phase2_results.py']


def strip_sh_comments(text):
    """Drop full-line shell comments so invariant scans see executable code."""
    return '\n'.join(l for l in text.splitlines()
                     if not l.lstrip().startswith('#'))


def strip_ps_comments(text):
    """Drop PowerShell comments but keep string literals (they hold paths)."""
    out = []
    i, n = 0, len(text)
    state = 'code'
    while i < n:
        c = text[i]
        nxt = text[i + 1] if i + 1 < n else ''
        if state == 'code':
            if c == '<' and nxt == '#':
                state = 'block'
                i += 2
            elif c == "'":
                state = 'single'
                out.append(c)
                i += 1
            elif c == '"':
                state = 'double'
                out.append(c)
                i += 1
            elif c == '#':
                state = 'line'
                i += 1
            else:
                out.append(c)
                i += 1
        elif state == 'block':
            if c == '#' and nxt == '>':
                state = 'code'
                i += 2
            else:
                i += 1
        elif state == 'line':
            if c == '\n':
                state = 'code'
                out.append('\n')
            else:
                i += 1
        elif state == 'single':
            if c == "'" and nxt == "'":
                out.append("''")
                i += 2
            else:
                if c == "'":
                    state = 'code'
                out.append(c)
                i += 1
        else:  # double
            if c == '`' and i + 1 < n:
                out.append(text[i:i + 2])
                i += 2
            else:
                if c == '"':
                    state = 'code'
                out.append(c)
                i += 1
    return ''.join(out)


def read(name):
    return (RUNNERS / name).read_text(encoding='utf-8')


def sh_code(name):
    return strip_sh_comments(read(name))


def ps_code(name):
    return strip_ps_literals(read(name))


def ps_code_with_literals(name):
    return strip_ps_comments(read(name))


def strip_ps_literals(text):
    """Drop comments and string literals so brace balancing is meaningful."""
    out = []
    i, n = 0, len(text)
    state = 'code'
    while i < n:
        c = text[i]
        nxt = text[i + 1] if i + 1 < n else ''
        if state == 'code':
            if c == '<' and nxt == '#':
                state = 'block'
                i += 2
            elif c == '#':
                state = 'line'
                i += 1
            elif c == "'":
                state = 'single'
                i += 1
            elif c == '"':
                state = 'double'
                i += 1
            else:
                out.append(c)
                i += 1
        elif state == 'block':
            if c == '#' and nxt == '>':
                state = 'code'
                i += 2
            else:
                i += 1
        elif state == 'line':
            if c == '\n':
                state = 'code'
                out.append('\n')
            i += 1
        elif state == 'single':
            if c == "'" and nxt == "'":
                i += 2
            elif c == "'":
                state = 'code'
                i += 1
            else:
                i += 1
        else:  # double
            if c == '`':
                i += 2
            elif c == '"':
                state = 'code'
                i += 1
            else:
                i += 1
    return ''.join(out)


class TestShellScripts(unittest.TestCase):
    @unittest.skipUnless(shutil.which('bash'), 'bash required')
    def test_bash_n(self):
        for name in SH_FILES:
            r = subprocess.run(['bash', '-n', str(RUNNERS / name)],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, f'{name}: {r.stderr}')

    def test_strict_mode(self):
        for name in SH_FILES:
            self.assertIn('set -euo pipefail', read(name), name)

    def test_no_xfel_spinand(self):
        self.assertIsNone(re.search(r'xfel\s+spinand', read('parse_phase2_results.py'), re.I))
        self.assertIsNone(re.search(r'xfel\s+spinand', read('README.md'), re.I))
        for name in SH_FILES:
            self.assertIsNone(re.search(r'xfel\s+spinand', sh_code(name), re.I), name)
        for name in PS1_FILES:
            self.assertIsNone(re.search(r'xfel\s+spinand', ps_code(name), re.I), name)

    def test_no_forbidden_spi_opcodes(self):
        # Never issue the SPI RESET (0xff) or write-enable-class (0x1f) opcodes.
        self.assertNotIn('0xff', read('parse_phase2_results.py'))
        self.assertNotIn('0x1f', read('parse_phase2_results.py'))
        for name in SH_FILES:
            code = sh_code(name)
            self.assertNotIn('0xff', code, name)
            self.assertNotIn('0x1f', code, name)
        for name in PS1_FILES:
            code = ps_code(name)
            self.assertNotIn('0xff', code, name)
            self.assertNotIn('0x1f', code, name)

    def test_phase2b_uses_audited_probe_tools(self):
        t = read('phase2b-wsl.sh')
        self.assertIn('probe-brom-and-wdt.sh', t)
        self.assertIn('fel-catch-disarm.sh', t)
        self.assertIn('fel_spinand_probe_xfel.py', t)
        self.assertIn('arm_gp2_reentry', t)
        self.assertIn('0x07090108', t)
        self.assertIn('0x5aa5a55a', t)
        self.assertIn('rdid_dummy0=', t)

    def test_phase2b_skips_bulk_rom_reads(self):
        runner = sh_code('phase2b-wsl.sh')
        self.assertIn('--skip-brom-dump', runner)
        self.assertNotIn('brom.bin', runner)
        helper = (BRINGUP / 'spl-fel-window' / 'probe-brom-and-wdt.sh').read_text()
        self.assertIn('.catplay-brom.XXXXXXXX', helper)
        self.assertIn('/mnt/*', helper)

    def test_phase2c_zero_nand_touches(self):
        t = read('phase2c-wsl.sh')
        self.assertIsNone(re.search(r'(?i)spinand|mtd', t),
                          'phase2c-wsl.sh must not touch raw or MTD devices')

    def test_phase2c_uses_l3b_load_addresses(self):
        t = read('phase2c-wsl.sh')
        for addr in ('0x28000', '0x41000000', '0x42000000'):
            self.assertIn(addr, t)


class TestPowerShellScripts(unittest.TestCase):
    def test_balanced_braces(self):
        for name in PS1_FILES:
            code = strip_ps_literals(read(name))
            self.assertEqual(code.count('{'), code.count('}'), name)

    def test_no_com_device_filenames(self):
        # Windows treats comN.* as DOS devices; never name a file that way.
        # Comments may mention the rule; executable code must never build
        # such a path (COM4 as a serial port name is fine).
        for name in PS1_FILES:
            code = ps_code_with_literals(name)
            self.assertIsNone(re.search(r'(?i)com[1-9](?:\.[a-z0-9]+|[\\/])', code),
                              f'{name} constructs a comN file name')

    def test_interactive_task_pattern(self):
        for name in PS1_FILES:
            t = read(name)
            self.assertIn('JLAP\\fowlt', t, name)
            self.assertIn('Register-ScheduledTask', t, name)
            self.assertIn('LogonType Interactive', t, name)
            self.assertIn('RunLevel Highest', t, name)

    def test_com4_protocol_framing(self):
        for name in PS1_FILES:
            t = read(name)
            self.assertIn("'HEARTBEAT '", t, name)
            self.assertIn("'CATPLAY_L3B_DIAG '", t, name)
            self.assertIn('REBOOT_FEL', t, name)
        # Only phase 2C drives SH commands over COM4.
        t2c = read('phase2c-ram-preview.ps1')
        self.assertIn("'SH_END rc='", t2c)
        self.assertIn('SH ls /dev/mtd*', t2c)

    def test_tcp_pattern_bound_to_local_ip(self):
        raw = read('phase2c-ram-preview.ps1')
        self.assertIn('GetStream', raw)
        self.assertIn('10.42.0.1', raw)
        self.assertIn("'10.42.0.2'", raw)
        # Receive-only probe: no send-shutdown call in executable code.
        self.assertNotIn('Shutdown', ps_code('phase2c-ram-preview.ps1'))

    def test_powershell_5_compatible_operators(self):
        # Avoid pwsh-only statement operators; the scheduled task host is
        # whichever engine launched the outer script (5.1 or pwsh).
        for name in PS1_FILES:
            code = strip_ps_literals(read(name))
            self.assertIsNone(re.search(r'&&|\|\|', code), name)
            self.assertIsNone(re.search(r'\$null\s*=\s*\$null\s*\?', code), name)

    def test_native_stderr_does_not_abort_under_stop(self):
        # usbipd-win 5.3+ and wsl tools write informational lines to stderr,
        # which PowerShell 5.1 turns into terminating NativeCommandError
        # under $ErrorActionPreference = 'Stop' unless wrapped with 'Continue'.
        for name in PS1_FILES:
            raw = read(name)
            self.assertIn('Invoke-NativeCapture', raw, name)
            self.assertIn("$ErrorActionPreference = 'Continue'", raw, name)


class TestPinnedArtifacts(unittest.TestCase):
    @staticmethod
    def sha(path):
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()

    def test_phase2b_pins_all_artifacts(self):
        wsl = read('phase2b-wsl.sh')
        host = read('phase2b-wdt-fel.ps1')
        for sha in (SHA_PROBE, SHA_PROBE_ENTRY, SHA_SPINAND):
            self.assertIn(sha, wsl)
            self.assertIn(sha, host)

    def test_phase2c_pins_all_artifacts(self):
        wsl = read('phase2c-wsl.sh')
        host = read('phase2c-ram-preview.ps1')
        for sha in (SHA_SPL, SHA_PROPER, SHA_FIT):
            self.assertIn(sha, wsl)
            self.assertIn(sha, host)

    def test_pins_match_real_files(self):
        self.assertEqual(self.sha(SPL_OUT / 'sunxi-spl-wdt-fel-probe.bin'), SHA_PROBE)
        self.assertEqual(self.sha(SPL_OUT / 'sunxi-spl-wdt-fel-probe-entry-0x20.bin'), SHA_PROBE_ENTRY)
        self.assertEqual(self.sha(SPINAND_OUT / 'fel_spinand_probe_sram.bin'), SHA_SPINAND)
        self.assertEqual(self.sha(NAND_OUT / 'stage-n1-ram-preview.fit'), SHA_FIT)

    @unittest.skipUnless(L3B_BOOT_SH.exists(), 'l3b-boot.sh reference not present')
    def test_phase2c_matches_l3b_boot_sh(self):
        # The exact live-pinned helper SPL, U-Boot proper and load addresses
        # must match the proven l3b-boot.sh RAM boot script.
        l3b = L3B_BOOT_SH.read_text(encoding='utf-8')
        self.assertIn(SHA_SPL, l3b)
        self.assertIn(SHA_PROPER, l3b)
        for addr in ('0x28000', '0x41000000', '0x42000000'):
            self.assertIn(addr, l3b)


LOG_2B_OK = """\
PHASE2B_START phase=2b
PHASE2B_STAGE_OK ok=1
PHASE2B_HOME_OK ok=1 home=/root
PHASE2B_XFEL_VERSION_OK ok=1
PHASE2B_BROM_DUMP_OK ok=1 bytes=65536 path=/root/.catplay-brom.ab12cd34/brom.bin
PHASE2B_GP3_INITIAL value=0x00000000
PHASE2B_GP3_CLEARED ok=1 trial=default
PHASE2B_SPINAND_PROBE status=0 rdid_no_dummy=ffcd7171 rdid_dummy0=cd7171cd feat_a0=0x00 feat_b0=0x10 feat_c0=0x00 feat_d0=0x00
PHASE2B_SPINAND_PROBE_OK ok=1
PHASE2B_PROBE_DEFAULT rc=0 exec_rc=0 transitions=2 transition_times=6.12,7.31
PHASE2B_GP3_AFTER_DEFAULT value=0x43504635 retained=1 fel_wait=1
PHASE2B_GP3_CLEARED ok=1 trial=entry_0x20
PHASE2B_PROBE_ENTRY_0X20 rc=7 exec_rc=124 transitions=3 transition_times=0.41,6.09,7.22
PHASE2B_GP3_AFTER_ENTRY_0X20 value=0x43504635 retained=1 fel_wait=1
PHASE2B_GP3_CLEARED ok=1 trial=disarm
PHASE2B_DISARM_TRIAL rc=0 exec_rc=0 mode=0x16aa0000 usb_identity_match=1
PHASE2B_GP3_FINAL value=0x43504635
PHASE2B_FEL_ALIVE_FINAL ok=1
PHASE2B_DONE
"""

LOG_2B_GP3_LOST = LOG_2B_OK.replace(
    'PHASE2B_GP3_AFTER_ENTRY_0X20 value=0x43504635 retained=1 fel_wait=1',
    'PHASE2B_GP3_AFTER_ENTRY_0X20 value=0x00000000 retained=0 fel_wait=1')

LOG_2B_DISARM_FAILED = LOG_2B_OK.replace(
    'PHASE2B_DISARM_TRIAL rc=0 exec_rc=0 mode=0x16aa0000 usb_identity_match=1',
    'PHASE2B_DISARM_TRIAL rc=5 exec_rc=0 mode=0x16aa0000 usb_identity_match=0')

LOG_2B_NO_EXPIRY = LOG_2B_OK.replace(
    'PHASE2B_PROBE_ENTRY_0X20 rc=7 exec_rc=124 transitions=3 transition_times=0.41,6.09,7.22',
    'PHASE2B_PROBE_ENTRY_0X20 rc=7 exec_rc=124 transitions=1 transition_times=0.41')

LOG_2B_SPINAND_MISMATCH = LOG_2B_OK.replace(
    'PHASE2B_SPINAND_PROBE_OK ok=1', 'PHASE2B_SPINAND_PROBE_MISMATCH ok=0')

LOG_2B_ABORTED = """\
PHASE2B_START phase=2b
PHASE2B_STAGE_OK ok=1
PHASE2B_XFEL_VERSION_OK ok=1
PHASE2B_ABORT reason=no_fel_device
"""

LOG_2C_OK = """\
2026-11-26T12:00:00.1234567Z PHASE2C_START phase=2c
PHASE2C_ARTIFACTS_OK ok=1 spl=7555b3b7a1204218d4146ae15a4ee400ebf4adabfc488360e0e431110f7cae0d proper=c96ff38f2542a35c3a9a16244ddd79abd25c19501e7c841f5005bdce8e4907ec fit=4fa237fc82250c793231d8adadb0880e2e861f351f7fd03eb9d41669e6cff197
2026-11-26T12:00:05.0000000Z PHASE2C_XFEL_VERSION_OK ok=1
PHASE2C_SRAM_MEDIA media=unknown
PHASE2C_SPL_HELPER_RETURNED ok=1
PHASE2C_HANDOFF_OK ok=1
PHASE2C_BOOT_DISPATCHED ok=1
2026-11-26T12:01:10.0000000Z PHASE2C_GADGET_ADAPTER ok=1 name="Ethernet 2"
PHASE2C_LOCAL_ADDR ok=1 assigned=0
PHASE2C_COM4_PORT ok=1 port=COM4
PHASE2C_PING ok=1 ncm=1
PHASE2C_STATUS ok=1 ncm=1 zero_nand=1
PHASE2C_WDT ok=1 lines=9
PHASE2C_MEM ok=1 lines=51
PHASE2C_SH_LS_MTD ok=1 rc=1 mtd_listed=0 first="ls: /dev/mtd*: No such file or directory"
PHASE2C_TCP_REACHABLE ok=1 target=10.42.0.2:9001
PHASE2C_DONE
"""

LOG_2C_MTD_PRESENT = LOG_2C_OK.replace(
    'PHASE2C_SH_LS_MTD ok=1 rc=1 mtd_listed=0 first="ls: /dev/mtd*: No such file or directory"',
    'PHASE2C_SH_LS_MTD ok=0 rc=0 mtd_listed=1')

LOG_2C_NO_TCP = LOG_2C_OK.replace(
    'PHASE2C_TCP_REACHABLE ok=1 target=10.42.0.2:9001',
    'PHASE2C_TCP_REACHABLE ok=0')

LOG_2C_STATUS_ZERO_NAND_0 = LOG_2C_OK.replace(
    'PHASE2C_STATUS ok=1 ncm=1 zero_nand=1',
    'PHASE2C_STATUS ok=0 ncm=1 zero_nand=0')

LOG_2C_ABORTED = """\
PHASE2C_START phase=2c
PHASE2C_ARTIFACTS_OK ok=1
PHASE2C_ABORT reason=spl_did_not_return_to_fel
"""


class MockLogMixin:
    def verdict_for(self, phase, text, prefix_bom=False):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / 'mock.log'
            data = text
            if prefix_bom:
                data = '\ufeff' + data
            log.write_text(data, encoding='utf-8')
            events = p2r.load_events([log])
            builder = p2r.BUILDERS[phase]
            return builder(events)


class TestParserPhase2b(MockLogMixin, unittest.TestCase):
    def test_proven_run_recommends_5sfel(self):
        v = self.verdict_for('phase2b', LOG_2B_OK)
        self.assertTrue(v['conclusive'])
        self.assertTrue(v['wdt_in_fel_proven'])
        self.assertTrue(v['gp3_retained'])
        self.assertTrue(v['fel_disarm_proven'])
        self.assertTrue(v['brom_dump_ok'])
        self.assertTrue(v['spinand_probe_ok'])
        self.assertEqual(v['recommended_spl'], '5sfel')
        self.assertEqual(v['missing_tags'], [])

    def test_skipped_brom_dump_does_not_gate_watchdog_proof(self):
        log = re.sub(r'^PHASE2B_BROM_DUMP_OK .*$', 'PHASE2B_BROM_DUMP_SKIPPED reason=independent_diagnostic',
                     LOG_2B_OK, flags=re.M)
        v = self.verdict_for('phase2b', log)
        self.assertFalse(v['brom_dump_ok'])
        self.assertTrue(v['brom_dump_skipped'])
        self.assertTrue(v['conclusive'])
        self.assertEqual(v['recommended_spl'], '5sfel')

    def test_timestamped_and_bom_logs_parse_the_same(self):
        stamped = '\n'.join('2026-11-26T12:00:00.0000000Z ' + line
                            for line in LOG_2B_OK.splitlines()) + '\n'
        self.assertEqual(self.verdict_for('phase2b', stamped)['recommended_spl'], '5sfel')
        self.assertEqual(self.verdict_for('phase2b', LOG_2B_OK, prefix_bom=True)['recommended_spl'], '5sfel')

    def test_gp3_marker_lost_falls_back_to_gp2only(self):
        v = self.verdict_for('phase2b', LOG_2B_GP3_LOST)
        self.assertTrue(v['conclusive'])
        self.assertFalse(v['gp3_retained'])
        self.assertFalse(v['gp3_retained_entry_0x20'])
        self.assertFalse(v['wdt_in_fel_proven'])
        self.assertEqual(v['recommended_spl'], 'gp2only')

    def test_disarm_failure_falls_back_to_gp2only(self):
        v = self.verdict_for('phase2b', LOG_2B_DISARM_FAILED)
        self.assertTrue(v['conclusive'])
        self.assertFalse(v['fel_disarm_proven'])
        self.assertEqual(v['recommended_spl'], 'gp2only')

    def test_no_near_six_transition_is_not_proven(self):
        v = self.verdict_for('phase2b', LOG_2B_NO_EXPIRY)
        self.assertFalse(v['wdt_reset_observed_entry_0x20'])
        self.assertFalse(v['wdt_in_fel_proven'])
        self.assertEqual(v['recommended_spl'], 'gp2only')

    def test_spinand_mismatch_is_inconclusive(self):
        v = self.verdict_for('phase2b', LOG_2B_SPINAND_MISMATCH)
        self.assertFalse(v['conclusive'])
        self.assertFalse(v['spinand_probe_ok'])
        self.assertIsNone(v['recommended_spl'])

    def test_aborted_run_is_inconclusive(self):
        v = self.verdict_for('phase2b', LOG_2B_ABORTED)
        self.assertFalse(v['conclusive'])
        self.assertEqual(v['abort_reason'], 'no_fel_device')
        self.assertIsNone(v['recommended_spl'])
        self.assertIn('PHASE2B_DONE', v['missing_tags'])

    def test_cli_writes_verdict_and_exit_code(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / 'mock.log'
            out = Path(tmp) / 'verdict.json'
            log.write_text(LOG_2B_OK, encoding='utf-8')
            r = subprocess.run(
                ['python3', str(RUNNERS / 'parse_phase2_results.py'),
                 'phase2b', '--log', str(log), '--out', str(out)],
                capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            v = json.loads(out.read_text(encoding='utf-8'))
            self.assertEqual(v['recommended_spl'], '5sfel')

            log.write_text(LOG_2B_ABORTED, encoding='utf-8')
            r = subprocess.run(
                ['python3', str(RUNNERS / 'parse_phase2_results.py'),
                 'phase2b', '--log', str(log), '--out', str(out)],
                capture_output=True, text=True)
            self.assertEqual(r.returncode, 3)
            v = json.loads(out.read_text(encoding='utf-8'))
            self.assertFalse(v['conclusive'])


class TestParserPhase2c(MockLogMixin, unittest.TestCase):
    def test_proven_run(self):
        v = self.verdict_for('phase2c', LOG_2C_OK)
        self.assertTrue(v['conclusive'])
        self.assertTrue(v['artifacts_pinned'])
        self.assertTrue(v['fel_dispatch_ok'])
        self.assertTrue(v['gadget_enumerated'])
        self.assertTrue(v['com4_diag_ok'])
        self.assertTrue(v['zero_nand_confirmed'])
        self.assertTrue(v['wdt_report_ok'])
        self.assertTrue(v['mem_report_ok'])
        self.assertTrue(v['mtd_absent'])
        self.assertTrue(v['ncm_up'])
        self.assertTrue(v['ram_preview_boot_proven'])
        self.assertEqual(v['missing_tags'], [])
        # The SH reply must be tolerated with a nonzero rc as long as no
        # device node was listed (busybox ls on the unmatched glob).
        self.assertEqual(v['sh_ls_mtd']['rc'], '1')

    def test_mtd_listed_fails_the_boot_proof(self):
        v = self.verdict_for('phase2c', LOG_2C_MTD_PRESENT)
        self.assertTrue(v['conclusive'])
        self.assertFalse(v['mtd_absent'])
        self.assertFalse(v['zero_nand_confirmed'])
        self.assertFalse(v['ram_preview_boot_proven'])

    def test_missing_tcp_fails_ncm_up(self):
        v = self.verdict_for('phase2c', LOG_2C_NO_TCP)
        self.assertFalse(v['tcp_reachable'])
        self.assertFalse(v['ncm_up'])
        self.assertFalse(v['ram_preview_boot_proven'])

    def test_status_zero_nand_fails(self):
        v = self.verdict_for('phase2c', LOG_2C_STATUS_ZERO_NAND_0)
        self.assertFalse(v['status_ok'])
        self.assertFalse(v['zero_nand_confirmed'])
        self.assertFalse(v['ram_preview_boot_proven'])

    def test_aborted_dispatch_is_inconclusive(self):
        v = self.verdict_for('phase2c', LOG_2C_ABORTED)
        self.assertFalse(v['conclusive'])
        self.assertEqual(v['abort_reason'], 'spl_did_not_return_to_fel')
        self.assertFalse(v['ram_preview_boot_proven'])
        self.assertIn('PHASE2C_DONE', v['missing_tags'])


if __name__ == '__main__':
    unittest.main()
