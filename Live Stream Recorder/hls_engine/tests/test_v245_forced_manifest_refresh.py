from __future__ import annotations

import inspect
import threading
import unittest

from hls_engine.engine import DedicatedHlsTsRecorder, HlsEngineNetworkError


class _FakeHttpClient:
    def __init__(self, status: int = 200, body: bytes = b"#EXTM3U\n#EXT-X-ENDLIST\n") -> None:
        self.status = int(status)
        self.body = bytes(body)
        self.request_headers = None
        self.force_fresh_connection = False

    def request(
        self, url, *, limit, resource_kind="resource",
        force_fresh_connection=False, request_headers=None,
    ):
        self.request_headers = dict(request_headers or {})
        self.force_fresh_connection = bool(force_fresh_connection)
        return self.body, url

    def get_last_response_metadata(self):
        return {
            "status": self.status,
            "etag": "fresh-etag",
            "last_modified": "fresh-date",
        }


class V245ForcedManifestRefreshTests(unittest.TestCase):
    URL = "https://soccerfull.example/fmrpl/full.txt"

    def _recorder(self, client: _FakeHttpClient) -> DedicatedHlsTsRecorder:
        recorder = object.__new__(DedicatedHlsTsRecorder)
        recorder.stop_event = threading.Event()
        recorder.http_client = client
        recorder._validated_manifest_cache = {
            self.URL: {
                "raw": b"#EXTM3U\n#EXT-X-OLD-URI:stale.ts\n",
                "final_url": self.URL,
                "etag": "stale-etag",
                "last_modified": "stale-date",
            }
        }
        return recorder

    def test_404_recovery_fetches_manifest_body_without_stale_validators(self) -> None:
        fresh_body = (
            b"#EXTM3U\n#EXTINF:6,\n"
            b"https://cdn.example/rotated-800.image\n#EXT-X-ENDLIST\n"
        )
        client = _FakeHttpClient(200, fresh_body)
        recorder = self._recorder(client)

        raw, final_url, candidate = recorder._fetch_manifest_document(
            self.URL, force_fresh=True
        )

        self.assertEqual(raw, fresh_body)
        self.assertEqual(final_url, self.URL)
        self.assertIsNotNone(candidate)
        self.assertEqual(client.request_headers.get("Cache-Control"), "no-cache")
        self.assertEqual(client.request_headers.get("Pragma"), "no-cache")
        self.assertNotIn("If-None-Match", client.request_headers)
        self.assertNotIn("If-Modified-Since", client.request_headers)
        self.assertTrue(client.force_fresh_connection)

    def test_unexpected_304_after_force_fresh_request_fails_closed(self) -> None:
        recorder = self._recorder(_FakeHttpClient(304, b""))
        with self.assertRaisesRegex(
            HlsEngineNetworkError, "304-after-unconditional-refresh"
        ):
            recorder._fetch_manifest_document(self.URL, force_fresh=True)

    def test_normal_manifest_refresh_retains_validated_conditional_cache(self) -> None:
        client = _FakeHttpClient(200)
        recorder = self._recorder(client)
        recorder._fetch_manifest_document(self.URL)
        self.assertEqual(client.request_headers.get("If-None-Match"), "stale-etag")
        self.assertFalse(client.force_fresh_connection)

    def test_sequence_gap_recovery_forces_fresh_manifest_after_http_404(self) -> None:
        source = inspect.getsource(DedicatedHlsTsRecorder._recover_missing_segment)
        self.assertIn("force_fresh_manifest = int(unavailable_status or 0) == 404", source)
        self.assertIn("self._manifest(", source)
        self.assertIn("force_fresh=force_fresh_manifest", source)
        self.assertIn("HLS_DEMUX_SEQUENCE_GAP_UNCONDITIONAL_MANIFEST_REFRESH", source)
        self.assertIn("sequence_skip=False", source)


if __name__ == "__main__":
    unittest.main(verbosity=2)
