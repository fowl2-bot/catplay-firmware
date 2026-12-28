#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Offline unit tests for the F35SQA001G UBI rootfs builder and verifier.

All fixtures are strictly synthetic: a dummy ``catplay_c2a`` shell stub,
dummy ``.ko`` files with random bytes and dummy configs. No private data,
no real firmware, no hardware access. Everything runs inside this
directory's ``.test-tmp`` scratch folder, which is removed afterwards.
"""

from __future__ import annotations

import io
import os
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
import unittest
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import build_ubi_rootfs as builder  # noqa: E402
import verify_ubi_image as verifier  # noqa: E402

SCRATCH = os.path.join(HERE, ".test-tmp")

SYNTH_ROOTFS_PEBS = 3
SYNTH_PERSIST_PEBS = 2


def make_stage_dir(base: str) -> str:
    """A synthetic /opt/catplay payload: dummy app, modules, configs."""
    stage = os.path.join(base, "catplay-stage")
    os.makedirs(os.path.join(stage, "bin"), exist_ok=True)
    os.makedirs(os.path.join(stage, "modules"), exist_ok=True)
    with open(os.path.join(stage, "bin", "catplay_c2a"), "w") as fh:
        fh.write("#!/bin/busybox sh\n# synthetic dummy app\nexec /bin/busybox true\n")
    os.chmod(os.path.join(stage, "bin", "catplay_c2a"), 0o755)
    for idx, mod in enumerate(builder.MODULE_ORDER):
        with open(os.path.join(stage, "modules", f"{mod}.ko"), "wb") as fh:
            fh.write(struct.pack("<Q", 0xD15EA5E ^ idx) + os.urandom(64))
    with open(os.path.join(stage, "release.txt"), "w") as fh:
        fh.write("synthetic stage fixture v1\n")
    return stage


class ScratchMixin:
    """Per-test scratch directory inside the project tree."""

    def setUp(self) -> None:
        os.makedirs(SCRATCH, exist_ok=True)
        self.tmp = tempfile.mkdtemp(prefix="t-", dir=SCRATCH)
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)


# --------------------------------------------------------------------------
# CRC convention
# --------------------------------------------------------------------------
class TestUbiCrcConvention(ScratchMixin, unittest.TestCase):

    def test_known_vectors(self):
        # standard CRC-32("123456789") = 0xCBF43926; UBI stores the
        # un-inverted kernel crc32_le value instead.
        self.assertEqual(builder.ubi_crc32(b"123456789"), 0x340BC6D9)
        self.assertEqual(zlib.crc32(b"123456789") ^ 0xFFFFFFFF, 0x340BC6D9)
        # canonical CRC of the 168 zero bytes of an empty vtbl record
        self.assertEqual(builder.ubi_crc32(b"\x00" * 168), 0xF116C36B)

    def test_builder_and_verifier_agree(self):
        blob = os.urandom(2048)
        self.assertEqual(builder.ubi_crc32(blob), verifier.ubi_crc32(blob))

    def test_matches_nand_init_bitwise_loop(self):
        # independent re-implementation of nand_init.c valid_ubi_header()
        def nand_init_crc(buf):
            crc = 0xFFFFFFFF
            for b in buf:
                crc ^= b
                for _ in range(8):
                    crc = (crc >> 1) ^ (0xEDB88320 & (0 - (crc & 1) & 0xFFFFFFFF))
            return crc & 0xFFFFFFFF

        blob = os.urandom(512)
        self.assertEqual(verifier.ubi_crc32(blob), nand_init_crc(blob))
        self.assertEqual(builder.ubi_crc32(blob), nand_init_crc(blob))

    def test_ec_and_vid_headers_roundtrip(self):
        ec = builder.pack_ec_hdr(7, builder.VID_HDR_OFFSET,
                                  builder.DATA_OFFSET, 0x11223344)
        parsed = verifier.parse_ec_hdr(ec, 0)
        self.assertEqual(parsed["ec"], 7)
        self.assertEqual(parsed["image_seq"], 0x11223344)
        vid = builder.pack_vid_hdr(builder.UBI_VID_DYNAMIC, 0, 5, data_size=123)
        self.assertEqual(verifier.parse_vid_hdr(vid, 0, 0)["lnum"], 5)


# --------------------------------------------------------------------------
# Geometry
# --------------------------------------------------------------------------
class TestF35Geometry(ScratchMixin, unittest.TestCase):

    def test_geometry(self):
        self.assertEqual(builder.PEB_SIZE, 131072)
        self.assertEqual(builder.MIN_IO_SIZE, 2048)
        self.assertEqual(builder.SUB_PAGE_SIZE, 2048)
        self.assertEqual(builder.VID_HDR_OFFSET, 2048)
        self.assertEqual(builder.DATA_OFFSET, 4096)
        self.assertEqual(builder.LEB_SIZE, 126976)
        self.assertEqual(builder.UBI_BYTES, 0x05B00000)
        self.assertEqual(builder.TOTAL_PEBS, 728)
        self.assertEqual(builder.RESERVE_PEBS, 15)
        self.assertEqual(builder.MAX_USABLE_PEBS, 728 - 15)
        self.assertEqual(builder.UBI_BYTES,
                         0x08000000 - 0x02500000)

    def test_geometry_relations(self):
        # libubigen derivation: vid@2048, data@4096, leb = peb - 4096
        self.assertEqual(builder.LEB_SIZE,
                         builder.PEB_SIZE - builder.DATA_OFFSET)
        self.assertEqual(builder.VTBL_BYTES,
                         128 * builder.VTBL_RECORD_SIZE)
        self.assertLessEqual(builder.VTBL_BYTES, builder.LEB_SIZE)

    def test_module_order_is_proven_six(self):
        self.assertEqual(builder.MODULE_ORDER,
                         ("aic8800_bsp", "aic8800_fdrv", "crc_ccitt",
                          "btrtl", "hci_uart", "aic8800_btlpm"))
        self.assertEqual(len(builder.MODULE_ORDER), 6)


# --------------------------------------------------------------------------
# Builder CLI end-to-end (synthetic payloads)
# --------------------------------------------------------------------------
class SyntheticBuildBase(ScratchMixin, unittest.TestCase):
    extra_args: list = []

    @classmethod
    def _build(cls, tmp: str, argv_extra: list) -> subprocess.CompletedProcess:
        stage = make_stage_dir(tmp)
        out = os.path.join(tmp, "out")
        return subprocess.run(
            [sys.executable, os.path.join(HERE, "build_ubi_rootfs.py"),
             "--stage-dir", stage, "--output-dir", out, *argv_extra],
            capture_output=True, text=True, timeout=300)

    def do_build(self, argv_extra: list, out_name: str = "out") -> tuple:
        stage = make_stage_dir(self.tmp)
        out = os.path.join(self.tmp, out_name)
        proc = subprocess.run(
            [sys.executable, os.path.join(HERE, "build_ubi_rootfs.py"),
             "--stage-dir", stage, "--output-dir", out, *argv_extra],
            capture_output=True, text=True, timeout=300)
        return proc, out, os.path.join(out, "ubi.img")


class TestSyntheticBuild(SyntheticBuildBase):

    def test_build_and_verify_ok(self):
        proc, out, image = self.do_build(["--synthetic"])
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        self.assertTrue(os.path.isfile(image))
        self.assertEqual(os.path.getsize(image),
                         (2 + SYNTH_ROOTFS_PEBS + SYNTH_PERSIST_PEBS)
                         * builder.PEB_SIZE)
        rep = verifier.verify_image(image)
        self.assertEqual(rep.errors, [], msg="; ".join(rep.errors))
        self.assertEqual(rep.layout_pebs, [0, 1])
        self.assertIn("rootfs", (rep.volumes[0]["name"]))
        self.assertEqual(rep.volumes[1]["name"], "persist")
        self.assertEqual(rep.volumes[0]["reserved_pebs"], SYNTH_ROOTFS_PEBS)
        self.assertEqual(rep.volumes[1]["reserved_pebs"], SYNTH_PERSIST_PEBS)

    def test_cli_verifier_accepts(self):
        _, out, image = self.do_build(["--synthetic"])
        proc = subprocess.run(
            [sys.executable, os.path.join(HERE, "verify_ubi_image.py"), image],
            capture_output=True, text=True, timeout=300)
        self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)
        self.assertIn("VERIFY OK", proc.stdout)

    def test_report_and_cfg_written(self):
        _, out, image = self.do_build(["--synthetic"])
        for name in ("ubi-build-report.txt", "ubinize.cfg"):
            self.assertTrue(os.path.isfile(os.path.join(out, name)), name)
        with open(os.path.join(out, "ubi-build-report.txt")) as fh:
            report = fh.read()
        self.assertIn("SYNTHETIC", report)
        self.assertIn(f"peb_size={builder.PEB_SIZE}", report)

    def test_static_rootfs_build_verifies(self):
        proc, out, image = self.do_build(
            ["--synthetic", "--rootfs-vol-type", "static"])
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        rep = verifier.verify_image(image)
        self.assertEqual(rep.errors, [], msg="; ".join(rep.errors))
        self.assertEqual(rep.volumes[0]["vol_type"], verifier.UBI_VID_STATIC)
        # static LEB data CRCs were validated per LEB by the verifier

    def test_deterministic_image_seq_option(self):
        _, _, image = self.do_build(["--synthetic", "--image-seq", "0x41424344"])
        with open(image, "rb") as fh:
            first = fh.read(builder.PEB_SIZE)
        self.assertEqual(verifier.parse_ec_hdr(first, 0)["image_seq"],
                         0x41424344)

    def test_synthetic_payload_deterministic(self):
        a = builder.synthetic_payload(2, seed=0x52524F00)
        b = builder.synthetic_payload(2, seed=0x52524F00)
        self.assertEqual(a, b)
        self.assertEqual(len(a), 2 * builder.LEB_SIZE)
        self.assertNotEqual(a, builder.synthetic_payload(2, seed=0x1))


# --------------------------------------------------------------------------
# Corruption / overflow rejection (verifier must fail closed)
# --------------------------------------------------------------------------
class CorruptionBase(SyntheticBuildBase):
    def setUp(self):
        super().setUp()
        proc, out, image = self.do_build(["--synthetic"])
        assert proc.returncode == 0, proc.stderr
        self.image = image
        self.out = out

    def mutated(self, name: str) -> str:
        dst = os.path.join(self.tmp, name)
        shutil.copyfile(self.image, dst)
        return dst

    @staticmethod
    def reread(path: str) -> list:
        rep = verifier.verify_image(path)
        return rep.errors

    def rebuild_layout_pebs(self, path: str, vtbl_records: dict) -> None:
        """Rewrite PEB 0/1 with a new volume table (valid CRCs)."""
        vtbl = builder.build_volume_table(vtbl_records)
        with open(path, "r+b") as fh:
            for lnum in (0, 1):
                peb = bytearray(builder.pack_layout_peb(vtbl, lnum, ec=0,
                                                         image_seq=0x53594E54))
                fh.seek(lnum * builder.PEB_SIZE)
                fh.write(peb)

    def rebuild_data_peb(self, path: str, pnum: int, new_peb: bytes) -> None:
        with open(path, "r+b") as fh:
            fh.seek(pnum * builder.PEB_SIZE)
            fh.write(new_peb)


class TestCorruptionRejection(CorruptionBase):

    def test_ec_magic_corruption_rejected(self):
        dst = self.mutated("ec-magic.img")
        with open(dst, "r+b") as fh:
            fh.seek(3 * builder.PEB_SIZE)
            fh.write(b"\x00")          # "UBI#" -> "UBI\x00"
        errs = self.reread(dst)
        self.assertTrue(any("bad EC magic" in e for e in errs), errs)

    def test_ec_crc_corruption_rejected(self):
        dst = self.mutated("ec-crc.img")
        with open(dst, "r+b") as fh:
            fh.seek(2 * builder.PEB_SIZE + 60)
            fh.write(b"\xff\xff\xff\xff")
        errs = self.reread(dst)
        self.assertTrue(any("EC header CRC mismatch" in e for e in errs), errs)

    def test_vid_magic_corruption_rejected(self):
        dst = self.mutated("vid-magic.img")
        with open(dst, "r+b") as fh:
            fh.seek(4 * builder.PEB_SIZE + builder.VID_HDR_OFFSET)
            fh.write(b"\x00")
        errs = self.reread(dst)
        self.assertTrue(any("bad VID magic" in e for e in errs), errs)

    def test_vid_crc_corruption_rejected(self):
        dst = self.mutated("vid-crc.img")
        with open(dst, "r+b") as fh:
            fh.seek(4 * builder.PEB_SIZE + builder.VID_HDR_OFFSET + 60)
            fh.write(b"\x00\x00\x00\x00")
        errs = self.reread(dst)
        self.assertTrue(any("VID header CRC mismatch" in e for e in errs), errs)

    def test_vtbl_crc_corruption_rejected(self):
        dst = self.mutated("vtbl-crc.img")
        # record 0 (rootfs) CRC lives at data_offset + 168 in the PEB-0 copy
        with open(dst, "r+b") as fh:
            fh.seek(builder.DATA_OFFSET + 168)
            fh.write(b"\x00\x00\x00\x00")
        errs = self.reread(dst)
        self.assertTrue(any("volume table record 0" in e and "CRC" in e
                            for e in errs), errs)

    def test_volume_rename_rejected(self):
        dst = self.mutated("rename.img")
        records = {
            0: builder.pack_vtbl_record(3, 1, 0, builder.UBI_VID_DYNAMIC,
                                        "notrootfs"),
            1: builder.pack_vtbl_record(2, 1, 0, builder.UBI_VID_DYNAMIC,
                                        "persist"),
        }
        self.rebuild_layout_pebs(dst, records)
        errs = self.reread(dst)
        self.assertTrue(any("is named" in e and "rootfs" in e for e in errs),
                        errs)

    def test_budget_overrun_rejected(self):
        dst = self.mutated("overrun.img")
        records = {
            0: builder.pack_vtbl_record(700, 1, 0, builder.UBI_VID_DYNAMIC,
                                        "rootfs"),
            1: builder.pack_vtbl_record(64, 1, 0, builder.UBI_VID_DYNAMIC,
                                        "persist"),
        }
        self.rebuild_layout_pebs(dst, records)
        errs = self.reread(dst)
        self.assertTrue(any("volume budget overrun" in e for e in errs), errs)

    def test_single_volume_hogging_budget_rejected(self):
        dst = self.mutated("hog.img")
        records = {
            0: builder.pack_vtbl_record(712, 1, 0, builder.UBI_VID_DYNAMIC,
                                        "rootfs"),
        }
        self.rebuild_layout_pebs(dst, records)
        errs = self.reread(dst)
        self.assertTrue(any("exceeds the" in e and "usable" in e
                            for e in errs), errs)

    def test_image_seq_mismatch_rejected(self):
        dst = self.mutated("imgseq.img")
        with open(dst, "r+b") as fh:
            fh.seek(5 * builder.PEB_SIZE)
            peb = bytearray(fh.read(builder.PEB_SIZE))
            peb[0:64] = builder.pack_ec_hdr(0, builder.VID_HDR_OFFSET,
                                            builder.DATA_OFFSET, 0xDEADBEEF)
            fh.seek(5 * builder.PEB_SIZE)
            fh.write(peb)
        errs = self.reread(dst)
        self.assertTrue(any("inconsistent image_seq" in e for e in errs), errs)

    def test_duplicate_lnum_rejected(self):
        dst = self.mutated("duplnum.img")
        with open(dst, "r+b") as fh:
            fh.seek(4 * builder.PEB_SIZE)
            peb = bytearray(fh.read(builder.PEB_SIZE))
        vid = builder.pack_vid_hdr(builder.UBI_VID_DYNAMIC, 0, lnum=0,
                                   data_pad=0)
        peb[builder.VID_HDR_OFFSET:builder.VID_HDR_OFFSET + 64] = vid
        self.rebuild_data_peb(dst, 4, bytes(peb))     # copy of rootfs LEB 0
        errs = self.reread(dst)
        self.assertTrue(any("maps to multiple PEBs" in e for e in errs), errs)

    def test_lnum_gap_rejected(self):
        dst = self.mutated("gap.img")
        with open(dst, "r+b") as fh:
            data = fh.read()
        # drop the rootfs LEB 1 PEB (PEB 3): lnum sequence 0,2,3...
        pebs = [data[i:i + builder.PEB_SIZE]
                for i in range(0, len(data), builder.PEB_SIZE)]
        del pebs[3]
        with open(dst, "wb") as fh:
            fh.write(b"".join(pebs))
        errs = self.reread(dst)
        self.assertTrue(any("not contiguous" in e for e in errs), errs)

    def test_truncated_image_rejected(self):
        dst = self.mutated("trunc.img")
        with open(dst, "r+b") as fh:
            fh.truncate(os.path.getsize(dst) - 1000)
        errs = self.reread(dst)
        self.assertTrue(any("not a multiple" in e for e in errs), errs)

    def test_partition_overrun_rejected(self):
        # 7-PEB image against a 5-PEB partition budget
        errs = verifier.verify_image(self.image, total_pebs=5).errors
        self.assertTrue(any("overrunning the 5-PEB" in e for e in errs), errs)

    def test_layout_volume_missing_rejected(self):
        dst = self.mutated("nolayout.img")
        with open(dst, "r+b") as fh:
            fh.seek(0)
            fh.write(b"\xff" * (2 * builder.PEB_SIZE))
        errs = self.reread(dst)
        self.assertTrue(any("layout volume" in e for e in errs), errs)

    def test_nand_init_gate_offset_mismatch_rejected(self):
        # attach gate expects the VID header at 2048; if the consumer geometry
        # expected something else the verifier fails closed
        errs = verifier.verify_image(self.image,
                                     vid_hdr_offset=4096,
                                     data_offset=8192).errors
        self.assertTrue(any("attach gate" in e or
                            "does not match" in e for e in errs), errs)

    def test_unknown_volume_rejected(self):
        dst = self.mutated("orphan.img")
        with open(dst, "r+b") as fh:
            fh.seek(4 * builder.PEB_SIZE)
            peb = bytearray(fh.read(builder.PEB_SIZE))
        vid = builder.pack_vid_hdr(builder.UBI_VID_DYNAMIC, 5, lnum=0,
                                   data_pad=0)
        peb[builder.VID_HDR_OFFSET:builder.VID_HDR_OFFSET + 64] = vid
        self.rebuild_data_peb(dst, 4, bytes(peb))
        errs = self.reread(dst)
        self.assertTrue(any("has no volume table record" in e for e in errs),
                        errs)

    def test_static_data_corruption_rejected(self):
        proc, out, image = self.do_build(["--synthetic",
                                          "--rootfs-vol-type", "static"],
                                         out_name="out-static")
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        with open(image, "r+b") as fh:
            fh.seek(2 * builder.PEB_SIZE + builder.DATA_OFFSET + 500)
            original = fh.read(1)
            fh.seek(2 * builder.PEB_SIZE + builder.DATA_OFFSET + 500)
            fh.write(bytes([original[0] ^ 0x40]))
        errs = self.reread(image)
        self.assertTrue(any("static data CRC mismatch" in e for e in errs),
                        errs)

    def test_empty_image_rejected(self):
        dst = os.path.join(self.tmp, "empty.img")
        with open(dst, "wb"):
            pass
        errs = self.reread(dst)
        self.assertTrue(any("image is empty" in e for e in errs), errs)


# --------------------------------------------------------------------------
# Generated hooks and ubinize.cfg
# --------------------------------------------------------------------------
class TestHooksAndCfg(ScratchMixin, unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        os.makedirs(SCRATCH, exist_ok=True)
        cls.tmp = tempfile.mkdtemp(prefix="hooks-", dir=SCRATCH)
        stage = make_stage_dir(cls.tmp)
        cls.out = os.path.join(cls.tmp, "out")
        proc = subprocess.run(
            [sys.executable, os.path.join(HERE, "build_ubi_rootfs.py"),
             "--stage-dir", stage, "--output-dir", cls.out, "--synthetic"],
            capture_output=True, text=True, timeout=300)
        assert proc.returncode == 0, proc.stderr
        cls.stage_dir = os.path.join(cls.out, "rootfs-staging", "opt", "catplay")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def read(self, name):
        with open(os.path.join(self.stage_dir, name)) as fh:
            return fh.read()

    def test_hooks_exist_and_executable(self):
        for name in ("start-bt.sh", "start-wifi.sh"):
            path = os.path.join(self.stage_dir, name)
            self.assertTrue(os.path.isfile(path), name)
            self.assertTrue(os.access(path, os.X_OK), name)

    def test_proven_six_module_order_preserved(self):
        import re
        modules = []
        for name in ("start-bt.sh", "start-wifi.sh"):
            for line in self.read(name).splitlines():
                m = re.search(r"^\s*for m in ([A-Za-z0-9_ ]+); do$", line)
                if m:
                    modules.extend(m.group(1).split())
        self.assertEqual(tuple(modules), builder.MODULE_ORDER)

    def test_wifi_hook_reads_runtime_config_from_persist(self):
        wifi = self.read("start-wifi.sh")
        self.assertIn('PERSIST="${CATPLAY_PERSIST:-/mnt/persist}"', wifi)
        self.assertIn('HOSTAPD_CONF="$PERSIST/catplay/hostapd.conf"', wifi)

    def test_no_hardcoded_credentials(self):
        for name in ("start-bt.sh", "start-wifi.sh"):
            content = self.read(name)
            self.assertNotIn("ssid=", content)
            self.assertNotIn("wpa_passphrase=", content)
            self.assertNotIn("psk=", content)

    def test_hooks_preserve_diagnostic_gadget(self):
        for name in ("start-bt.sh", "start-wifi.sh"):
            content = self.read(name)
            self.assertNotIn("usb_gadget", content)
            self.assertNotIn("UDC", content)
            self.assertNotIn("rfkill", content)

    def test_hooks_always_exit_zero(self):
        for name in ("start-bt.sh", "start-wifi.sh"):
            content = self.read(name)
            self.assertNotIn("exit 1", content)
            self.assertGreaterEqual(content.count("exit 0"), 1)
        self.assertGreaterEqual(self.read("start-wifi.sh").count("exit 0"), 4)

    def test_placeholder_guard_rejects_example_config(self):
        wifi = self.read("start-wifi.sh")
        self.assertIn('grep -q "CHANGE_ME_"', wifi)

    def test_example_config_has_placeholders_only(self):
        example = os.path.join(self.out, "persist-staging", "catplay",
                               "hostapd.conf.example")
        with open(example) as fh:
            content = fh.read()
        self.assertIn("CHANGE_ME_SSID", content)
        self.assertIn("CHANGE_ME_PASSPHRASE", content)
        self.assertIn("never", content.lower())       # "never read at runtime"

    def test_persist_overlay_dirs_prepopulated(self):
        for sub in ("upper", "work"):
            self.assertTrue(os.path.isdir(
                os.path.join(self.out, "persist-staging", sub)), sub)

    def test_ubinize_cfg_structure(self):
        with open(os.path.join(self.out, "ubinize.cfg")) as fh:
            cfg = fh.read()
        self.assertIn("[rootfs-volume]", cfg)
        self.assertIn("[persist-volume]", cfg)
        for key in ("vol_id=0", "vol_id=1", "vol_name=rootfs",
                    "vol_name=persist", "vol_type=dynamic",
                    "vol_alignment=1", "mode=ubi",
                    "image=rootfs.ubifs", "image=persist.ubifs"):
            self.assertIn(key, cfg)
        for line in cfg.splitlines():
            if line.startswith("vol_size="):
                self.assertEqual(int(line.split("=")[1]) % builder.LEB_SIZE, 0)

    def test_ubinize_cfg_documents_invocation(self):
        with open(os.path.join(self.out, "ubinize.cfg")) as fh:
            cfg = fh.read()
        self.assertIn(f"ubinize -p {builder.PEB_SIZE}", cfg)
        self.assertIn(f"-m {builder.MIN_IO_SIZE}", cfg)
        self.assertIn(f"-s {builder.SUB_PAGE_SIZE}", cfg)
        self.assertIn(f"-O {builder.VID_HDR_OFFSET}", cfg)
        self.assertIn(f"{builder.TOTAL_PEBS} PEBs total", cfg)
        self.assertIn(f"{builder.RESERVE_PEBS} reserved for bad blocks", cfg)


# --------------------------------------------------------------------------
# Pure-Python packer paths and failure modes
# --------------------------------------------------------------------------
class TestBuilderPaths(ScratchMixin, unittest.TestCase):
    _build_count = 0

    def build(self, argv_extra: list, env_path: str | None = None) -> tuple:
        stage = make_stage_dir(self.tmp)
        TestBuilderPaths._build_count += 1
        out = os.path.join(self.tmp, f"out-{TestBuilderPaths._build_count}")
        env = dict(os.environ)
        if env_path is not None:
            env["PATH"] = env_path
        proc = subprocess.run(
            [sys.executable, os.path.join(HERE, "build_ubi_rootfs.py"),
             "--stage-dir", stage, "--output-dir", out, *argv_extra],
            capture_output=True, text=True, timeout=300, env=env)
        return proc, out

    def test_prebuilt_payloads_pack_and_verify(self):
        rootfs_payload = os.urandom(2 * builder.LEB_SIZE + 4096)
        persist_payload = os.urandom(builder.LEB_SIZE)
        rf = os.path.join(self.tmp, "rootfs.ubifs")
        pf = os.path.join(self.tmp, "persist.ubifs")
        with open(rf, "wb") as fh:
            fh.write(rootfs_payload)
        with open(pf, "wb") as fh:
            fh.write(persist_payload)
        proc, out = self.build(["--rootfs-image", rf, "--persist-image", pf])
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        image = os.path.join(out, "ubi.img")
        rep = verifier.verify_image(image)
        self.assertEqual(rep.errors, [], msg="; ".join(rep.errors))
        # rootfs carries 3 LEBs (2 full + partial), persist 1
        self.assertEqual(rep.volumes[0]["reserved_pebs"], 3)
        self.assertEqual(rep.volumes[1]["reserved_pebs"], 64)  # default size

    def test_emit_only_path_fails_clearly_without_tools(self):
        # PATH cleared -> mkfs.ubifs/ubinize cannot be found even if installed
        proc, out = self.build([], env_path="")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("BUILD ERROR", proc.stderr)
        self.assertIn("mkfs.ubifs", proc.stderr)
        self.assertIn("No ubi.img was produced", proc.stderr)
        # ubinize-ready staging and cfg were still emitted
        self.assertTrue(os.path.isfile(os.path.join(out, "ubinize.cfg")))
        hooks = os.path.join(out, "rootfs-staging", "opt", "catplay")
        for name in ("start-bt.sh", "start-wifi.sh"):
            self.assertTrue(os.path.isfile(os.path.join(hooks, name)))

    def test_stage_tar_path_builds(self):
        stage = make_stage_dir(self.tmp)
        tar_path = os.path.join(self.tmp, "stage.tar.gz")
        with tarfile.open(tar_path, "w:gz") as tf:
            tf.add(stage, arcname="catplay-stage")
        out = os.path.join(self.tmp, "out-tar")
        proc = subprocess.run(
            [sys.executable, os.path.join(HERE, "build_ubi_rootfs.py"),
             "--stage-tar", tar_path, "--output-dir", out, "--synthetic"],
            capture_output=True, text=True, timeout=300)
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        rep = verifier.verify_image(os.path.join(out, "ubi.img"))
        self.assertEqual(rep.errors, [], msg="; ".join(rep.errors))

    def test_stage_tar_path_traversal_rejected(self):
        make_stage_dir(self.tmp)
        tar_path = os.path.join(self.tmp, "evil.tar.gz")
        with tarfile.open(tar_path, "w:gz") as tf:
            info = tarfile.TarInfo("../evil.sh")
            info.size = 4
            tf.addfile(info, fileobj=io.BytesIO(b"evil"))
        out = os.path.join(self.tmp, "out-evil")
        proc = subprocess.run(
            [sys.executable, os.path.join(HERE, "build_ubi_rootfs.py"),
             "--stage-tar", tar_path, "--output-dir", out, "--synthetic"],
            capture_output=True, text=True, timeout=300)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("unsafe path", proc.stderr)

    def test_missing_catplay_c2a_rejected(self):
        stage = os.path.join(self.tmp, "no-app")
        os.makedirs(os.path.join(stage, "bin"), exist_ok=True)
        out = os.path.join(self.tmp, "out-noapp")
        proc = subprocess.run(
            [sys.executable, os.path.join(HERE, "build_ubi_rootfs.py"),
             "--stage-dir", stage, "--output-dir", out, "--synthetic"],
            capture_output=True, text=True, timeout=300)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("catplay_c2a", proc.stderr)

    def test_existing_hooks_rejected_without_force(self):
        stage = make_stage_dir(self.tmp)
        with open(os.path.join(stage, "start-bt.sh"), "w") as fh:
            fh.write("#!/bin/busybox sh\nexit 0\n")
        out = os.path.join(self.tmp, "out-hooks")
        proc = subprocess.run(
            [sys.executable, os.path.join(HERE, "build_ubi_rootfs.py"),
             "--stage-dir", stage, "--output-dir", out, "--synthetic"],
            capture_output=True, text=True, timeout=300)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("refusing to overwrite", proc.stderr)

    def test_budget_overflow_build_rejected(self):
        proc, _ = self.build(["--synthetic",
                              "--synthetic-rootfs-pebs", "720",
                              "--synthetic-persist-pebs", "64"])
        self.assertEqual(proc.returncode, 2)
        self.assertIn("exceeds the", proc.stderr)

    def test_packer_rejects_payload_larger_than_reserved(self):
        with self.assertRaises(builder.BuildError):
            builder.pack_ubi_image(b"\x00" * builder.LEB_SIZE * 3,
                                   b"\x00" * builder.LEB_SIZE,
                                   rootfs_reserved_pebs=2,
                                   persist_reserved_pebs=1)


# --------------------------------------------------------------------------
# Cross-consistency between builder and verifier constants
# --------------------------------------------------------------------------
class TestCrossConsistency(ScratchMixin, unittest.TestCase):

    def test_constants_agree(self):
        self.assertEqual(builder.PEB_SIZE, verifier.PEB_SIZE)
        self.assertEqual(builder.VID_HDR_OFFSET, verifier.VID_HDR_OFFSET)
        self.assertEqual(builder.DATA_OFFSET, verifier.DATA_OFFSET)
        self.assertEqual(builder.LEB_SIZE, verifier.LEB_SIZE)
        self.assertEqual(builder.TOTAL_PEBS, verifier.TOTAL_PEBS)
        self.assertEqual(builder.UBI_LAYOUT_VOLUME_ID,
                         verifier.UBI_LAYOUT_VOLUME_ID)
        self.assertEqual(builder.UBI_LAYOUT_VOLUME_ID, 0x7FFFEFFF)

    def test_vtbl_record_size_matches_kernel(self):
        # struct ubi_vtbl_record: 4+4+4+1+1+2+128+1+23+4 = 172 bytes,
        # CRC covers the first 168 bytes
        self.assertEqual(builder.VTBL_RECORD_SIZE, 172)
        self.assertEqual(builder.VTBL_RECORD_CRC_LEN, 168)
        rec = builder.pack_vtbl_record(3, 1, 0, builder.UBI_VID_DYNAMIC,
                                       "rootfs")
        self.assertEqual(len(rec), 172)
        self.assertEqual(verifier.ubi_crc32(rec[:168]),
                         struct.unpack_from(">I", rec, 168)[0])

    def test_layout_volume_matches_nand_init_constant(self):
        # nand_init.c: #define UBI_LAYOUT_ID 0x7fffefffu
        self.assertEqual(builder.UBI_LAYOUT_VOLUME_ID, 0x7FFFEFFF)


if __name__ == "__main__":
    unittest.main()
