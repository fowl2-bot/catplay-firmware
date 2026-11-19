"""Regression checks for the independent, text-only component CI lane."""
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github/workflows/v851se-components.yml"

class ComponentWorkflowTests(unittest.TestCase):
    def test_recipe_groups_are_independent_of_full_image(self):
        text = WORKFLOW.read_text()
        for group in ("kernel-dtb", "bootloader", "wireless", "apps"):
            self.assertIn(group + ") targets=", text)
        for target in ("virtual/kernel", "v851s3-dtb", "virtual/bootloader",
                       "aic8800", "hostapd", "bluez5", "busybox",
                       "catplay", "catplay-g-iphone"):
            self.assertIn(target, text)
        self.assertNotIn("--target c2a-system-bundle", text)

    def test_no_public_binary_artifacts_or_unsafe_actions(self):
        text = WORKFLOW.read_text()
        self.assertIn("--no-keep-container", text)
        self.assertIn("component-report/", text)
        self.assertIn("tail -n 4000", text)
        self.assertNotIn("--artifacts-output", text)
        self.assertNotIn("--pack-artifacts", text)
        self.assertNotIn("upload-release-asset", text)
        self.assertNotIn("actions/upload-release-asset", text)
        self.assertIn("permissions:\n  contents: read", text)

if __name__ == "__main__":
    unittest.main()
