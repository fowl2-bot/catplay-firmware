"""Unit tests for V851SE DTS NAND partition-map validation."""
from __future__ import annotations

import importlib.util
from pathlib import Path
import unittest

CHECKER = Path(__file__).resolve().parents[1] / "check-v851se-kernel-config.py"
spec = importlib.util.spec_from_file_location("v851se_kernel_config", CHECKER)
assert spec and spec.loader
contract = importlib.util.module_from_spec(spec)
spec.loader.exec_module(contract)

BASE = contract.DTS.read_text()
ANCHOR = "            /* MTD5: 91 MiB UBI"


def insert_extra_node(node: str) -> str:
    assert BASE.count(ANCHOR) == 1
    mutated = BASE.replace(ANCHOR, node + ANCHOR, 1)
    assert mutated != BASE
    return mutated


class PartitionMapTests(unittest.TestCase):
    def test_checked_in_dts_passes(self):
        contract.check_partition_map(BASE)

    def test_compact_label_whitespace_is_accepted(self):
        mutated = BASE.replace('label = "boot0";', 'label="boot0";', 1)
        self.assertNotEqual(mutated, BASE)
        contract.check_partition_map(mutated)

    def test_unlabelled_partition_is_rejected(self):
        mutated = insert_extra_node(
            "            partition@200000 {\n"
            "                reg = <0x00200000 0x00100000>;\n"
            "            };\n\n"
        )
        with self.assertRaisesRegex(AssertionError, "label"):
            contract.check_partition_map(mutated)

    def test_line_comment_before_block_comment_cannot_hide_partition(self):
        mutated = insert_extra_node(
            "            // comment /*\n"
            "            partition@200000 {\n"
            "                reg = <0x00200000 0x00100000>;\n"
            "            };\n"
            "            /* trailing */\n\n"
        )
        with self.assertRaisesRegex(AssertionError, "label"):
            contract.check_partition_map(mutated)

    def test_unlabelled_named_overlap_is_rejected(self):
        mutated = insert_extra_node(
            "            evil@200000 {\n"
            "                reg = <0x00200000 0x00100000>;\n"
            "            };\n\n"
        )
        with self.assertRaisesRegex(AssertionError, "label"):
            contract.check_partition_map(mutated)

    def test_overlap_with_compact_label_is_not_skipped(self):
        mutated = insert_extra_node(
            "            partition@200000 {\n"
            '                label="x";\n'
            "                reg = <0x00200000 0x00100000>;\n"
            "            };\n\n"
        )
        with self.assertRaisesRegex(AssertionError, "partition map drifted"):
            contract.check_partition_map(mutated)


if __name__ == "__main__":
    unittest.main()
