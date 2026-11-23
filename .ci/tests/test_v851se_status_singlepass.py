"""Source-level no-heap-tree invariant for the no_std 64-MiB status reader.

Actual reject/accept semantics are separately tested by Rust native fixtures.
This is NOT a target CPU/RSS benchmark or proof of zero allocations.
"""
from pathlib import Path
import unittest

STATUS = Path(__file__).resolve().parents[2] / "meta-carlinkit/recipes-bsp/carlinkit-otalib/src/web/status.rs"


class OnePassSourceInvariant(unittest.TestCase):
    def test_no_second_dynamic_json_tree_parse(self):
        production = STATUS.read_text().split("#[cfg(test)]", 1)[0]
        self.assertEqual(production.count("serde_json::from_slice(raw)"), 1)
        self.assertNotIn("serde_json::Value", production)
        self.assertEqual(production.count("#[serde(default)]"), 16)
        self.assertIn("present: bool", production)
        self.assertIn("doc.source.last_transition_at.present", production)
        self.assertIn("doc.last_error.origin.present", production)
        self.assertIn("Option::<T>::deserialize(deserializer)", production)


if __name__ == "__main__":
    unittest.main()
