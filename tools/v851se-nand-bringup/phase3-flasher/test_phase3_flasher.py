#!/usr/bin/env python3
"""Comprehensive offline unit tests for the Phase-3 F35SQA001G flasher toolkit.

Covers pack_boot0_nand.py (round-trips through the live-dump checker
verify_boot0_raw_layout, synthetic AND the real 5sfel SPL),
plan_and_flash_nand.py (dry-run gating, bad-block skipping, read-back
mismatch, every secure_storage bypass vector, script emission) and
restore_factory_nand.py (extraction, sacred-region immunity, full
round-trip restore on the synthetic 128 MiB raw NAND simulator).

Run with:
    python3 -m unittest discover -s /data/workspace/catplay-nand-bringup/phase3-flasher -v
"""
from __future__ import annotations

import hashlib
import json
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import nand_lib as nl                    # noqa: E402
import pack_boot0_nand as pk             # noqa: E402
import plan_and_flash_nand as pfn        # noqa: E402
import restore_factory_nand as rfn       # noqa: E402

SPL_REAL = HERE.parent / "spl-fel-window" / "out" / "sunxi-spl-nand-5sfel.bin"
SENTINEL_MARK = b"CATPLAY-FACTORY-SECRET-DO-NOT-LEAK"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def make_spl(length: int = 40 * 1024) -> bytes:
    """Deterministic synthetic eGON.BT0 image with a valid additive checksum."""
    vm = nl.verify_module()
    data = bytearray((i * 253 ^ i >> 8) & 255 for i in range(length))
    struct.pack_into("<I8sII", data, 0, 0xEA000016, vm.MAGIC, vm.STAMP_VALUE, length)
    total = sum(struct.unpack(f"<{length // 4}I", data)) & 0xFFFFFFFF
    struct.pack_into("<I", data, 0x0C, total)
    return bytes(data)


def wrap_verify(main: bytes, bad_blocks=(), blocks: int = 8) -> dict:
    vm = nl.verify_module()
    wrapped = nl.wrap_boot0_main_with_spare(main, bad_blocks, blocks=blocks)
    return vm.verify_boot0_raw_layout(wrapped, nl.PAGE_SIZE, nl.SPARE_SIZE, nl.PAGES_PER_BLOCK)


