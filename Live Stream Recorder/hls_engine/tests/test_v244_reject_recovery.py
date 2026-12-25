from __future__ import annotations

import threading
import unittest

from hls_engine.engine import (
    DedicatedHlsTsRecorder,
    HlsEngineFailure,
    HlsEngineTimelineRejected,
    MediaPlaylist,
    Segment,
    HLS_GAP_HISTORY_SEGMENTS,
    OUTPUT_BATCH_REJECTED,
    _playlist_endlist_reached,
)


class _FakeProcess:
    def __init__(self, exit_code: int) -> None:
        self.exit_code = int(exit_code)
        self.stdin = None
        self.stderr = None

    def poll(self):
        return self.exit_code

    def wait(self, timeout=None):
        return self.exit_code


class _FakeDiagnostics:
    def __init__(self) -> None:
        self.events = []
        self.anomalies = []

    def write_event(self, name, fields):
        self.events.append((name, dict(fields)))

    def record_anomaly(self, *args, **kwargs):
        self.anomalies.append((args, kwargs))


class _FakeInputPipe:
    def __init__(self) -> None:
        self.frames = []
        self.closed = False

    def write(self, data):
        value = bytes(data)
        self.frames.append(value)
        return len(value)

    def flush(self):
        return None

    def close(self):
        self.closed = True


class _FakeRejectWorkerProcess(_FakeProcess):
    def __init__(self) -> None:
        super().__init__(0)
        import io
        import struct
        self.stdin = _FakeInputPipe()
        self.stdout = io.BytesIO(struct.pack("<I", OUTPUT_BATCH_REJECTED))


class _FakeOutput:
    def __init__(self) -> None:
        self.writes = []

    def write(self, data):
        self.writes.append(bytes(data))

    def flush(self):
        return None


class V244ExpectedRejectExitTests(unittest.TestCase):
    def _recorder(self, exit_code: int, expected_reject: bool):
        recorder = object.__new__(DedicatedHlsTsRecorder)
        recorder.process = _FakeProcess(exit_code)
        recorder.stderr_thread = None
        recorder.stop_event = threading.Event()
        recorder.last_sequence = 717
        recorder._worker_expected_reject_exit = expected_reject
        recorder.diagnostics = _FakeDiagnostics()
        recorder.events = []
        recorder.log = lambda event, detail: recorder.events.append((event, detail))
        recorder.process_callback = lambda process: recorder.events.append(
            ("process-callback", process)
        )
        return recorder

    def test_python_marks_worker_exit_expected_only_after_reject_sentinel(self):
        recorder = object.__new__(DedicatedHlsTsRecorder)
        recorder.process = _FakeRejectWorkerProcess()
        recorder.worker_segment_index = 0
        recorder.worker_sources = {}
        recorder.output_handle = _FakeOutput()
        recorder.inspector = type("Inspector", (), {"last_report": {}})()
        recorder.diagnostics = _FakeDiagnostics()
        recorder.process_callback = None
        recorder.log = lambda _event, _detail: None
        segment = Segment(717, "https://cdn.example/717.ts", 6.0)

        with self.assertRaises(HlsEngineTimelineRejected):
            recorder._send_segment(segment, b"transport-stream-evidence")

        self.assertTrue(recorder._worker_expected_reject_exit)
        self.assertEqual(recorder.worker_sources[1], (717, b"transport-stream-evidence"))
        self.assertEqual(len(recorder.diagnostics.anomalies), 1)
        self.assertEqual(recorder.output_handle.writes, [])

    def test_explicit_reject_sentinel_allows_only_expected_worker_exit_3(self):
        recorder = self._recorder(3, True)

        recorder._close_worker()

        self.assertIsNone(recorder.process)
        self.assertFalse(recorder._worker_expected_reject_exit)
        self.assertIn(
            "HLS_DEMUX_WORKER_REJECT_EXIT_ACCEPTED",
            [event for event, _detail in recorder.events],
        )
        exit_event = next(
            fields for name, fields in recorder.diagnostics.events
            if name == "remux-worker-exit"
        )
        self.assertTrue(exit_event["expected_reject_exit"])
        self.assertIn(("process-callback", None), recorder.events)

    def test_unannounced_worker_exit_3_remains_fatal(self):
        recorder = self._recorder(3, False)

        with self.assertRaisesRegex(HlsEngineFailure, "remux-worker-exit-3"):
            recorder._close_worker()

        self.assertIsNone(recorder.process)
        self.assertFalse(recorder._worker_expected_reject_exit)

    def test_expected_reject_does_not_authorize_other_exit_codes(self):
        recorder = self._recorder(2, True)

        with self.assertRaisesRegex(HlsEngineFailure, "remux-worker-exit-2"):
            recorder._close_worker()

        self.assertFalse(recorder._worker_expected_reject_exit)


