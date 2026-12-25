from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from hls_browser_context import HlsBrowserContextCache


PAGE = "https://tvmon.example/watch/stream"
FRAME_URL = "https://player.example/embed/stream"


class V354WorkerSourceCorrelationTests(unittest.TestCase):
    def setUp(self):
        self.cache = HlsBrowserContextCache(ttl_seconds=300)

    def store(self, *, url, size=1903888, status=200, resource_type="xmlhttprequest",
              document="doc-v354", now=100.0):
        return self.cache.store(
            raw_url=url,
            browser_status=status,
            tab_id=996,
            frame_id=280,
            page_identity=PAGE,
            resource_type=resource_type,
            response_mime="application/octet-stream",
            response_size=size,
            frame_url=FRAME_URL,
            parent_frame_url=PAGE,
            frame_document_id=document,
            now=now,
        )

    def match(self, *, document="doc-v354", size=1903888, now=105.0, max_age_seconds=30.0):
        return self.cache.match_worker_response(
            tab_id=996, frame_id=280, document_id=document,
            response_size=size, now=now, max_age_seconds=max_age_seconds,
        )

    def test_unique_exact_document_size_match_returns_only_safe_metadata(self):
        self.assertTrue(self.store(url="https://c1.example/resource/a?sig=secret"))
        result = self.match()
        self.assertEqual(result["status"], "unique")
        self.assertEqual(result["host"], "c1.example")
        self.assertEqual(result["browser_status"], 200)
        self.assertEqual(result["response_size"], 1903888)
        self.assertEqual(result["resource_type"], "xmlhttprequest")
        self.assertRegex(result["url_fingerprint"], r"^[0-9a-f]{16}$")
        for forbidden in ("url", "cookie", "cookie_host", "request_headers", "response_body", "query"):
            self.assertNotIn(forbidden, result)

    def test_different_document_is_never_correlated(self):
        self.assertTrue(self.store(url="https://c1.example/resource/a?sig=secret", document="old-doc"))
        self.assertEqual(self.match(document="new-doc")["status"], "none")

    def test_multiple_same_size_resources_are_ambiguous_not_guessed(self):
        self.assertTrue(self.store(url="https://c1.example/resource/a?sig=one"))
        self.assertTrue(self.store(url="https://c2.example/resource/b?sig=two"))
        result = self.match()
        self.assertEqual(result["status"], "ambiguous")
        self.assertEqual(result["match_count"], 2)
        self.assertNotIn("host", result)
        self.assertNotIn("url_fingerprint", result)

    def test_denied_or_non_xhr_responses_are_not_sources(self):
        self.assertTrue(self.store(url="https://c1.example/resource/denied", status=403))
        self.assertEqual(self.match()["status"], "none")
        self.cache.clear()
        self.assertTrue(self.store(url="https://c1.example/resource/media", resource_type="media"))
        self.assertEqual(self.match()["status"], "none")

    def test_expired_response_is_not_correlated(self):
        self.assertTrue(self.store(url="https://c1.example/resource/old", now=100.0))
        self.assertEqual(self.match(now=140.0, max_age_seconds=30.0)["status"], "none")

    def test_wrong_size_is_not_correlated(self):
        self.assertTrue(self.store(url="https://c1.example/resource/a", size=1903888))
        self.assertEqual(self.match(size=1903889)["status"], "none")

    def test_capture_pipeline_carries_input_size_and_stores_safe_source_match(self):
        root = PROJECT_ROOT
        app = (root / "app.py").read_text(encoding="utf-8")
        worker = (root / "edge_extension" / "blob_worker_webcrypto_metadata_main.js").read_text(encoding="utf-8")
        bridge = (root / "edge_extension" / "media_observer_bridge.js").read_text(encoding="utf-8")
        background = (root / "edge_extension" / "background.js").read_text(encoding="utf-8")
        self.assertIn("worker_input_bytes", worker)
        self.assertIn("worker_input_bytes:raw.worker_input_bytes", bridge)
        self.assertIn("worker_input_bytes:workerInputBytes", background)
        self.assertIn("HLS_BROWSER_CONTEXT_CACHE.match_worker_response(", app)
        self.assertIn('"browser_source_match_v354": browser_source_match_v354', app)
        self.assertIn('"browser_source_match_v356": browser_source_match_v356', app)
        self.assertIn('"version": "V356"', app)
        self.assertIn("worker_input_bytes", app)
        self.assertIn("url_fingerprint", app)
        self.assertIn("key_bytes_logged=False", app)


if __name__ == "__main__":
    unittest.main(verbosity=2)
