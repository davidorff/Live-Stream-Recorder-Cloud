from __future__ import annotations

import sys
import threading
import unittest
from pathlib import Path

TEST_DIR = Path(__file__).resolve().parent
LSR_ROOT = TEST_DIR.parents[1]
sys.path.insert(0, str(LSR_ROOT))

from hls_engine.engine import (
    DedicatedHlsTsRecorder,
    HlsEngineNetworkError,
    HlsEngineUnsupported,
    parse_media_playlist,
    select_initial_playlist_segment,
)


VOD_TEXT = """#EXTM3U
#EXT-X-VERSION:6
#EXT-X-TARGETDURATION:8
#EXT-X-MEDIA-SEQUENCE:697
#EXT-X-DISCONTINUITY-SEQUENCE:0
#EXT-X-PLAYLIST-TYPE:VOD
#EXTINF:7.68,
#EXT-X-PROGRAM-DATE-TIME:2026-12-04T14:15:31.000Z
https://cdn.example/first.image
#EXTINF:5.76,
#EXT-X-PROGRAM-DATE-TIME:2026-12-04T14:15:38.680Z
https://cdn.example/second.image
#EXT-X-ENDLIST
"""


class _FakeHttpClient:
    def __init__(self) -> None:
        self.metadata: dict = {}

    def get_last_response_metadata(self) -> dict:
        return dict(self.metadata)


class V243PlaylistTests(unittest.TestCase):
    def test_txt_url_is_content_sniffed_as_hls_and_preserves_metadata(self) -> None:
        url = "https://soccerfull.net/fmrpl/example_finished.txt"
        playlist = parse_media_playlist(url, VOD_TEXT)
        self.assertEqual(playlist.version, 6)
        self.assertEqual(playlist.playlist_type, "VOD")
        self.assertTrue(playlist.endlist)
        self.assertEqual(playlist.media_sequence, 697)
        self.assertEqual(len(playlist.segments), 2)
        self.assertEqual(playlist.segments[0].sequence, 697)
        self.assertEqual(playlist.segments[0].duration, 7.68)
        self.assertEqual(
            playlist.segments[0].program_date_time,
            "2026-12-04T14:15:31.000Z",
        )
        self.assertTrue(playlist.segments[0].uri.endswith(".image"))

    def test_vod_playlist_requires_endlist(self) -> None:
        incomplete = VOD_TEXT.replace("#EXT-X-ENDLIST\n", "")
        with self.assertRaisesRegex(HlsEngineUnsupported, "vod-playlist-missing-endlist"):
            parse_media_playlist("https://soccerfull.net/fmrpl/incomplete.txt", incomplete)

    def test_segment_after_endlist_is_rejected(self) -> None:
        invalid = VOD_TEXT.replace(
            "#EXT-X-ENDLIST\n",
            "#EXT-X-ENDLIST\n#EXTINF:1.0,\nhttps://cdn.example/late.image\n",
        )
        with self.assertRaisesRegex(HlsEngineUnsupported, "media-segment-after-endlist"):
            parse_media_playlist("https://soccerfull.net/fmrpl/invalid.txt", invalid)

    def test_vod_starts_at_first_sequence_but_live_keeps_latest_start(self) -> None:
        vod = parse_media_playlist("https://x.example/vod.txt", VOD_TEXT)
        self.assertEqual(select_initial_playlist_segment(vod).sequence, 697)

        live_text = VOD_TEXT.replace("#EXT-X-PLAYLIST-TYPE:VOD\n", "").replace(
            "#EXT-X-ENDLIST\n", ""
        )
        live = parse_media_playlist("https://x.example/live.m3u8", live_text)
        self.assertEqual(select_initial_playlist_segment(live).sequence, 698)

    def _recorder(self, responses: list[tuple[int, bytes, dict]]) -> tuple[DedicatedHlsTsRecorder, list]:
        recorder = object.__new__(DedicatedHlsTsRecorder)
        recorder._validated_manifest_cache = {}
        recorder.requested_height = None
        recorder.stop_event = threading.Event()
        recorder.http_client = _FakeHttpClient()
        calls: list[dict] = []

        def fake_request(url: str, **kwargs):
            status, body, metadata = responses.pop(0)
            recorder.http_client.metadata = {"status": status, **metadata}
            calls.append({"url": url, **kwargs})
            return body, url

        recorder._request = fake_request
        return recorder, calls

    def test_304_reuses_only_same_url_validated_manifest(self) -> None:
        body = VOD_TEXT.encode("utf-8")
        recorder, calls = self._recorder([
            (200, body, {"etag": '"vod-v1"'}),
            (304, b"", {}),
        ])
        first, _ = recorder._manifest("https://soccerfull.net/fmrpl/vod_finished.txt")
        second, _ = recorder._manifest("https://soccerfull.net/fmrpl/vod_finished.txt")
        self.assertEqual(first, second)
        self.assertEqual(calls[1]["request_headers"], {"If-None-Match": '"vod-v1"'})

    def test_304_without_validated_cache_is_not_endlist_or_empty_playlist(self) -> None:
        recorder, _ = self._recorder([(304, b"", {})])
        with self.assertRaisesRegex(HlsEngineNetworkError, "304-without-validated-cache"):
            recorder._manifest("https://soccerfull.net/fmrpl/unknown_finished.txt")


if __name__ == "__main__":
    unittest.main()