def pattern(n: int, seed: int) -> bytes:
    """Fast deterministic byte pattern via a sha256 chain."""
    out = bytearray()
    state = f"catplay-phase3-{seed}".encode()
    while len(out) < n:
        state = hashlib.sha256(state).digest()
        out += state * (nl.PAGE_SIZE // len(state))
    return bytes(out[:n])


def block_file(directory: Path, name: str, nblocks: int, seed: int) -> Path:
    path = directory / name
    path.write_bytes(pattern(nblocks * nl.BLOCK_MAIN, seed))
    return path


class MockMtdFlasherDevice(nl.NandSimDevice):
    """Synthetic 128 MiB raw NAND (138,412,032 B with spare) + mock MTD flasher.

    Adds page-level write corruption, partition-table overrides and op logs
    on top of the dict-backed raw simulator.
    """

    def __init__(self, factory_bad_blocks=(), corrupt_pages=frozenset(),
                 partition_overrides=None, layout: str = nl.DEFAULT_LAYOUT):
        super().__init__(factory_bad_blocks, layout=layout)
        self.corrupt_pages = set(corrupt_pages)
        self.partition_overrides = dict(partition_overrides or {})

    def partitions(self):
        return tuple(self.partition_overrides.get(p.label, p)
                     for p in nl.partitions_for_layout(self.layout))

    def write_page(self, page: int, main: bytes) -> None:
        if page in self.corrupt_pages:
            main = bytes(main[:-1]) + bytes([main[-1] ^ 0xFF])
        super().write_page(page, main)


def preload_main(device, block: int, data: bytes) -> None:
    """Drop pre-existing main content into a block (bypasses erase/write logs)."""
    arr = device._materialize(block)
    for page in range(nl.PAGES_PER_BLOCK):
        base = page * nl.RAW_STRIDE
        arr[base:base + nl.PAGE_SIZE] = data[page * nl.PAGE_SIZE:(page + 1) * nl.PAGE_SIZE]


# ---------------------------------------------------------------------------
# Boot0 packing
# ---------------------------------------------------------------------------
class TestPackBoot0Nand(unittest.TestCase):
    def test_synthetic_full_page_roundtrip(self):
        image = make_spl()
        packed, info = pk.pack_boot0(image)
        self.assertEqual(len(packed), 8 * nl.BLOCK_MAIN)
        self.assertEqual(info["target_blocks"], list(range(8)))
        report = pk.roundtrip_verify(packed, info)
        self.assertEqual(report["valid_copies"], 8)
        for block in report["blocks"]:
            self.assertEqual(block["matched_strides"], ["full_page"])
        # Cross-check against the live-dump checker directly.
        direct = wrap_verify(packed)
        self.assertEqual(direct["valid_copies"], 8)
        self.assertEqual(direct["blocks"][0]["strides"]["full_page"]["sha256"],
                         hashlib.sha256(image).hexdigest())

    def test_synthetic_brom_stride_roundtrip(self):
        image = make_spl(32 * 1024)
        packed, info = pk.pack_boot0(image, stride="brom_1024_per_page")
        report = pk.roundtrip_verify(packed, info)
        self.assertEqual(report["valid_copies"], 8)
        for block in report["blocks"]:
            self.assertEqual(block["matched_strides"], ["brom_1024_per_page"])
            self.assertIs(block["strides"]["full_page"]["checksum_pass"], False)

    def test_real_spl_full_page_roundtrip(self):
        if not SPL_REAL.is_file():
            self.skipTest(f"real SPL not present: {SPL_REAL}")
        image = pk.load_and_validate_spl(SPL_REAL)
        packed, info = pk.pack_boot0(image)
        report = pk.roundtrip_verify(packed, info)
        self.assertEqual(report["valid_copies"], 8)
        self.assertEqual(report["blocks"][0]["strides"]["full_page"]["length"], len(image))
        self.assertEqual(report["blocks"][0]["strides"]["full_page"]["sha256"],
                         hashlib.sha256(image).hexdigest())

    def test_real_spl_brom_stride_roundtrip(self):
        if not SPL_REAL.is_file():
            self.skipTest(f"real SPL not present: {SPL_REAL}")
        image = pk.load_and_validate_spl(SPL_REAL)
        packed, info = pk.pack_boot0(image, stride="brom_1024_per_page")
        report = pk.roundtrip_verify(packed, info)
        self.assertEqual(report["valid_copies"], 8)
        for block in report["blocks"]:
            self.assertEqual(block["matched_strides"], ["brom_1024_per_page"])

    def test_default_stride_is_full_page(self):
        packed, info = pk.pack_boot0(make_spl())
        self.assertEqual(info["stride"], "full_page")
        self.assertIn("empirical_note", info)

    def test_rejects_invalid_images(self):
        vm = nl.verify_module()
        cases = {}
        bad_magic = bytearray(make_spl())
        bad_magic[4] ^= 0xFF
        cases["magic"] = bytes(bad_magic)
        bad_sum = bytearray(make_spl())
        bad_sum[-2] ^= 0x01
        cases["checksum"] = bytes(bad_sum)
        cases["truncated"] = make_spl()[:100]
        cases["tiny"] = b"\xea\x00\x00\x16eGON.BT0" + b"\x00" * 8
        no_branch = bytearray(make_spl())
        struct.pack_into("<I", no_branch, 0, 0xE12FFF1F)
        cases["branch"] = bytes(no_branch)
        for name, data in cases.items():
            with self.subTest(case=name), tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "spl.bin"
                path.write_bytes(data)
                with self.assertRaises(nl.Boot0Error):
                    pk.load_and_validate_spl(path)

    def test_rejects_oversized_for_stride(self):
        image = make_spl(100 * 1024)  # valid image, too big for brom stride
        with self.assertRaisesRegex(nl.Boot0Error, "full_page"):
            pk.pack_boot0(image, stride="brom_1024_per_page")

    def test_rejects_unknown_stride(self):
        with self.assertRaises(nl.Boot0Error):
            pk.pack_boot0(make_spl(), stride="nonsense")

    def test_bad_block_skipping(self):
        image = make_spl()
        packed, info = pk.pack_boot0(image, copies=6, bad_blocks={0, 5})
        self.assertEqual(info["target_blocks"], [1, 2, 3, 4, 6, 7])
        self.assertEqual(info["bad_blocks_in_window"], [0, 5])
        # Untargeted bad blocks stay erased in the main-area output.
        self.assertEqual(packed[0:nl.BLOCK_MAIN], b"\xff" * nl.BLOCK_MAIN)
        self.assertEqual(packed[5 * nl.BLOCK_MAIN:6 * nl.BLOCK_MAIN], b"\xff" * nl.BLOCK_MAIN)
        report = pk.roundtrip_verify(packed, info)
        self.assertEqual(report["valid_copies"], 6)
        self.assertTrue(report["blocks"][0]["factory_bad_block"])
        self.assertTrue(report["blocks"][5]["factory_bad_block"])

    def test_too_many_copies_for_good_blocks(self):
        with self.assertRaisesRegex(nl.Boot0Error, "cannot place 8 copies"):
            pk.pack_boot0(make_spl(), copies=8, bad_blocks={0, 5})

    def test_cli_packs_real_spl(self):
        if not SPL_REAL.is_file():
            self.skipTest(f"real SPL not present: {SPL_REAL}")
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "boot0_packed.bin"
            proc = subprocess.run(
                [sys.executable, str(HERE / "pack_boot0_nand.py"),
                 "--spl", str(SPL_REAL), "--output", str(out)],
                capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(out.stat().st_size, 8 * nl.BLOCK_MAIN)
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["stride"], "full_page")
            self.assertEqual(payload["roundtrip"]["valid_copies"], 8)
            self.assertEqual(wrap_verify(out.read_bytes())["valid_copies"], 8)

    def test_cli_refuses_corrupt_spl(self):
        with tempfile.TemporaryDirectory() as tmp:
            spl = Path(tmp) / "spl.bin"
            data = bytearray(make_spl())
            data[-2] ^= 0x01
            spl.write_bytes(data)
            proc = subprocess.run(
                [sys.executable, str(HERE / "pack_boot0_nand.py"),
                 "--spl", str(spl), "--output", str(Path(tmp) / "out.bin")],
                capture_output=True, text=True)
            self.assertEqual(proc.returncode, 2)
            self.assertIn("checksum", proc.stderr)

    def test_cli_refuses_unknown_stride(self):
        with tempfile.TemporaryDirectory() as tmp:
            spl = Path(tmp) / "spl.bin"
            spl.write_bytes(make_spl())
            proc = subprocess.run(
                [sys.executable, str(HERE / "pack_boot0_nand.py"),
                 "--spl", str(spl), "--output", str(Path(tmp) / "out.bin"),
                 "--stride", "nope"],
                capture_output=True, text=True)
            self.assertEqual(proc.returncode, 2)


# ---------------------------------------------------------------------------
# secure_storage guards
# ---------------------------------------------------------------------------
class TestSecureStorageGuards(unittest.TestCase):
    def test_label_normalization_rejects_all_spellings(self):
        for label in ("secure_storage", "Secure-Storage", "SECURE_STORAGE",
                      "securestorage", "mtd2", "MTD2", "mtd 2"):
            with self.subTest(label=label):
                with self.assertRaises(nl.SecureStorageViolation):
                    nl.assert_label_not_sacred(label)

    def test_innocent_labels_pass(self):
        for label in ("boot0", "uboot", "fit_a", "fit_b", "persist", "ubi", "data", "raw@0x500000"):
            nl.assert_label_not_sacred(label)  # must not raise

    def test_region_guard_matrix(self):
        bad_regions = [
            ("data", 0x00400000, 0x00100000),   # exactly the sacred range
            ("data", 0x00400000, 0x00020000),   # single sacred block
            ("data", 0x003F0000, 0x00020000),   # 0x3F0000..0x410000 (task vector)
            ("data", 0x003E0000, 0x00040000),   # ends at 0x420000
            ("data", 0x004E0000, 0x00020000),   # ends inside the sacred range
        ]
        for label, start, size in bad_regions:
            with self.subTest(start=hex(start)):
                with self.assertRaises(nl.SecureStorageViolation):
                    nl.assert_region_writable(label, start, size)
        # Adjacent regions are fine.
        nl.assert_region_writable("data", 0x003E0000, 0x00020000)   # ends at 0x400000
        nl.assert_region_writable("data", 0x00500000, 0x00020000)   # starts at 0x500000
        nl.assert_region_writable("data", 0x00000000, 0x00100000)

    def test_block_guard(self):
        for block in range(32, 40):
            with self.subTest(block=block):
                with self.assertRaises(nl.SecureStorageViolation):
                    nl.assert_block_writable(block)
        for block in (0, 7, 31, 40, 167, 1023):
            nl.assert_block_writable(block)  # must not raise

    def _small_file(self, tmp: Path, nblocks: int = 1) -> Path:
        path = tmp / "payload.bin"
        path.write_bytes(pattern(nblocks * nl.BLOCK_MAIN, 42))
        return path

    def test_planner_bypass_vectors(self):
        """Every bypass vector fails loudly at plan-build time."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            payload = self._small_file(tmp_path)
            vectors = {
                # (a) custom partition literally named secure_storage
                "label_secure_storage": dict(
                    custom_partitions=[("secure_storage", 0x400000, 0x100000)],
                    writes=[("secure_storage", payload)]),
                # (b) custom partition named mtd2 even at an innocent offset
                "label_mtd2": dict(
                    custom_partitions=[("mtd2", 0x600000, 0x100000)],
                    writes=[("mtd2", payload)]),
                # (c) raw write starting exactly at 0x400000
                "raw_at_0x400000": dict(writes=[], raw_writes=[(0x400000, payload)]),
                # (d) raw write 0x3F0000..0x410000 overlapping the range
                "raw_overlap_3f0000": dict(writes=[], raw_writes=[(0x3F0000, payload)]),
                # (e) innocent-named custom partition over the sacred range
                "custom_data_over_sacred": dict(
                    custom_partitions=[("data", 0x400000, 0x100000)],
                    writes=[("data", payload)]),
                # (f) label spoof: partition called boot0 overlapping sacred
                "boot0_label_spoof": dict(
                    custom_partitions=[("boot0", 0x3E0000, 0x40000)],
                    writes=[("boot0", payload)]),
                # (g) custom partition ending inside the sacred range
                "custom_ends_inside": dict(
                    custom_partitions=[("data", 0x4E0000, 0x20000)],
                    writes=[("data", payload)]),
                # (h) direct write to the fixed secure_storage partition
                "fixed_secure_write": dict(writes=[("secure_storage", payload)]),
            }
            for name, kwargs in vectors.items():
                with self.subTest(vector=name):
                    with self.assertRaises(nl.SecureStorageViolation) as ctx:
                        pfn.build_flash_plan(**kwargs)
                    self.assertIn("secure_storage", str(ctx.exception))

    def test_executor_rejects_forged_step(self):
        """A hand-forged plan cannot sneak a sacred block past the executor."""
        with tempfile.TemporaryDirectory() as tmp:
            payload = self._small_file(Path(tmp))
            device = MockMtdFlasherDevice()
            forged = nl.WriteStep(
                label="fit_a", start=0x400000, size=nl.BLOCK_MAIN, source=payload,
                mode="fixed", partition=nl.FIXED_BY_LABEL["fit_a"],
                assignments=[(32, 0)])
            plan = nl.NandPlan(steps=[forged], bad_blocks=frozenset())
            executor = nl.NandExecutor(device)
            with self.assertRaises(nl.SecureStorageViolation):
                executor.execute(plan)
            self.assertEqual(device.erase_log, [])
            self.assertEqual(device.write_log, [])

    def test_device_backend_refuses_sacred_blocks(self):
        device = MockMtdFlasherDevice()
        with self.assertRaises(nl.SecureStorageViolation):
            device.erase_block(32)
        with self.assertRaises(nl.SecureStorageViolation):
            device.write_page(39 * nl.PAGES_PER_BLOCK, b"\x00" * nl.PAGE_SIZE)
        with tempfile.TemporaryDirectory() as tmp:
            fb = nl.FileBackedNandDevice(Path(tmp) / "sim.bin")
            try:
                with self.assertRaises(nl.SecureStorageViolation):
                    fb.erase_block(35)
                with self.assertRaises(nl.SecureStorageViolation):
                    fb.write_page(32 * nl.PAGES_PER_BLOCK, b"\x00" * nl.PAGE_SIZE)
            finally:
                fb.close()

    def test_cli_refuses_bypass_vector_and_emits_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            payload = self._small_file(tmp_path)
            script_dir = tmp_path / "scripts"
            proc = subprocess.run(
                [sys.executable, str(HERE / "plan_and_flash_nand.py"),
                 "--custom-partition", "secure_storage,0x400000,0x100000",
                 "--custom-write", f"secure_storage={payload}",
                 "--out-script-dir", str(script_dir)],
                capture_output=True, text=True)
            self.assertEqual(proc.returncode, 2)
            self.assertIn("secure_storage", proc.stderr)
            self.assertFalse((script_dir / "flash_plan.sh").exists())


# ---------------------------------------------------------------------------
# plan_and_flash_nand
# ---------------------------------------------------------------------------
class TestPlanAndFlashNand(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.boot0 = self.tmp / "boot0_packed.bin"
        self.boot0.write_bytes(pk.pack_boot0(make_spl())[0])
        self.uboot = block_file(self.tmp, "uboot.bin", 2, seed=1)
        self.fit_a = block_file(self.tmp, "fit_a.bin", 4, seed=2)
        self.fit_b = block_file(self.tmp, "fit_b.bin", 4, seed=3)
        self.ubi = block_file(self.tmp, "ubi.bin", 8, seed=4)

    def tearDown(self):
        self._tmp.cleanup()

    def plan(self, writes, bad_blocks=frozenset(), **kwargs):
        return pfn.build_flash_plan(writes, bad_blocks=bad_blocks,
                                    boot0_stride="full_page", **kwargs)

    def test_dry_run_builds_plan_without_any_device(self):
        plan = self.plan([("boot0", self.boot0), ("uboot", self.uboot),
                          ("fit_a", self.fit_a)])
        payload = plan.to_dict()
        self.assertEqual(len(payload["steps"]), 3)
        self.assertTrue(payload["secure_storage"]["protected"])
        self.assertEqual([s["mtd"] for s in payload["steps"]], [0, 1, 3])
        boot0_step = payload["steps"][0]
        self.assertEqual(boot0_step["blocks_written"], list(range(8)))
        self.assertTrue(boot0_step["expected_readback_sha256"])

    def test_cli_dry_run_is_default_and_outputs_json(self):
        proc = subprocess.run(
            [sys.executable, str(HERE / "plan_and_flash_nand.py"),
             "--boot0-file", str(self.boot0), "--uboot-file", str(self.uboot),
             "--fit-a-file", str(self.fit_a), "--bad-blocks", "10"],
            capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertEqual(len(payload["steps"]), 3)
        self.assertEqual(payload["bad_blocks"], [10])
        self.assertEqual(payload["secure_storage"]["protected"], True)

    def test_boot0_file_validation(self):
        raw_spl = self.tmp / "spl_raw.bin"
        raw_spl.write_bytes(make_spl())
        with self.assertRaisesRegex(nl.PlanError, "pack_boot0_nand"):
            self.plan([("boot0", raw_spl)])
        corrupt = bytearray(self.boot0.read_bytes())
        corrupt[0x4000] ^= 0x01  # break one copy's checksum
        bad_copy = self.tmp / "boot0_corrupt.bin"
        bad_copy.write_bytes(bytes(corrupt))
        with self.assertRaisesRegex(nl.PlanError, "neither a valid"):
            self.plan([("boot0", bad_copy)])
        blank = self.tmp / "boot0_blank.bin"
        blank.write_bytes(b"\xff" * (8 * nl.BLOCK_MAIN))
        with self.assertRaisesRegex(nl.PlanError, "no valid Boot0 copy"):
            self.plan([("boot0", blank)])

    def test_bad_block_stream_shift(self):
        uboot4 = block_file(self.tmp, "uboot4.bin", 4, seed=7)
        device = MockMtdFlasherDevice(factory_bad_blocks={8})
        plan = self.plan([("uboot", uboot4)], bad_blocks={8})
        report = nl.NandExecutor(device).execute(plan)
        self.assertEqual(report["status"], "ok")
        # 4 blocks were shifted past the bad block 8 into 9..12.
        self.assertEqual(device.erase_log, [9, 10, 11, 12])
        source = uboot4.read_bytes()
        self.assertEqual(device.read_block_main(9), source[0:nl.BLOCK_MAIN])
        self.assertEqual(device.read_block_main(12), source[3 * nl.BLOCK_MAIN:4 * nl.BLOCK_MAIN])
        self.assertNotIn(8, device.erase_log)

    def test_readback_mismatch_halts_plan(self):
        # Corrupt the first page written inside fit_a (block 40, page 0).
        bad_page = 40 * nl.PAGES_PER_BLOCK
        device = MockMtdFlasherDevice(corrupt_pages={bad_page})
        plan = self.plan([("uboot", self.uboot), ("fit_a", self.fit_a),
                          ("ubi", self.ubi)])
        with self.assertRaises(nl.ReadBackMismatch):
            nl.NandExecutor(device).execute(plan)
        # uboot fully written; fit_a halted at its first block; ubi untouched.
        self.assertIn(8, device.erase_log)
        self.assertIn(40, device.erase_log)
        self.assertNotIn(41, device.erase_log)
        self.assertFalse(any(b >= 296 for b in device.erase_log))
        self.assertFalse(any(p >= 296 * nl.PAGES_PER_BLOCK for p in device.write_log))

    def test_preflight_rejects_wrong_partition_table(self):
        device = MockMtdFlasherDevice(
            partition_overrides={"fit_a": nl.Partition("fit_a", 3, 0x500000, 0x2000000)})
        plan = self.plan([("uboot", self.uboot)])
        with self.assertRaises(nl.PreflightError):
            nl.NandExecutor(device).execute(plan)
        self.assertEqual(device.erase_log, [])

    def test_preflight_stage_n1_vs_yocto_mtd5_labels(self):
        stage_n1_parts = nl.partitions_for_layout("stage-n1")
        yocto_parts = nl.partitions_for_layout("yocto")
        # Default (stage-n1) accepts 'ubi' and rejects 'persist'.
        nl.preflight_partition_table(stage_n1_parts)
        with self.assertRaisesRegex(nl.PreflightError, "ubi"):
            nl.preflight_partition_table(yocto_parts, layout="stage-n1")
        # Yocto layout accepts 'persist' and rejects 'ubi'.
        nl.preflight_partition_table(yocto_parts, layout="yocto")
        with self.assertRaisesRegex(nl.PreflightError, "persist"):
            nl.preflight_partition_table(stage_n1_parts, layout="yocto")

    def test_cli_ubi_file_respects_layout(self):
        proc_n1 = subprocess.run(
            [sys.executable, str(HERE / "plan_and_flash_nand.py"),
             "--ubi-file", str(self.ubi)],
            capture_output=True, text=True)
        self.assertEqual(proc_n1.returncode, 0, proc_n1.stderr)
        p_n1 = json.loads(proc_n1.stdout)
        self.assertEqual(p_n1["layout"], "stage-n1")
        self.assertEqual(p_n1["steps"][0]["label"], "ubi")
        self.assertEqual(p_n1["steps"][0]["mtd"], 5)
        self.assertEqual(p_n1["partitions"][5]["label"], "ubi")

        proc_y = subprocess.run(
            [sys.executable, str(HERE / "plan_and_flash_nand.py"),
             "--layout", "yocto", "--ubi-file", str(self.ubi)],
            capture_output=True, text=True)
        self.assertEqual(proc_y.returncode, 0, proc_y.stderr)
        p_y = json.loads(proc_y.stdout)
        self.assertEqual(p_y["layout"], "yocto")
        self.assertEqual(p_y["steps"][0]["label"], "persist")
        self.assertEqual(p_y["steps"][0]["mtd"], 5)
        self.assertEqual(p_y["partitions"][5]["label"], "persist")

    def test_script_emission_for_valid_plan(self):
        plan = self.plan([("boot0", self.boot0), ("uboot", self.uboot)])
        out_dir = self.tmp / "scripts"
        emitted = nl.emit_target_scripts(plan, out_dir)
        self.assertEqual(sorted(emitted), ["flash_plan.ps1", "flash_plan.sh"])
        sh = (out_dir / "flash_plan.sh").read_text()
        self.assertIn("nandwrite", sh)
        self.assertIn("/dev/mtd0", sh)
        self.assertIn("/dev/mtd1", sh)
        self.assertNotIn("mtd2", sh)
        self.assertIn(plan.steps[0].expected_readback_sha256, sh)
        ps1 = (out_dir / "flash_plan.ps1").read_text()
        self.assertIn("flash_erase", ps1)
        self.assertNotIn("mtd2", ps1)

    def test_cli_apply_gating_requires_every_flag(self):
        base = [sys.executable, str(HERE / "plan_and_flash_nand.py"),
                "--boot0-file", str(self.boot0), "--uboot-file", str(self.uboot)]
        full = base + ["--apply", "--i-acknowledge-nand-write",
                       "--backup-sha256", "a" * 64,
                       "--boot0-stride", "full_page", "--spl-mode", "5sfel"]
        # Missing all four safety flags.
        proc = subprocess.run(base + ["--apply"], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 2)
        for flag in ("--i-acknowledge-nand-write", "--backup-sha256",
                     "--boot0-stride", "--spl-mode"):
            self.assertIn(flag, proc.stderr)
        # Every flag present but no execution backend.
        proc = subprocess.run(full, capture_output=True, text=True)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("--simulate-device", proc.stderr)

    def test_apply_gating_unit(self):
        def ns(**kwargs):
            return argparse_namespace(i_acknowledge_nand_write=kwargs.get("ack", False),
                                      backup_sha256=kwargs.get("sha"),
                                      boot0_stride=kwargs.get("stride"),
                                      spl_mode=kwargs.get("mode"))
        full = dict(ack=True, sha="a" * 64, stride="full_page", mode="5sfel")
        self.assertEqual(pfn.check_apply_gating(ns(**full)), [])
        self.assertEqual(len(pfn.check_apply_gating(ns())), 4)
        self.assertIn("--backup-sha256", " ".join(pfn.check_apply_gating(ns(ack=True))))
        self.assertIn("--boot0-stride", " ".join(pfn.check_apply_gating(ns(ack=True, sha="a" * 64))))

    def test_cli_apply_with_simulate_device(self):
        sim = self.tmp / "sim.bin"
        proc = subprocess.run(
            [sys.executable, str(HERE / "plan_and_flash_nand.py"),
             "--boot0-file", str(self.boot0), "--uboot-file", str(self.uboot),
             "--fit-a-file", str(self.fit_a),
             "--apply", "--i-acknowledge-nand-write",
             "--backup-sha256", "b" * 64,
             "--boot0-stride", "full_page", "--spl-mode", "5sfel",
             "--simulate-device", str(sim)],
            capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        report = json.loads(proc.stdout)
        self.assertEqual(report["status"], "ok")
        # Spot-check the file-backed rehearsal device content.
        with open(sim, "rb") as stream:
            stream.seek(0x100000)
            self.assertEqual(stream.read(2 * nl.BLOCK_MAIN), self.uboot.read_bytes())
            stream.seek(0)
            self.assertEqual(stream.read(8 * nl.BLOCK_MAIN), self.boot0.read_bytes())


def argparse_namespace(**kwargs):
    import argparse
    return argparse.Namespace(**kwargs)


# ---------------------------------------------------------------------------
# restore_factory_nand
# ---------------------------------------------------------------------------
def build_factory_backup(directory: Path, bad_blocks=(0, 5),
                         blank_boot0: bool = False):
    """Assemble a full synthetic 138,412,032 B raw main+OOB factory backup."""
    bad = set(bad_blocks)
    boot0_main, boot0_info = pk.pack_boot0(
        make_spl(), "full_page", copies=8 - len(bad & set(range(8))), bad_blocks=bad)
    if blank_boot0:
        boot0_main = b"\xff" * (8 * nl.BLOCK_MAIN)
    uboot_main = pattern(3 * 1024 * 1024, seed=11)
    fit_a = pattern(16 * 1024 * 1024, seed=12)
    fit_b = pattern(16 * 1024 * 1024, seed=13)
    ubi_main = pattern(91 * 1024 * 1024, seed=14)   # persist (UBI) partition is 91 MiB
    post_main = fit_a + fit_b + ubi_main            # 123 MiB: 0x500000..0x8000000
    secure_main = bytearray(pattern(1024 * 1024, seed=99))
    secure_main[1234:1234 + len(SENTINEL_MARK)] = SENTINEL_MARK
    secure_main = bytes(secure_main)

    def main_at(block: int) -> bytes:
        if block in bad:
            return b"\x00" * nl.BLOCK_MAIN  # factory-bad garbage main
        if block < 8:
            return boot0_main[block * nl.BLOCK_MAIN:(block + 1) * nl.BLOCK_MAIN]
        if block < 32:
            return uboot_main[(block - 8) * nl.BLOCK_MAIN:(block - 7) * nl.BLOCK_MAIN]
        if block < 40:
            return secure_main[(block - 32) * nl.BLOCK_MAIN:(block - 31) * nl.BLOCK_MAIN]
        return post_main[(block - 40) * nl.BLOCK_MAIN:(block - 39) * nl.BLOCK_MAIN]

    path = directory / "factory_raw_backup.bin"
    directory.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    with open(path, "wb") as stream:
        for block in range(nl.TOTAL_BLOCKS):
            raw = bytearray(b"\xff" * nl.BLOCK_RAW)
            main = main_at(block)
            for page in range(nl.PAGES_PER_BLOCK):
                base = page * nl.RAW_STRIDE
                raw[base:base + nl.PAGE_SIZE] = main[page * nl.PAGE_SIZE:(page + 1) * nl.PAGE_SIZE]
            if block in bad:
                raw[nl.PAGE_SIZE] = 0x00  # factory bad marker in spare byte 0
            data = bytes(raw)
            stream.write(data)
            digest.update(data)
    return path, digest.hexdigest(), frozenset(bad)


class TestRestoreFactoryNand(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._class_tmp = tempfile.TemporaryDirectory(prefix="phase3-restore-")
        cls.tmp = Path(cls._class_tmp.name)
        # Factory bad blocks sit in the Boot0 window (which tolerates them
        # via copy placement); exact-size data partitions refuse internal
        # bad blocks loudly, which is covered by a dedicated test below.
        cls.backup, cls.backup_sha, cls.bad = build_factory_backup(cls.tmp, bad_blocks=(0, 5))
        cls.uboot_main_expected = pattern(3 * 1024 * 1024, seed=11)
        cls.post_expected = (pattern(16 * 1024 * 1024, seed=12) +
                             pattern(16 * 1024 * 1024, seed=13) +
                             pattern(91 * 1024 * 1024, seed=14))

    @classmethod
    def tearDownClass(cls):
        cls._class_tmp.cleanup()

    def test_extraction_sizes_and_no_secure_leak(self):
        out_dir = self.tmp / "extract-check"
        paths = rfn.extract_main_regions(self.backup, out_dir)
        self.assertEqual(sorted(paths), ["boot0", "post_secure", "uboot"])
        self.assertEqual(paths["boot0"].stat().st_size, 0x100000)
        self.assertEqual(paths["uboot"].stat().st_size, 0x300000)
        self.assertEqual(paths["post_secure"].stat().st_size, 0x7B00000)
        for label, path in paths.items():
            with open(path, "rb") as stream:
                self.assertNotIn(SENTINEL_MARK, stream.read(),
                                  f"secure_storage bytes leaked into {label}")
        # Extraction is faithful: uboot matches the source pattern.
        self.assertEqual(paths["uboot"].read_bytes(), self.uboot_main_expected)
        # Bad blocks are extracted as-is (garbage main preserved).
        boot0 = paths["boot0"].read_bytes()
        self.assertEqual(boot0[5 * nl.BLOCK_MAIN:6 * nl.BLOCK_MAIN],
                         b"\x00" * nl.BLOCK_MAIN)

    def test_backup_size_and_sha_guards(self):
        with tempfile.TemporaryDirectory() as tmp:
            bogus = Path(tmp) / "bogus.bin"
            bogus.write_bytes(b"\x00" * 1000)
            with self.assertRaises(nl.BackupError):
                rfn.verify_backup_size(bogus)
        rfn.verify_backup_size(self.backup)  # must not raise
        rfn.verify_backup_sha256(self.backup, self.backup_sha)
        with self.assertRaises(nl.BackupError):
            rfn.verify_backup_sha256(self.backup, "0" * 64)
        with self.assertRaises(nl.BackupError):
            rfn.verify_backup_sha256(self.backup, "not-hex")

    def test_boot0_validation_counts_copies(self):
        paths = rfn.extract_main_regions(self.backup, self.tmp / "extract-b0")
        report = rfn.validate_extracted_boot0(paths["boot0"], self.bad)
        self.assertEqual(report["valid_copies"], 6)  # blocks 0 and 5 are factory bad
        self.assertTrue(report["blocks"][0]["factory_bad_block"])
        self.assertTrue(report["blocks"][5]["factory_bad_block"])

    def test_restore_plan_structure_and_guards(self):
        paths = rfn.extract_main_regions(self.backup, self.tmp / "extract-plan")
        report = rfn.validate_extracted_boot0(paths["boot0"], self.bad)
        plan = rfn.build_restore_plan(paths, self.bad, report)
        payload = plan.to_dict()
        self.assertEqual([s["label"] for s in payload["steps"]],
                         ["boot0", "uboot", "fit_a", "fit_b", "ubi"])
        self.assertEqual([s["mtd"] for s in payload["steps"]], [0, 1, 3, 4, 5])
        self.assertTrue(payload["secure_storage"]["protected"])
        # No step ever enters the sacred byte range or blocks 32..39.
        for step in plan.steps:
            lo, hi = step.span()
            self.assertFalse(lo < 0x500000 and hi > 0x400000,
                             f"step {step.label} overlaps secure_storage")

    def test_restore_apply_roundtrip_on_simulator(self):
        paths = rfn.extract_main_regions(self.backup, self.tmp / "extract-apply")
        report = rfn.validate_extracted_boot0(paths["boot0"], self.bad)
        plan = rfn.build_restore_plan(paths, self.bad, report)

        device = MockMtdFlasherDevice(factory_bad_blocks=self.bad)
        # Preload the sacred region with sentinel bytes; it must survive.
        for block in range(32, 40):
            preload_main(device, block, pattern(nl.BLOCK_MAIN, seed=77))
        before = rfn.sacred_main_snapshot(device)

        result = nl.NandExecutor(device).execute(plan)
        self.assertEqual(result["status"], "ok")

        # secure_storage untouched, byte for byte.
        self.assertEqual(rfn.sacred_main_snapshot(device), before)
        for block in range(32, 40):
            self.assertEqual(device.read_block_main(block), pattern(nl.BLOCK_MAIN, seed=77))

        # Boot0 window on the device passes the live-dump checker.
        raw_boot0 = b"".join(device.read_block_raw(b) for b in range(8))
        vm = nl.verify_module()
        device_report = vm.verify_boot0_raw_layout(
            raw_boot0, nl.PAGE_SIZE, nl.SPARE_SIZE, nl.PAGES_PER_BLOCK)
        self.assertEqual(device_report["valid_copies"], 6)
        self.assertTrue(device_report["blocks"][0]["factory_bad_block"])
        self.assertTrue(device_report["blocks"][5]["factory_bad_block"])
        # Bad Boot0 blocks were skipped, never erased.
        self.assertNotIn(0, device.erase_log)
        self.assertNotIn(5, device.erase_log)

        # uboot restored verbatim.
        for block in range(8, 32):
            self.assertEqual(device.read_block_main(block),
                             self.uboot_main_expected[(block - 8) * nl.BLOCK_MAIN:(block - 7) * nl.BLOCK_MAIN])

        # fit_a / fit_b / persist restored verbatim (no bad blocks past block 5).
        post = paths["post_secure"].read_bytes()
        for block in (40, 100, 167, 168, 250, 295, 296, 512, 700, 1023):
            self.assertEqual(device.read_block_main(block),
                             post[(block - 40) * nl.BLOCK_MAIN:(block - 39) * nl.BLOCK_MAIN])

    def test_restore_rejects_blank_boot0_backup(self):
        blank_path, _, bad = build_factory_backup(self.tmp / "blank", bad_blocks=(300,),
                                                   blank_boot0=True)
        out_dir = self.tmp / "extract-blank"
        paths = rfn.extract_main_regions(blank_path, out_dir)
        with self.assertRaisesRegex(nl.BackupError, "no valid eGON.BT0"):
            rfn.validate_extracted_boot0(paths["boot0"], bad)

    def test_restore_plan_yocto_layout_targets_persist(self):
        paths = rfn.extract_main_regions(self.backup, self.tmp / "extract-yocto")
        report = rfn.validate_extracted_boot0(paths["boot0"], self.bad)
        plan = rfn.build_restore_plan(paths, self.bad, report, layout="yocto")
        payload = plan.to_dict()
        self.assertEqual(payload["layout"], "yocto")
        self.assertEqual([s["label"] for s in payload["steps"]],
                         ["boot0", "uboot", "fit_a", "fit_b", "persist"])
        self.assertEqual([s["mtd"] for s in payload["steps"]], [0, 1, 3, 4, 5])

    def test_restore_preserves_block_positions_with_mtd5_factory_bad_block(self):
        """mtd5 has 728 blocks but one factory bad block (global 972 here via
        local 676-like fixture): preserve mode restores the 727 good blocks
        at their exact physical indices and skips the bad block."""
        # bad_blocks in build_factory_backup are factory-global block numbers.
        backup_path, _, bad = build_factory_backup(self.tmp / "ubibad", bad_blocks=(300,))
        self.assertIsNotNone(backup_path)
        paths = rfn.extract_main_regions(backup_path, self.tmp / "extract-ubibad")
        plan = rfn.build_restore_plan(paths, bad)
        mtd5 = [s for s in plan.steps if s.partition and s.partition.index == 5][0]
        self.assertEqual(mtd5.mode, "preserve")
        self.assertEqual(len(mtd5.assignments), 727)
        self.assertNotIn(300, [b for b, _ in mtd5.assignments])
        self.assertIn((301, 0x2000000 + (301 - 296) * nl.BLOCK_MAIN), mtd5.assignments)
        device = MockMtdFlasherDevice(factory_bad_blocks=bad)
        result = nl.NandExecutor(device).execute(plan)
        self.assertEqual(result["status"], "ok")
        self.assertNotIn(300, device.erase_log)
        post = paths["post_secure"].read_bytes()
        for block in (296, 299, 301, 700, 1023):
            self.assertEqual(device.read_block_main(block),
                             post[(block - 40) * nl.BLOCK_MAIN:(block - 39) * nl.BLOCK_MAIN])

    def test_restore_executor_guard_forged_step(self):
        with tempfile.TemporaryDirectory() as tmp:
            payload = Path(tmp) / "x.bin"
            payload.write_bytes(pattern(nl.BLOCK_MAIN, seed=5))
            device = MockMtdFlasherDevice()
            forged = nl.WriteStep(label="uboot", start=0x400000, size=nl.BLOCK_MAIN,
                                  source=payload, mode="fixed",
                                  partition=nl.FIXED_BY_LABEL["uboot"],
                                  assignments=[(39, 0)])
            plan = nl.NandPlan(steps=[forged], bad_blocks=frozenset())
            with self.assertRaises(nl.SecureStorageViolation):
                nl.NandExecutor(device).execute(plan)
            self.assertEqual(device.erase_log, [])

    def test_restore_cli_dry_run(self):
        out_dir = self.tmp / "cli-extract"
        proc = subprocess.run(
            [sys.executable, str(HERE / "restore_factory_nand.py"),
             "--backup", str(self.backup), "--bad-blocks", "0,5",
             "--out-dir", str(out_dir)],
            capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertEqual(len(payload["steps"]), 5)
        self.assertEqual(payload["secure_storage"]["protected"], True)
        self.assertEqual(payload["boot0_valid_copies"], 6)
        self.assertIn("secure_storage", payload["secure_storage_policy"])
        for name in ("boot0_main.bin", "uboot_main.bin", "post_secure_main.bin"):
            self.assertTrue((out_dir / name).is_file())

    def test_restore_cli_apply_gating(self):
        proc = subprocess.run(
            [sys.executable, str(HERE / "restore_factory_nand.py"),
             "--backup", str(self.backup), "--apply"],
            capture_output=True, text=True)
        self.assertEqual(proc.returncode, 2)
        for flag in ("--i-acknowledge-nand-write", "--backup-sha256"):
            self.assertIn(flag, proc.stderr)
        self.assertIn("--simulate-device", proc.stderr)

    def test_restore_cli_sha_assertion(self):
        proc = subprocess.run(
            [sys.executable, str(HERE / "restore_factory_nand.py"),
             "--backup", str(self.backup), "--backup-sha256", "5" * 64],
            capture_output=True, text=True)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("SHA-256 mismatch", proc.stderr)


# ---------------------------------------------------------------------------
# Misc
# ---------------------------------------------------------------------------
class TestBlockSpec(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(nl.parse_block_spec(""), frozenset())
        self.assertEqual(nl.parse_block_spec("3"), {3})
        self.assertEqual(nl.parse_block_spec("3,7-9,0x20"), {3, 7, 8, 9, 32})
        self.assertEqual(nl.parse_block_spec("32-39"), set(range(32, 40)))
        for bad_spec in ("4096", "0x400", "9-7", "abc", "-1"):
            with self.subTest(spec=bad_spec):
                with self.assertRaises(nl.PlanError):
                    nl.parse_block_spec(bad_spec)


if __name__ == "__main__":
    unittest.main()
