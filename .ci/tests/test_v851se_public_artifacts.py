import importlib.util
from pathlib import Path
import tempfile
import unittest

SPEC = importlib.util.spec_from_file_location("v851se_public", Path(__file__).resolve().parents[1] / "v851se-public-artifacts.py")
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class PublicArtifactsTests(unittest.TestCase):
    def test_opaque_firmware_and_image_are_not_permitted(self):
        for name in (
            "c2a-initrd-image-v851se-yunlian.erofs-lz4hc",
            "c2a-system-image-v851se-yunlian.rootfs.ubi",
            "fmacfw_8800d80_u02.bin",
            "catplay-svc.bin",
            "catplay-full-bundle.7z",
            "fitImage",  # FIT can embed initramfs with proprietary radio blobs.
            "fitImage-v851se-yunlian.bin",
            "mtd0-nand.dump",
        ):
            self.assertFalse(MODULE.permitted(name), name)

    def test_selection_only_copies_allowlisted_components(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "source"
            board = root / "tmp/deploy/images/v851se-yunlian"
            board.mkdir(parents=True)
            allowed = ["v851se-yunlian.dtb", "v851se-yunlian-u-boot-spl.egon.bin"]
            (board / 'devicetree').mkdir()
            (board / 'devicetree' / 'v851se-yunlian.dtb').write_bytes(b"synthetic DTB")
            (board / 'v851se-yunlian-u-boot-spl.egon.bin').write_bytes(b"synthetic U-Boot")
            (board / "c2a-initrd-image-v851se-yunlian.erofs-lz4hc").write_bytes(b"vendor firmware inside")
            (board / "fitImage").write_bytes(b"vendor firmware inside FIT ramdisk")
            target = Path(tmp) / "public"
            selected = MODULE.stage(root, target)
            self.assertEqual(sorted(selected), sorted(allowed))
            self.assertEqual(sorted(p.name for p in target.iterdir()), sorted(allowed))

    def test_nested_devicetree_dtb_is_safe_to_export_without_fit(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "source"
            board = root / "tmp/deploy/images/v851se-yunlian"
            nested = board / "devicetree"
            nested.mkdir(parents=True)
            (nested / "v851se-yunlian.dtb").write_bytes(bytes.fromhex("d00dfeed"))
            (board / "v851se-yunlian-u-boot-spl.egon.bin").write_bytes(b"egon")
            (board / "fitImage").write_bytes(b"radio firmware in initrd")
            (nested / "unrelated.dtb").write_bytes(b"not for this board")
            target = Path(tmp) / "selected"
            copied = MODULE.stage(root, target)
            self.assertEqual(sorted(copied), ["v851se-yunlian-u-boot-spl.egon.bin",
                                              "v851se-yunlian.dtb"])
            self.assertEqual(sorted(p.name for p in target.iterdir()), sorted(copied))
            self.assertFalse((target / "fitImage").exists())

    def test_duplicate_root_and_nested_dtb_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "source"
            board = root / "tmp/deploy/images/v851se-yunlian"
            nested = board / "devicetree"
            nested.mkdir(parents=True)
            (nested / "v851se-yunlian.dtb").write_bytes(b"nested")
            (board / "v851se-yunlian.dtb").write_bytes(b"root")
            with self.assertRaisesRegex(ValueError, "ambiguous duplicate"):
                MODULE.stage(root, Path(tmp) / "selected")

    def test_missing_board_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "source/tmp/deploy/images/v851se-yunlian"
            p.mkdir(parents=True)
            (p / "fitImage").write_bytes(b"fit")
            with self.assertRaisesRegex(ValueError, "board DTB"):
                MODULE.stage(Path(tmp) / "source", Path(tmp) / "out")


if __name__ == "__main__":
    unittest.main()
