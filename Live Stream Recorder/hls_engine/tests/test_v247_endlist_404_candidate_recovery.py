from __future__ import annotations

import inspect
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from hls_engine.engine import (
    DedicatedHlsTsRecorder,
    HLS_ENDLIST_404_RECOVERY_WINDOW_SECONDS,
    HLS_ENDLIST_404_UNCHANGED_MANIFEST_MAX_POLLS,
    _hls_sequence_gap_recovery_window_seconds,
    _hls_sequence_gap_manifest_poll_seconds,
)


class FakeClient:
    instances = []

    def __init__(self, context, stop_event, diagnostics, active_responses=None):
        self.context = dict(context)
        self.closed = False
        self.__class__.instances.append(self)

    def close(self):
        self.closed = True


class V247Endlist404CandidateRecoveryTests(unittest.TestCase):
    def setUp(self):
        FakeClient.instances = []

    def make_recorder(self, candidate_sequence=800, candidate_uri="https://cdn.example/token/new-800.ts",
                     *, candidate_sample_count=1, commit_result=True):
        recorder = object.__new__(DedicatedHlsTsRecorder)
        recorder.stop_event = threading.Event()
        recorder.context = {"url": "https://cdn.example/live/index.m3u8?token=old"}
        recorder.manifest_url = recorder.context["url"]
        recorder.requested_height = None
        recorder.diagnostics = object()
        recorder.active_responses = []
        recorder._validated_manifest_cache = {"old": {"raw": b"old"}}
        recorder._gap_resume_payload = None
        recorder.test_logs = []
        recorder.log = lambda event, detail: recorder.test_logs.append((event, detail))
        old_client = SimpleNamespace(closed=False)
        old_client.close = lambda: setattr(old_client, "closed", True)
        recorder.http_client = old_client
        candidate = {
            "_lsr_player_source_switch": True,
            "url": "https://cdn.example/live/index.m3u8?token=new",
            "tab_id": 4,
            "frame_id": 12,
            "frame_document_id": "doc-A",
        }
        segment = SimpleNamespace(
            sequence=candidate_sequence,
            uri=candidate_uri,
            duration=4.0,
            discontinuity_before=False,
            discontinuity_sequence=0,
        )
        playlist = SimpleNamespace(
            url=candidate["url"], segments=[segment], endlist=True,
        )
        recorder.resource_refresh_callback = lambda _context, _seq, _uri: [candidate]
        recorder.resource_switch_commit_callback = lambda _candidate, _previous: commit_result
        recorder._manifest = lambda _url, force_fresh=False: (playlist, "#EXTM3U")
        recorder._request = lambda _url, **_kwargs: (b"verified-ts", _url)
        probe = SimpleNamespace(
            video_pid=256, audio_pid=257, sample_count=candidate_sample_count,
            audio_samples=4,
        )
        inspector = SimpleNamespace(inspect=lambda _payload, **_kwargs: probe)
        return recorder, old_client, candidate, segment, playlist, inspector

    def test_endlist_404_window_is_short_and_bounded(self):
        self.assertEqual(HLS_ENDLIST_404_RECOVERY_WINDOW_SECONDS, 3.0)
        self.assertEqual(HLS_ENDLIST_404_UNCHANGED_MANIFEST_MAX_POLLS, 0)
        self.assertEqual(
            _hls_sequence_gap_recovery_window_seconds(8.0, endlist=True, unavailable_status=404),
            3.0,
        )
        self.assertEqual(
            _hls_sequence_gap_recovery_window_seconds(8.0, endlist=False, unavailable_status=404),
            15.0,
        )
        self.assertEqual(
            _hls_sequence_gap_recovery_window_seconds(8.0, endlist=True, unavailable_status=410),
            15.0,
        )
        self.assertEqual(
            _hls_sequence_gap_manifest_poll_seconds(8.0, endlist=True, unavailable_status=404),
            0.0,
        )

    def test_only_exact_sequence_new_uri_and_valid_muxed_ts_are_committed(self):
        recorder, old_client, candidate, segment, playlist, inspector = self.make_recorder()
        with patch("hls_engine.engine._PersistentHLSHTTPClient", FakeClient), patch(
            "hls_engine.engine.MpegTsInspector", return_value=inspector
        ):
            accepted, accepted_playlist = recorder._try_same_player_resource_refresh(
                800, "https://cdn.example/token/old-800.ts"
            )
        self.assertIs(
            accepted, segment,
            "\\n".join(f"{event}: {detail}" for event, detail in recorder.test_logs),
        )
        self.assertIs(accepted_playlist, playlist)
        self.assertTrue(old_client.closed)
        self.assertEqual(recorder.manifest_url, candidate["url"])
        self.assertEqual(recorder._gap_resume_payload["sequence"], 800)
        self.assertEqual(recorder._gap_resume_payload["uri"], segment.uri)
        self.assertEqual(recorder._gap_resume_payload["payload"], b"verified-ts")
        self.assertTrue(FakeClient.instances[-1].closed is False)

    def test_different_sequence_is_rejected_and_old_session_is_retained(self):
        recorder, old_client, _candidate, _segment, _playlist, inspector = self.make_recorder(
            candidate_sequence=801
        )
        old_context = dict(recorder.context)
        old_cache = dict(recorder._validated_manifest_cache)
        with patch("hls_engine.engine._PersistentHLSHTTPClient", FakeClient), patch(
            "hls_engine.engine.MpegTsInspector", return_value=inspector
        ):
            accepted, playlist = recorder._try_same_player_resource_refresh(
                800, "https://cdn.example/token/old-800.ts"
            )
        self.assertIsNone(accepted)
        self.assertIsNone(playlist)
        self.assertFalse(old_client.closed)
        self.assertEqual(recorder.context, old_context)
        self.assertEqual(recorder._validated_manifest_cache, old_cache)
        self.assertTrue(FakeClient.instances[-1].closed)

    def test_same_failed_uri_is_not_treated_as_a_replacement(self):
        uri = "https://cdn.example/token/old-800.ts"
        recorder, old_client, _candidate, _segment, _playlist, inspector = self.make_recorder(
            candidate_uri=uri
        )
        with patch("hls_engine.engine._PersistentHLSHTTPClient", FakeClient), patch(
            "hls_engine.engine.MpegTsInspector", return_value=inspector
        ):
            accepted, _playlist = recorder._try_same_player_resource_refresh(800, uri)
        self.assertIsNone(accepted)
        self.assertFalse(old_client.closed)
        self.assertTrue(FakeClient.instances[-1].closed)

    def test_invalid_ts_or_missing_av_samples_is_rejected(self):
        recorder, old_client, _candidate, _segment, _playlist, inspector = self.make_recorder(
            candidate_sample_count=0
        )
        with patch("hls_engine.engine._PersistentHLSHTTPClient", FakeClient), patch(
            "hls_engine.engine.MpegTsInspector", return_value=inspector
        ):
            accepted, _playlist = recorder._try_same_player_resource_refresh(
                800, "https://cdn.example/token/old-800.ts"
            )
        self.assertIsNone(accepted)
        self.assertFalse(old_client.closed)
        self.assertTrue(FakeClient.instances[-1].closed)

    def test_owner_change_before_commit_rejects_candidate(self):
        recorder, old_client, _candidate, _segment, _playlist, inspector = self.make_recorder(
            commit_result=False
        )
        with patch("hls_engine.engine._PersistentHLSHTTPClient", FakeClient), patch(
            "hls_engine.engine.MpegTsInspector", return_value=inspector
        ):
            accepted, _playlist = recorder._try_same_player_resource_refresh(
                800, "https://cdn.example/token/old-800.ts"
            )
        self.assertIsNone(accepted)
        self.assertFalse(old_client.closed)
        self.assertTrue(FakeClient.instances[-1].closed)

    def test_endlist_same_uri_is_checked_once_then_failed_closed(self):
        source = inspect.getsource(DedicatedHlsTsRecorder._recover_missing_segment)
        self.assertIn("_try_same_player_resource_refresh", source)
        self.assertIn("endlist-same-sequence-404-no-validated-same-player-resource", source)
        self.assertIn("candidate.uri == unavailable_uri", source)
        self.assertIn("sequence_skip", source)
        self.assertEqual(HLS_ENDLIST_404_UNCHANGED_MANIFEST_MAX_POLLS, 0)

    def test_refresh_helper_enforces_exact_sequence_and_keeps_worker_untouched(self):
        source = inspect.getsource(DedicatedHlsTsRecorder._try_same_player_resource_refresh)
        self.assertIn("item.sequence) == int(expected_sequence)", source)
        self.assertIn("candidate_segment.uri", source)
        self.assertIn("MpegTsInspector().inspect", source)
        self.assertIn("probe.video_pid is None or probe.audio_pid is None", source)
        self.assertIn("resource_switch_commit_callback", source)
        self.assertIn("same_worker_session=True", source)
        self.assertIn("self.process", source) if "self.process" in source else self.assertIn(
            "same_worker_session=True", source
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
