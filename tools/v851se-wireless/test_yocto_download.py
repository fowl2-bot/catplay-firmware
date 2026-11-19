"""No-network tests for safe Yocto zlib download-cache repair."""
import hashlib
from pathlib import Path
import tempfile
import unittest

from prepare_yocto_download import (
    EXPECTED_SHA256, FILENAME, SourceVerificationError, seed_downloads,
    validate_recipe,
)


class VerifiedSourceTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.root = Path(self.dir.name)
        self.payload = b"synthetic, not actual zlib release bytes"
        self.expected = hashlib.sha256(self.payload).hexdigest()

    def test_accepts_existing_correct_cache_without_download(self):
        (self.root / FILENAME).write_bytes(self.payload)
        origin, digest = seed_downloads(
            self.root, expected_sha256=self.expected,
            fetch=lambda url, path: self.fail("unexpected network access"),
        )
        self.assertEqual(("verified-cache", self.expected), (origin, digest))

    def test_replaces_bad_cached_html_using_verified_fossil(self):
        (self.root / FILENAME).write_bytes(b"<html>HTTP 404</html>")
        origins = []
        def fetch(url, path):
            origins.append(url)
            path.write_bytes(self.payload)
        origin, digest = seed_downloads(self.root, expected_sha256=self.expected,
                                        sources=("https://zlib.net/fossils/",), fetch=fetch)
        self.assertEqual([origin], origins)
        self.assertEqual(self.expected, digest)
        self.assertEqual(self.payload, (self.root / FILENAME).read_bytes())
        self.assertEqual([FILENAME], [p.name for p in self.root.iterdir()])

    def test_bad_fossil_hash_then_valid_release_fallback(self):
        calls = []
        def fetch(url, path):
            calls.append(url)
            path.write_bytes(b"404" if len(calls) == 1 else self.payload)
        origin, _ = seed_downloads(self.root, expected_sha256=self.expected,
                                   sources=("fossil", "release"), fetch=fetch)
        self.assertEqual("release", origin)
        self.assertEqual(["fossil", "release"], calls)
        self.assertEqual(self.payload, (self.root / FILENAME).read_bytes())

    def test_both_bad_sources_fail_closed_with_no_staged_file(self):
        with self.assertRaisesRegex(SourceVerificationError, "No upstream archive matched"):
            seed_downloads(self.root, expected_sha256=self.expected, sources=("404", "wrong"),
                           fetch=lambda url, path: path.write_bytes(b"invalid"))
        self.assertEqual([], list(self.root.iterdir()))

    def test_failed_download_does_not_publish_partial(self):
        def fail(url, path):
            path.write_bytes(b"partial")
            raise ConnectionError("connection reset")
        with self.assertRaises(SourceVerificationError):
            seed_downloads(self.root, expected_sha256=self.expected, sources=("broken",), fetch=fail)
        self.assertEqual([], list(self.root.iterdir()))

    def test_discard_only_known_bad_zlib_quarantines(self):
        (self.root / (FILENAME + "_bad-checksum_0123")).write_bytes(b"old rejected 404")
        unrelated = self.root / "curl-elsewhere-bad-checksum"
        unrelated.write_bytes(b"leave me alone")
        (self.root / FILENAME).write_bytes(self.payload)
        origin, _ = seed_downloads(self.root, expected_sha256=self.expected,
                                   fetch=lambda *a: self.fail("cache valid; no network"))
        self.assertEqual("verified-cache", origin)
        self.assertEqual(b"leave me alone", unrelated.read_bytes())
        self.assertEqual({FILENAME, unrelated.name}, {p.name for p in self.root.iterdir()})

    def test_wrong_recipe_sha_is_rejected(self):
        recipe = self.root / "zlib_1.3.2.bb"
        recipe.write_text('SRC_URI = "https://zlib.net/${BP}.tar.gz"\nSRC_URI[sha256sum] = "' + self.expected + '"\n')
        with self.assertRaisesRegex(SourceVerificationError, "SHA-256 differs"):
            validate_recipe(recipe)
        recipe.write_text('SRC_URI = "https://zlib.net/${BP}.tar.gz"\nSRC_URI[sha256sum] = "' + EXPECTED_SHA256 + '"\n')
        validate_recipe(recipe)

    def test_unreviewed_new_source_url_is_rejected(self):
        recipe = self.root / "zlib_1.3.2.bb"
        recipe.write_text('SRC_URI = "https://elsewhere.invalid/${BP}.tar.gz"\nSRC_URI[sha256sum] = "' + EXPECTED_SHA256 + '"\n')
        with self.assertRaisesRegex(SourceVerificationError, "source URL changed"):
            validate_recipe(recipe)


if __name__ == "__main__":
    unittest.main()
