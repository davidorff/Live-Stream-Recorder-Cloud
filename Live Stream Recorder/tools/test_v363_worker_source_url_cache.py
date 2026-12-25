import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from hls_browser_context import BrowserPlayerWorkerSourceUrlCacheV363


class BrowserPlayerWorkerSourceUrlCacheV363Tests(unittest.TestCase):
    def setUp(self):
        self.cache = BrowserPlayerWorkerSourceUrlCacheV363(ttl_seconds=5.0, max_entries=64)
        self.base = {
            "tab_id": 41, "frame_id": 7, "document_id": "doc-exact",
            "page_host": "tvmon1.com", "frame_host": "bunny-video.com",
            "method": "GET", "resource_type": "xmlhttprequest",
            "browser_status": 200, "response_mime": "application/octet-stream",
            "response_size": 16384, "document_id_present": True,
            "document_id_match": True, "request_start_observed": True,
            "now": 100.0,
        }

    def store(self, url, **changes):
        values = dict(self.base)
        values.update(changes)
        values["raw_url"] = url
        values["url_fingerprint"] = __import__("hashlib").sha256(url.encode()).hexdigest()
        return self.cache.store(**values)

    def test_unique_exact_document_candidate_returns_transient_source_url(self):
        url = "https://media.example/opaque/chunk.bin?sig=temporary"
        self.assertTrue(self.store(url))
        result = self.cache.match(
            tab_id=41, frame_id=7, document_id="doc-exact", response_size=16384,
            page_host="tvmon1.com", frame_host="bunny-video.com",
            now=101.0, max_age_seconds=4.0,
        )
        self.assertEqual(result["status"], "unique-exact-document-response-size")
        self.assertEqual(result["match_count"], 1)
        self.assertEqual(result["source_url"], url)
        self.assertFalse(result["body_identity_match"])

    def test_different_document_never_matches(self):
        self.assertTrue(self.store("https://media.example/a.bin?sig=a"))
        result = self.cache.match(
            tab_id=41, frame_id=7, document_id="other-document",
            response_size=16384, now=101.0,
        )
        self.assertEqual(result["status"], "none")

    def test_multiple_urls_with_same_size_fail_closed(self):
        self.assertTrue(self.store("https://media.example/a.bin?sig=a"))
        self.assertTrue(self.store(
            "https://media.example/b.bin?sig=b", now=100.1
        ))
        result = self.cache.match(
            tab_id=41, frame_id=7, document_id="doc-exact",
            response_size=16384, now=100.5,
        )
        self.assertEqual(result["status"], "ambiguous")
        self.assertEqual(result["match_count"], 2)
        self.assertNotIn("source_url", result)

    def test_stale_candidate_is_not_returned(self):
        self.assertTrue(self.store("https://media.example/a.bin?sig=a", now=100.0))
        result = self.cache.match(
            tab_id=41, frame_id=7, document_id="doc-exact",
            response_size=16384, now=106.0, max_age_seconds=4.0,
        )
        self.assertEqual(result["status"], "none")

    def test_unmatched_document_and_response_without_request_start_are_rejected(self):
        url = "https://media.example/a.bin?sig=a"
        self.assertFalse(self.store(url, document_id_match=False))
        self.assertFalse(self.store(url, request_start_observed=False))
        self.assertFalse(self.store(url, document_id_present=False))
        self.assertFalse(self.store(url, resource_type="image"))

    def test_size_and_method_are_strict(self):
        url = "https://media.example/a.bin?sig=a"
        self.assertFalse(self.store(url, response_size=16385))
        self.assertFalse(self.store(url, method="POST"))
        self.assertFalse(self.store(url, response_size=0))


if __name__ == "__main__":
    unittest.main(verbosity=2)
