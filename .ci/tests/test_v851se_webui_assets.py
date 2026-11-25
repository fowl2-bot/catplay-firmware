"""Self-contained pinned SPA provenance + firmware recipe source acceptance.

No Node/Vite/browser/service/network or peer branch writes needed; these tests
verify byte-stable outputs of the independently built dashboard worker.
"""
import gzip
import hashlib
import json
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[2]
CRATE = ROOT / "meta-carlinkit/recipes-bsp/carlinkit-otalib"
ASSETS = CRATE / "src/web/assets"
JS = "/assets/admin-FSlsVAA-.js"
SOURCE_SHA = "3d576436a6d1d292fd7431c6aad345e974313e8b"
PINNED = {
    '/admin.html': {
        "identity": (39750, "96dff06f4b39e5bd8c5d08c61437a37e264ce9d0634bd4bb5c894836e22704ed"),
        "br": (8806, "f307338459679984872a8695c2fe4625e6a6fb1eee042068e4e4b1d9393584ee"),
        "gzip": (10508, "efcda74691f2444e848774c0681bcdf04f200b0ed06379138e97aeb07d2fc557"),
    },
    JS: {
        "identity": (73432, "3720e8df0de1d1c3a8832450a91ff435f2d04def40fa1dcd75f691be7cd7f941"),
        "br": (18932, "6fce5643d77d07ac8be9bf8c67f99c99343b29d0e4a8e855d895422cea5b7d16"),
        "gzip": (21345, "aee2398721c4e9cff9d207a3664594e067ca677381da62cd919175a8e52ec41b"),
    },
}


def file_for(name: str, variant: str) -> Path:
    return ASSETS / (name.lstrip("/") + {"identity": "", "br": ".br", "gzip": ".gz"}[variant])


class FirmwareSpaAssetTests(unittest.TestCase):
    def test_exact_manifest_and_six_sha256_variants(self):
        manifest = json.loads((ASSETS / "asset-manifest.json").read_text())
        self.assertEqual(manifest["version"], 1)
        self.assertEqual(set(manifest["assets"]), set(PINNED))
        self.assertEqual(
            {p.relative_to(ASSETS).as_posix() for p in ASSETS.rglob("*") if p.is_file()},
            {"asset-manifest.json"} | {name.lstrip("/") + suffix for name in PINNED for suffix in ("", ".br", ".gz")},
        )
        for name, variants in PINNED.items():
            for variant, (size, sha) in variants.items():
                with self.subTest(name=name, variant=variant):
                    body = file_for(name, variant).read_bytes()
                    self.assertEqual(len(body), size)
                    self.assertEqual(hashlib.sha256(body).hexdigest(), sha)
                    self.assertEqual(manifest["assets"][name][variant], {"size": size, "sha256": sha})

    def test_off_device_gzip_roundtrip_and_frontend_link(self):
        for name in PINNED:
            self.assertEqual(gzip.decompress(file_for(name, "gzip").read_bytes()), file_for(name, "identity").read_bytes())
        html = file_for("/admin.html", "identity").read_text()
        js = file_for(JS, "identity").read_text()
        self.assertIn("./assets/admin-FSlsVAA-.js", html)
        self.assertIn("/api/v1/status", js)
        self.assertIn("/props", js)
        self.assertIn("/api/v1/phones/identifiers", js)
        self.assertIn("/api/v1/diagnostics/audio", js)
        self.assertNotIn("https://cdn", html + js)

    def test_fixed_allowlist_embedded_in_no_std_source(self):
        rust = (CRATE / "src/web/assets.rs").read_text()
        self.assertIn(SOURCE_SHA, rust)
        self.assertIn('"/" | "/admin.html"', rust)
        self.assertIn('"/assets/admin-FSlsVAA-.js"', rust)
        self.assertNotIn('std::fs::', rust)
        self.assertNotIn('libc::open(', rust)
        self.assertIn("include_bytes!", rust)
        self.assertIn("qvalue(raw:", rust)
        self.assertIn("if br > 0 && br >= gzip", rust)

    def test_yocto_recipe_includes_all_actual_sources_and_variants(self):
        recipe = (CRATE / "carlinkit-otalib_git.bb").read_text()
        for relative in (
            "src/web/status.rs", "src/web/tools.rs", "src/web/tools/deep.rs", "src/web/assets.rs", "src/web/props.rs", "src/web/mod.rs",
            "src/web/assets/asset-manifest.json",
            *("src/web/assets/" + name.lstrip("/") + suffix for name in PINNED for suffix in ("", ".br", ".gz")),
        ):
            with self.subTest(path=relative):
                self.assertTrue((CRATE / relative).is_file())
                self.assertEqual(len(re.findall(re.escape("file://" + relative) + r"(?=\s|\\)", recipe)), 1)


if __name__ == "__main__":
    unittest.main()
