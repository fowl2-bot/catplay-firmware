#!/usr/bin/env python3
"""Host unit and negative tests for L3 USB CDC-ACM diagnostic init & FIT."""
from __future__ import annotations

import json
import os
from pathlib import Path
import pty
import select
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import unittest

TOOLS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(TOOLS_DIR))
import build_usb_diag_fit as builder  # noqa: E402


def _read_until(fd: int, marker: bytes, timeout: float = 4.0) -> bytes:
    deadline = time.monotonic() + timeout
    buf = bytearray()
    while time.monotonic() < deadline:
        rlist, _, _ = select.select([fd], [], [], 0.1)
        if not rlist:
            continue
        chunk = os.read(fd, 4096)
        if not chunk:
            break
        buf.extend(chunk)
        if marker in buf:
            break
    return bytes(buf)


def _host_gcc_env() -> dict[str, str]:
    return dict(
        os.environ,
        PATH=str(builder.BOOT / 'bin') + ':' + str(builder.BOOT / 'extract/usr/bin') + ':' + os.environ.get('PATH', ''),
        LD_LIBRARY_PATH=str(builder.LIB),
    )


class TestUsbDiagInitAndFit(unittest.TestCase):
    def test_host_execution_configfs_and_commands(self) -> None:
        with tempfile.TemporaryDirectory(prefix='usb_diag_host_') as td:
            root = Path(td)
            exe = root / 'usb_diag_host'
            subprocess.run(
                [
                    str(builder.BOOT / 'bin/gcc'),
                    '-DHOST_TEST',
                    '-O2',
                    '-Wall',
                    '-Wextra',
                    '-Werror',
                    str(TOOLS_DIR / 'usb_diag_init.c'),
                    '-o',
                    str(exe),
                ],
                check=True,
                env=_host_gcc_env(),
                capture_output=True,
                text=True,
                timeout=30,
            )

            mock = root / 'mockroot'
            for rel in (
                'proc',
                'dev',
                'sys/class/udc/musb-hdrc.0.auto',
                'sys/kernel/config/usb_gadget',
                'sys/bus/mmc/devices/mmc1',
                'sys/bus/sdio/devices/mmc1:0001:1',
                'sys/bus/i2c/devices/i2c-0',
                'sys/bus/i2c/devices/i2c-3',
            ):
                (mock / rel).mkdir(parents=True, exist_ok=True)

            (mock / 'proc/version').write_text('Linux version 7.2.13-c2a (mock@host)\n')
            (mock / 'proc/uptime').write_text('12.34 10.00\n')
            (mock / 'proc/meminfo').write_text('MemTotal:          48000 kB\nMemFree:           34000 kB\n')
            (mock / 'sys/class/udc/musb-hdrc.0.auto/state').write_text('configured\n')
            (mock / 'dev/kmsg').write_text('6,0,0,-;sunxi-musb initialized\n6,1,100,-;usb_diag_init ready\n')

            master_fd, slave_fd = pty.openpty()
            try:
                slave_name = os.ttyname(slave_fd)
                os.symlink(slave_name, mock / 'dev/ttyGS0')

                env = dict(os.environ, CATPLAY_DIAG_ROOT=str(mock), CATPLAY_DIAG_MAX_LOOPS='140', CATPLAY_DIAG_TEST_SHORT_STREAM='1')
                proc = subprocess.Popen(
                    [str(exe)],
                    env=env,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                )
                try:
                    boot_out = _read_until(master_fd, b'version="Linux version 7.2.13-c2a', timeout=4.0)
                    self.assertIn(b'CATPLAY_USB_DIAG ready zero_nand=1', boot_out)
                    self.assertIn(b'udc=musb-hdrc.0.auto udc_state=configured', boot_out)

                    os.write(master_fd, b'PI')
                    time.sleep(0.1)
                    os.write(master_fd, b'NG\n')
                    pong = _read_until(master_fd, b'PONG catplay-v851se-ram-diag\n')
                    self.assertIn(b'PONG catplay-v851se-ram-diag\n', pong)
                    self.assertNotIn(b'\x00', boot_out + pong)
                    for bad in (b'PING\x00junk\n', b'PING' + b' ' * 150 + b'\n'):
                        os.write(master_fd, bad)
                        rejected = _read_until(master_fd, b'ERR invalid_line\n')
                        self.assertIn(b'ERR invalid_line\n', rejected)
                        self.assertNotIn(b'PONG', rejected)
                    os.write(master_fd, b'PING\n')
                    self.assertIn(b'PONG catplay-v851se-ram-diag\n', _read_until(master_fd, b'PONG catplay-v851se-ram-diag\n'))

                    os.write(master_fd, b'MEM\n')
                    mem_out = _read_until(master_fd, b'MEM_END')
                    self.assertIn(b'MemTotal:', mem_out)
                    self.assertIn(b'MemFree:', mem_out)

                    os.write(master_fd, b'BUS\n')
                    bus_out = _read_until(master_fd, b'BUS_END')
                    self.assertIn(b'mmc1:0001:1', bus_out)
                    self.assertIn(b'i2c-3', bus_out)

                    os.write(master_fd, b'DMESG\n')
                    dmesg_out = _read_until(master_fd, b'DMESG_END')
                    self.assertIn(b'sunxi-musb initialized', dmesg_out)

                    os.write(master_fd, b'BOGUS\n')
                    self.assertIn(b'ERR unknown_cmd', _read_until(master_fd, b'ERR unknown_cmd'))
                finally:
                    proc.terminate()
                    proc.wait(timeout=5)
            finally:
                os.close(master_fd)
                os.close(slave_fd)

            gadget = mock / 'sys/kernel/config/usb_gadget/catplay_diag'
            self.assertEqual((gadget / 'idVendor').read_text().strip(), '0x1d6b')
            self.assertEqual((gadget / 'idProduct').read_text().strip(), '0x0104')
            self.assertEqual((gadget / 'strings/0x409/manufacturer').read_text().strip(), 'CatPlay')
            self.assertEqual((gadget / 'strings/0x409/serialnumber').read_text().strip(), 'RAM-ONLY-NO-FLASH')
            self.assertEqual((gadget / 'configs/c.1/strings/0x409/configuration').read_text().strip(), 'CDC-ACM Diag')
            self.assertEqual(os.readlink(gadget / 'configs/c.1/acm.usb0'), '../../functions/acm.usb0')
            self.assertEqual((gadget / 'UDC').read_text().strip(), 'musb-hdrc.0.auto')

    def test_host_handles_missing_udc_without_crash(self) -> None:
        with tempfile.TemporaryDirectory(prefix='usb_diag_noudc_') as td:
            root = Path(td)
            exe = root / 'usb_diag_host'
            subprocess.run(
                [str(builder.BOOT / 'bin/gcc'), '-DHOST_TEST', '-O2', str(TOOLS_DIR / 'usb_diag_init.c'), '-o', str(exe)],
                check=True,
                env=_host_gcc_env(),
                capture_output=True,
                timeout=30,
            )
            mock = root / 'mockroot'
            (mock / 'sys/class/udc').mkdir(parents=True)
            # Only sleep loop takes 50 * 100ms = 5s; check process exits cleanly on SIGTERM after seeing no UDC
            proc = subprocess.Popen(
                [str(exe)],
                env=dict(os.environ, CATPLAY_DIAG_ROOT=str(mock)),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            time.sleep(0.3)
            proc.terminate()
            out, _ = proc.communicate(timeout=5)
            self.assertIn('mounting virtual filesystems (zero NAND)', out)
            self.assertFalse((mock / 'sys/kernel/config/usb_gadget/catplay_diag/UDC').exists())

    def test_setup_failure_does_not_bind_udc(self) -> None:
        with tempfile.TemporaryDirectory(prefix='usb_diag_failclosed_') as td:
            root = Path(td)
            exe = root / 'usb_diag_host'
            subprocess.run(
                [str(builder.BOOT / 'bin/gcc'), '-DHOST_TEST', '-O2', '-Wall', '-Wextra', '-Werror',
                 str(TOOLS_DIR / 'usb_diag_init.c'), '-o', str(exe)],
                check=True, env=_host_gcc_env(), capture_output=True, timeout=30,
            )
            for case in ('short_attribute', 'existing_gadget', 'ambiguous_udc', 'missing_configfs'):
                with self.subTest(case=case):
                    mock = root / case
                    (mock / 'sys/class/udc/musb-hdrc.0.auto').mkdir(parents=True)
                    gadget = mock / 'sys/kernel/config/usb_gadget/catplay_diag'
                    if case != 'missing_configfs':
                        gadget.parent.mkdir(parents=True)
                    env = dict(os.environ, CATPLAY_DIAG_ROOT=str(mock))
                    if case == 'short_attribute':
                        env['CATPLAY_DIAG_TEST_SHORT_ATTR'] = '/sys/kernel/config/usb_gadget/catplay_diag/idVendor'
                    elif case == 'existing_gadget':
                        gadget.mkdir()
                        (gadget / 'idVendor').write_text('untouched')
                    elif case == 'ambiguous_udc':
                        (mock / 'sys/class/udc/second').mkdir()
                    run = subprocess.run([str(exe)], env=env, capture_output=True, timeout=5)
                    self.assertIn(b'setup failed; sleeping safely', run.stdout)
                    self.assertNotIn(b'CDC-ACM bound', run.stdout)
                    self.assertFalse((gadget / 'UDC').exists())
                    if case == 'existing_gadget':
                        self.assertEqual((gadget / 'idVendor').read_text(), 'untouched')

    def test_dts_patch_rejects_existing_chosen_or_missing_spi0(self) -> None:
        with self.assertRaises(ValueError):
            builder.patch_dts_for_usb_diag('/ {\n\tchosen {\n\t\tbootargs = "x";\n\t};\n\tdcxo-clk {\n\t};\n};\n')
        with self.assertRaises(ValueError):
            builder.patch_dts_for_usb_diag('/ {\n\tdcxo-clk {\n\t};\n};\n')

    def test_forbidden_token_rejected_in_elf_verifier(self) -> None:
        real_init = builder.DEFAULT_OUT / 'init'
        if not real_init.is_file():
            builder.build(builder.DEFAULT_OUT)
        with tempfile.TemporaryDirectory(prefix='usb_diag_badelf_') as td:
            bad = Path(td) / 'bad_init'
            shutil.copyfile(real_init, bad)
            with bad.open('ab') as f:
                f.write(b'\x00sunxi_dump\x00')
            with self.assertRaises(ValueError):
                builder.verify_usb_diag_elf(bad)

    def test_built_fit_proof_and_native_fixup(self) -> None:
        report = builder.build(builder.DEFAULT_OUT)
        self.assertEqual(report['status'], 'PASS_OFFLINE_HOST_BUILT_NOT_TARGET_EXECUTED')
        self.assertEqual(report['spi0_status'], 'disabled')
        self.assertEqual(report['usb_otg_status'], 'okay')
        self.assertEqual(report['usb_otg_dr_mode'], 'peripheral')
        self.assertTrue(report['native_boot_ramdisk_high_verified'])
        self.assertTrue(report['native_fdt_initrd_verified'])
        self.assertTrue(report['lmb_alloc_failure_negative_verified'])
        self.assertTrue(report['zero_spi_nand_dt_disabled'])
        self.assertFalse(report['ram_boot_verified'])
        self.assertFalse(report['hardware_trial_authorized'])
        proof = json.loads((builder.DEFAULT_OUT / 'proof.json').read_text())
        self.assertEqual(proof['fit_sha256'], report['fit_sha256'])


if __name__ == '__main__':
    unittest.main()
