import gzip
import hashlib
import os
from pathlib import Path
import pty
import re
import select
import subprocess
import tempfile
import time
import unittest

import build_nand_stage1_fit as builder
import verify_nand_layout as v


class LayoutTests(unittest.TestCase):
    def test_nand_geometries(self):
        for size in (128 * 1024, 256 * 1024):
            with self.subTest(size=size):
                v.check_nand(block_size=size)

    def test_nand_secure_storage_readonly(self):
        parts = list(v.PARTITIONS)
        parts[2] = ("secure_storage", 4 * v.M, 5 * v.M, False)
        with self.assertRaisesRegex(ValueError, "read-only"):
            v.check_nand(parts)

    def test_nand_overlap(self):
        parts = list(v.PARTITIONS)
        parts[2] = ("secure_storage", 3 * v.M, 5 * v.M, True)
        with self.assertRaisesRegex(ValueError, "overlaps"):
            v.check_nand(parts)

    def test_nand_unaligned_partition(self):
        parts = list(v.PARTITIONS)
        parts[2] = ("secure_storage", 4 * v.M + 1, 5 * v.M, True)
        with self.assertRaisesRegex(ValueError, "unaligned"):
            v.check_nand(parts)

    def test_nand_unsupported_geometry(self):
        with self.assertRaisesRegex(ValueError, "geometry"):
            v.check_nand(block_size=192 * 1024)

    def test_ram_overlap(self):
        with self.assertRaisesRegex(ValueError, "overlaps"):
            v.check_ram([("a", 0x40000000, 0x40200000), ("b", 0x40100000, 0x40300000)])

    def test_ram_bounds(self):
        with self.assertRaisesRegex(ValueError, "out of bounds"):
            v.check_ram([("a", 0x43f00000, 0x44000001)])

    def test_ram_adjacent(self):
        v.check_ram([("a", 0x40000000, 0x42000000), ("b", 0x42000000, 0x44000000)])


