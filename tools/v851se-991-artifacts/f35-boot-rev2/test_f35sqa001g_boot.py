#!/usr/bin/env python3
"""Offline verification for the CatPlay V851SE FORESEE F35SQA001G boot chain.

Run from the repository root with:

    python3 -m unittest discover -s /data/workspace/v851se-991-artifacts/f35-boot-rev2 -v

Everything here is host-side analysis of build artifacts: no dongle, USB,
FEL, jLap or hardware access of any kind.
"""

import re
import struct
import subprocess
import unittest
import zlib
from pathlib import Path

BASE = Path(__file__).resolve().parent
SRC = BASE / "uboot-src"
OUT = BASE / "out"
BUILD5 = BASE / "build-5sfel"
BUILD2 = BASE / "build-gp2only"

FDT_MAGIC = 0xD00DFEED
EGON_STAMP = 0x5F0A6C39
EGON_MAGIC = b"eGON.BT0"
EGON_MAX_SIZE = 0x1E000
SPL_MAX_SIZE = 0x1DFA0
UBOOT_SLOT_SIZE = 0x300000

# Verified FORESEE F35SQA001G facts (JEDEC 0xcd 0x71 0x71).
F35SQA001G = {
    "mfr": 0xCD,
    "devid": 0x71,
    "page_size": 2048,
    "oob_size": 64,
    "pages_per_block": 64,
    "page_count": 65536,
    "first_block": 8,
    "block_count": 24,
    "io_chunk": 2048,
    "ecc_mask": 0x20,
    "ecc_uncorrectable": 0x20,
}

# The exact comparison compiled into drivers/mtd/nand/spi/spl.c.
SPL_ECC_SOURCE = "drivers/mtd/nand/spi/spl.c"


# ---------------------------------------------------------------------------
# Minimal read-only FDT (DTB) parser, enough for the control DTB and the
# firmware FIT (.itb is a DTB).
# ---------------------------------------------------------------------------

class FdtNode:
    def __init__(self, name):
        self.name = name
        self.props = {}
        self.children = {}

    def __getitem__(self, key):
        return self.children[key]

    def u32(self, prop):
        return struct.unpack(">I", self.props[prop])[0]

    def str(self, prop):
        return self.props[prop].split(b"\0")[0].decode()

    def find(self, path):
        node = self
        for part in path.strip("/").split("/"):
            if part not in node.children:
                return None
            node = node.children[part]
        return node


def fdt_parse(data):
    magic, totalsize, off_struct, off_strings = struct.unpack_from(">IIII", data, 0)
    if magic != FDT_MAGIC:
        raise ValueError("not an FDT blob (magic 0x%08x)" % magic)

    def name_at(off):
        end = data.index(b"\0", off_strings + off)
        return data[off_strings + off:end].decode()

    root = None
    stack = []
    pos = off_struct
    while True:
        (token,) = struct.unpack_from(">I", data, pos)
        pos += 4
        if token == 0x1:  # FDT_BEGIN_NODE
            end = data.index(b"\0", pos)
            name = data[pos:end].decode()
            node = FdtNode(name)
            if stack:
                stack[-1].children[name] = node
            else:
                root = node
            stack.append(node)
            pos = (end + 1 + 3) & ~3
        elif token == 0x2:  # FDT_END_NODE
            stack.pop()
        elif token == 0x3:  # FDT_PROP
            length, nameoff = struct.unpack_from(">II", data, pos)
            pos += 8
            stack[-1].props[name_at(nameoff)] = data[pos:pos + length]
            pos = (pos + length + 3) & ~3
        elif token == 0x4:  # FDT_NOP
            continue
        elif token == 0x9:  # FDT_END
            break
        else:
            raise ValueError("unknown FDT token 0x%x" % token)
    if root is None:
        raise ValueError("empty FDT")
    return root


def egon_header(blob):
    """Decode and verify an eGON.BT0 image header."""
    self_check = {}
    self_check["b_instruction"] = struct.unpack_from("<I", blob, 0x00)[0]
    self_check["magic"] = blob[0x04:0x0C]
    self_check["check_sum"] = struct.unpack_from("<I", blob, 0x0C)[0]
    self_check["length"] = struct.unpack_from("<I", blob, 0x10)[0]
    return self_check


