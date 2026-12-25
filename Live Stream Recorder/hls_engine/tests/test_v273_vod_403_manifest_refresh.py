from __future__ import annotations

import hashlib
import inspect
import sys
import threading
import unittest
from pathlib import Path

TEST_DIR = Path(__file__).resolve().parent
LSR_ROOT = TEST_DIR.parents[1]
sys.path.insert(0, str(LSR_ROOT))

from hls_engine.engine import (
    DedicatedHlsTsRecorder,
    HlsEngineSequenceGap,
    HlsEngineUnsupported,
    MediaPlaylist,
    Segment,
    parse_media_playlist,
)


class _Diagnostics:
    def __init__(self):
        self.events = []

    def write_event(self, name, fields):
        self.events.append((name, dict(fields)))


class V273Vod403ManifestRefreshTests(unittest.TestCase):
    MANIFEST_URL = "https://cdn.example/vod/index.m3u8?playlist=old"
    OLD_URI = "https://media.example/segment-100.ts?token=old-secret"
    NEW_URI = "https://media.example/segment-100.ts?token=new-secret"
    NEXT_URI = "https://media.example/segment-101.ts?token=stable"

    def playlist(self, *, first_uri=None, second_uri=None, first_key=None,
                 first_duration=8.0, endlist=True, playlist_type="VOD",
                 source_hash="a" * 64, tag_hash=""):
        first = Segment(
            100, first_uri or self.OLD_URI, first_duration,
            False, 0, "2026-12-11T10:00:00.000Z", first_key,
        )
        second = Segment(
            101, second_uri or self.NEXT_URI, 8.0,
            False, 0, "2026-12-11T10:00:08.000Z", None,
        )
        return MediaPlaylist(
            self.MANIFEST_URL, 8.0, 100, (first, second), endlist,
            0, 3, playlist_type, source_hash, tag_hash,
        )

    def recorder(self, refreshed=None, *, refresh_error=None):
        recorder = object.__new__(DedicatedHlsTsRecorder)
        recorder.stop_event = threading.Event()
        recorder.manifest_url = self.MANIFEST_URL
        recorder.diagnostics = _Diagnostics()
        recorder.logs = []
        recorder.log = lambda event, detail: recorder.logs.append((event, detail))
        recorder._merge_manifest_watch_history = lambda history: None
        recorder._reset_network_recovery = lambda phase: None

        def remember(history, playlist):
            for segment in playlist.segments:
                history[int(segment.sequence)] = segment

        recorder._remember_playlist_segments = remember
        recorder._publish_manifest_to_watcher = lambda playlist: None
        recorder._same_uri_404_retries = {}
        recorder._vod_403_refresh_attempts = {}
        recorder._force_fresh_sequence_once = None
        recorder._vod_403_pending_retry = None
        recorder.process = None
        calls = []

        def manifest(url, *, force_fresh=False):
            calls.append((url, force_fresh))
            if refresh_error is not None:
                raise refresh_error
            return refreshed, "fresh playlist response"

        recorder._manifest = manifest
        return recorder, calls

    def recover(self, recorder, old, *, status=403):
        history = {int(item.sequence): item for item in old.segments}
        recovered, refreshed = recorder._recover_missing_segment(
            100, old, history,
            unavailable_uri=old.segments[0].uri,
            unavailable_status=status,
        )
        return recovered, refreshed, history

    def test_vod_403_accepts_only_exact_sequence_uri_rotation_and_forces_one_retry(self):
        old = self.playlist(source_hash="a" * 64)
        fresh = self.playlist(first_uri=self.NEW_URI, source_hash="b" * 64)
        recorder, calls = self.recorder(fresh)

        replacement, returned, history = self.recover(recorder, old)

        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0], (old.url, True))
        self.assertEqual(replacement.sequence, 100)
        self.assertEqual(replacement.uri, self.NEW_URI)
        self.assertIs(returned, fresh)
        self.assertEqual(history[100].uri, self.NEW_URI)
        self.assertEqual(recorder._force_fresh_sequence_once, 100)
        self.assertEqual(recorder._vod_403_pending_retry["sequence"], 100)
        self.assertTrue(any(event == "HLS_VOD_403_MANIFEST_REFRESH_ACCEPTED"
                            for event, _detail in recorder.logs))
        evidence = next(fields for name, fields in recorder.diagnostics.events
                        if name == "vod-403-manifest-refresh")
        self.assertEqual(evidence["old_manifest_sha256"], "a" * 64)
        self.assertEqual(evidence["new_manifest_sha256"], "b" * 64)
        self.assertTrue(evidence["uri_changed"])
        self.assertTrue(evidence["retry_scheduled"])
        self.assertNotIn("old-secret", str(recorder.logs))
        self.assertNotIn("new-secret", str(recorder.logs))

    def test_same_uri_refresh_fails_closed_without_retry(self):
        old = self.playlist()
        recorder, calls = self.recorder(self.playlist(source_hash="b" * 64))

        with self.assertRaisesRegex(HlsEngineSequenceGap, "vod-403-refreshed-playlist"):
            self.recover(recorder, old)

        self.assertEqual(len(calls), 1)
        self.assertIsNone(recorder._vod_403_pending_retry)
        evidence = next(fields for name, fields in recorder.diagnostics.events
                        if name == "vod-403-manifest-refresh")
        self.assertFalse(evidence["uri_changed"])
        self.assertFalse(evidence["validation_passed"])
        self.assertFalse(evidence["retry_scheduled"])

    def test_refresh_must_preserve_every_other_uri_duration_sequence_and_discontinuity(self):
        old = self.playlist()
        changed_other_uri = self.playlist(
            first_uri=self.NEW_URI,
            second_uri="https://media.example/changed-101.ts",
            source_hash="c" * 64,
        )
        recorder, calls = self.recorder(changed_other_uri)

        with self.assertRaises(HlsEngineSequenceGap):
            self.recover(recorder, old)

        self.assertEqual(len(calls), 1)
        evidence = next(fields for name, fields in recorder.diagnostics.events
                        if name == "vod-403-manifest-refresh")
        self.assertFalse(evidence["validation_passed"])

    def test_refresh_must_preserve_key_state_and_program_timing(self):
        old = self.playlist(first_key="#EXT-X-KEY:METHOD=NONE")
        changed_key = self.playlist(
            first_uri=self.NEW_URI,
            first_key='#EXT-X-KEY:METHOD=NONE,URI="not-the-same-state"',
            source_hash="d" * 64,
        )
        recorder, _calls = self.recorder(changed_key)

        with self.assertRaises(HlsEngineSequenceGap):
            self.recover(recorder, old)

        evidence = next(fields for name, fields in recorder.diagnostics.events
                        if name == "vod-403-manifest-refresh")
        self.assertFalse(evidence["segment_state_preserved"])

    def test_any_changed_playlist_tag_state_is_rejected(self):
        old = self.playlist(tag_hash="tag-state-old")
        fresh = self.playlist(
            first_uri=self.NEW_URI, source_hash="b" * 64,
            tag_hash="tag-state-changed",
        )
        recorder, _calls = self.recorder(fresh)

        with self.assertRaises(HlsEngineSequenceGap):
            self.recover(recorder, old)

        evidence = next(fields for name, fields in recorder.diagnostics.events
                        if name == "vod-403-manifest-refresh")
        self.assertFalse(evidence["playlist_state_preserved"])
        self.assertFalse(evidence["validation_passed"])

    def test_unsupported_map_byterange_and_encryption_profiles_remain_fail_closed(self):
        base = (
            "#EXTM3U\n#EXT-X-TARGETDURATION:8\n#EXT-X-MEDIA-SEQUENCE:100\n"
            "#EXT-X-PLAYLIST-TYPE:VOD\n#EXTINF:8,\n"
            "https://media.example/100.ts\n#EXT-X-ENDLIST\n"
        )
        profiles = (
            (base.replace("#EXTINF:8,", '#EXT-X-MAP:URI="init.mp4"\n#EXTINF:8,'), "fmp4-cmaf"),
            (base.replace("#EXTINF:8,", "#EXT-X-BYTERANGE:188@0\n#EXTINF:8,"), "byterange"),
            (base.replace("#EXTINF:8,", '#EXT-X-KEY:METHOD=AES-128,URI="key.bin"\n#EXTINF:8,'), "encrypted-hls"),
        )
        for text, reason in profiles:
            with self.subTest(reason=reason):
                with self.assertRaisesRegex(HlsEngineUnsupported, reason):
                    parse_media_playlist(self.MANIFEST_URL, text)

    def test_manifest_parser_records_raw_response_hash_and_supported_key_state(self):
        body = (
            "#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-TARGETDURATION:8\n"
            "#EXT-X-MEDIA-SEQUENCE:100\n#EXT-X-PLAYLIST-TYPE:VOD\n"
            "#EXT-X-KEY:METHOD=NONE\n#EXTINF:8,\n"
            "https://media.example/100.ts\n#EXT-X-ENDLIST\n"
        )
        digest = hashlib.sha256(body.encode("utf-8")).hexdigest()
        playlist = parse_media_playlist(self.MANIFEST_URL, body, source_sha256=digest)
        self.assertEqual(playlist.source_sha256, digest)
        self.assertEqual(playlist.segments[0].key_state, "#EXT-X-KEY:METHOD=NONE")

    def test_only_one_manifest_refresh_is_allowed_for_the_same_failed_sequence(self):
        old = self.playlist()
        fresh = self.playlist(first_uri=self.NEW_URI, source_hash="b" * 64)
        recorder, calls = self.recorder(fresh)
        replacement, _returned, history = self.recover(recorder, old)
        self.assertEqual(replacement.uri, self.NEW_URI)

        with self.assertRaisesRegex(HlsEngineSequenceGap, "refresh-already-used"):
            recorder._recover_missing_segment(
                100, fresh, history,
                unavailable_uri=self.NEW_URI,
                unavailable_status=403,
            )
        self.assertEqual(len(calls), 1)

    def test_live_403_does_not_enter_vod_force_fresh_refresh_branch(self):
        live = self.playlist(endlist=False, playlist_type=None)
        recorder, calls = self.recorder(live)

        with self.assertRaises(HlsEngineSequenceGap):
            self.recover(recorder, live)

        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][1], False)
        self.assertFalse(recorder._vod_403_refresh_attempts)

    def test_recovery_guard_is_explicitly_vod_endlist_only(self):
        source = inspect.getsource(DedicatedHlsTsRecorder._recover_missing_segment)
        self.assertIn("int(unavailable_status or 0) == 403", source)
        self.assertIn("bool(playlist.endlist)", source)
        self.assertIn('playlist.playlist_type == "VOD"', source)
        self.assertIn("force_fresh=True", source)
        self.assertIn("self.http_client", inspect.getsource(DedicatedHlsTsRecorder.__init__))
        self.assertIn("sequence_skip=False", source)


if __name__ == "__main__":
    unittest.main(verbosity=2)
