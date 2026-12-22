"""Run with python3 -m unittest discover -s .ci/tests -v."""
import importlib.util
from pathlib import Path
import struct
import tempfile
import unittest

SPEC = importlib.util.spec_from_file_location("v851se_manifest", Path(__file__).resolve().parents[1] / "v851se-image-manifest.py")
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class ImageManifestTests(unittest.TestCase):
    def test_colorized_bitbake_errors_and_warnings_counted(self):
        warnings, errors = MODULE.build_log_diagnostics(
            "\x1b[1;33mWARNING\x1b[0m: configure warning\n"
            "\x1b[1;31mERROR\x1b[0m: No recipes in default available for:\n"
            "  /workdir/meta-sunxi/recipes-system/example.bbappend\n"
        )
        self.assertEqual(warnings, ["WARNING: configure warning"])
        self.assertEqual(errors, ["ERROR: No recipes in default available for:"])

    def test_absent_success_artifacts_fail_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            items, problems, _ = MODULE.inspect(Path(directory), True)
            self.assertEqual(items, [])
            self.assertIn("Missing board DTB: v851se-yunlian.dtb", problems)
            self.assertIn("Missing deployed image package manifest", problems)

    def test_deployed_board_dtb_in_devicetree_directory_is_detected(self):
        # devicetree_c2a.bbclass deploys the V851SE DTB into devicetree/.
        with tempfile.TemporaryDirectory() as directory:
            board = Path(directory) / "tmp/deploy/images/v851se-yunlian"
            deployed = board / "devicetree/v851se-yunlian.dtb"
            deployed.parent.mkdir(parents=True)
            deployed.write_bytes(bytes.fromhex("d00dfeed") + b"synthetic fixture")
            files, errors, _ = MODULE.inspect(Path(directory), True)
            self.assertFalse(any("Missing board DTB:" in e for e in errors), errors)
            self.assertFalse(any("Invalid board DTB signature:" in e for e in errors), errors)
            self.assertTrue(any(a["path"].endswith("devicetree/v851se-yunlian.dtb")
                                for a in files))

    def test_nested_board_dtb_invalid_signature_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            board = Path(directory) / "tmp/deploy/images/v851se-yunlian/devicetree"
            board.mkdir(parents=True)
            (board / "v851se-yunlian.dtb").write_bytes(b"not a flattened device tree")
            _, errors, _ = MODULE.inspect(Path(directory), True)
            self.assertIn("Invalid board DTB signature: v851se-yunlian.dtb", errors)

    def test_missing_carplay_package_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            board = Path(directory) / "tmp/deploy/images/v851se-yunlian"
            board.mkdir(parents=True)
            for filename in ("v851se-yunlian.dtb", "fitImage",
                             "c2a-initrd-image-v851se-yunlian.erofs-lz4hc",
                             "c2a-system-image-v851se-yunlian.rootfs.ubi"):
                (board / filename).write_bytes(b"test")
            (board / "c2a-initrd-image-v851se-yunlian.rootfs.manifest").write_text(
                "bluez5 armv7a 1\nhostapd armv7a 1\n"
            )
            _, errors, _ = MODULE.inspect(Path(directory), True)
            self.assertIn("Missing installed package: catplay", errors)
            self.assertIn("Invalid board DTB signature: v851se-yunlian.dtb", errors)
            self.assertIn("Invalid UBI persist signature: c2a-system-image-v851se-yunlian.rootfs.ubi", errors)

    def test_forbid_private_backup(self):
        with tempfile.TemporaryDirectory() as directory:
            (Path(directory) / "stock-nand.dump").write_bytes(b"private")
            files, errors, _ = MODULE.inspect(Path(directory), False)
            self.assertEqual(files, [])
            self.assertTrue(any("Forbidden" in error for error in errors))

    def test_regulatory_country_and_definition_source_recorded(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory)
            definition = source / MODULE.REGULATORY_COUNTRY_DEFINITION
            definition.parent.mkdir(parents=True)
            definition.write_text(
                '/// Operator-recorded deployment default.\n'
                'pub const DEFAULT_REGULATORY_COUNTRY: &str = "AU";\n'
            )
            country = MODULE.regulatory_country(source)
            self.assertEqual(country["country"], "AU")
            self.assertTrue(country["source"].endswith(":DEFAULT_REGULATORY_COUNTRY"))

    def test_missing_regulatory_country_is_explicit(self):
        with tempfile.TemporaryDirectory() as directory:
            country = MODULE.regulatory_country(Path(directory))
            self.assertEqual(country, {"country": None, "source": None})


if __name__ == "__main__":
    unittest.main()
