"""Static stock V851SE BusyBox compatibility and one-run safety regression."""
from pathlib import Path
import unittest

ROOT=Path(__file__).resolve().parents[1]


class StockCommandCompatibility(unittest.TestCase):
    def test_target_requires_exact_stock_applets_not_unavailable_tools(self):
        s=(ROOT/'ondevice-g1-volatile-once.sh').read_text()
        self.assertNotIn('id -u',s)
        self.assertNotIn('command -v nohup',s)
        self.assertNotIn('nohup ',s)
        self.assertIn("grep -q '^Uid:[[:space:]]*0[[:space:]]' /proc/self/status",s)
        self.assertIn('[ -x /usr/bin/setsid ]',s)
        self.assertIn('/usr/bin/setsid /bin/sh "$0" restore',s)
        self.assertIn('ADB_TRANSPORT_PORT=5555 /usr/bin/setsid /bin/adbd -D',s)

    def test_single_run_has_independent_target_restore(self):
        s=(ROOT/'ondevice-g1-volatile-once.sh').read_text()
        self.assertIn('sleep 38',s)
        self.assertIn('kill -0 "$wpid"',s)
        self.assertIn('restore || log WATCHDOG_RESTORE_FAILED',s)
        self.assertIn('sleep 25',s)
        self.assertIn('SUNXI_UNBOUND',s)
        self.assertIn('STOCK_BOUND_OK',s)
        self.assertNotIn('rm -rf',s)
        self.assertNotIn('/dev/mtd',s)
        self.assertNotIn('nandwrite',s)

    def test_windows_driver_has_detached_guard_and_compatible_launcher(self):
        s=(ROOT/'windows-g1-volatile-once.ps1').read_text()
        self.assertIn("'shell','/usr/bin/setsid','/bin/sh',$remote,'start'",s)
        self.assertNotIn('nohup sh',s)
        self.assertIn('function TestUsbIpdTargetLine',s)
        self.assertIn('function TestStockDescriptorBytesViaWsl',s)
        self.assertIn('Get-PnpDevice -PresentOnly',s)
        self.assertIn(r'Shared \(forced\)',s)
        self.assertIn('fa93fc7eae44a864341b60927565204844a9489fab1d59e205cf29b1ed1319db',s)
        self.assertIn('read_bytes()',s)
        self.assertIn('WaitForExit(12000)',s)
        self.assertNotIn('wc -c /sys/bus/usb/devices/1-1/descriptors',s)
        self.assertIn('-WifiGuard',s)
        self.assertIn('GuardDelaySeconds=165',s)
        self.assertIn('RestoreHome $original',s)
        self.assertIn("if(-not $Execute -and -not $InspectOnly){Log 'Dry-run completed",s)


if __name__ == '__main__':
    unittest.main()
