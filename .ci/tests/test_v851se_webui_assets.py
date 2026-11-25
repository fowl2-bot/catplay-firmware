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
JS = "/assets/admin-Cuz5-0oC.js"
SOURCE_SHA = "276d8ae6c6add4149da5bd1e4c3cafb0c2acb52f"
PINNED = {
    '/admin.html': {
        "identity": (39750, "736caee6ef927f6b190dd92175da151537929e70d659daeb0c7ddbb9e39e13de"),
        "br": (8808, "aad4009f68bd4edfaa455d203655fec73a2c382365a16b076467e68c305cb6f5"),
        "gzip": (10507, "8d4c7d167a1ff874d460d5e8ce488726d23f8ec84b1adb778f0e9ece8b2dab15"),
    },
    JS: {
        "identity": (71997, "498606377b0f999ffa2879c51c817c3c7721ab9b2225c180809a1486ad0a79d8"),
        "br": (18562, "8afede3db9d62d9c7e1bca590c55b1ae9a50f9f9e6ba077449abb6c338e70b55"),
        "gzip": (20991, "2788e33cafc319d33d2d3668eb369f7a0930c2b64356a5f2938804981b59de44"),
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
        self.assertIn("./assets/admin-Cuz5-0oC.js", html)
        self.assertIn("/api/v1/status", js)
        self.assertIn("/props", js)
        self.assertIn("/api/v1/phones/identifiers", js)
        self.assertIn("/api/v1/diagnostics/audio", js)
        self.assertNotIn("https://cdn", html + js)

    def test_fixed_allowlist_embedded_in_no_std_source(self):
        rust = (CRATE / "src/web/assets.rs").read_text()
        self.assertIn(SOURCE_SHA, rust)
        self.assertIn('"/" | "/admin.html"', rust)
        self.assertIn('"/assets/admin-Cuz5-0oC.js"', rust)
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