class V244VodSequenceHistoryTests(unittest.TestCase):
    def _vod_playlist(self, count: int = 526) -> MediaPlaylist:
        first = 697
        segments = tuple(
            Segment(sequence, f"https://cdn.example/{sequence}.image", 6.0)
            for sequence in range(first, first + count)
        )
        return MediaPlaylist(
            "https://soccerfull.example/fmrpl/full.txt",
            8.0,
            first,
            segments,
            True,
            0,
            6,
            "VOD",
        )

    def test_complete_vod_retains_all_526_advertised_sequences(self):
        playlist = self._vod_playlist()
        history = {}

        DedicatedHlsTsRecorder._remember_playlist_segments(history, playlist)

        self.assertEqual(len(history), 526)
        self.assertEqual(min(history), 697)
        self.assertEqual(max(history), 1222)
        self.assertEqual(history[697].uri, "https://cdn.example/697.image")
        self.assertEqual(history[1222].uri, "https://cdn.example/1222.image")

    def test_complete_vod_history_retains_526_537_and_536_segment_playlists(self):
        for count in (526, 537, 536):
            with self.subTest(segment_count=count):
                playlist = self._vod_playlist(count)
                history = {}
                DedicatedHlsTsRecorder._remember_playlist_segments(history, playlist)
                first = playlist.media_sequence
                last = first + count - 1
                self.assertEqual(len(history), count)
                self.assertEqual(min(history), first)
                self.assertEqual(max(history), last)
                self.assertEqual(history[first].uri, f"https://cdn.example/{first}.image")
                self.assertEqual(history[last].uri, f"https://cdn.example/{last}.image")

    def test_live_history_remains_bounded_to_existing_256_segment_policy(self):
        vod = self._vod_playlist()
        playlist = MediaPlaylist(
            "https://soccerfull.example/live.m3u8",
            8.0,
            697,
            vod.segments,
            False,
            0,
            6,
            None,
        )
        history = {}

        DedicatedHlsTsRecorder._remember_playlist_segments(history, playlist)

        self.assertEqual(len(history), HLS_GAP_HISTORY_SEGMENTS)
        self.assertEqual(min(history), 697 + 526 - HLS_GAP_HISTORY_SEGMENTS)
        self.assertEqual(max(history), 1222)


    def test_endlist_without_vod_playlist_type_still_retains_final_sequence_history(self):
        vod = self._vod_playlist()
        completed = MediaPlaylist(
            vod.url, vod.target_duration, vod.media_sequence,
            vod.segments, True, vod.discontinuity_sequence, vod.version, None,
        )
        history = {}

        DedicatedHlsTsRecorder._remember_playlist_segments(history, completed)

        self.assertEqual(len(history), 526)
        self.assertEqual(min(history), 697)
        self.assertEqual(max(history), 1222)

    def test_endlist_watcher_merge_does_not_reapply_live_history_cap(self):
        playlist = self._vod_playlist()
        recorder = object.__new__(DedicatedHlsTsRecorder)
        recorder._manifest_watch_state = {
            "lock": threading.RLock(),
            "history": {item.sequence: item for item in playlist.segments},
            "playlist": playlist,
        }
        history = {}

        merged = recorder._merge_manifest_watch_history(history)

        self.assertIs(merged, playlist)
        self.assertEqual(len(history), 526)
        self.assertEqual(min(history), 697)
        self.assertEqual(max(history), 1222)

    def test_endlist_is_complete_only_after_last_sequence_is_consumed(self):
        playlist = self._vod_playlist()
        last = max(item.sequence for item in playlist.segments)
        self.assertFalse(_playlist_endlist_reached(playlist, last - 1))
        self.assertTrue(_playlist_endlist_reached(playlist, last))
        self.assertTrue(_playlist_endlist_reached(playlist, last + 1))

    def test_live_playlist_never_uses_endlist_completion_gate(self):
        vod = self._vod_playlist()
        live = MediaPlaylist(
            vod.url,
            vod.target_duration,
            vod.media_sequence,
            vod.segments,
            False,
            vod.discontinuity_sequence,
            vod.version,
            None,
        )
        self.assertFalse(_playlist_endlist_reached(live, 999999))

    def test_empty_endlist_has_no_completion_boundary(self):
        empty = MediaPlaylist(
            "https://soccerfull.example/fmrpl/empty.txt",
            8.0,
            697,
            (),
            True,
            0,
            6,
            "VOD",
        )
        self.assertFalse(_playlist_endlist_reached(empty, 697))


if __name__ == "__main__":
    unittest.main()
