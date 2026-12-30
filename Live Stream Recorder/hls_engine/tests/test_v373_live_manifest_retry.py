from __future__ import annotations

import hashlib
import unittest
import sys
from pathlib import Path
from unittest.mock import patch

TEST_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(TEST_DIR.parents[1]))

from hls_engine.engine import DedicatedHlsTsRecorder, HlsEngineUnsupported


class V373LiveManifestRetryTests(unittest.TestCase):
    def make_engine(self, responses):
        engine = object.__new__(DedicatedHlsTsRecorder)
        engine._validated_manifest_cache = {}
        engine.requested_height = 480
        events = []
        engine.log = lambda event, detail: events.append((event, detail))
        calls = []

        def fetch(url, *, force_fresh=False):
            calls.append((url, force_fresh))
            if not responses:
                raise AssertionError("unexpected manifest fetch")
            return responses.pop(0)

        engine._fetch_manifest_document = fetch
        return engine, calls, events

    def test_incomplete_live_manifest_recovers_with_fresh_same_identity(self):
        url = "https://cdn.example/live/index.m3u8?token=old"
        body = (
            "#EXTM3U\n#EXT-X-TARGETDURATION:2\n"
            "#EXT-X-MEDIA-SEQUENCE:9\n#EXTINF:2.0,\nseg9.ts\n"
        ).encode()
        responses = [
            (b"#EXTM3U\n", url, None),
            (body, "https://cdn.example/live/index.m3u8?token=rotated", {
                "raw": body, "final_url": "https://cdn.example/live/index.m3u8?token=rotated",
                "etag": "", "last_modified": "",
            }),
        ]
        engine, calls, events = self.make_engine(responses)
        with patch("hls_engine.engine.time.sleep"):
            playlist, _text = engine._manifest(url)
        self.assertEqual([item.sequence for item in playlist.segments], [9])
        self.assertEqual(calls, [(url, False), (url, True)])
        self.assertTrue(any(item[0] == "HLS_LIVE_MANIFEST_INCOMPLETE_RETRY" for item in events))

    def test_manifest_retry_rejects_host_or_path_change(self):
        url = "https://cdn.example/live/index.m3u8?token=old"
        responses = [
            (b"#EXTM3U\n", url, None),
            (b"#EXTM3U\n#EXT-X-TARGETDURATION:2\n", 
             "https://other.example/live/index.m3u8?token=new", None),
        ]
        engine, calls, _events = self.make_engine(responses)
        with patch("hls_engine.engine.time.sleep"):
            with self.assertRaisesRegex(HlsEngineUnsupported, "identity-changed"):
                engine._manifest(url)
        self.assertEqual(len(calls), 2)
        self.assertTrue(calls[1][1])

    def test_empty_endlist_or_vod_manifest_is_not_retried_as_live(self):
        url = "https://cdn.example/live/index.m3u8"
        finite_bodies = (
            b"#EXTM3U\\n#EXT-X-TARGETDURATION:2\\n#EXT-X-ENDLIST\\n",
            b"#EXTM3U\\n#EXT-X-TARGETDURATION:2\\n#EXT-X-PLAYLIST-TYPE:VOD\\n",
        )
        for body in finite_bodies:
            with self.subTest(body=body):
                engine, calls, _events = self.make_engine([(body, url, None)])
                with patch("hls_engine.engine.time.sleep"):
                    with self.assertRaisesRegex(
                        HlsEngineUnsupported, "empty-or-incomplete-media-playlist"
                    ):
                        engine._manifest(url)
                self.assertEqual(len(calls), 1)
    def test_manifest_retry_identity_ignores_query_but_not_host_or_path(self):
        identity = DedicatedHlsTsRecorder._manifest_retry_identity
        self.assertEqual(
            identity("https://CDN.example/live/index.m3u8?token=a"),
            identity("https://cdn.example/live/index.m3u8?token=b"),
        )
        self.assertNotEqual(
            identity("https://cdn.example/live/index.m3u8"),
            identity("https://other.example/live/index.m3u8"),
        )
        self.assertNotEqual(
            identity("https://cdn.example/live/index.m3u8"),
            identity("https://cdn.example/live/other.m3u8"),
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
