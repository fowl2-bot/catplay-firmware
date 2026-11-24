"""Actual compiled proper-only U-Boot checks and negative fixtures."""
import importlib.util
from pathlib import Path
import unittest

ROOT=Path(__file__).resolve().parents[2]
spec=importlib.util.spec_from_file_location('proper_candidate',ROOT/'tools/v851se-ram-diag/verify_proper_ram_only.py')
P=importlib.util.module_from_spec(spec)
spec.loader.exec_module(P)

class ProperCandidateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not (P.OUT/'u-boot.bin').is_file():raise unittest.SkipTest('private candidate absent')
        cls.config=(P.OUT/'.config').read_text()
        cls.elf=(P.OUT/'u-boot').read_bytes()
        cls.binary=(P.OUT/'u-boot.bin').read_bytes()
    def test_actual_candidate(self):
        r=P.check(self.config,self.elf,self.binary)
        self.assertEqual(r['linked_entry'],'0x42000000')
        self.assertFalse(r['actual_target_boot_verified'])
        self.assertFalse(r['hardware_trial_authorized'])
    def test_storage_recovery_or_watchdog_reenable_rejected(self):
        for flag in ('SPL','SUNXI_FEL_RECOVERY','MTD','SPI','MMC','WDT','WATCHDOG','SYSRESET_WATCHDOG'):
            with self.subTest(flag=flag),self.assertRaises(ValueError):
                P.check(self.config.replace('# CONFIG_'+flag+' is not set','CONFIG_'+flag+'=y'),self.elf,self.binary)
    def test_wrong_arm_entry_rejected(self):
        mutated=bytearray(self.elf);mutated[24:28]=(0x41000000).to_bytes(4,'little')
        with self.assertRaises(ValueError):P.check(self.config,bytes(mutated),self.binary)
    def test_bootargs_or_command_not_compiled_rejected(self):
        for token in (b'bootargs=rdinit=/init\x00',b'bootcmd='+P.BOOTCMD.encode()+b'\x00'):
            with self.subTest(token=token),self.assertRaises(ValueError):
                P.check(self.config,self.elf,self.binary.replace(token,b'\x00'*len(token),1))
if __name__=='__main__':unittest.main()