class ArtifactTests(unittest.TestCase):
    def test_static_arm_init(self):
        path = v.OUT / "nand_init"
        builder.verify_init_elf(path)
        header = v.run(v.BOOT / "extract/usr/bin/arm-linux-gnueabihf-readelf", "-h", "-l", path)
        self.assertRegex(header, r"Machine:\s+ARM")
        self.assertNotRegex(header, r"\b(INTERP|DYNAMIC)\b")
        self.assertTrue(os.access(path, os.X_OK))

    def test_compiled_dtbs(self):
        for variant, expected in (("ram-preview", "disabled"), ("nand-mtd", "okay")):
            with self.subTest(variant=variant):
                dts = v.verify_dtb(v.OUT / f"board-{variant}.dtb", variant)
                self.assertRegex(dts, rf'spi@4025000\s*\{{[^{{}}]*status = "{expected}";')
                if variant == "nand-mtd":
                    self.assertRegex(dts, r"secure_storage@400000\s*\{[^{}]*read-only;")

    def test_compiled_dtb_rejects_writable_secure_storage(self):
        original = (v.OUT / "board-nand-mtd.dts").read_text()
        modified, count = re.subn(r"(secure_storage@400000[^\n]+) read-only;", r"\1", original)
        self.assertEqual(count, 1)
        with tempfile.TemporaryDirectory(dir=v.OUT) as temp:
            directory = Path(temp)
            source = directory / "unsafe.dts"
            dtb = directory / "unsafe.dtb"
            source.write_text(modified)
            v.run(v.DTC, "-I", "dts", "-O", "dtb", "-o", dtb, source, cwd=directory)
            with self.assertRaisesRegex(ValueError, "read-only"):
                v.verify_dtb(dtb, "nand-mtd")

    def test_ram_flasher_dtb_labels_mtd5_persist_and_enables_spi0(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            dtb = directory / "board-ram-flasher.dtb"
            v.run(v.DTC, "-I", "dts", "-O", "dtb", "-o", dtb,
                  v.ROOT / "out-flasher/board-ram-flasher.dts", cwd=directory)
            dts = v.verify_dtb(dtb, "ram-flasher")
        self.assertRegex(dts, r'persist@2500000\s*\{[^{}]*label = "persist";')
        self.assertNotRegex(dts, r'ubi@2500000')
        self.assertRegex(dts, r'spi@4025000\s*\{[^{}]*status = "okay";')
        self.assertRegex(dts, r'secure_storage@400000\s*\{[^{}]*read-only;')

    def test_fits_sizes_payloads_and_hashes(self):
        _, config = v.reference().HANDOFF.check_sources()
        for variant in v.VARIANTS:
            with self.subTest(variant=variant):
                proof, payloads, _ = v.verify_fit(v.OUT, variant, config)
                self.assertLess(proof["fit_bytes"], 16 * v.M)
                self.assertEqual(proof["hash_count"], 3)
                self.assertEqual(hashlib.sha256(payloads["kernel"]).hexdigest(), v.IMAGE_HASH)

    def test_fit_rejects_bad_hash(self):
        reference = v.reference()
        _, config = reference.HANDOFF.check_sources()
        fit = bytearray((v.OUT / "stage-n1-nand-mtd.fit").read_bytes())
        tree = reference.HANDOFF.F.Fdt(bytes(fit), str(reference.LIBFDT))
        kernel = tree.path("/images/kernel-1")
        start = tree.total + reference.HANDOFF.F.u32(tree.prop(kernel, "data-offset"), "offset")
        fit[start + 64] ^= 1
        with self.assertRaisesRegex(ValueError, "hash mismatch"):
            reference.HANDOFF.selected_payload(bytes(fit), config)

    def test_measured_dram_for_both_artifacts(self):
        report = v.verify_artifacts()
        self.assertEqual(tuple(report), v.VARIANTS)
        for variant, result in report.items():
            with self.subTest(variant=variant):
                expected_len = (v.OUT / "initramfs.cpio.gz").stat().st_size
                for ranges in result["phases"].values():
                    v.check_ram(ranges)
                linux = result["phases"]["Linux entry and initramfs consumption"]
                _, start, end = next(item for item in linux if item[0] == "relocated-initrd")
                self.assertEqual(end - start, expected_len)
                self.assertLessEqual(end, 0x41000000)

    def test_initramfs_contents_and_receiver_regression(self):
        raw = gzip.decompress((v.OUT / "initramfs.cpio.gz").read_bytes())
        entries = {}
        offset = 0
        while offset < len(raw):
            self.assertEqual(raw[offset:offset + 6], b"070701")
            fields = [int(raw[i:i + 8], 16) for i in range(offset + 6, offset + 110, 8)]
            size, name_len = fields[6], fields[11]
            start = offset + 110
            name = raw[start:start + name_len - 1].decode()
            start = v.align_up(start + name_len, 4)
            self.assertNotIn(name, entries)
            entries[name] = (fields[1], raw[start:start + size])
            offset = v.align_up(start + size, 4)
        self.assertEqual(entries["init"], (0o100755, (v.OUT / "nand_init").read_bytes()))
        self.assertEqual(entries["bin/sh"], (0o120777, b"busybox"))
        self.assertEqual(hashlib.sha256(entries["bin/busybox"][1]).hexdigest(), v.BUSYBOX_HASH)
        self.assertEqual(entries["TRAILER!!!"], (0, b""))
        script = entries["etc/l3b-start.sh"][1].decode()
        self.assertEqual(script, (v.ROOT / "l3b-start.sh").read_text())
        self.assertIn("busybox nc -l -s 10.42.0.2 -p 9001", script)
        self.assertIn("wifi_stage_limit_512_blocks=8192", script)
        self.assertIn('ulimit -f "$wifi_stage_limit_512_blocks" && exec', script)
        self.assertIn('= "$wifi_stage_sha256  $archive"', script)
        self.assertIn("e96edef06765d5e966b8250b8f050f44892f1713cb076c0cb59528d23cda6578", script)
        self.assertNotIn("sha256sum -c", script)

    def test_output_manifest(self):
        checksums = {}
        for line in (v.OUT / "SHA256SUMS").read_text().splitlines():
            digest, name = line.split("  ", 1)
            checksums[name] = digest
        self.assertEqual(tuple(checksums), builder.ARTIFACTS)
        for name, expected in checksums.items():
            self.assertEqual(hashlib.sha256((v.OUT / name).read_bytes()).hexdigest(), expected, name)


class SerialProtocolTests(unittest.TestCase):
    def setUp(self):
        self.directory = self.enterContext(tempfile.TemporaryDirectory(dir=v.OUT))
        self.root = Path(self.directory)
        self.exe = self.root / "nand_init_host"
        v.run(v.BOOT / "bin/cc", "-DHOST_TEST", "-O2", "-Wall", "-Wextra", "-Werror",
              v.ROOT / "nand_init.c", "-o", self.exe, cwd=self.root)
        self.mock = self.root / "mock"
        for directory in ("proc", "dev", "sys/kernel/config/usb_gadget",
                          "sys/class/udc/mock-musb", "sys/class/watchdog/watchdog0",
                          "sys/module/watchdog/parameters", "sys/bus/i2c/devices/i2c-0"):
            (self.mock / directory).mkdir(parents=True, exist_ok=True)
        for path, value in (("proc/version", "Linux mock\n"), ("proc/uptime", "0.0 0.0\n"),
                            ("proc/meminfo", "MemTotal: 64000 kB\n"),
                            ("dev/kmsg", "mock kernel message\n"),
                            ("sys/class/udc/mock-musb/state", "configured\n")):
            (self.mock / path).write_text(value)
        self.master, self.slave = pty.openpty()
        self.addCleanup(os.close, self.master)
        self.addCleanup(os.close, self.slave)
        (self.mock / "dev/ttyGS0").symlink_to(os.ttyname(self.slave))

    def start(self, **overrides):
        env = dict(os.environ, CATPLAY_DIAG_ROOT=str(self.mock), CATPLAY_DIAG_MAX_LOOPS="200",
                   **overrides)
        proc = subprocess.Popen([self.exe], env=env, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL)

        def stop():
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=5)

        self.addCleanup(stop)
        return proc

    def receive(self, end):
        buffer = bytearray()
        deadline = time.monotonic() + 5
        while end not in buffer and time.monotonic() < deadline:
            if select.select([self.master], [], [], .1)[0]:
                buffer.extend(os.read(self.master, 4096))
        self.assertIn(end, buffer)
        return bytes(buffer)

    def command(self, command, end):
        os.write(self.master, command + b"\n")
        return self.receive(end)

    def test_commands_and_watchdog_status(self):
        proc = self.start()
        banner = self.receive(b'version="Linux mock"')
        self.assertIn(b"ready zero_nand=1", banner)
        self.assertIn(b"ncm=1", banner)
        self.command(b"PING", b"PONG catplay-v851se-ram-diag ncm=1\n")
        self.assertIn(b"/dev/watchdog0=0 bootstatus=unknown",
                      self.command(b"WDT", b"WDT_END\n"))

        for node in ("mtd0", "watchdog", "watchdog0"):
            (self.mock / "dev" / node).touch()
        (self.mock / "sys/class/watchdog/watchdog0/bootstatus").write_text("32\n")
        (self.mock / "sys/class/watchdog/watchdog0/state").write_text("active\n")
        (self.mock / "sys/module/watchdog/parameters/handle_boot_enabled").write_text("Y\n")
        self.assertIn(b"zero_nand=0", self.command(b"STATUS", b'version="Linux mock"'))
        watchdogs = self.command(b"WDT", b"WDT_END\n")
        self.assertIn(b"/dev/watchdog=1", watchdogs)
        self.assertIn(b"/dev/watchdog0=1 bootstatus=32 state=active", watchdogs)
        self.assertIn(b"handle_boot_enabled=Y", watchdogs)
        self.assertIn(b"MemTotal: 64000 kB", self.command(b"MEM", b"MEM_END\n"))
        self.assertIn(b"i2c-0", self.command(b"BUS", b"BUS_END\n"))
        self.assertIn(b"mock kernel message", self.command(b"DMESG", b"DMESG_END\n"))
        self.assertIn(b"mock-shell\n", self.command(b"SH echo mock-shell", b"SH_END rc=0\n"))
        self.command(b"REBOOT_FEL", b"OK rebooting to fel\n")
        self.assertEqual(proc.wait(timeout=5), 0)

    def test_ram_flasher_sh_timeout_is_300s(self):
        exe = self.root / "nand_init_flasher_host"
        v.run(v.BOOT / "bin/cc", "-DHOST_TEST", "-DCATPLAY_RAM_FLASHER=1",
              "-O2", "-Wall", "-Wextra", "-Werror", v.ROOT / "nand_init.c",
              "-o", exe, cwd=self.root)
        self.assertIn(b"[TIMEOUT 300s]", exe.read_bytes())
        self.assertNotIn(b"[TIMEOUT 30s]", exe.read_bytes())
        self.assertIn(b"[TIMEOUT 30s]", self.exe.read_bytes())

    def test_acm_survives_ncm_failure(self):
        self.start(CATPLAY_TEST_FAIL_NCM="1")
        self.assertIn(b"ncm=0", self.receive(b'version="Linux mock"'))
        self.command(b"PING", b"PONG catplay-v851se-ram-diag ncm=0\n")
        gadget = self.mock / "sys/kernel/config/usb_gadget/catplay_diag"
        self.assertTrue((gadget / "configs/c.1/acm.usb0").is_symlink())
        self.assertFalse((gadget / "configs/c.1/ncm.usb0").exists())


if __name__ == "__main__":
    unittest.main()
