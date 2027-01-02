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
JS = "/assets/admin-BFxbIeb6.js"
SOURCE_SHA = "2b6569b9eca17aad8addae3f8f4035a41487d898"
PINNED = {
    '/admin.html': {
        "identity": (56890, "0cc3f0970d4c24aaf53636a7a53a066f6169de4d806f37236e2d18b12127a20d"),
        "br": (12149, "5966cbe31c9fe4cc4c937b9e90975168f4db14c00c1303f7f5984a37dd7e7cc1"),
        "gzip": (14281, "ffc10a38997ed629e047c993762fac79e348729d7c4b3d10aa652af962908937"),
    },
    '/assets/admin-BFxbIeb6.js': {
        "identity": (158689, "516ea68f9e7caa97c4fba9af3f48e5a08e937f91dafd4e1e4c85a58cef5baa58"),
        "br": (40174, "4f965084e665f16056ef6c0baa53529976e7a703b5cbff21c691ce6a3e9882c8"),
        "gzip": (47324, "f94a73a2c3eb80616d2a7505973578cbe36b57ccb9189ab2b0dce9e75ca10b02"),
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
        self.assertIn("./assets/admin-BFxbIeb6.js", html)
        self.assertIn("/api/v1/status", js)
        self.assertIn("/props", js)
        self.assertIn("/api/v1/diagnostics/audio", js)
        self.assertIn("/api/v1/actions", js)
        # #1111/#1112: identifiers are disclosed only by one confirmed private POST.
        self.assertIn("/api/v1/phones/identifiers", js)
        self.assertIn('method:`POST`', js)
        self.assertIn('"X-CatPlay-Action":`1`', js)
        self.assertIn("JSON.stringify({confirm:!0})", js)
        # #1115 PR 961: exactly the reviewed browser preference storage is
        # allowed: one localStorage access and one setItem, keyed only by the
        # versioned preference key. Phone, identifier and credential storage
        # stay forbidden.
        self.assertEqual(js.count("localStorage"), 1)
        self.assertEqual(js.count(".setItem("), 1)
        self.assertEqual(js.count("catplay.dashboard.prefs"), 1)
        key_var = re.search(r"let (\w+)=`catplay\.dashboard\.prefs\.v1`", js)
        self.assertIsNotNone(key_var)
        set_call = re.search(r"\.setItem\((\w+),JSON\.stringify\(\{v:1,\.\.\.\w+\}\)\)", js)
        self.assertIsNotNone(set_call)
        self.assertEqual(set_call.group(1), key_var.group(1))
        for forbidden in ("sessionStorage", "indexedDB", "document.cookie", ".removeItem(", "/api/v1/phones/select"):
            self.assertNotIn(forbidden, js)
        self.assertNotIn("https://cdn", html + js)

    def test_fixed_allowlist_embedded_in_no_std_source(self):
        rust = (CRATE / "src/web/assets.rs").read_text()
        self.assertIn(SOURCE_SHA, rust)
        self.assertIn('"/" | "/admin.html"', rust)
        self.assertIn('"/assets/admin-BFxbIeb6.js"', rust)
        self.assertNotIn('std::fs::', rust)
        self.assertNotIn('libc::open(', rust)
        self.assertIn("include_bytes!", rust)
        self.assertIn("qvalue(raw:", rust)
        self.assertIn("if br > 0 && br >= gzip", rust)

    def test_yocto_recipe_includes_all_actual_sources_and_variants(self):
        recipe = (CRATE / "carlinkit-otalib_git.bb").read_text()
        for relative in (
            "src/web/status.rs", "src/web/tools.rs", "src/web/tools/deep.rs", "src/web/assets.rs", "src/web/props.rs", "src/web/mod.rs", "src/web/phone.rs", "src/web/tls.rs",
            "src/web/assets/asset-manifest.json",
            *("src/web/assets/" + name.lstrip("/") + suffix for name in PINNED for suffix in ("", ".br", ".gz")),
        ):
            with self.subTest(path=relative):
                self.assertTrue((CRATE / relative).is_file())
                self.assertEqual(len(re.findall(re.escape("file://" + relative) + r"(?=\s|\\)", recipe)), 1)


if __name__ == "__main__":
    unittest.main()
