from __future__ import annotations

import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from hls_engine.engine import DedicatedHlsTsRecorder, HLS_SAME_URI_404_MAX_RETRIES


class V248SameManifestCacheBustTests(unittest.TestCase):
    def make_recorder(
        self,
        *,
        candidate_sequence: int = 800,
        candidate_uri: str = "https://cdn.example/rotated/800.ts?token=fresh",
        video_samples: int = 4,
        audio_samples: int = 4,
    ):
        recorder = object.__new__(DedicatedHlsTsRecorder)
        recorder.stop_event = threading.Event()
        recorder.manifest_url = "https://soccerfull.example/fmrpl/match_finished.txt"
        recorder.context = {"url": recorder.manifest_url, "tab_id": 3, "frame_id": 8}
        recorder._validated_manifest_cache = {"original": {"raw": b"old"}}
        recorder._gap_resume_payload = None
        recorder._same_manifest_cache_bust_attempts = {}
        recorder.test_logs = []
        recorder.log = lambda event, detail: recorder.test_logs.append((event, detail))
        recorder.resource_refresh_callback = None
        candidate = SimpleNamespace(
            sequence=candidate_sequence, uri=candidate_uri, duration=6.4,
            discontinuity_before=False, discontinuity_sequence=0,
        )
        playlist = SimpleNamespace(
            url=recorder.manifest_url, segments=[candidate],
            endlist=True, media_sequence=candidate_sequence,
        )
        requests = []
        def manifest(url, force_fresh=False):
            requests.append((url, force_fresh))
            return playlist, "#EXTM3U"
        recorder._manifest = manifest
        ts_requests = []
        def request(url, **kwargs):
            ts_requests.append((url, kwargs))
            return b"validated-ts", url
        recorder._request = request
        probe = SimpleNamespace(
            video_pid=256, audio_pid=257,
            sample_count=video_samples, audio_samples=audio_samples,
        )
        return recorder, candidate, playlist, requests, ts_requests, probe

    def invoke(self, recorder, probe, old_uri, manifest_url=None):
        with patch("hls_engine.engine.MpegTsInspector", return_value=SimpleNamespace(
            inspect=lambda *_args, **_kwargs: probe
        )):
            return recorder._try_same_player_resource_refresh(
                800, old_uri, manifest_url=manifest_url or recorder.manifest_url
            )

    def test_same_manifest_cache_bust_yields_exact_sequence_and_valid_ts(self):
        old_uri = "https://cdn.example/expired/800.ts?token=old"
        recorder, candidate, playlist, requests, ts_requests, probe = self.make_recorder()
        accepted, accepted_playlist = self.invoke(recorder, probe, old_uri)
        self.assertIs(accepted, candidate)
        self.assertIs(accepted_playlist, playlist)
        self.assertEqual(len(requests), 1)
        request_url, force_fresh = requests[0]
        parts = urlsplit(request_url)
        self.assertEqual((parts.scheme, parts.netloc, parts.path), (
            "https", "soccerfull.example", "/fmrpl/match_finished.txt"
        ))
        self.assertTrue(force_fresh)
        self.assertTrue(parts.query.startswith("__lsr_refresh="))
        self.assertEqual(len(parse_qs(parts.query)), 1)
        self.assertEqual(ts_requests[0][0], candidate.uri)
        self.assertTrue(ts_requests[0][1]["force_fresh_connection"])
        self.assertEqual(recorder._gap_resume_payload["sequence"], 800)
        self.assertEqual(recorder._gap_resume_payload["uri"], candidate.uri)
        self.assertEqual(recorder._gap_resume_payload["payload"], b"validated-ts")
        self.assertEqual(recorder.manifest_url, "https://soccerfull.example/fmrpl/match_finished.txt")
        self.assertTrue(any(e == "HLS_DEMUX_SAME_MANIFEST_CACHE_BUST_VALIDATED" for e, _ in recorder.test_logs))

    def test_later_sequence_is_rejected(self):
        old_uri = "https://cdn.example/expired/800.ts?token=old"
        recorder, _candidate, _playlist, requests, ts_requests, probe = self.make_recorder(
            candidate_sequence=801
        )
        accepted, refreshed = self.invoke(recorder, probe, old_uri)
        self.assertIsNone(accepted)
        self.assertIsNone(refreshed)
        self.assertEqual(len(requests), 1)
        self.assertEqual(ts_requests, [])
        self.assertIsNone(recorder._gap_resume_payload)
        self.assertTrue(any("does-not-advertise-exact-sequence" in d for _, d in recorder.test_logs))

    def test_same_404_uri_is_rejected(self):
        old_uri = "https://cdn.example/expired/800.ts?token=old"
        recorder, _candidate, _playlist, _requests, ts_requests, probe = self.make_recorder(
            candidate_uri=old_uri
        )
        accepted, refreshed = self.invoke(recorder, probe, old_uri)
        self.assertIsNone(accepted)
        self.assertIsNone(refreshed)
        self.assertEqual(ts_requests, [])
        self.assertIsNone(recorder._gap_resume_payload)

    def test_missing_video_or_audio_samples_is_rejected(self):
        old_uri = "https://cdn.example/expired/800.ts?token=old"
        recorder, candidate, _playlist, _requests, ts_requests, probe = self.make_recorder(
            video_samples=0
        )
        accepted, refreshed = self.invoke(recorder, probe, old_uri)
        self.assertIsNone(accepted)
        self.assertIsNone(refreshed)
        self.assertEqual(ts_requests[0][0], candidate.uri)
        self.assertIsNone(recorder._gap_resume_payload)

    def test_manifest_authority_or_path_change_is_rejected(self):
        old_uri = "https://cdn.example/expired/800.ts?token=old"
        recorder, _candidate, playlist, _requests, ts_requests, probe = self.make_recorder()
        playlist.url = "https://other.example/fmrpl/match_finished.txt"
        accepted, refreshed = self.invoke(recorder, probe, old_uri)
        self.assertIsNone(accepted)
        self.assertIsNone(refreshed)
        self.assertEqual(ts_requests, [])
        self.assertIsNone(recorder._gap_resume_payload)

    def test_signed_source_query_is_never_rewritten(self):
        old_uri = "https://cdn.example/expired/800.ts?token=old"
        recorder, _candidate, _playlist, requests, ts_requests, probe = self.make_recorder()
        signed = "https://soccerfull.example/fmrpl/match_finished.txt?sid=signature"
        accepted, refreshed = self.invoke(recorder, probe, old_uri, manifest_url=signed)
        self.assertIsNone(accepted)
        self.assertIsNone(refreshed)
        self.assertEqual(requests, [])
        self.assertEqual(ts_requests, [])
        self.assertTrue(any(e == "HLS_DEMUX_SAME_MANIFEST_CACHE_BUST_SKIPPED" for e, _ in recorder.test_logs))

    def test_same_uri_retries_are_short_before_source_refresh(self):
        self.assertEqual(HLS_SAME_URI_404_MAX_RETRIES, 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
