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
JS = "/assets/admin-jIGHGFKW.js"
SOURCE_SHA = "a48963fe9f843bb760bb5839b96c3d920e381a32"
PINNED = {
    '/admin.html': {
        "identity": (59495, "27d2f52942160a57086b067881f335f930ed10dd116a86c7ff6a13801fb16c44"),
        "br": (12630, "f310df444c8986e67fe0e4b01c48a1e0b1fc2ecf6a0314df5f49e91e3036a6a9"),
        "gzip": (14846, "ce0ad3b2f9ddd1f9161f645b2b7bbcfcbb39fc2b414e20c11d148e2d27e704e7"),
    },
    '/assets/admin-jIGHGFKW.js': {
        "identity": (181650, "a21ab54168345846b3c2235e7abe9d328fe4500e7f58386824eabd1fd1e58f55"),
        "br": (46101, "8996e78af016701457ec4f1e7a857e4e425f1f8591bcdce3e93fb42cff15b0b6"),
        "gzip": (54620, "318f092c75cfa55e91b85b20763a5a8afd189a5ac1176ef7108ecf41b3f8ef10"),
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
        self.assertIn("./assets/admin-jIGHGFKW.js", html)
        self.assertIn("img-src blob:;", html)
        self.assertNotIn("img-src 'none'", html)
        self.assertNotIn("img-src data:", html)
        self.assertNotIn("img-src *", html)
        self.assertIn("/api/v1/status", js)
        self.assertIn("/props", js)
        self.assertIn("/api/v1/diagnostics/audio", js)
        self.assertIn("/api/v1/actions", js)
        # PR #1063: Now Playing album art is fetched as bytes and shown from a
        # same-document blob: URL, revoked when replaced or cleared.
        self.assertIn("/api/v1/media/album-art", js)
        self.assertIn("createObjectURL", js)
        self.assertIn("revokeObjectURL", js)
        # PR #1069: A/B firmware update panel with pure-JS SHA-256 fallback,
        # a manifest without byte_len, a calm 503 ota_disabled status and a
        # separately confirmed reboot button.
        for endpoint in ("/api/v1/firmware/update/status", "/api/v1/firmware/update", "/api/v1/firmware/reboot"):
            self.assertIn(endpoint, js)
        self.assertIn("sha256HexPure", js)
        self.assertIn("subtle", js)
        self.assertIn("schema_version:1,board:s,version:e,sha256:t,allow_downgrade:n===!0", js)
        self.assertIn("OTA writes are disabled on this device (503 ota_disabled). Local provisioning is required.", js)
        self.assertIn("Confirm reboot to new slot", js)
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
        self.assertIn('"/assets/admin-jIGHGFKW.js"', rust)
        self.assertNotIn('std::fs::', rust)
        self.assertNotIn('libc::open(', rust)
        self.assertIn("include_bytes!", rust)
        self.assertIn("qvalue(raw:", rust)
        self.assertIn("if br > 0 && br >= gzip", rust)

    def test_yocto_recipe_includes_all_actual_sources_and_variants(self):
        recipe = (CRATE / "carlinkit-otalib_git.bb").read_text()
        bbappend = (CRATE / "carlinkit-otalib_git.bbappend").read_text()
        self.assertNotIn("admin-BFxbIeb6", recipe)
        self.assertNotIn("admin-BFxbIeb6", bbappend)
        self.assertIn("src/web/assets/assets/admin-jIGHGFKW.js.gz", bbappend)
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