def egon_checksum_ok(blob):
    """BROM-style additive checksum: word 3 holds the stamp while summing."""
    words = struct.unpack_from("<%dI" % (len(blob) // 4), blob, 0)
    words = list(words)
    words[3] = EGON_STAMP
    return (sum(words) & 0xFFFFFFFF) == struct.unpack_from("<I", blob, 0x0C)[0]


def read(path):
    return Path(path).read_bytes()


# ---------------------------------------------------------------------------
# 1. F35SQA001G on-die ECC semantics (spl.c line 59 comparison).
# ---------------------------------------------------------------------------

class TestF35Sqa001gEccSemantics(unittest.TestCase):
    """ECC_MASK=0x20, ECC_UNCORRECTABLE=0x20 must fail 0x20 and 0x30 and
    pass 0x00 and 0x10 with the exact comparison used by the SPL reader."""

    STATUS = {0x00: "clean", 0x10: "corrected", 0x20: "uncorrectable",
              0x30: "uncorrectable"}

    def test_source_uses_exact_comparison(self):
        text = (SRC / SPL_ECC_SOURCE).read_text()
        self.assertIn(
            "return check_ecc && (status & nand->ecc_mask) ==\n"
            "\t\t\t\tnand->ecc_uncorrectable ? -EBADMSG : 0;", text)

    def test_ecc_mask_catches_both_uncorrectable_encodings(self):
        mask = F35SQA001G["ecc_mask"]
        uncorrectable = F35SQA001G["ecc_uncorrectable"]
        for status, expected in self.STATUS.items():
            fails = (status & mask) == uncorrectable
            self.assertEqual(
                fails, expected == "uncorrectable",
                "status 0x%02x: (status & 0x%02x) == 0x%02x misclassified"
                % (status, mask, uncorrectable))

    def test_ecc_config_values_satisfy_reader_validation(self):
        # spinand_spl_read() rejects: zero mask, zero value, or value bits
        # outside the mask.
        mask = F35SQA001G["ecc_mask"]
        value = F35SQA001G["ecc_uncorrectable"]
        self.assertTrue(mask and value and not (value & ~mask),
                        "ECC pair violates the spinand_spl_read() checks")

    def test_defconfig_has_ecc_values(self):
        text = (SRC / "configs" / "f35sqa001g_yunlian_defconfig").read_text()
        self.assertIn("CONFIG_SPL_SUNXI_SPI_NAND_ECC_MASK=0x20", text)
        self.assertIn("CONFIG_SPL_SUNXI_SPI_NAND_ECC_UNCORRECTABLE=0x20", text)


# ---------------------------------------------------------------------------
# 2. Defconfig: exact F35SQA001G geometry, slot and boot command.
# ---------------------------------------------------------------------------

class TestDefconfig(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.text = (SRC / "configs" / "f35sqa001g_yunlian_defconfig").read_text()

    def test_nand_geometry(self):
        pairs = {
            "CONFIG_SPL_SUNXI_SPI_NAND_MFR": "0xcd",
            "CONFIG_SPL_SUNXI_SPI_NAND_DEVID": "0x71",
            "CONFIG_SPL_SUNXI_SPI_NAND_PAGE_SIZE": "2048",
            "CONFIG_SPL_SUNXI_SPI_NAND_OOB_SIZE": "64",
            "CONFIG_SPL_SUNXI_SPI_NAND_PAGES_PER_BLOCK": "64",
            "CONFIG_SPL_SUNXI_SPI_NAND_PAGE_COUNT": "65536",
            "CONFIG_SPL_SUNXI_SPI_NAND_FIRST_BLOCK": "8",
            "CONFIG_SPL_SUNXI_SPI_NAND_BLOCK_COUNT": "24",
            "CONFIG_SPL_SUNXI_SPI_NAND_IO_CHUNK": "2048",
            "CONFIG_SPL_SUNXI_SPI_NAND_ECC_MASK": "0x20",
            "CONFIG_SPL_SUNXI_SPI_NAND_ECC_UNCORRECTABLE": "0x20",
        }
        for symbol, value in pairs.items():
            self.assertIn("%s=%s" % (symbol, value), self.text,
                          "%s missing from the defconfig" % symbol)

    def test_geometry_matches_verified_chip(self):
        block_bytes = F35SQA001G["page_size"] * F35SQA001G["pages_per_block"]
        self.assertEqual(block_bytes, 0x20000, "128 KiB erase block expected")
        blocks = F35SQA001G["page_count"] // F35SQA001G["pages_per_block"]
        self.assertEqual(blocks, 1024)
        self.assertEqual(blocks * block_bytes, 0x8000000, "128 MiB total")
        slot = F35SQA001G["first_block"] * block_bytes
        self.assertEqual(slot, 0x100000, "uboot slot at 0x100000")
        self.assertEqual(F35SQA001G["block_count"] * block_bytes,
                         UBOOT_SLOT_SIZE, "24 blocks = 3 MiB uboot slot")

    def test_spl_fit_chain(self):
        for symbol in ("CONFIG_SPL_LOAD_FIT=y",
                       "CONFIG_SPL_FIT_HASH_VERIFY=y",
                       "CONFIG_SPL_FIT_REQUIRE_IMAGE_HASHES=y",
                       "CONFIG_SPL_CRC32=y",
                       "CONFIG_SPL_SUNXI_SPI_NAND=y",
                       "CONFIG_TEXT_BASE=0x42000000",
                       "CONFIG_SPL_TEXT_BASE=0x20060",
                       "CONFIG_SPL_MAX_SIZE=0x1dfa0",
                       "CONFIG_EGON_MAX_SIZE=0x1e000"):
            self.assertIn(symbol, self.text)

    def test_bootcommand_contract(self):
        m = re.search(r'^CONFIG_BOOTCOMMAND="(.*)"$', self.text, re.M)
        self.assertIsNotNone(m, "no BOOTCOMMAND in the defconfig")
        cmd = m.group(1)
        # Environment required by the task.
        for fragment in ("setenv bootargs rdinit=/init console=ttyGS0,115200;",
                         "setenv bootm_low 40000000",
                         "setenv bootm_size 02000000",
                         "setenv bootm_mapsize 02000000",
                         "setenv initrd_high 41000000",
                         "setenv fdt_high 41000000",
                         "setenv verify yes",
                         "mtd read fit_a 41000000",
                         "bootm 41000000#conf-1",
                         "mtd read fit_b 41000000",
                         "mw.l 0x07090108 0x5aa5a55a",
                         "reset"):
            self.assertIn(fragment, cmd)
        self.assertIn("wdt dev watchdog@20500a0; wdt stop; mw.l 0x020500b8 0x16aa0000;", cmd)
        self.assertNotIn("wdt start 0", cmd)
        self.assertIn("CONFIG_SPL_SUNXI_SPI_NAND_CLOCK_HZ=24000000", self.text)
        # Sequential Hush blocks ensure both read failure and bootm failure
        # fall through to fit_b and then to GP2 FEL recovery.
        self.assertNotIn("elif", cmd)
        self.assertIn("if mtd read fit_a 41000000 0 900000; then bootm 41000000#conf-1; fi;", cmd)
        self.assertIn("if mtd read fit_b 41000000 0 900000; then bootm 41000000#conf-1; fi;", cmd)
        a_pos = cmd.index("if mtd read fit_a")
        b_pos = cmd.index("if mtd read fit_b")
        rec_pos = cmd.index("mw.l 0x07090108 0x5aa5a55a; reset")
        self.assertLess(a_pos, b_pos)
        self.assertLess(b_pos, rec_pos)
        self.assertGreater(rec_pos, cmd.rindex("fi"))
        self.assertEqual(cmd.count("bootm 41000000#conf-1"), 2)
        self.assertLess(len(cmd), 1024, "BOOTCOMMAND exceeds CONFIG_SYS_CBSIZE")


# ---------------------------------------------------------------------------
# 2b. Behavioural Hush execution of CONFIG_BOOTCOMMAND with stubbed commands.
# ---------------------------------------------------------------------------

class TestBootCommandFallback(unittest.TestCase):
    """Execute the defconfig BOOTCOMMAND in bash (matching U-Boot Hush
    if/elif/else/fi control flow) with stubbed U-Boot commands."""

    @classmethod
    def setUpClass(cls):
        text = (SRC / "configs" / "f35sqa001g_yunlian_defconfig").read_text()
        m = re.search(r'^CONFIG_BOOTCOMMAND="(.*)"$', text, re.M)
        if not m:
            raise AssertionError("no BOOTCOMMAND in defconfig")
        cls.bootcmd = m.group(1)

    def run_bootcmd(self, cmd, *, fit_a_read_rc=0, fit_a_bootm_rc=0,
                    fit_b_read_rc=0, fit_b_bootm_rc=0):
        # Stub U-Boot builtins; a successful bootm simulates handoff (no return)
        # by exiting 0 with a distinct exit code (99) so recovery never runs.
        harness = f"""
set +e
LAST_SLOT=none
wdt() {{ echo "WDT:$*"; return 0; }}
mw.l() {{ echo "MWL:$*"; return 0; }}
setenv() {{ echo "SETENV:$*"; return 0; }}
reset() {{ echo "RESET"; exit 42; }}
mtd() {{
    echo "MTD:$*"
    if [ "$1" = "read" ] && [ "$2" = "fit_a" ]; then
        LAST_SLOT=fit_a
        return {fit_a_read_rc}
    fi
    if [ "$1" = "read" ] && [ "$2" = "fit_b" ]; then
        LAST_SLOT=fit_b
        return {fit_b_read_rc}
    fi
    return 1
}}
bootm() {{
    echo "BOOTM:$LAST_SLOT:$*"
    if [ "$LAST_SLOT" = "fit_a" ]; then
        rc={fit_a_bootm_rc}
    elif [ "$LAST_SLOT" = "fit_b" ]; then
        rc={fit_b_bootm_rc}
    else
        rc=1
    fi
    if [ "$rc" -eq 0 ]; then
        echo "HANDOFF:$LAST_SLOT"
        exit 99
    fi
    return "$rc"
}}
{cmd}
echo "FELL_OFF_END"
exit 98
"""
        res = subprocess.run(["bash", "-c", harness], capture_output=True, text=True)
        events = [line.strip() for line in res.stdout.splitlines() if line.strip()]
        return res.returncode, events

    def assert_preamble_before_first_read(self, events):
        first_mtd = next(i for i, e in enumerate(events) if e.startswith("MTD:"))
        preamble = events[:first_mtd]
        self.assertIn("WDT:dev watchdog@20500a0", preamble)
        self.assertIn("WDT:stop", preamble)
        self.assertIn("MWL:0x020500b8 0x16aa0000", preamble)
        self.assertIn("SETENV:verify yes", preamble)

    def test_fit_a_succeeds_does_not_touch_fit_b(self):
        rc, events = self.run_bootcmd(self.bootcmd)
        self.assertEqual(rc, 99)
        self.assert_preamble_before_first_read(events)
        self.assertIn("MTD:read fit_a 41000000 0 900000", events)
        self.assertIn("HANDOFF:fit_a", events)
        self.assertFalse(any("fit_b" in e for e in events))
        self.assertNotIn("MWL:0x07090108 0x5aa5a55a", events)
        self.assertNotIn("RESET", events)

    def test_fit_a_read_fail_falls_through_to_fit_b(self):
        rc, events = self.run_bootcmd(self.bootcmd, fit_a_read_rc=1)
        self.assertEqual(rc, 99)
        self.assert_preamble_before_first_read(events)
        self.assertIn("MTD:read fit_a 41000000 0 900000", events)
        self.assertNotIn("BOOTM:fit_a:41000000#conf-1", events)
        self.assertIn("MTD:read fit_b 41000000 0 900000", events)
        self.assertIn("HANDOFF:fit_b", events)
        self.assertNotIn("RESET", events)

    def test_fit_a_bootm_fail_falls_through_to_fit_b(self):
        rc, events = self.run_bootcmd(self.bootcmd, fit_a_read_rc=0, fit_a_bootm_rc=1)
        self.assertEqual(rc, 99, f"expected fit_b handoff, got events={events}")
        self.assert_preamble_before_first_read(events)
        self.assertIn("MTD:read fit_a 41000000 0 900000", events)
        self.assertIn("BOOTM:fit_a:41000000#conf-1", events)
        self.assertIn("MTD:read fit_b 41000000 0 900000", events)
        self.assertIn("BOOTM:fit_b:41000000#conf-1", events)
        self.assertIn("HANDOFF:fit_b", events)
        self.assertNotIn("MWL:0x07090108 0x5aa5a55a", events)
        self.assertNotIn("RESET", events)

    def test_fit_a_bootm_fail_fit_b_read_fail_enters_recovery(self):
        rc, events = self.run_bootcmd(self.bootcmd, fit_a_bootm_rc=1, fit_b_read_rc=1)
        self.assertEqual(rc, 42)
        self.assertIn("MTD:read fit_b 41000000 0 900000", events)
        self.assertNotIn("BOOTM:fit_b:41000000#conf-1", events)
        self.assertEqual(events[-2:], ["MWL:0x07090108 0x5aa5a55a", "RESET"])

    def test_both_bootm_fail_enters_recovery(self):
        rc, events = self.run_bootcmd(self.bootcmd, fit_a_bootm_rc=1, fit_b_bootm_rc=1)
        self.assertEqual(rc, 42)
        self.assertIn("BOOTM:fit_a:41000000#conf-1", events)
        self.assertIn("BOOTM:fit_b:41000000#conf-1", events)
        self.assertEqual(events[-2:], ["MWL:0x07090108 0x5aa5a55a", "RESET"])

    def test_both_read_fail_enters_recovery(self):
        rc, events = self.run_bootcmd(self.bootcmd, fit_a_read_rc=1, fit_b_read_rc=1)
        self.assertEqual(rc, 42)
        self.assertNotIn("BOOTM:fit_a:41000000#conf-1", events)
        self.assertNotIn("BOOTM:fit_b:41000000#conf-1", events)
        self.assertEqual(events[-2:], ["MWL:0x07090108 0x5aa5a55a", "RESET"])

    def test_negative_control_old_elif_form_skips_fit_b_on_bootm_fail(self):
        broken_cmd = (
            "wdt dev watchdog@20500a0; wdt stop; mw.l 0x020500b8 0x16aa0000; "
            "setenv verify yes; "
            "if mtd read fit_a 41000000 0 900000; then bootm 41000000#conf-1; "
            "elif mtd read fit_b 41000000 0 900000; then bootm 41000000#conf-1; "
            "else mw.l 0x07090108 0x5aa5a55a; reset; fi; "
            "mw.l 0x07090108 0x5aa5a55a; reset"
        )
        rc, events = self.run_bootcmd(broken_cmd, fit_a_read_rc=0, fit_a_bootm_rc=1)
        self.assertEqual(rc, 42)
        self.assertIn("BOOTM:fit_a:41000000#conf-1", events)
        self.assertFalse(any("fit_b" in e for e in events),
                         f"broken elif unexpectedly tried fit_b: {events}")
        self.assertEqual(events[-2:], ["MWL:0x07090108 0x5aa5a55a", "RESET"])

    def test_hush_and_env_commands_enabled(self):
        self.assertIn("CONFIG_HUSH_PARSER=y", self.text)
        self.assertIn("CONFIG_CMD_MTD=y", self.text)
        self.assertIn("CONFIG_CMD_WDT=y", self.text)
        self.assertIn("CONFIG_CMD_MEMORY=y", self.text)
        self.assertIn("CONFIG_CMD_ECHO=y", self.text)

    def test_watchdog_settings(self):
        self.assertIn("CONFIG_SPL_WATCHDOG=y", self.text)
        self.assertIn("CONFIG_WATCHDOG_AUTOSTART=y", self.text)
        self.assertIn("CONFIG_WATCHDOG_TIMEOUT_MSECS=16000", self.text)


# ---------------------------------------------------------------------------
# 3. Patch hygiene.
# ---------------------------------------------------------------------------

class TestPatches(unittest.TestCase):

    def test_0039_patch_covers_required_files(self):
        patch = (BASE / "patches" /
                 "0039-f35sqa001g-spl-wdt-ddr-and-nand-boot.patch").read_text()
        for path in ("arch/arm/mach-sunxi/fel.c",
                     "arch/arm/mach-sunxi/board.c",
                     "board/sunxi/board.c",
                     "arch/arm/mach-sunxi/Kconfig",
                     "arch/arm/include/asm/arch-sunxi/fel.h",
                     "arch/arm/dts/sun8i-v851s-yunlian.dts",
                     "configs/f35sqa001g_yunlian_defconfig"):
            self.assertIn("diff --git a/%s b/%s" % (path, path), patch,
                          "0039 must touch %s" % path)

    def test_0039_arms_sixteen_second_wdt_before_ddr(self):
        patch = (BASE / "patches" /
                 "0039-f35sqa001g-spl-wdt-ddr-and-nand-boot.patch").read_text()
        self.assertIn("sunxi_fel_boot_watchdog", patch)
        self.assertIn("v851s_fel_wdt_start(0xb)", patch)
        self.assertIn("DDR2", patch)

    def test_0039_explicit_only_option(self):
        patch = (BASE / "patches" /
                 "0039-f35sqa001g-spl-wdt-ddr-and-nand-boot.patch").read_text()
        self.assertIn("config SUNXI_FEL_EXPLICIT_ONLY", patch)
        self.assertIn("IS_ENABLED(CONFIG_SUNXI_FEL_EXPLICIT_ONLY)", patch)

    def test_0038_patch_is_staged(self):
        self.assertTrue((BASE / "patches" /
                         "0038-v851s-spl-5s-fel-boot-window.patch").exists())

    def test_0039_uses_independent_slot_fallback(self):
        patch = (BASE / "patches" /
                 "0039-f35sqa001g-spl-wdt-ddr-and-nand-boot.patch").read_text()
        self.assertNotIn("elif mtd read fit_b", patch)
        self.assertIn(
            "if mtd read fit_a 41000000 0 900000; then bootm 41000000#conf-1; fi; "
            "if mtd read fit_b 41000000 0 900000; then bootm 41000000#conf-1; fi; "
            "mw.l 0x07090108 0x5aa5a55a; reset",
            patch,
        )


# ---------------------------------------------------------------------------
# 4. Device tree: exact fixed partitions of the F35SQA001G layout.
# ---------------------------------------------------------------------------

class TestControlDeviceTree(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        dtb = BUILD5 / "dts" / "dt.dtb"
        if not dtb.exists():
            raise unittest.SkipTest("control DTB not built yet")
        cls.root = fdt_parse(read(dtb))

    def test_partitions(self):
        parts = self.root.find("/soc/spi@4025000/flash@0/partitions")
        self.assertIsNotNone(parts, "no fixed partitions under flash@0")
        self.assertEqual(parts.str("compatible"), "fixed-partitions")
        expected = {
            "boot0@0": ("boot0", 0x00000000, 0x00100000, True),
            "uboot@100000": ("uboot", 0x00100000, 0x00300000, True),
            "secure_storage@400000": ("secure_storage", 0x00400000, 0x00100000, True),
            "fit_a@500000": ("fit_a", 0x00500000, 0x01000000, False),
            "fit_b@1500000": ("fit_b", 0x01500000, 0x01000000, False),
            "ubi@2500000": ("ubi", 0x02500000, 0x05B00000, False),
        }
        for name, (label, offset, size, ro) in expected.items():
            node = parts.find(name)
            self.assertIsNotNone(node, "missing partition %s" % name)
            self.assertEqual(node.str("label"), label, "%s label mismatch" % name)
            reg = struct.unpack(">II", node.props["reg"])
            self.assertEqual(reg, (offset, size),
                             "%s reg mismatch" % name)
            if ro:
                self.assertIn("read-only", node.props,
                              "%s must be read-only" % name)
            else:
                self.assertNotIn("read-only", node.props,
                                 "%s must be writable" % name)

    def test_partitions_cover_the_whole_chip(self):
        parts = self.root.find("/soc/spi@4025000/flash@0/partitions")
        total = 0
        for name, node in parts.children.items():
            offset, size = struct.unpack(">II", node.props["reg"])
            self.assertEqual(total, offset,
                             "partition %s not contiguous" % name)
            total += size
        self.assertEqual(total, 0x8000000, "128 MiB device expected")

    def test_spi_sampling_settings_kept(self):
        flash = self.root.find("/soc/spi@4025000/flash@0")
        spi = self.root.find("/soc/spi@4025000")
        self.assertEqual(spi.u32("allwinner,sample-mode"), 1)
        self.assertEqual(spi.u32("allwinner,sample-delay"), 27)
        self.assertEqual(flash.u32("spi-max-frequency"), 24000000)

    def test_source_dts_partitions(self):
        dts = (SRC / "arch" / "arm" / "dts" /
               "sun8i-v851s-yunlian.dts").read_text()
        for fragment in ('compatible = "fixed-partitions";',
                         "boot0@0", 'label = "boot0";',
                         "uboot@100000", 'label = "uboot";',
                         "secure_storage@400000", 'label = "secure_storage";',
                         "fit_a@500000", 'label = "fit_a";',
                         "fit_b@1500000", 'label = "fit_b";',
                         "ubi@2500000", 'label = "ubi";',
                         "0x02500000 0x05b00000", "read-only;"):
            self.assertIn(fragment, dts)


# ---------------------------------------------------------------------------
# 5. eGON headers of both SPL images.
# ---------------------------------------------------------------------------

class TestEgonHeaders(unittest.TestCase):

    def check_egon(self, path):
        blob = read(path)
        head = egon_header(blob)
        self.assertEqual(head["magic"], EGON_MAGIC,
                         "%s is not an eGON.BT0 image" % path)
        # ARM branch over the 0x60-byte header to the entry at +0x60.
        self.assertEqual(head["b_instruction"] >> 24, 0xEA,
                         "first word is not an ARM branch")
        imm = head["b_instruction"] & 0x00FFFFFF
        target = 0x20000 + 8 + imm * 4
        self.assertEqual(target, 0x20060,
                         "branch does not enter at SPL_TEXT_BASE 0x20060")
        self.assertEqual(head["length"] % 4, 0, "length not word aligned")
        self.assertGreater(head["length"], 0)
        self.assertLessEqual(head["length"], EGON_MAX_SIZE,
                             "eGON length exceeds CONFIG_EGON_MAX_SIZE")
        self.assertLessEqual(head["length"], len(blob),
                             "length larger than the file")
        self.assertTrue(egon_checksum_ok(blob),
                        "additive checksum mismatch (stamp 0x%08x)"
                        % EGON_STAMP)

    def test_5sfel_spl_header(self):
        self.check_egon(OUT / "sunxi-spl-f35sqa001g-5sfel.bin")

    def test_gp2only_spl_header(self):
        self.check_egon(OUT / "sunxi-spl-f35sqa001g-gp2only.bin")

    def test_spl_payload_fits_sram_budget(self):
        for name in ("sunxi-spl-f35sqa001g-5sfel.bin",
                     "sunxi-spl-f35sqa001g-gp2only.bin"):
            head = egon_header(read(OUT / name))
            self.assertLessEqual(head["length"] + 0x60, EGON_MAX_SIZE,
                                 "%s eGON image too large for SRAM" % name)


# ---------------------------------------------------------------------------
# 6. SPL disassembly: GP2/GP3, watchdog programming, DDR2 WDT, chip ID.
#
# LTO inlines the FEL helpers into board_init_f(), so the tests work on
# the whole board_init_f symbol block. The sun20i watchdog MODE register
# value KEY|(interval<<4)|enable appears as 0x16aa00XX immediates: 0x61 is
# the 6 s window arm, 0xb1 the 16 s DDR2-training arm, 0x01 the recover
# reset, and a plain 0x16aa0000 store stops the watchdog.
# ---------------------------------------------------------------------------

def objdump_blocks(text):
    """Split objdump -d output into {symbol_name: block_text}."""
    blocks = {}
    parts = re.split(r"(?m)^[0-9a-f]{8} <", text)
    for part in parts[1:]:
        name = part.split(">:", 1)[0]
        blocks[name] = part
    return blocks


class TestSplDisassembly(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        try:
            cls.obj5 = (BUILD5 /
                       "sunxi-spl-f35sqa001g-5sfel.objdump").read_text(
                           errors="replace")
            cls.obj2 = (BUILD2 /
                        "sunxi-spl-f35sqa001g-gp2only.objdump").read_text(
                            errors="replace")
        except OSError:
            raise unittest.SkipTest("SPL disassembly not generated yet")
        cls.blocks5 = objdump_blocks(cls.obj5)
        cls.blocks2 = objdump_blocks(cls.obj2)
        cls.bif5 = cls.blocks5.get("board_init_f")
        cls.bif2 = cls.blocks2.get("board_init_f")
        cls.loader5 = cls.blocks5.get("spl_sunxi_spinand_load_image")
        cls.loader2 = cls.blocks2.get("spl_sunxi_spinand_load_image")

    def near(self, block, anchor, near, window=8, must=True, msg=""):
        lines = block.splitlines()
        for i, line in enumerate(lines):
            if re.search(anchor, line):
                lo = max(0, i - window)
                hi = min(len(lines), i + window + 1)
                found = any(re.search(near, l) for l in lines[lo:hi])
                if must and found:
                    return
                if not must and not found:
                    return
        self.fail(msg or "pattern %s / %s not %s in block"
                  % (anchor, near, "found" if must else "absent"))

    def test_gp2_probe_compare_in_both(self):
        # RTC GP2 read: [rX, #0x108] over the 0x07090100 window, compared
        # against the request magic 0x5aa5a55a (movw 0xa55a/movt 0x5aa5).
        for block, label in ((self.bif5, "5sfel"), (self.bif2, "gp2only")):
            self.assertIsNotNone(block)
            self.near(block,
                      r"ldr\.w\s+r\d+,\s+\[r\d+,\s+#264\]\s*@ 0x108",
                      r"movw\s+r\d+,\s+#42330\s*@ 0xa55a", msg=label)
            self.near(block,
                      r"movw\s+r\d+,\s+#42330\s*@ 0xa55a",
                      r"cmp\s+r\d+,\s+r\d+", msg=label)

    def test_chip_id_checks_in_both(self):
        # The reader refuses to touch NAND geometry/ECC of another chip:
        # id[0] must equal 0xcd and id[1] must equal 0x71.
        for block, label in ((self.loader5, "5sfel"),
                             (self.loader2, "gp2only")):
            self.assertIsNotNone(block)
            self.assertRegex(block, r"cmp\s+r\d+,\s+#205\s*@ 0xcd",
                             "%s: 0xcd ID compare missing" % label)
            self.assertRegex(block, r"cmp\s+r\d+,\s+#113\s*@ 0x71",
                             "%s: 0x71 ID compare missing" % label)

    def test_ddr2_watchdog_arm_in_both(self):
        # sunxi_fel_boot_watchdog(): MODE gets KEY | (0xb << 4) | enable
        # = 0x16aa00b1 (16 s), then CTRL reload 0x14af.
        for block, label in ((self.bif5, "5sfel"), (self.bif2, "gp2only")):
            self.assertIsNotNone(block)
            self.near(block,
                      r"movs\s+r\d+,\s+#177\s*@ 0xb1",
                      r"movt\s+r\d+,\s+#5802\s*@ 0x16aa", msg=label)
            self.near(block,
                      r"movs\s+r\d+,\s+#177\s*@ 0xb1",
                      r"str\.w\s+r\d+,\s+\[r\d+,\s+#184\]\s*@ 0xb8",
                      msg="%s: 16 s MODE store missing" % label)
            self.near(block,
                      r"movw\s+r\d+,\s+#5295\s*@ 0x14af",
                      r"str\.w\s+r\d+,\s+\[r\d+,\s+#176\]\s*@ 0xb0",
                      msg="%s: CTRL reload missing" % label)

    def test_window_only_in_5sfel(self):
        # GP3 window magic 0x43504635 (movw 0x4635/movt 0x4350) and the
        # 6 s MODE arm 0x16aa0061 exist only in the timed-window build.
        self.assertIsNotNone(self.bif5)
        self.assertRegex(self.bif5, r"movw\s+r\d+,\s+#17973\s*@ 0x4635")
        self.assertRegex(self.bif5, r"movt\s+r\d+,\s+#17232\s*@ 0x4350")
        self.assertRegex(self.bif5, r"movs\s+r\d+,\s+#97\s*@ 0x61")
        self.near(self.bif5,
                  r"movs\s+r\d+,\s+#97\s*@ 0x61",
                  r"str\.w\s+r\d+,\s+\[r\d+,\s+#184\]\s*@ 0xb8",
                  msg="6 s window MODE store missing")
        # ...and are compiled out of the GP2-only fallback.
        for pattern in (r"0x4635", r"0x4350",
                        r"movs\s+r\d+,\s+#97\s*@ 0x61"):
            self.assertNotRegex(self.bif2, pattern,
                                "window code leaked into gp2only: %s"
                                % pattern)

    def test_gp3_consume_stops_window_wdt_then_arms_ddr2_wdt(self):
        # Consumed path: clear GP3 with readback, write the stop word
        # 0x16aa0000 to MODE, then fall through into the 16 s arm.
        self.near(self.bif5,
                  r"str\.w\s+r\d+,\s+\[r\d+,\s+#268\]\s*@ 0x10c",
                  r"cmp\s+r\d+,\s+#0", msg="GP3 clear readback missing")
        self.near(self.bif5,
                  r"movt\s+r\d+,\s+#5802\s*@ 0x16aa",
                  r"str\.w\s+r\d+,\s+\[r\d+,\s+#184\]\s*@ 0xb8",
                  msg="WDT MODE stop store missing")
        self.near(self.bif5,
                  r"str\.w\s+r\d+,\s+\[r\d+,\s+#184\]\s*@ 0xb8",
                  r"movs\s+r\d+,\s+#0\b", window=12,
                  msg="MODE stop is not the 0x16aa0000 stop word")

    def test_egon_boot_media_gate_in_5sfel(self):
        # The timed window applies only to a ROM-loaded SPI NAND image:
        # the eGON header boot_media byte (offset 0x28) must read 4.
        self.near(self.bif5,
                  r"ldrb\.w\s+r\d+,\s+\[r\d+,\s+#40\]\s*@ 0x28",
                  r"cmp\s+r\d+,\s+#4\b", msg="boot_media==4 check missing")

    def test_explicit_gp2_only_no_magic_arming(self):
        # Neither SPL arms GP2 automatically: inside board_init_f any
        # GP2 store ([rX, #0x108]) must be a clear (0), never the magic.
        for block, label in ((self.bif5, "5sfel"), (self.bif2, "gp2only")):
            lines = block.splitlines()
            for i, line in enumerate(lines):
                if re.search(r"str\.w\s+r\d+,\s+\[r\d+,\s+#264\]", line):
                    lo = max(0, i - 12)
                    self.assertNotRegex(
                        "\n".join(lines[lo:i + 1]), r"0xa55a",
                        "%s: automatic GP2 magic write at %s"
                        % (label, line.strip()))

    def test_recover_uses_shortest_wdt_timeout(self):
        # sunxi_fel_recover() requests the shortest reset: MODE value
        # 0x16aa0001 (interval 0) with the 0x14af reload.
        for text in (self.obj5, self.obj2):
            self.assertRegex(text, r"<sunxi_fel_recover\.isra\.0>:")
        block = self.blocks5.get("sunxi_fel_recover.isra.0")
        self.near(block, r"movs\s+r\d+,\s+#1\b",
                  r"movt\s+r\d+,\s+#5802\s*@ 0x16aa")
        self.near(block, r"movt\s+r\d+,\s+#5802\s*@ 0x16aa",
                  r"str\.w\s+r\d+,\s+\[r\d+,\s+#184\]\s*@ 0xb8",
                  window=12)
        self.assertIn("#5295\t@ 0x14af", block)


# ---------------------------------------------------------------------------
# 7. U-Boot proper binary and the SPL-loadable firmware FIT.
# ---------------------------------------------------------------------------

class TestUBootProper(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.uboot = read(OUT / "u-boot-f35sqa001g.bin")
        cls.fit = fdt_parse(read(OUT / "uboot-proper-fit.itb"))

    def test_uboot_bin_carries_control_dtb(self):
        # OF_SEPARATE appends the control DTB exactly at _end.
        dtb_off = self.uboot.rfind(struct.pack(">I", FDT_MAGIC))
        self.assertGreater(dtb_off, 0, "no appended DTB in u-boot.bin")
        total = struct.unpack_from(">I", self.uboot, dtb_off + 4)[0]
        self.assertEqual(dtb_off + total, len(self.uboot),
                         "appended DTB must end at the end of the image")

    def test_fit_load_and_entry(self):
        uboot = self.fit.find("/images/uboot")
        self.assertEqual(uboot.u32("load"), 0x42000000)
        self.assertEqual(uboot.u32("entry"), 0x42000000)
        self.assertEqual(uboot.str("type"), "firmware")
        self.assertEqual(uboot.str("os"), "u-boot")
        self.assertEqual(uboot.str("arch"), "arm")
        self.assertEqual(uboot.str("compression"), "none")

    def test_fit_crc32_hash(self):
        uboot = self.fit.find("/images/uboot")
        data = uboot.props["data"]
        self.assertEqual(data, self.uboot,
                          "FIT payload differs from u-boot-f35sqa001g.bin")
        hash_node = uboot.find("hash-1")
        self.assertIsNotNone(hash_node, "no hash-1 node")
        self.assertEqual(hash_node.str("algo"), "crc32")
        stored = struct.unpack(">I", hash_node.props["value"])[0]
        self.assertEqual(stored, zlib.crc32(data) & 0xFFFFFFFF,
                         "crc32 hash mismatch")

    def test_fit_configuration(self):
        conf = self.fit.find("/configurations/conf-1")
        self.assertIsNotNone(conf, "no conf-1 configuration")
        self.assertEqual(conf.str("firmware"), "uboot")
        default = self.fit.find("/configurations")
        self.assertEqual(default.str("default"), "conf-1")

    def test_fit_size_budget(self):
        size = len(read(OUT / "uboot-proper-fit.itb"))
        self.assertLess(size, UBOOT_SLOT_SIZE,
                        "FIT must fit the 3 MiB uboot slot")
        self.assertLess(size, 3 * 1024 * 1024)

    def test_uboot_bin_sane_size(self):
        self.assertLess(len(self.uboot), UBOOT_SLOT_SIZE)
        self.assertGreater(len(self.uboot), 0x10000)


# ---------------------------------------------------------------------------
# 8. Built .config files of both variants.
# ---------------------------------------------------------------------------

class TestBuiltConfigs(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.cfg5 = (BUILD5 / ".config").read_text()
        cls.cfg2 = (BUILD2 / ".config").read_text()

    def test_5sfel_window_config(self):
        self.assertIn("CONFIG_SUNXI_FEL_BOOT_WINDOW=y", self.cfg5)
        self.assertIn("CONFIG_SUNXI_FEL_BOOT_WINDOW_TIMEOUT=6", self.cfg5)
        self.assertNotIn("CONFIG_SUNXI_FEL_EXPLICIT_ONLY=y", self.cfg5)

    def test_gp2only_explicit_config(self):
        self.assertNotIn("CONFIG_SUNXI_FEL_BOOT_WINDOW=y", self.cfg2)
        self.assertIn("CONFIG_SUNXI_FEL_EXPLICIT_ONLY=y", self.cfg2)

    def test_both_variants_share_nand_geometry(self):
        for cfg in (self.cfg5, self.cfg2):
            for symbol, value in (
                    ("CONFIG_SPL_SUNXI_SPI_NAND_MFR", "0xcd"),
                    ("CONFIG_SPL_SUNXI_SPI_NAND_DEVID", "0x71"),
                    ("CONFIG_SPL_SUNXI_SPI_NAND_PAGE_SIZE", "2048"),
                    ("CONFIG_SPL_SUNXI_SPI_NAND_OOB_SIZE", "64"),
                    ("CONFIG_SPL_SUNXI_SPI_NAND_PAGES_PER_BLOCK", "64"),
                    ("CONFIG_SPL_SUNXI_SPI_NAND_PAGE_COUNT", "65536"),
                    ("CONFIG_SPL_SUNXI_SPI_NAND_FIRST_BLOCK", "8"),
                    ("CONFIG_SPL_SUNXI_SPI_NAND_BLOCK_COUNT", "24"),
                    ("CONFIG_SPL_SUNXI_SPI_NAND_CLOCK_HZ", "24000000"),
                    ("CONFIG_SPL_SUNXI_SPI_NAND_ECC_MASK", "0x20"),
                    ("CONFIG_SPL_SUNXI_SPI_NAND_ECC_UNCORRECTABLE",
                     "0x20")):
                self.assertIn("%s=%s" % (symbol, value), cfg,
                             "%s wrong in %s" % (symbol, cfg[:20]))

    def test_gp2only_has_no_legacy_gp2_arming(self):
        # SUNXI_FEL_EXPLICIT_ONLY compiles the automatic
        # sunxi_fel_set() in sunxi_fel_jump_if_requested() out.
        self.assertIn("CONFIG_SUNXI_FEL_EXPLICIT_ONLY=y", self.cfg2)


# ---------------------------------------------------------------------------
# 9. SHA256SUMS in out/.
# ---------------------------------------------------------------------------

class TestSha256Sums(unittest.TestCase):

    def test_sums_cover_all_artifacts(self):
        text = (OUT / "SHA256SUMS").read_text()
        for name in ("sunxi-spl-f35sqa001g-5sfel.bin",
                     "sunxi-spl-f35sqa001g-5sfel.elf",
                     "sunxi-spl-f35sqa001g-gp2only.bin",
                     "sunxi-spl-f35sqa001g-gp2only.elf",
                     "u-boot-f35sqa001g.bin",
                     "uboot-proper-fit.itb"):
            self.assertRegex(text, r"\b%s\b" % re.escape(name))

    def test_sha256sum_c_passes(self):
        result = subprocess.run(
            ["sha256sum", "-c", "SHA256SUMS"], cwd=OUT,
            capture_output=True, text=True)
        self.assertEqual(result.returncode, 0,
                         "sha256sum -c failed:\n" + result.stdout +
                         result.stderr)


if __name__ == "__main__":
    unittest.main()
