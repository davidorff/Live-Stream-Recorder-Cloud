from __future__ import annotations

import sys
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from hls_browser_context import sanitize_worker_source_v355


class V355WorkerBufferSourceTests(unittest.TestCase):
    def valid(self, **changes):
        value = {
            "version": "V355",
            "status": "exact-buffer",
            "transport": "fetch",
            "host": "cdn.example",
            "browser_http_status": 200,
            "response_mime": "application/octet-stream",
            "response_bytes": 1903888,
            "input_bytes": 1903888,
            "age_ms": 12,
            "body_identity_match": True,
            "url": "https://cdn.example/secret?sig=do-not-persist",
            "cookie": "do-not-persist",
        }
        value.update(changes)
        return value

    def test_exact_buffer_is_accepted_and_secrets_are_not_returned(self):
        result = sanitize_worker_source_v355(self.valid(), worker_input_bytes=1903888)
        self.assertEqual(result["status"], "exact-buffer")
        self.assertEqual(result["host"], "cdn.example")
        self.assertEqual(result["transport"], "fetch")
        self.assertTrue(result["body_identity_match"])
        self.assertNotIn("url", result)
        self.assertNotIn("cookie", result)
        self.assertNotIn("sig", str(result))

    def test_same_buffer_view_is_accepted_only_when_contained(self):
        value = self.valid(
            status="same-buffer-view",
            response_bytes=1903888,
            input_bytes=1903872,
            transport="xmlhttprequest",
            response_mime="video/mp4",
        )
        result = sanitize_worker_source_v355(value, worker_input_bytes=1903872)
        self.assertEqual(result["status"], "same-buffer-view")
        self.assertEqual(result["response_bytes"], 1903888)
        self.assertEqual(result["input_bytes"], 1903872)

    def test_size_mismatch_is_invalid_not_a_source_match(self):
        result = sanitize_worker_source_v355(self.valid(input_bytes=1903887), worker_input_bytes=1903888)
        self.assertEqual(result["status"], "invalid")
        self.assertFalse(result["body_identity_match"])

    def test_exact_buffer_requires_equal_sizes_and_identity(self):
        mismatch = sanitize_worker_source_v355(
            self.valid(response_bytes=1903890), worker_input_bytes=1903888
        )
        self.assertEqual(mismatch["status"], "invalid")
        no_identity = sanitize_worker_source_v355(
            self.valid(body_identity_match=False), worker_input_bytes=1903888
        )
        self.assertEqual(no_identity["status"], "invalid")

    def test_malformed_host_mime_and_old_version_fail_closed(self):
        for changes in (
            {"host": "cdn.example/path?token=secret"},
            {"response_mime": "not-a-mime"},
            {"version": "V354"},
            {"browser_http_status": 403},
        ):
            with self.subTest(changes=changes):
                result = sanitize_worker_source_v355(self.valid(**changes), worker_input_bytes=1903888)
                self.assertEqual(result["status"], "invalid")

    def test_missing_source_is_explicitly_not_observed(self):
        result = sanitize_worker_source_v355(None, worker_input_bytes=1903888)
        self.assertEqual(result["status"], "not-observed")
        self.assertEqual(result["input_bytes"], 1903888)
        self.assertFalse(result["body_identity_match"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
