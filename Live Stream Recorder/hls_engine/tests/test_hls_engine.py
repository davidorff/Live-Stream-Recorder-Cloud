from __future__ import annotations

import hashlib
import struct
import unittest
import tempfile
import io
from pathlib import Path
import threading
from urllib.error import HTTPError
from unittest.mock import ANY, Mock, patch
from urllib.parse import urljoin
import ssl
import socket
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from hls_engine.disk_chain import (
    merge_compatible_fragmented_mp4_epochs,
    _bmff_boxes,
    _bmff_child,
    _bmff_children,
    _bmff_payload,
    _bmff_read_tfhd,
    _bmff_read_tfdt,
    _bmff_u32,
)

from hls_engine.engine import (
    HlsEngineFailure,
    HlsEngineDiscontinuity,
    HlsEngineSequenceGap,
    HlsEngineSegmentRejected,
    HlsEngineUnsupported,
    HlsEngineNetworkError,
    HlsEngineStreamIncomplete,
    safe_hls_error_summary,
    _PersistentHLSHTTPClient,
    MediaPlaylist,
    DedicatedHlsTsRecorder,
    Segment,
    TsProbe,
    TS_WRAP,
    HLS_GAP_HISTORY_SEGMENTS,
    HLS_GAP_MANIFEST_REFRESH_ATTEMPTS,
    HLS_SAME_URI_404_MAX_RETRIES,
    HLS_TS_ALIGNMENT_RETRY_MAX_RETRIES,
    HLS_TS_ALIGNMENT_RETRY_BASE_SECONDS,
    HLS_MANIFEST_WATCH_MIN_INTERVAL_SECONDS,
    HLS_MANIFEST_WATCH_MAX_INTERVAL_SECONDS,
    MpegTsInspector,
    HlsDiagnosticRecorder,
    _adts_frames,
    _parse_pat,
    _parse_pmt,
    _read_pts,
    _resolve_master,
    parse_media_playlist,
    verify_fragmented_mp4_structure,
    _validate_segment_epoch,
    select_initial_playlist_segment,
)


def adts_frame(sample_rate_index=3, channels=2, raw_blocks=0, payload=b"\x11\x22\x33\x44"):
    length = 7 + len(payload)
    b2 = (1 << 6) | (sample_rate_index << 2) | ((channels >> 2) & 1)
    b3 = ((channels & 3) << 6) | ((length >> 11) & 3)
    b4 = (length >> 3) & 0xff
    b5 = ((length & 7) << 5) | 0x1f
    b6 = 0xfc | (raw_blocks & 3)
    return bytes([0xff, 0xf1, b2, b3, b4, b5, b6]) + payload


def encode_pts(value):
    return bytes([
        0x21 | (((value >> 30) & 7) << 1),
        (value >> 22) & 0xff,
        (((value >> 15) & 0x7f) << 1) | 1,
        (value >> 7) & 0xff,
        ((value & 0x7f) << 1) | 1,
    ])


def packet(pid, payload, *, pusi=True, cc=0):
    header = bytes([
        0x47,
        ((0x40 if pusi else 0) | ((pid >> 8) & 0x1f)),
        pid & 0xff,
        0x10 | (cc & 0x0f),
    ])
    return header + payload[:184].ljust(184, b"\xff")


def pes(stream_id, pts, data, dts=None, *, video_pid=0x101, audio_pid=0x102, cc=0):
    if dts is None:
        timestamp_flags = 0x80
        timestamps = encode_pts(pts)
    else:
        timestamp_flags = 0xc0
        timestamps = encode_pts(pts) + encode_pts(dts)
    header = b"\x00\x00\x01" + bytes([stream_id]) + b"\x00\x00\x80" + bytes([timestamp_flags, len(timestamps)]) + timestamps
    media_pid = video_pid if stream_id == 0xe0 else audio_pid
    return packet(media_pid, header + data, cc=cc)


def ts_fixture(
    *,
    video_dts=False,
    sps=b"\x67\x42\x00\x1e",
    pps=b"\x68\xce\x06\xe2",
    video_nals=None,
    audio_frame=None,
    video_pid=0x101,
    audio_pid=0x102,
    cc=0,
):
    pat = bytes.fromhex("00 b0 0d 00 01 c1 00 00 00 01 e1 00 00 00 00 00")
    pmt = bytearray.fromhex("02 b0 17 00 01 c1 00 00 e1 01 f0 00 1b e1 01 f0 00 0f e1 02 f0 00 00 00 00 00")
    pmt[8] = 0xE0 | ((video_pid >> 8) & 0x1F)
    pmt[9] = video_pid & 0xFF
    pmt[13] = 0xE0 | ((video_pid >> 8) & 0x1F)
    pmt[14] = video_pid & 0xFF
    pmt[18] = 0xE0 | ((audio_pid >> 8) & 0x1F)
    pmt[19] = audio_pid & 0xFF
    pts = 90000
    if video_nals is None:
        video_nals = b"\x00\x00\x00\x01" + sps + b"\x00\x00\x00\x01" + pps + b"\x00\x00\x00\x01\x65\x88\x84"
    packets = [
        packet(0, b"\x00" + pat, cc=cc),
        packet(0x100, b"\x00" + bytes(pmt), cc=cc),
        pes(0xe0, pts, video_nals, dts=pts if video_dts else None,
            video_pid=video_pid, audio_pid=audio_pid, cc=cc),
        pes(0xc0, pts, audio_frame if audio_frame is not None else adts_frame(),
            video_pid=video_pid, audio_pid=audio_pid, cc=cc),
    ]
    while len(packets) < 8:
        packets.append(bytes.fromhex("47 1f ff 10") + b"\xff" * 184)
    return b"".join(packets)


class PlaylistTests(unittest.TestCase):
    def test_standard_live_media_playlist(self):
        text = """#EXTM3U
#EXT-X-VERSION:3
#EXT-X-TARGETDURATION:6
#EXT-X-MEDIA-SEQUENCE:42
#EXTINF:5.96,
seg42.ts
#EXTINF:6.00,
seg43.ts
"""
        parsed = parse_media_playlist("https://cdn.example/live/index.m3u8?token=x", text)
        self.assertEqual(parsed.media_sequence, 42)
        self.assertEqual(len(parsed.segments), 2)
        self.assertEqual(parsed.segments[0].sequence, 42)
        self.assertEqual(parsed.segments[0].uri, "https://cdn.example/live/seg42.ts")
        self.assertFalse(parsed.endlist)

    def test_endlist_is_reported(self):
        text = """#EXTM3U
#EXT-X-TARGETDURATION:4
#EXT-X-MEDIA-SEQUENCE:1
#EXTINF:4,
1.ts
#EXT-X-ENDLIST
"""
        self.assertTrue(parse_media_playlist("https://x/a.m3u8", text).endlist)

    def test_explicit_gap_segment_is_rejected(self):
        text = """#EXTM3U
#EXT-X-TARGETDURATION:4
#EXT-X-GAP
#EXTINF:4,
1.ts
"""
        with self.assertRaisesRegex(HlsEngineUnsupported, "gap-segment"):
            parse_media_playlist("https://x/a.m3u8", text)

    def test_session_key_is_rejected(self):
        text = """#EXTM3U
#EXT-X-TARGETDURATION:4
#EXT-X-SESSION-KEY:METHOD=AES-128,URI="key.bin"
#EXTINF:4,
1.ts
"""
        with self.assertRaisesRegex(HlsEngineUnsupported, "session-key"):
            parse_media_playlist("https://x/a.m3u8", text)

    def test_discontinuity_is_recorded_as_a_new_segment_epoch(self):
        text = """#EXTM3U
#EXT-X-TARGETDURATION:4
#EXT-X-DISCONTINUITY-SEQUENCE:7
#EXT-X-MEDIA-SEQUENCE:1
#EXTINF:4,
1.ts
#EXT-X-DISCONTINUITY
#EXTINF:4,
2.ts
"""
        parsed = parse_media_playlist("https://x/a.m3u8", text)
        self.assertEqual(parsed.discontinuity_sequence, 7)
        self.assertFalse(parsed.segments[0].discontinuity_before)
        self.assertEqual(parsed.segments[0].discontinuity_sequence, 7)
        self.assertTrue(parsed.segments[1].discontinuity_before)
        self.assertEqual(parsed.segments[1].discontinuity_sequence, 8)

    def test_marker_before_first_visible_segment_sets_epoch_without_mid_session_split(self):
        text = """#EXTM3U
#EXT-X-TARGETDURATION:4
#EXT-X-DISCONTINUITY
#EXTINF:4,
1.ts
"""
        parsed = parse_media_playlist("https://x/a.m3u8", text)
        self.assertEqual(parsed.segments[0].discontinuity_sequence, 1)
        self.assertFalse(parsed.segments[0].discontinuity_before)

    def test_trailing_discontinuity_marker_waits_for_next_segment(self):
        text = """#EXTM3U
#EXT-X-TARGETDURATION:4
#EXTINF:4,
1.ts
#EXT-X-DISCONTINUITY
"""
        parsed = parse_media_playlist("https://x/a.m3u8", text)
        self.assertEqual(len(parsed.segments), 1)
        self.assertFalse(parsed.segments[0].discontinuity_before)

    def test_discontinuity_sequence_tag_is_preserved_as_the_current_epoch(self):
        text = """#EXTM3U
#EXT-X-TARGETDURATION:4
#EXT-X-DISCONTINUITY-SEQUENCE:7
#EXT-X-MEDIA-SEQUENCE:8
#EXTINF:4,
8.ts
"""
        parsed = parse_media_playlist("https://x/a.m3u8", text)
        self.assertEqual(parsed.segments[0].sequence, 8)
        self.assertEqual(parsed.discontinuity_sequence, 7)
        self.assertEqual(parsed.segments[0].discontinuity_sequence, 7)
        self.assertFalse(parsed.segments[0].discontinuity_before)

    def test_sequence_3688_unmarked_epoch_1_to_0_is_rejected_without_timestamp_mutation(self):
        segment = Segment(
            3688, "https://cdn.example/live/3688.ts", 2.0,
            discontinuity_before=False, discontinuity_sequence=0,
        )
        events = []
        with self.assertRaises(HlsEngineDiscontinuity) as caught:
            _validate_segment_epoch(
                1, segment,
                lambda event, detail: events.append((event, detail)),
            )
        self.assertEqual(caught.exception.previous_epoch, 1)
        self.assertEqual(caught.exception.current_epoch, 0)
        self.assertEqual(caught.exception.reason, "unmarked-or-nonadvancing-epoch")
        self.assertEqual(caught.exception.sequence, 3688)
        self.assertTrue(events)
        self.assertEqual(events[0][0], "HLS_DEMUX_DISCONTINUITY_UNSAFE_BOUNDARY")
        self.assertIn("sequence_skip=False", events[0][1])

    def test_explicit_forward_epoch_marker_remains_only_a_validation_candidate(self):
        segment = Segment(
            3689, "https://cdn.example/live/3689.ts", 2.0,
            discontinuity_before=True, discontinuity_sequence=2,
        )
        events = []
        self.assertTrue(_validate_segment_epoch(
            1, segment, lambda event, detail: events.append((event, detail))
        ))
        self.assertEqual(events[0][0], "HLS_DEMUX_DISCONTINUITY_CANDIDATE")
        self.assertIn("timestamp_mutation=False", events[0][1])

    def test_reconnect_start_selects_exact_discontinuity_segment_not_latest(self):
        playlist = MediaPlaylist(
            "https://x/a.m3u8", 2.0, 100,
            (
                Segment(100, "100.ts", 2.0, False, 0),
                Segment(101, "101.ts", 2.0, True, 1),
                Segment(102, "102.ts", 2.0, False, 1),
                Segment(103, "103.ts", 2.0, False, 1),
            ),
            False,
        )
        self.assertEqual(select_initial_playlist_segment(playlist, 101).sequence, 101)
        self.assertEqual(select_initial_playlist_segment(playlist).sequence, 103)

    def test_reconnect_start_fails_closed_when_boundary_segment_expired(self):
        playlist = MediaPlaylist(
            "https://x/a.m3u8", 2.0, 105,
            (
                Segment(105, "105.ts", 2.0, False, 1),
                Segment(106, "106.ts", 2.0, False, 1),
            ),
            False,
        )
        with self.assertRaisesRegex(HlsEngineStreamIncomplete, "reconnect-boundary-sequence-expired-101"):
            select_initial_playlist_segment(playlist, 101)
        resumed = select_initial_playlist_segment(
            playlist, 101, allow_forward_skip=True
        )
        self.assertEqual(resumed.sequence, 105)

    def test_forward_gap_resume_is_not_allowed_without_explicit_authorization(self):
        playlist = MediaPlaylist(
            "https://x/a.m3u8", 2.0, 205,
            (Segment(205, "205.ts", 2.0), Segment(206, "206.ts", 2.0)),
            False,
        )
        with self.assertRaisesRegex(HlsEngineStreamIncomplete, "reconnect-boundary-sequence-expired-201"):
            select_initial_playlist_segment(playlist, 201)
        self.assertEqual(
            select_initial_playlist_segment(playlist, 201, allow_forward_skip=True).sequence,
            205,
        )

    def test_reconnect_start_fails_closed_for_internal_sequence_hole(self):
        playlist = MediaPlaylist(
            "https://x/a.m3u8", 2.0, 100,
            (
                Segment(100, "100.ts", 2.0, False, 0),
                Segment(102, "102.ts", 2.0, True, 1),
            ),
            False,
        )
        with self.assertRaisesRegex(HlsEngineStreamIncomplete, "reconnect-boundary-sequence-missing-inside-window-101"):
            select_initial_playlist_segment(playlist, 101)

    def test_explicit_discontinuity_is_candidate_for_same_worker_continuation(self):
        events = []
        segment = Segment(12, "12.ts", 2.0, True, 8)
        candidate = _validate_segment_epoch(
            7, segment, lambda event, detail: events.append((event, detail))
        )
        self.assertTrue(candidate)
        self.assertEqual(events[0][0], "HLS_DEMUX_DISCONTINUITY_CANDIDATE")
        self.assertIn("same_worker=True", events[0][1])
        self.assertIn("same_output=True", events[0][1])
        self.assertIn("aac_gap_recovery_200ms_preserved=True", events[0][1])

    def test_unmarked_epoch_change_remains_fail_closed(self):
        events = []
        segment = Segment(12, "12.ts", 2.0, False, 8)
        with self.assertRaisesRegex(HlsEngineDiscontinuity, "hls-discontinuity-before-sequence-12") as caught:
            _validate_segment_epoch(7, segment, lambda event, detail: events.append((event, detail)))
        self.assertEqual(events[0][0], "HLS_DEMUX_DISCONTINUITY_UNSAFE_BOUNDARY")
        self.assertIn("sequence_skip=False", events[0][1])
        self.assertFalse(caught.exception.compatible)
        self.assertTrue(caught.exception.incompatible_epoch)
        self.assertIn("unmarked-or-nonadvancing-epoch", caught.exception.reason)

    def test_explicit_epoch_resets_transport_state_but_keeps_source_clocks_and_codec_profile(self):
        inspector = MpegTsInspector()
        inspector.pmt_pid = 4096
        inspector.video_pid = 256
        inspector.audio_pid = 257
        inspector.psi[0] = bytearray(b"old-pat")
        inspector.continuity[256] = (7, b"packet")
        inspector.last_audio_pts = 123
        inspector.last_video_pts = 456
        inspector.last_video_dts = 400
        inspector.sample_rate = 48000
        inspector.channels = 2
        inspector.sample_count = 1024
        inspector.has_sps = inspector.has_pps = inspector.has_idr = True

        inspector.begin_explicit_epoch()

        self.assertIsNone(inspector.pmt_pid)
        self.assertIsNone(inspector.video_pid)
        self.assertIsNone(inspector.audio_pid)
        self.assertEqual(inspector.psi, {})
        self.assertEqual(inspector.continuity, {})
        self.assertEqual(inspector.last_audio_pts, 123)
        self.assertEqual(inspector.last_video_pts, 456)
        self.assertEqual(inspector.last_video_dts, 400)
        self.assertEqual((inspector.sample_rate, inspector.channels, inspector.sample_count),
                         (48000, 2, 1024))
        self.assertFalse(inspector.has_sps or inspector.has_pps or inspector.has_idr)

    def test_discontinuity_object_marks_incompatible_boundary_for_same_sequence_replay(self):
        exc = HlsEngineDiscontinuity(
            1226, 0, 1, True, compatible=False,
            reason="source-av-timeline:HlsEngineUnsupported:backward-dts",
        )
        self.assertEqual(exc.sequence, 1226)
        self.assertFalse(exc.compatible)
        self.assertTrue(exc.incompatible_epoch)
        self.assertIn("backward-dts", str(exc))

    def test_b_frame_pts_reordering_is_not_reported_when_video_dts_is_monotonic(self):
        events = []
        recorder = HlsDiagnosticRecorder(
            io.BytesIO(),
            lambda event, detail: events.append((event, detail)),
        )
        metrics = {
            "audio_frames": 100, "audio_pes_count": 1, "video_pes_count": 1,
            "vcl_nal_units": 40, "approx_frame_starts": 40,
            "audio_pts": {"backward_steps": 0, "max_gap_ms": 21.333},
            "video_pts": {"backward_steps": 18, "max_gap_ms": 83.333},
            "video_dts": {"backward_steps": 0, "max_gap_ms": 40.0},
            "pcr": {"backward_steps": 0, "max_gap_ms": 40.0},
            "av_first_pts_offset_ms": 85.333,
            "video_payload_sha256": "",
        }
        recorder.record_segment(
            1225, b"synthetic-ts-payload", metrics,
            download_ms=1.0, remux_ms=1.0, output_bytes=1024, duration=2.4,
        )
        self.assertEqual(recorder.anomaly_counts, {})
        self.assertFalse(any("MEDIA_TIMELINE_ANOMALY" in event for event, _ in events))

    def test_manifest_window_without_discontinuity_sequence_keeps_epoch_from_overlap(self):
        history = {
            10: Segment(10, "10.ts", 2.0, False, 0),
            11: Segment(11, "11.ts", 2.0, True, 1),
        }
        slid = MediaPlaylist(
            "https://x/a.m3u8", 2.0, 11,
            (
                Segment(11, "11-new.ts", 2.0, False, 0),
                Segment(12, "12.ts", 2.0, False, 0),
                Segment(13, "13.ts", 2.0, False, 0),
            ),
            False,
        )
        DedicatedHlsTsRecorder._remember_playlist_segments(history, slid)
        self.assertEqual(history[11].discontinuity_sequence, 1)
        self.assertTrue(history[11].discontinuity_before)
        self.assertEqual(history[12].discontinuity_sequence, 1)
        self.assertEqual(history[13].discontinuity_sequence, 1)

    def test_encrypted_hls_is_rejected(self):
        text = """#EXTM3U
#EXT-X-TARGETDURATION:4
#EXT-X-KEY:METHOD=AES-128,URI="key.bin"
#EXTINF:4,
1.ts
"""
        with self.assertRaisesRegex(HlsEngineUnsupported, "encrypted"):
            parse_media_playlist("https://x/a.m3u8", text)

    def test_cmaf_hls_is_rejected(self):
        text = """#EXTM3U
#EXT-X-TARGETDURATION:4
#EXT-X-MAP:URI="init.mp4"
#EXTINF:4,
1.m4s
"""
        with self.assertRaisesRegex(HlsEngineUnsupported, "cmaf"):
            parse_media_playlist("https://x/a.m3u8", text)

    def test_master_selects_exact_requested_h264_aac_height(self):
        text = """#EXTM3U
#EXT-X-STREAM-INF:BANDWIDTH=800000,RESOLUTION=640x360,CODECS="avc1.4d401e,mp4a.40.2"
low/index.m3u8
#EXT-X-STREAM-INF:BANDWIDTH=1800000,RESOLUTION=854x480,CODECS="avc1.4d401f,mp4a.40.2"
mid/index.m3u8
"""
        result = _resolve_master("https://cdn.example/master.m3u8", text, 480)
        self.assertEqual(result, "https://cdn.example/mid/index.m3u8")

    def test_master_fails_when_requested_quality_not_present(self):
        text = """#EXTM3U
#EXT-X-STREAM-INF:BANDWIDTH=800000,RESOLUTION=640x360,CODECS="avc1.4d401e,mp4a.40.2"
low/index.m3u8
"""
        with self.assertRaisesRegex(HlsEngineUnsupported, "requested-height"):
            _resolve_master("https://cdn.example/master.m3u8", text, 480)



class CodecEpochRotationTests(unittest.TestCase):
    def test_sps_pps_change_is_reported_without_rejecting_the_live_inspector(self):
        inspector = MpegTsInspector()
        first = inspector.inspect(ts_fixture(video_dts=True))
        self.assertFalse(first.codec_config_changed)
        self.assertTrue(first.first_video_vcl_is_idr)

        inspector.begin_explicit_epoch()
        changed = inspector.inspect(
            ts_fixture(
                video_dts=True,
                sps=b"\x67\x64\x00\x1f",
                pps=b"\x68\xde\x06\xe2",
            ),
            allow_codec_config_change=True,
        )
        self.assertTrue(changed.codec_config_changed)
        self.assertEqual(
            set(changed.codec_config_change_reasons),
            {"h264-sps-changed", "h264-pps-changed"},
        )
        self.assertTrue(changed.first_video_vcl_is_idr)
        self.assertTrue(inspector.last_report["codec_config_changed"])
        self.assertTrue(inspector.last_report["first_video_vcl_is_idr"])

    def test_first_vcl_must_be_idr_even_when_a_later_idr_exists(self):
        inspector = MpegTsInspector()
        inspector.inspect(ts_fixture(video_dts=True))
        inspector.begin_explicit_epoch()
        changed = inspector.inspect(
            ts_fixture(
                video_dts=True,
                sps=b"\x67\x64\x00\x1f",
                pps=b"\x68\xde\x06\xe2",
                video_nals=(
                    b"\x00\x00\x00\x01\x67\x64\x00\x1f"
                    b"\x00\x00\x00\x01\x68\xde\x06\xe2"
                    b"\x00\x00\x00\x01\x41\x9a\x20"
                    b"\x00\x00\x00\x01\x65\x88\x84"
                ),
            ),
            allow_codec_config_change=True,
        )
        self.assertTrue(changed.codec_config_changed)
        self.assertFalse(changed.first_video_vcl_is_idr)
        self.assertFalse(inspector.last_report["first_video_vcl_is_idr"])

    def test_pending_codec_epoch_ts_is_persisted_without_the_normal_evidence_cap(self):
        with tempfile.TemporaryDirectory(prefix="lsr-codec-epoch-evidence-") as tmp:
            diagnostics = HlsDiagnosticRecorder(
                io.BytesIO(),
                lambda _event, _detail: None,
                evidence_dir=tmp,
                capture_id="capture-test",
            )
            payload = b"\x47" * 4096
            first = diagnostics.record_codec_epoch_pending_segment(
                101,
                payload,
                reasons=("h264-sps-changed",),
                first_video_vcl_is_idr=False,
            )
            second = diagnostics.record_codec_epoch_pending_segment(
                101,
                payload,
                reasons=("h264-sps-changed",),
                first_video_vcl_is_idr=False,
            )
            self.assertTrue(first)
            self.assertEqual(first, second)
            self.assertEqual(Path(first).read_bytes(), payload)
            index = Path(first).with_name("index.jsonl")
            rows = [line for line in index.read_text(encoding="utf-8").splitlines() if line]
            self.assertEqual(len(rows), 1)
            self.assertIn(hashlib.sha256(payload).hexdigest(), rows[0])
            self.assertIn('"first_video_vcl_is_idr":false', rows[0])

    def test_remux_worker_rotation_retains_single_mp4_output_and_receiver(self):
        class Output:
            def __init__(self, name):
                self.name = name
                self.closed = False

            def write(self, _payload):
                return 0

        recorder = object.__new__(DedicatedHlsTsRecorder)
        one_output = Output("recording.mp4")
        forbidden_output = Output("must-not-be-opened.mp4")
        http_client = object()
        watcher_state = {"history": {}}
        watcher_release = threading.Event()
        watcher = threading.Thread(target=watcher_release.wait, daemon=True)
        watcher.start()
        diagnostics = type("Diagnostics", (), {})()
        diagnostics.output_name = "recording.mp4"
        events = []
        recorder.output_handle = one_output
        recorder.epoch_output_factory = Mock(return_value=forbidden_output)
        recorder.http_client = http_client
        recorder._manifest_watch_state = watcher_state
        recorder._manifest_watch_thread = watcher
        recorder.diagnostics = diagnostics
        recorder.remux_worker_epoch_count = 1
        recorder.worker_segment_index = 7
        recorder.worker_sources = {7: (100, b"ts")}
        recorder.worker_output_window = {"segments": 7, "output_bytes": 999}
        recorder.log = lambda event, detail: events.append((event, detail))
        recorder._close_worker = Mock()
        recorder._start_worker = Mock()

        try:
            recorder._rotate_remux_worker_epoch(101, ("h264-sps-changed",))
            self.assertIs(recorder.output_handle, one_output)
            self.assertFalse(one_output.closed)
            self.assertIs(recorder.http_client, http_client)
            self.assertIs(recorder._manifest_watch_state, watcher_state)
            self.assertIs(recorder._manifest_watch_thread, watcher)
            self.assertTrue(watcher.is_alive())
            recorder._close_worker.assert_called_once_with()
            recorder._start_worker.assert_called_once_with()
            recorder.epoch_output_factory.assert_not_called()
            self.assertEqual(recorder.worker_segment_index, 0)
            self.assertEqual(recorder.worker_sources, {})
            self.assertEqual(recorder.worker_output_window["segments"], 0)
            self.assertEqual(recorder.remux_worker_epoch_count, 2)
            self.assertEqual(diagnostics.output_name, "recording.mp4")
            self.assertEqual(events[-1][0], "HLS_DEMUX_CODEC_EPOCH_WORKER_ROTATED")
            self.assertIn("same_http_client=True", events[-1][1])
            self.assertIn("output_handle_retained=True", events[-1][1])
            self.assertIn("one_mp4_file=True", events[-1][1])
        finally:
            watcher_release.set()
            watcher.join(timeout=1.0)


class TimelineGateTests(unittest.TestCase):
    @staticmethod
    def recorder():
        recorder = object.__new__(DedicatedHlsTsRecorder)
        recorder.last_audio_pts = 90000
        recorder.last_audio_duration = 180000
        recorder.last_video_dts = 90000
        recorder.last_segment_duration = 2.0
        recorder.last_av_offset = 5000
        recorder.initialized = True
        recorder.audio_gap_pending = False
        recorder.source_audio_missing_sequences = set()
        recorder.source_audio_clock_unknown_sequences = set()
        recorder.source_audio_forward_gap_sequences = set()
        recorder.source_video_forward_gap_sequences = set()
        recorder.source_av_offset_shift_sequences = set()
        recorder.log = Mock()
        return recorder

    @staticmethod
    def probe(*, audio_pts=270000, video_pts=275000, video_dts=270000):
        return TsProbe(
            video_pid=0x101, audio_pid=0x102, sample_rate=48000,
            channels=2, sample_count=1024, audio_samples=96000,
            has_sps=True, has_pps=True, has_idr=False,
            audio_pts=audio_pts, video_pts=video_pts, video_dts=video_dts,
        )

    def test_contiguous_aac_and_h264_dts_with_b_frame_offset_is_accepted(self):
        recorder = self.recorder()
        recorder._validate_segment_timeline(self.probe(), Segment(2, "2.ts", 2.0))
        self.assertEqual(recorder.last_audio_pts, 270000)
        self.assertEqual(recorder.last_video_dts, 270000)
        self.assertEqual(recorder.last_av_offset, 5000)

    def test_audio_forward_boundary_gap_is_preserved_and_reported(self):
        recorder = self.recorder()
        recorder._validate_segment_timeline(
            self.probe(audio_pts=300000, video_pts=305000), Segment(2, "2.ts", 2.0)
        )
        recorder.log.assert_any_call("HLS_DEMUX_SOURCE_TIMELINE_GAP_PRESERVED", ANY)
        self.assertEqual(recorder.last_audio_pts, 300000)
        self.assertEqual(recorder.source_audio_forward_gap_sequences, {2})

    def test_video_forward_dts_gap_is_preserved_and_reported(self):
        recorder = self.recorder()
        recorder._validate_segment_timeline(
            self.probe(video_pts=305000, video_dts=300000), Segment(2, "2.ts", 2.0)
        )
        self.assertEqual(recorder.last_video_dts, 300000)
        self.assertEqual(recorder.source_video_forward_gap_sequences, {2})
        self.assertTrue(any(
            call.args[0] == "HLS_DEMUX_SOURCE_TIMELINE_GAP_PRESERVED"
            for call in recorder.log.call_args_list
        ))

    def test_audio_overlap_over_200ms_is_rejected(self):
        recorder = self.recorder()
        with self.assertRaisesRegex(HlsEngineUnsupported, "aac-segment-boundary-overlap"):
            recorder._validate_segment_timeline(
                self.probe(audio_pts=240000), Segment(2, "2.ts", 2.0)
            )

    def test_video_dts_overlap_over_200ms_is_rejected(self):
        recorder = self.recorder()
        with self.assertRaisesRegex(HlsEngineUnsupported, "h264-dts-segment-boundary-overlap"):
            recorder._validate_segment_timeline(
                self.probe(video_pts=245000, video_dts=240000), Segment(2, "2.ts", 2.0)
            )

    def test_missing_aac_does_not_advance_observed_audio_clock_with_extinf(self):
        recorder = self.recorder()
        original_audio_pts = recorder.last_audio_pts
        original_audio_duration = recorder.last_audio_duration
        missing = TsProbe(
            video_pid=0x101, audio_pid=0x102, sample_rate=48000, channels=2,
            sample_count=1024, audio_samples=0, has_sps=True, has_pps=True,
            has_idr=False, audio_pts=None, video_pts=275000, video_dts=270000,
        )
        recorder._validate_segment_timeline(missing, Segment(2, "2.ts", 2.0))
        self.assertEqual(recorder.last_audio_pts, original_audio_pts)
        self.assertEqual(recorder.last_audio_duration, original_audio_duration)
        self.assertTrue(recorder.audio_gap_pending)
        self.assertEqual(recorder.source_audio_missing_sequences, {2})
        recorder._validate_segment_timeline(
            self.probe(audio_pts=450000, video_pts=455000, video_dts=450000),
            Segment(3, "3.ts", 2.0),
        )
        self.assertEqual(recorder.last_audio_pts, 450000)
        self.assertFalse(recorder.audio_gap_pending)
        recorder.log.assert_any_call("HLS_DEMUX_SOURCE_AUDIO_GAP_PRESERVED", ANY)
        recorder.log.assert_any_call("HLS_DEMUX_SOURCE_TIMELINE_GAP_PRESERVED", ANY)
        self.assertEqual(recorder.source_audio_forward_gap_sequences, {3})

    def test_aac_offset_change_after_gap_is_observed_without_recovery_grace(self):
        recorder = self.recorder()
        recorder._validate_segment_timeline(
            self.probe(audio_pts=400000, video_pts=305000, video_dts=270000),
            Segment(2, "2.ts", 2.0),
        )
        recorder._validate_segment_timeline(
            self.probe(audio_pts=580000, video_pts=585000, video_dts=450000),
            Segment(3, "3.ts", 2.0),
        )
        self.assertEqual(recorder.last_av_offset, 5000)
        self.assertEqual(recorder.last_video_dts, 450000)
        self.assertEqual(recorder.source_av_offset_shift_sequences, {2, 3})
        self.assertFalse(any(
            call.args[0] == "HLS_DEMUX_SOURCE_AUDIO_OFFSET_RECOVERY_PRESERVED"
            for call in recorder.log.call_args_list
        ))

    def test_relative_av_shift_after_forward_audio_gap_is_preserved(self):
        recorder = self.recorder()
        recorder._validate_segment_timeline(
            self.probe(audio_pts=400000, video_pts=305000, video_dts=270000),
            Segment(2, "2.ts", 2.0),
        )
        recorder.log.assert_any_call("HLS_DEMUX_SOURCE_AV_OFFSET_SHIFT_PRESERVED", ANY)

    def test_av_offset_change_without_per_track_gap_is_still_reported(self):
        recorder = self.recorder()
        recorder._validate_segment_timeline(
            self.probe(audio_pts=270000, video_pts=400000, video_dts=270000),
            Segment(2, "2.ts", 2.0),
        )
        recorder.log.assert_any_call("HLS_DEMUX_SOURCE_AV_OFFSET_SHIFT_PRESERVED", ANY)
        self.assertEqual(recorder.last_audio_pts, 270000)
        self.assertEqual(recorder.last_video_dts, 270000)
        self.assertEqual(recorder.last_av_offset, 130000)
        self.assertEqual(recorder.source_av_offset_shift_sequences, {2})

    def test_aac_pts_wrap_is_handled_as_contiguous(self):
        recorder = self.recorder()
        recorder.last_audio_pts = TS_WRAP - 90000
        recorder.last_video_dts = TS_WRAP - 90000
        recorder.last_av_offset = 5000
        recorder._validate_segment_timeline(
            self.probe(audio_pts=90000, video_pts=95000, video_dts=90000),
            Segment(2, "2.ts", 2.0),
        )
        self.assertEqual(recorder.last_audio_pts, 90000)
        self.assertEqual(recorder.last_video_dts, 90000)

    def test_large_av_offset_change_is_kept_when_each_decode_clock_is_contiguous(self):
        recorder = self.recorder()
        recorder._validate_segment_timeline(
            self.probe(video_pts=300000, video_dts=270000),
            Segment(2, "2.ts", 2.0),
        )
        recorder.log.assert_any_call("HLS_DEMUX_SOURCE_AV_OFFSET_SHIFT_PRESERVED", ANY)
        self.assertEqual(recorder.last_audio_pts, 270000)
        self.assertEqual(recorder.last_video_dts, 270000)
        self.assertEqual(recorder.last_av_offset, 30000)



class TransportTests(unittest.TestCase):
    def test_truncated_adts_frame_is_rejected(self):
        with self.assertRaisesRegex(HlsEngineUnsupported, "truncated-adts-frame"):
            _adts_frames(adts_frame()[:-1])

    def test_adts_returns_actual_sample_count(self):
        self.assertEqual(_adts_frames(adts_frame(raw_blocks=0)), [(48000, 2, 1024)])
        self.assertEqual(_adts_frames(adts_frame(raw_blocks=1)), [(48000, 2, 2048)])

    def test_reserved_adts_sampling_index_is_rejected(self):
        bad = bytes([0xff, 0xf1, 0x7c, 0x80, 0x01, 0x1f, 0xfc]) + b"abc"
        with self.assertRaisesRegex(HlsEngineUnsupported, "sample-rate-index"):
            _adts_frames(bad)

    def test_pat_and_pmt_pid_discovery(self):
        pat = bytes.fromhex("00 b0 0d 00 01 c1 00 00 00 01 e1 00 00 00 00 00")
        pmt = bytes.fromhex("02 b0 17 00 01 c1 00 00 e1 01 f0 00 1b e1 01 f0 00 0f e1 02 f0 00 00 00 00 00")
        self.assertEqual(_parse_pat(pat), 0x100)
        self.assertEqual(_parse_pmt(pmt), (0x101, 0x102))

    def test_mpegts_detects_avc_and_adts_aac(self):
        probe = MpegTsInspector().inspect(ts_fixture())
        self.assertEqual(probe.video_pid, 0x101)
        self.assertEqual(probe.audio_pid, 0x102)
        self.assertEqual(probe.sample_rate, 48000)
        self.assertEqual(probe.channels, 2)
        self.assertEqual(probe.sample_count, 1024)
        self.assertTrue(probe.has_sps)
        self.assertTrue(probe.has_pps)
        self.assertTrue(probe.has_idr)
        self.assertEqual(probe.audio_pts, 90000)
        self.assertEqual(probe.video_pts, 90000)

    def test_mpegts_pid_changes_preserve_logical_video_audio_track_identity(self):
        inspector = MpegTsInspector()
        first = inspector.inspect(ts_fixture())
        second = inspector.inspect(
            ts_fixture(video_pid=0x151, audio_pid=0x152, cc=1)
        )
        self.assertEqual((first.video_pid, first.audio_pid), (0x101, 0x102))
        self.assertEqual((second.video_pid, second.audio_pid), (0x151, 0x152))
        self.assertFalse(second.codec_config_changed)
        self.assertEqual(second.codec_config_change_reasons, ())
        self.assertEqual((second.sample_rate, second.channels), (48000, 2))

    def test_aac_channel_count_change_is_a_new_media_codec_epoch(self):
        inspector = MpegTsInspector()
        inspector.inspect(ts_fixture())
        mono = inspector.inspect(
            ts_fixture(audio_frame=adts_frame(channels=1), cc=1),
            allow_codec_config_change=True,
        )
        self.assertEqual(mono.channels, 1)
        self.assertTrue(mono.codec_config_changed)
        self.assertIn("aac-channel-count-changed", mono.codec_config_change_reasons)
        stereo = inspector.inspect(
            ts_fixture(audio_frame=adts_frame(channels=2), cc=2),
            allow_codec_config_change=True,
        )
        self.assertEqual(stereo.channels, 2)
        self.assertTrue(stereo.codec_config_changed)
        self.assertIn("aac-channel-count-changed", stereo.codec_config_change_reasons)

    def test_aac_channel_count_change_without_epoch_permission_is_rejected(self):
        inspector = MpegTsInspector()
        inspector.inspect(ts_fixture())
        with self.assertRaisesRegex(HlsEngineUnsupported, "aac-channel-count-changed"):
            inspector.inspect(
                ts_fixture(audio_frame=adts_frame(channels=1), cc=1),
                allow_codec_config_change=False,
            )


    def test_non_media_sdt_counter_gap_does_not_reject_h264_aac(self):
        data = (
            ts_fixture()
            + packet(0x0011, b"\x42sdt", cc=0)
            + packet(0x0011, b"\x43sdt", cc=2)
        )
        inspector = MpegTsInspector()
        probe = inspector.inspect(data)
        self.assertEqual(probe.video_pid, 0x101)
        self.assertEqual(probe.audio_pid, 0x102)
        self.assertEqual(
            inspector.last_report["ignored_non_media_continuity_gaps"][0]["pid"],
            0x0011,
        )

    def test_audio_pid_counter_gap_remains_rejected(self):
        data = ts_fixture() + packet(0x0102, pes(0xc0, 180000, adts_frame())[4:], cc=5)
        with self.assertRaisesRegex(HlsEngineUnsupported, "transport-continuity-counter-gap-pid-0102"):
            MpegTsInspector().inspect(data)

    def test_media_pid_counter_reset_at_new_hls_segment_pes_start_is_accepted(self):
        inspector = MpegTsInspector()
        inspector.inspect(ts_fixture(video_dts=True, cc=13))

        second_segment = ts_fixture(video_dts=True, cc=0)
        probe = inspector.inspect(
            second_segment,
            allow_segment_boundary_counter_reset=True,
        )

        self.assertEqual(probe.video_pid, 0x101)
        self.assertEqual(probe.audio_pid, 0x102)
        resets = inspector.last_report.get("segment_boundary_counter_resets", [])
        self.assertEqual([item["pid"] for item in resets], [0x101, 0x102])
        self.assertTrue(all(item["packet_index"] >= 0 for item in resets))
        self.assertEqual(probe.video_pts, 90000)
        self.assertEqual(probe.audio_pts, 90000)

    def test_media_pid_counter_reset_remains_rejected_without_segment_policy(self):
        inspector = MpegTsInspector()
        inspector.inspect(ts_fixture(cc=13))
        with self.assertRaisesRegex(HlsEngineUnsupported, "transport-continuity-counter-gap-pid-0101"):
            inspector.inspect(ts_fixture(cc=0))

    def test_interior_media_pid_counter_gap_after_boundary_reset_remains_rejected(self):
        inspector = MpegTsInspector()
        inspector.inspect(ts_fixture(cc=13))
        payload = ts_fixture(cc=0) + packet(0x0101, b"not-a-new-pes", pusi=False, cc=5)
        with self.assertRaisesRegex(HlsEngineUnsupported, "transport-continuity-counter-gap-pid-0101"):
            inspector.inspect(payload, allow_segment_boundary_counter_reset=True)

    def test_media_pid_counter_reset_requires_first_packet_to_start_a_pes(self):
        inspector = MpegTsInspector()
        inspector.inspect(ts_fixture(cc=13))
        payload = bytearray(ts_fixture(cc=0))
        video_packet_offset = 2 * 188
        payload[video_packet_offset + 4:video_packet_offset + 7] = b"BAD"
        with self.assertRaisesRegex(HlsEngineUnsupported, "transport-continuity-counter-gap-pid-0101"):
            inspector.inspect(bytes(payload), allow_segment_boundary_counter_reset=True)

    def test_hls_segment_reacquires_pat_pmt_on_new_section_after_counter_reset(self):
        pat = bytes.fromhex("00 b0 0d 00 01 c1 00 00 00 01 e1 00 00 00 00 00")
        pmt = bytes.fromhex("02 b0 17 00 01 c1 00 00 e1 01 f0 00 1b e1 01 f0 00 0f e1 02 f0 00 00 00 00 00")
        data = ts_fixture() + packet(0, b"\x00" + pat, cc=3) + packet(0x100, b"\x00" + pmt, cc=5)
        inspector = MpegTsInspector()
        probe = inspector.inspect(data)
        self.assertEqual((probe.video_pid, probe.audio_pid), (0x101, 0x102))
        self.assertEqual(
            [item["pid"] for item in inspector.last_report["reacquired_psi_counter_resets"]],
            [0, 0x100],
        )

    def test_pat_counter_gap_without_new_section_start_remains_rejected(self):
        pat = bytes.fromhex("00 b0 0d 00 01 c1 00 00 00 01 e1 00 00 00 00 00")
        data = ts_fixture() + packet(0, b"\x00" + pat, pusi=False, cc=3)
        with self.assertRaisesRegex(HlsEngineUnsupported, "transport-continuity-counter-gap-pid-0000"):
            MpegTsInspector().inspect(data)

    def test_transport_discontinuity_indicator_is_rejected(self):
        pat = bytes.fromhex("00 b0 0d 00 01 c1 00 00 00 01 e1 00 00 00 00 00")
        adaptation = bytes([0x47, 0x40, 0x00, 0x30, 0x01, 0x80]) + b"\x00" + pat
        adaptation = adaptation.ljust(188, b"\xff")
        data = adaptation + ts_fixture()[188:]
        with self.assertRaisesRegex(HlsEngineUnsupported, "discontinuity-indicator"):
            MpegTsInspector().inspect(data)

    def test_non_aligned_transport_stream_is_rejected(self):
        with self.assertRaisesRegex(HlsEngineUnsupported, "packet-alignment"):
            MpegTsInspector().inspect(b"not-a-transport-stream")

    def test_invalid_size_report_is_refreshed_before_packet_alignment_rejection(self):
        inspector = MpegTsInspector()
        inspector.inspect(ts_fixture())
        payload = bytes(262144)
        with self.assertRaisesRegex(HlsEngineUnsupported, "packet-alignment"):
            inspector.inspect(payload)
        self.assertEqual(inspector.last_report["ts_bytes"], 262144)
        self.assertEqual(inspector.last_report["ts_packets"], 1394)
        self.assertEqual(inspector.last_report["packet_alignment_remainder"], 72)
        self.assertEqual(inspector.last_report["minimum_size_bytes"], 1504)
        self.assertTrue(inspector.last_report["minimum_size_met"])
        self.assertEqual(
            inspector.last_report["failure_reason"],
            "invalid-ts-size-or-packet-alignment",
        )

    def test_pes_pts_parser(self):
        pts = 0x12345678
        self.assertEqual(_read_pts(encode_pts(pts)), pts)



class TsSegmentIntegrityRetryTests(unittest.TestCase):
    URL = "https://cdn.example/live/index.m3u8"

    @staticmethod
    def probe():
        return TsProbe(
            video_pid=0x101, audio_pid=0x102, sample_rate=48000, channels=2,
            sample_count=1024, audio_samples=1024, has_sps=True, has_pps=True,
            has_idr=True, audio_pts=90000, video_pts=90000, video_dts=90000,
        )

    def make_recorder(self, inspector_results, retry_payloads):
        recorder = object.__new__(DedicatedHlsTsRecorder)
        recorder.stop_event = threading.Event()
        recorder.stop_event.wait = Mock(return_value=False)
        recorder.inspector = Mock()
        recorder.inspector.inspect.side_effect = inspector_results
        recorder.inspector.last_report = {
            "ts_bytes": 262144,
            "ts_packets": 1394,
            "packet_alignment_remainder": 72,
            "minimum_size_bytes": 1504,
            "minimum_size_met": True,
            "parse_state": "rejected",
            "failure_reason": "invalid-ts-size-or-packet-alignment",
        }
        recorder.diagnostics = Mock()
        recorder.log = Mock()
        recorder.http_client = Mock()
        recorder.http_client.get_last_response_metadata.return_value = {
            "status": 200,
            "content_length_bytes": None,
            "content_length_header_present": False,
            "transfer_encoding": "",
            "bytes_read": 262144,
            "response_chunks": 1,
            "last_chunk_bytes": 262144,
            "force_fresh_connection": False,
        }
        recorder._request = Mock(side_effect=retry_payloads)
        return recorder

    def test_alignment_error_retries_same_uri_and_recovers_same_sequence(self):
        bad = bytes(262144)
        good = ts_fixture()
        segment = Segment(1071, "https://cdn.example/live/1071.ts", 2.0)
        playlist = MediaPlaylist(self.URL, 2.0, 1071, (segment,), False)
        recorder = self.make_recorder(
            [HlsEngineUnsupported("invalid-ts-size-or-packet-alignment"), self.probe()],
            [(good, segment.uri)],
        )
        recorder._manifest = Mock(return_value=(playlist, ""))
        recorder._remember_playlist_segments = Mock()
        recorder._publish_manifest_to_watcher = Mock()
        probe, payload, final_segment, final_playlist, download_ms = (
            recorder._inspect_segment_with_alignment_retry(
                segment, bad, playlist, {1071: segment}, download_ms=12.0,
            )
        )
        self.assertEqual(probe, self.probe())
        self.assertEqual(payload, good)
        self.assertEqual(final_segment.sequence, 1071)
        self.assertEqual(final_segment.uri, segment.uri)
        self.assertEqual(final_playlist, playlist)
        self.assertGreaterEqual(download_ms, 12.0)
        recorder._request.assert_called_once_with(
            segment.uri,
            limit=64 * 1024 * 1024,
            resource_kind="segment",
            force_fresh_connection=True,
        )
        recorder.stop_event.wait.assert_called_once_with(HLS_TS_ALIGNMENT_RETRY_BASE_SECONDS)
        self.assertEqual(recorder.diagnostics.record_anomaly.call_count, 1)
        anomaly = recorder.diagnostics.record_anomaly.call_args
        self.assertEqual(anomaly.kwargs["phase"], "source-ts-alignment-retry")
        self.assertEqual(anomaly.kwargs["details"]["input_bytes"], 262144)
        self.assertEqual(anomaly.kwargs["details"]["packet_alignment_remainder"], 72)
        recorder.log.assert_any_call(
            "HLS_DEMUX_SEGMENT_TS_ALIGNMENT_RECOVERED",
            ANY,
        )

    def test_alignment_retry_is_bounded_and_preserves_exact_failed_sequence(self):
        bad = bytes(262144)
        segment = Segment(1071, "https://cdn.example/live/1071.ts", 2.0)
        playlist = MediaPlaylist(self.URL, 2.0, 1071, (segment,), False)
        recorder = self.make_recorder(
            [HlsEngineUnsupported("invalid-ts-size-or-packet-alignment")] *
            (HLS_TS_ALIGNMENT_RETRY_MAX_RETRIES + 1),
            [(bad, segment.uri)] * HLS_TS_ALIGNMENT_RETRY_MAX_RETRIES,
        )
        recorder._manifest = Mock(return_value=(playlist, ""))
        recorder._remember_playlist_segments = Mock()
        recorder._publish_manifest_to_watcher = Mock()
        with self.assertRaisesRegex(HlsEngineSegmentRejected, "invalid-ts-size-or-packet-alignment"):
            recorder._inspect_segment_with_alignment_retry(
                segment, bad, playlist, {1071: segment}, download_ms=0.0,
            )
        self.assertEqual(
            recorder._request.call_count,
            HLS_TS_ALIGNMENT_RETRY_MAX_RETRIES,
        )
        self.assertTrue(all(
            call.args[0] == segment.uri and call.kwargs.get("force_fresh_connection") is True
            for call in recorder._request.call_args_list
        ))
        self.assertGreaterEqual(
            recorder.stop_event.wait.call_count,
            HLS_TS_ALIGNMENT_RETRY_MAX_RETRIES,
        )
        self.assertEqual(
            recorder.diagnostics.record_anomaly.call_count,
            HLS_TS_ALIGNMENT_RETRY_MAX_RETRIES + 1,
        )

    def test_exhausted_alignment_retries_resume_at_first_later_valid_muxed_segment(self):
        bad = bytes(262144)
        good = ts_fixture(video_dts=True)
        rejected = Segment(1071, "https://cdn.example/live/1071.ts", 2.0)
        invalid_later = Segment(1072, "https://cdn.example/live/1072.ts", 2.0)
        usable_later = Segment(1073, "https://cdn.example/live/1073.ts", 2.0)
        playlist = MediaPlaylist(
            self.URL, 2.0, 1071, (rejected, invalid_later, usable_later), False
        )
        recorder = self.make_recorder(
            [HlsEngineUnsupported("invalid-ts-size-or-packet-alignment")] *
            (HLS_TS_ALIGNMENT_RETRY_MAX_RETRIES + 1),
            [(bad, rejected.uri)] * HLS_TS_ALIGNMENT_RETRY_MAX_RETRIES
            + [(bad, invalid_later.uri), (good, usable_later.uri)],
        )
        recorder._manifest = Mock(return_value=(playlist, ""))
        recorder._remember_playlist_segments = Mock()
        recorder._publish_manifest_to_watcher = Mock()
        history = {1071: rejected, 1072: invalid_later, 1073: usable_later}

        with self.assertRaises(HlsEngineSequenceGap) as caught:
            recorder._inspect_segment_with_alignment_retry(
                rejected, bad, playlist, history, download_ms=0.0,
            )

        gap = caught.exception
        self.assertEqual(gap.expected_sequence, 1071)
        self.assertEqual(gap.resume_sequence, 1073)
        self.assertTrue(gap.continuation_allowed)
        self.assertEqual(gap.gap_start_sequence, 1071)
        self.assertEqual(gap.gap_end_sequence, 1072)
        self.assertEqual(
            recorder._request.call_args_list[-2].args[0], invalid_later.uri
        )
        self.assertEqual(
            recorder._request.call_args_list[-1].args[0], usable_later.uri
        )
        # The TS bytes that authorized this Gap must survive the exception
        # and be available to the active Recorder without another network GET.
        self.assertEqual(recorder._gap_resume_payload["sequence"], 1073)
        self.assertEqual(recorder._gap_resume_payload["uri"], usable_later.uri)
        self.assertEqual(recorder._gap_resume_payload["payload"], good)
        self.assertEqual(
            recorder.sequence_gaps[-1]["missing_from_sequence"], 1071
        )
        self.assertEqual(
            recorder.sequence_gaps[-1]["missing_through_sequence"], 1072
        )
        self.assertTrue(all(
            call.kwargs.get("force_fresh_connection") is True
            for call in recorder._request.call_args_list[HLS_TS_ALIGNMENT_RETRY_MAX_RETRIES:]
        ))
        self.assertTrue(any(
            call.args[0] == "HLS_DEMUX_INVALID_TS_FORWARD_RESUME_VALIDATED"
            and "missing_from=1071" in call.args[1]
            and "missing_through=1072" in call.args[1]
            and "timestamp_mutation=False" in call.args[1]
            and "silent_skip=False" in call.args[1]
            for call in recorder.log.call_args_list
        ))

    def test_forward_resume_fails_closed_when_manifest_source_identity_changes(self):
        bad = bytes(262144)
        rejected = Segment(1071, "https://cdn.example/live/1071.ts", 2.0)
        same_source = MediaPlaylist(self.URL, 2.0, 1071, (rejected,), False)
        changed_source = MediaPlaylist(
            "https://other.example/live/index.m3u8", 2.0, 1072,
            (Segment(1072, "https://other.example/live/1072.ts", 2.0),), False,
        )
        recorder = self.make_recorder(
            [HlsEngineUnsupported("invalid-ts-size-or-packet-alignment")] *
            (HLS_TS_ALIGNMENT_RETRY_MAX_RETRIES + 1),
            [(bad, rejected.uri)] * HLS_TS_ALIGNMENT_RETRY_MAX_RETRIES,
        )
        recorder._manifest = Mock(side_effect=[
            (same_source, ""), (same_source, ""), (changed_source, "")
        ])
        recorder._remember_playlist_segments = Mock()
        recorder._publish_manifest_to_watcher = Mock()
        with self.assertRaises(HlsEngineSegmentRejected):
            recorder._inspect_segment_with_alignment_retry(
                rejected, bad, same_source, {1071: rejected}, download_ms=0.0,
            )
        self.assertEqual(recorder._request.call_count, HLS_TS_ALIGNMENT_RETRY_MAX_RETRIES)
        recorder.log.assert_any_call(
            "HLS_DEMUX_INVALID_TS_FORWARD_PROBE_STOPPED",
            ANY,
        )

    def test_non_alignment_ts_error_is_not_retried(self):
        bad = bytes(262144)
        segment = Segment(1071, "https://cdn.example/live/1071.ts", 2.0)
        playlist = MediaPlaylist(self.URL, 2.0, 1071, (segment,), False)
        recorder = self.make_recorder(
            [HlsEngineUnsupported("transport-sync-or-tei-error")],
            [(ts_fixture(), segment.uri)],
        )
        with self.assertRaisesRegex(HlsEngineSegmentRejected, "transport-sync-or-tei-error"):
            recorder._inspect_segment_with_alignment_retry(
                segment, bad, playlist, {1071: segment}, download_ms=0.0,
            )
        recorder._request.assert_not_called()
        recorder.stop_event.wait.assert_not_called()

    def test_retry_refreshes_manifest_and_uses_rotated_uri_for_same_sequence(self):
        bad = bytes(262144)
        good = ts_fixture()
        original = Segment(1071, "https://cdn.example/live/1071-old.ts", 2.0)
        replacement = Segment(1071, "https://cdn.example/live/1071-new.ts?token=x", 2.0)
        later = Segment(1072, "https://cdn.example/live/1072.ts", 2.0)
        original_playlist = MediaPlaylist(self.URL, 2.0, 1071, (original,), False)
        refreshed_playlist = MediaPlaylist(
            self.URL, 2.0, 1071, (replacement, later), False
        )
        recorder = self.make_recorder(
            [HlsEngineUnsupported("invalid-ts-size-or-packet-alignment"), self.probe()],
            [(good, replacement.uri)],
        )
        recorder._manifest = Mock(return_value=(refreshed_playlist, ""))
        recorder._remember_playlist_segments = Mock()
        recorder._publish_manifest_to_watcher = Mock()
        history = {1071: original}
        probe, payload, final_segment, final_playlist, _ = (
            recorder._inspect_segment_with_alignment_retry(
                original, bad, original_playlist, history, download_ms=0.0,
            )
        )
        self.assertEqual(probe, self.probe())
        self.assertEqual(payload, good)
        self.assertEqual(final_segment.sequence, 1071)
        self.assertEqual(final_segment.uri, replacement.uri)
        self.assertEqual(final_playlist, refreshed_playlist)
        recorder._request.assert_called_once_with(
            replacement.uri,
            limit=64 * 1024 * 1024,
            resource_kind="segment",
            force_fresh_connection=True,
        )
        recorder._remember_playlist_segments.assert_called_once_with(
            history, refreshed_playlist
        )
        recorder._publish_manifest_to_watcher.assert_called_once_with(refreshed_playlist)

    def test_retry_aborts_when_exact_sequence_expires_before_refetch(self):
        bad = bytes(262144)
        segment = Segment(1071, "https://cdn.example/live/1071.ts", 2.0)
        later = Segment(1072, "https://cdn.example/live/1072.ts", 2.0)
        playlist = MediaPlaylist(self.URL, 2.0, 1071, (segment,), False)
        refreshed = MediaPlaylist(self.URL, 2.0, 1072, (later,), False)
        recorder = self.make_recorder(
            [HlsEngineUnsupported("invalid-ts-size-or-packet-alignment")],
            [(ts_fixture(), later.uri)],
        )
        recorder._manifest = Mock(return_value=(refreshed, ""))
        recorder._remember_playlist_segments = Mock()
        recorder._publish_manifest_to_watcher = Mock()
        with self.assertRaisesRegex(
            HlsEngineSequenceGap, "invalid-ts-payload-forward-resume-validated"
        ) as captured:
            recorder._inspect_segment_with_alignment_retry(
                segment, bad, playlist, {1071: segment}, download_ms=0.0,
            )
        self.assertTrue(captured.exception.continuation_allowed)
        self.assertEqual(captured.exception.resume_sequence, 1072)
        recorder._request.assert_called_once_with(
            later.uri,
            limit=64 * 1024 * 1024,
            resource_kind="segment",
            force_fresh_connection=True,
        )
        self.assertEqual(recorder._gap_resume_payload["sequence"], 1072)
        self.assertEqual(recorder._gap_resume_payload["payload"], ts_fixture())
        recorder._remember_playlist_segments.assert_called()
        recorder._publish_manifest_to_watcher.assert_called()

    def test_retry_404_refreshes_only_the_same_sequence(self):
        bad = bytes(262144)
        good = ts_fixture()
        original = Segment(1071, "https://cdn.example/live/1071-old.ts", 2.0)
        replacement = Segment(1071, "https://cdn.example/live/1071-new.ts?token=x", 2.0)
        playlist = MediaPlaylist(self.URL, 2.0, 1071, (original,), False)
        refreshed = MediaPlaylist(self.URL, 2.0, 1071, (replacement,), False)
        retry_404 = HTTPError(original.uri, 404, "Not Found", {}, None)
        recorder = self.make_recorder(
            [HlsEngineUnsupported("invalid-ts-size-or-packet-alignment"), self.probe()],
            [retry_404, (good, replacement.uri)],
        )
        recorder._manifest = Mock(return_value=(playlist, ""))
        recorder._remember_playlist_segments = Mock()
        recorder._publish_manifest_to_watcher = Mock()
        recorder._recover_missing_segment = Mock(return_value=(replacement, refreshed))
        probe, payload, final_segment, final_playlist, _ = (
            recorder._inspect_segment_with_alignment_retry(
                original, bad, playlist, {1071: original}, download_ms=0.0,
            )
        )
        self.assertEqual(probe, self.probe())
        self.assertEqual(payload, good)
        self.assertEqual(final_segment.sequence, 1071)
        self.assertEqual(final_segment.uri, replacement.uri)
        self.assertEqual(final_playlist, refreshed)
        recorder._recover_missing_segment.assert_called_once()
        args = recorder._recover_missing_segment.call_args
        self.assertEqual(args.args[0], 1071)
        self.assertEqual(args.kwargs["unavailable_uri"], original.uri)
        self.assertEqual(args.kwargs["unavailable_status"], 404)
        self.assertTrue(args.kwargs["allow_missing_tail"])


class SourceExpiredFinalizationTests(unittest.TestCase):
    URL = "https://cdn.example/live/index.m3u8"

    @staticmethod
    def http_error(url, status):
        return HTTPError(url, status, "Not Found", {}, None)

    def make_recorder(self, manifest_results, request_results=None):
        recorder = object.__new__(DedicatedHlsTsRecorder)
        recorder.manifest_url = self.URL
        recorder.context = {}
        recorder.output_handle = Mock()
        recorder.stop_event = threading.Event()
        recorder.stop_event.wait = Mock(return_value=False)
        recorder.deno_path = "deno"
        recorder.worker_bundle = "worker.js"
        recorder.opener_factory = Mock()
        recorder.log = Mock()
        recorder.requested_height = None
        recorder.active_responses = None
        recorder.process_callback = None
        recorder.inspector = Mock()
        recorder.diagnostics = Mock()
        recorder.inspector.inspect.return_value = TsProbe(
            video_pid=0x101, audio_pid=0x102, sample_rate=48000, channels=2,
            sample_count=1024, audio_samples=1024, has_sps=True, has_pps=True, has_idr=True,
            audio_pts=90000, video_pts=90000, video_dts=90000,
        )
        recorder.process = None
        recorder.stderr_thread = None
        recorder.last_sequence = None
        recorder.last_segment_duration = None
        recorder.last_av_offset = None
        recorder.last_audio_pts = None
        recorder.last_audio_duration = None
        recorder.last_video_dts = None
        recorder.initialized = False
        recorder._pending_codec_segments = []
        recorder._pending_codec_bytes = 0
        recorder._pending_codec_reasons = ()
        recorder.epoch_output_factory = None
        recorder.remux_worker_epoch_count = 0
        recorder.sequence_gaps = []
        recorder._gap_resume_payload = None
        recorder.worker_segment_index = 0
        recorder.worker_sources = {}
        recorder.worker_output_window = {
            "segments": 0, "video_samples": 0, "audio_samples": 0,
            "video_keyframes": 0, "output_bytes": 0, "elapsed_ms": 0,
        }
        # _manifest() returns (MediaPlaylist, final_url); preserve that contract in fixtures.
        normalized_manifest_results = [
            (result, result.url) if isinstance(result, MediaPlaylist) else result
            for result in manifest_results
        ]
        recorder._manifest = Mock(side_effect=normalized_manifest_results)
        recorder._request = Mock(return_value=(ts_fixture(), self.URL))
        recorder._start_worker = Mock()
        recorder._send_segment = Mock()
        recorder._validate_segment_timeline = Mock()
        recorder._close_worker = Mock()
        recorder._request = Mock(side_effect=request_results or [(b"synthetic-ts", self.URL)])
        return recorder

    def playlist(self, *sequences):
        segments = tuple(Segment(seq, f"https://cdn.example/live/{seq}.ts", 2.0) for seq in sequences)
        return MediaPlaylist(self.URL, 2.0, sequences[0], segments, False)

    def test_prefetched_start_segment_is_consumed_after_manifest_window_rolls_forward(self):
        advanced = self.playlist(101, 102)
        recorder = self.make_recorder([advanced, advanced])
        expected_payload = b"preflight-segment-100"
        recorder.start_sequence = 100
        recorder.prefetched_segment = {
            "sequence": 100,
            "uri": "https://cdn.example/live/100.ts?preflight=valid",
            "duration": 2.0,
            "discontinuity_before": False,
            "discontinuity_sequence": 0,
            "manifest_url_sha256": hashlib.sha256(self.URL.encode("utf-8")).hexdigest(),
            "payload": expected_payload,
        }
        recorder._start_manifest_watcher = Mock()
        recorder._stop_manifest_watcher = Mock()

        def send_cached_segment(segment, payload, *, audio_missing=False):
            self.assertEqual(segment.sequence, 100)
            self.assertEqual(payload, expected_payload)
            recorder.stop_event.set()
            return 2048

        recorder._send_segment = Mock(side_effect=send_cached_segment)
        result = recorder.run()

        self.assertEqual(result["segments"], 1)
        self.assertTrue(result["initialized"])
        recorder._send_segment.assert_called_once()
        recorder._request.assert_not_called()
        recorder._close_worker.assert_called_once()
        recorder._start_manifest_watcher.assert_called_once()

    def test_manifest_404_after_completed_segment_is_not_misclassified_as_broadcast_end(self):
        playlist = self.playlist(100)
        missing = self.http_error(self.URL, 404)
        recorder = self.make_recorder([playlist, playlist, missing, missing])
        # First bounded recheck fails; the next wait is interrupted to keep the
        # unit test deterministic while exercising the unavailable-not-ENDLIST result.
        recorder.stop_event.wait = Mock(side_effect=[False, True])
        result = recorder.run()
        self.assertEqual(result["segments"], 1)
        self.assertIn("manifest-http-404-unavailable-after-", result["termination_reason"])
        self.assertTrue(result["source_expired"])
        self.assertTrue(result["manifest_unavailable_confirmed"])
        self.assertFalse(result["broadcast_end_confirmed"])
        recorder._send_segment.assert_called_once()
        recorder._close_worker.assert_called_once()

    def test_segment_410_after_completed_segment_salvages_prior_segment(self):
        first, extended = self.playlist(100), self.playlist(100, 101)
        # A 410 is permanent for that URI; one fresh manifest check confirms
        # the same exact tail URI is still present and no later sequence exists.
        recorder = self.make_recorder(
            [first] + [extended] * (HLS_GAP_MANIFEST_REFRESH_ATTEMPTS + 1),
            [(b"segment-100", self.URL), self.http_error("https://cdn.example/live/101.ts", 410)],
        )
        result = recorder.run()
        self.assertEqual(result["segments"], 1)
        self.assertEqual(result["termination_reason"], "segment-http-410")
        self.assertTrue(result["source_expired"])
        recorder._send_segment.assert_called_once()
        recorder._close_worker.assert_called_once()

    def test_initial_video_only_segment_is_deferred_until_complete_av_idr_segment(self):
        first = self.playlist(100)
        advanced = self.playlist(100, 101)
        recorder = self.make_recorder([first, advanced])
        video_only = TsProbe(
            video_pid=0x101, audio_pid=0x102, sample_rate=0, channels=0,
            sample_count=0, audio_samples=0, has_sps=True, has_pps=True,
            has_idr=True, audio_pts=None, video_pts=90000, video_dts=90000,
        )
        av_ready = TsProbe(
            video_pid=0x101, audio_pid=0x102, sample_rate=48000, channels=2,
            sample_count=1024, audio_samples=1024, has_sps=True, has_pps=True,
            has_idr=True, audio_pts=270000, video_pts=275000, video_dts=270000,
        )
        recorder.inspector.inspect.side_effect = [video_only, av_ready]
        recorder._request = Mock(side_effect=[
            (b"video-only-segment", self.URL),
            (b"complete-av-idr-segment", self.URL),
        ])
        recorder._validate_segment_timeline = Mock()

        def send_and_stop(segment, _payload, *, audio_missing=False):
            recorder.stop_event.set()
            return 2048

        recorder._send_segment = Mock(side_effect=send_and_stop)
        result = recorder.run()
        self.assertTrue(result["initialized"])
        self.assertEqual(result["segments"], 1)
        self.assertEqual(result["preflight_skipped_segments"], 1)
        self.assertEqual(recorder._send_segment.call_args.args[0].sequence, 101)
        recorder._start_worker.assert_called_once()
        recorder._close_worker.assert_called_once()
        recorder.log.assert_any_call("HLS_DEMUX_PREFLIGHT_SEGMENT_DEFERRED", ANY)

    def test_stop_during_segment_transport_retry_closes_worker_normally(self):
        playlist = self.playlist(100)
        recorder = self.make_recorder([playlist, playlist])

        def stop_during_request(*_args, **_kwargs):
            recorder.stop_event.set()
            raise HlsEngineFailure("stop-requested-during-http-retry")

        recorder._request = Mock(side_effect=stop_during_request)
        result = recorder.run()
        self.assertTrue(result["initialized"] is False)
        self.assertEqual(result["termination_reason"], "user-stop")
        recorder._close_worker.assert_called_once()


    def test_manifest_404_before_first_completed_segment_still_raises(self):
        playlist = self.playlist(100)
        recorder = self.make_recorder([playlist, self.http_error(self.URL, 404)])
        with self.assertRaises(HTTPError):
            recorder.run()
        recorder._send_segment.assert_not_called()
        recorder._close_worker.assert_not_called()




class PersistentTransportTests(unittest.TestCase):
    def test_two_requests_reuse_the_same_http_connection(self):
        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_GET(self):
                self.server.client_ports.append(self.client_address[1])
                body = self.path.encode("ascii")
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.daemon_threads = True
        server.client_ports = []
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        client = _PersistentHLSHTTPClient({}, threading.Event(), Mock())
        try:
            base = f"http://127.0.0.1:{server.server_port}"
            first = client.request(base + "/manifest.m3u8", limit=1024, resource_kind="manifest")
            second = client.request(base + "/segment.ts", limit=1024, resource_kind="segment")
            self.assertEqual(first[0], b"/manifest.m3u8")
            self.assertEqual(second[0], b"/segment.ts")
            response_metadata = client.get_last_response_metadata()
            self.assertEqual(response_metadata["content_length_bytes"], len(b"/segment.ts"))
            self.assertTrue(response_metadata["content_length_header_present"])
            self.assertEqual(response_metadata["bytes_read"], len(b"/segment.ts"))
            self.assertTrue(response_metadata["body_length_matches_content_length"])
            self.assertEqual(response_metadata["response_chunks"], 1)
            self.assertEqual(response_metadata["transfer_encoding"], "")
            self.assertEqual(len(server.client_ports), 2)
            self.assertEqual(len(set(server.client_ports)), 1, "TCP keep-alive connection was not reused")
            pool = client.pool_manager.connection_from_url(base)
            metrics = pool._lsr_last_request_metrics
            self.assertTrue(metrics["connection_reused"])
            self.assertFalse(metrics["new_tcp_connection"])
            self.assertIsNone(metrics["tcp_connect_ms"])
        finally:
            client.close()
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

    def test_truncated_http_content_length_is_retried_and_reported(self):
        body = b"x" * (256 * 1024)
        declared_length = len(body) + 188 - 72

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_GET(self):
                self.server.attempts += 1
                self.send_response(200)
                self.send_header("Content-Length", str(declared_length))
                self.end_headers()
                self.wfile.write(body)
                self.wfile.flush()
                self.close_connection = True

            def log_message(self, *_args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.daemon_threads = True
        server.attempts = 0
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        stop_event = threading.Event()
        client = _PersistentHLSHTTPClient({}, stop_event, Mock())
        try:
            url = f"http://127.0.0.1:{server.server_port}/1071.ts"
            with patch("hls_engine.engine.random.uniform", return_value=1.0):
                with patch.object(stop_event, "wait", return_value=False):
                    with self.assertRaisesRegex(
                        HlsEngineNetworkError, "segment-network-retries-exhausted"
                    ):
                        client.request(url, limit=1024 * 1024, resource_kind="segment")
            metadata = client.get_last_response_metadata()
            self.assertEqual(metadata["content_length_bytes"], declared_length)
            self.assertTrue(metadata["content_length_header_present"])
            self.assertEqual(metadata["bytes_read"], len(body))
            self.assertEqual(metadata["body_length_matches_content_length"], False)
            self.assertTrue(metadata.get("body_read_error"))
            self.assertGreaterEqual(server.attempts, 2)
        finally:
            client.close()
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

    def test_transport_timeout_retries_same_resource_with_backoff(self):
        stop_event = threading.Event()
        client = _PersistentHLSHTTPClient({}, stop_event, Mock())
        url = "https://cdn.example/live/1.ts"
        client._request_once = Mock(side_effect=[
            socket.timeout("handshake operation timed out"),
            (b"complete-segment", url),
        ])
        with patch("hls_engine.engine.random.uniform", return_value=1.0):
            with patch.object(stop_event, "wait", return_value=False) as wait:
                payload, final_url = client.request(url, limit=1024, resource_kind="segment")
        self.assertEqual(payload, b"complete-segment")
        self.assertEqual(final_url, url)
        self.assertEqual(client._request_once.call_count, 2)
        wait.assert_called_once()
        client.pool_manager.clear = Mock()
        # A single failed host connection must not flush healthy pools for
        # unrelated CDN hosts; close() owns the final full pool cleanup.
        client.pool_manager.clear.assert_not_called()
        client.close()

    def test_pool_requires_certificate_and_hostname_verification_defaults(self):
        client = _PersistentHLSHTTPClient({}, threading.Event(), Mock())
        try:
            pool = client.pool_manager.connection_from_url("https://cdn.example/live/index.m3u8")
            self.assertEqual(pool.cert_reqs, ssl.CERT_REQUIRED)
            self.assertIsNone(pool.assert_hostname)
            self.assertTrue(pool.ca_certs)
            self.assertTrue(Path(pool.ca_certs).is_file())
        finally:
            client.close()

    def test_certificate_verification_failure_is_never_retried(self):
        stop_event = threading.Event()
        client = _PersistentHLSHTTPClient({}, stop_event, Mock())
        failure = ssl.SSLCertVerificationError("certificate verify failed")
        client._request_once = Mock(side_effect=failure)
        with self.assertRaises(ssl.SSLCertVerificationError):
            client.request(
                "https://cdn.example/live/index.m3u8",
                limit=1024,
                resource_kind="manifest",
            )
        client._request_once.assert_called_once()
        client.close()

    def test_custom_credentials_are_not_forwarded_to_a_different_host(self):
        context = {
            "cookie": "session=secret",
            "cookie_host": "origin.example",
            "origin": "https://origin.example",
            "referer": "https://origin.example/watch",
            "request_headers": {"X-Private-Header": "private"},
        }
        client = _PersistentHLSHTTPClient(context, threading.Event(), Mock())
        try:
            headers = client._headers_for_hop(
                "cdn.example",
                initial_host="origin.example",
                previous_host="origin.example",
                initial=False,
                cookie_allowed=False,
                origin_allowed=False,
                extras_allowed=False,
            )
            self.assertNotIn("Cookie", headers)
            self.assertNotIn("Origin", headers)
            self.assertNotIn("X-Private-Header", headers)
            self.assertEqual(headers.get("Referer"), "https://origin.example/watch")
        finally:
            client.close()


class SequenceGapRecoveryTests(unittest.TestCase):
    URL = "https://cdn.example/live/index.m3u8"

    @staticmethod
    def playlist(*sequences, endlist=False):
        segments = tuple(
            Segment(seq, f"https://cdn.example/live/{seq}.ts", 2.0)
            for seq in sequences
        )
        return MediaPlaylist(
            SequenceGapRecoveryTests.URL,
            2.0,
            sequences[0] if sequences else 0,
            segments,
            endlist,
        )

    def make_recorder(self, manifests):
        recorder = object.__new__(DedicatedHlsTsRecorder)
        recorder.stop_event = threading.Event()
        recorder.stop_event.wait = Mock(return_value=False)
        recorder.diagnostics = Mock()
        recorder.log = Mock()
        recorder.process = None
        recorder.manifest_url = self.URL
        recorder.last_sequence = 100
        recorder.sequence_cursor = 100
        recorder._gap_resume_payload = None
        recorder.sequence_gaps = []
        normalized = [(item, item.url) for item in manifests]
        recorder._manifest = Mock(side_effect=normalized)
        recorder._request = Mock(return_value=(ts_fixture(), self.URL))
        recorder._start_manifest_watcher = Mock()
        return recorder


    def test_unanchored_gap_does_not_resume_from_master_or_resolved_playlist(self):
        media_url = "https://cdn.example/live/variant_720p/index.m3u8"
        prior = MediaPlaylist(
            media_url, 2.0, 100,
            (Segment(100, "https://cdn.example/live/variant_720p/100.ts", 2.0),),
            False,
        )
        refreshed = MediaPlaylist(
            media_url, 2.0, 102,
            (
                Segment(102, "https://cdn.example/live/variant_720p/102.ts", 2.0),
                Segment(103, "https://cdn.example/live/variant_720p/103.ts", 2.0),
            ),
            False,
        )
        recorder = self.make_recorder([refreshed])
        # Resolving the same media playlist identity does not prove which epoch
        # the first visible sequence belongs to when a media sequence was lost.
        recorder.manifest_url = "https://origin.example/live/master.m3u8"
        with self.assertRaisesRegex(
            HlsEngineStreamIncomplete, "unanchored-window-without-overlap"
        ):
            recorder._recover_missing_segment(
                101, prior, {100: prior.segments[0]},
            )
        self.assertIsNone(recorder._gap_resume_payload)

    def test_background_watcher_history_is_not_used_without_current_manifest_advertisement(self):
        old = self.playlist(102, 103)
        fresh_segment = Segment(101, "https://cdn.example/live/101.ts?fresh=1", 2.0)
        fresh = MediaPlaylist(
            self.URL, 2.0, 100,
            (Segment(100, "https://cdn.example/live/100.ts", 2.0), fresh_segment,
             Segment(102, "https://cdn.example/live/102.ts", 2.0)),
            False,
        )
        recorder = self.make_recorder([fresh])
        recorder._manifest_watch_state = {
            "lock": threading.RLock(),
            "history": {101: fresh_segment, 102: Segment(102, "https://cdn.example/live/102.ts", 2.0)},
            "playlist": old,
        }
        segment, current = recorder._recover_missing_segment(
            101, self.playlist(102, 103),
            {100: Segment(100, "https://cdn.example/live/100.ts", 2.0)},
        )
        self.assertEqual(segment.uri, fresh_segment.uri)
        self.assertEqual(current.segments[1].uri, fresh_segment.uri)
        recorder._manifest.assert_called_once()

    def test_previous_manifest_uri_is_not_used_after_sequence_rolls_out(self):
        recorder = self.make_recorder([self.playlist(102, 103)])
        history = {101: Segment(101, "https://cdn.example/live/101.ts", 2.0)}
        segment, refreshed = recorder._recover_missing_segment(101, self.playlist(102, 103), history)
        self.assertIn(101, history)
        self.assertEqual(recorder._manifest.call_count, 1)
        self.assertEqual(segment.sequence, 102)
        self.assertEqual(refreshed.segments[0].sequence, 102)
        self.assertEqual(recorder._gap_resume_payload["sequence"], 102)
        self.assertEqual(recorder._gap_resume_payload["payload"], ts_fixture())
        self.assertEqual(recorder.sequence_gaps[-1]["missing_from_sequence"], 101)
        self.assertEqual(recorder.sequence_gaps[-1]["missing_through_sequence"], 101)

    def test_manifest_refresh_can_recover_a_not_yet_published_exact_sequence(self):
        recorder = self.make_recorder([self.playlist(100), self.playlist(100, 101, 102)])
        history = {100: Segment(100, "https://cdn.example/live/100.ts", 2.0)}
        segment, refreshed = recorder._recover_missing_segment(101, self.playlist(100), history)
        self.assertEqual(segment.sequence, 101)
        self.assertEqual(refreshed.segments[1].sequence, 101)
        self.assertIn(101, history)

    def test_expired_signed_segment_url_is_replaced_from_refreshed_manifest(self):
        old = Segment(101, "https://cdn.example/live/101-old.ts", 2.0)
        replacement = Segment(101, "https://cdn.example/live/101-new.ts?token=rotated", 2.0)
        next_segment = Segment(102, "https://cdn.example/live/102.ts?token=rotated", 2.0)
        refreshed = MediaPlaylist(self.URL, 2.0, 101, (replacement, next_segment), False)
        recorder = self.make_recorder([refreshed])
        history = {101: old}
        segment, playlist = recorder._recover_missing_segment(
            101, self.playlist(101), history,
            unavailable_uri=old.uri, unavailable_status=404,
        )
        self.assertEqual(segment.sequence, 101)
        self.assertEqual(segment.uri, replacement.uri)
        self.assertIn(102, history)
        self.assertEqual(playlist.segments[0].uri, replacement.uri)
        self.assertFalse(getattr(recorder, "_same_uri_404_retries", {}))

    def test_expired_tail_is_finalized_without_retrying_a_gone_410_uri(self):
        existing = Segment(101, "https://cdn.example/live/101.ts", 2.0)
        same_playlist = self.playlist(101)
        recorder = self.make_recorder([same_playlist])
        history = {101: existing}
        segment, refreshed = recorder._recover_missing_segment(
            101, same_playlist, history, unavailable_uri=existing.uri,
            unavailable_status=410, allow_missing_tail=True,
        )
        self.assertIsNone(segment)
        self.assertEqual(refreshed.segments[0].sequence, 101)
        recorder.stop_event.wait.assert_not_called()

    def test_stop_during_gap_refresh_returns_without_marking_gap_unrecoverable(self):
        recorder = self.make_recorder([])
        recorder.stop_event.set()
        history = {101: Segment(101, "https://cdn.example/live/101.ts", 2.0)}
        segment, refreshed = recorder._recover_missing_segment(
            101, self.playlist(101), history,
            unavailable_uri="https://cdn.example/live/101.ts", unavailable_status=404,
        )
        self.assertIsNone(segment)
        recorder._manifest.assert_not_called()

    def test_expired_internal_sequence_without_epoch_anchor_fails_closed(self):
        recorder = self.make_recorder([self.playlist(102, 103)])
        history = {100: Segment(100, "https://cdn.example/live/100.ts", 2.0)}
        with self.assertRaisesRegex(
            HlsEngineStreamIncomplete, "unanchored-window-without-overlap"
        ):
            recorder._recover_missing_segment(101, self.playlist(102, 103), history)
        self.assertNotIn(101, history)
        self.assertNotIn(102, history)
        self.assertNotIn(103, history)
        self.assertIsNone(recorder._gap_resume_payload)
        self.assertFalse(any(
            call.args and call.args[0] == "sequence-gap-continuation-authorized"
            for call in recorder.diagnostics.write_event.call_args_list
        ))

    def test_404_same_uri_retry_can_succeed_without_skipping_sequence(self):
        current = self.playlist(101, 102)
        recorder = self.make_recorder([current])
        failed_uri = current.segments[0].uri
        recorder._request = Mock(side_effect=[
            HTTPError(failed_uri, 404, "Not Found", {}, None),
            (b"recovered-segment-101", failed_uri),
        ])
        history = {100: Segment(100, "https://cdn.example/live/100.ts", 2.0),
                   101: current.segments[0], 102: current.segments[1]}
        with self.assertRaises(HTTPError):
            recorder._request(failed_uri, limit=1024, resource_kind="segment")
        segment, refreshed = recorder._recover_missing_segment(
            101, current, history, unavailable_uri=failed_uri, unavailable_status=404,
        )
        payload, final_url = recorder._request(segment.uri, limit=1024, resource_kind="segment")
        self.assertEqual(segment.sequence, 101)
        self.assertEqual(payload, b"recovered-segment-101")
        self.assertEqual(final_url, failed_uri)
        self.assertEqual(refreshed.segments[0].sequence, 101)
        self.assertEqual(recorder.stop_event.wait.call_args.args[0], 0.45)

    def test_same_uri_404_retry_budget_is_bounded_for_internal_gap(self):
        current = self.playlist(101, 102)
        recorder = self.make_recorder([current] * (HLS_SAME_URI_404_MAX_RETRIES + 1))
        history = {100: Segment(100, "https://cdn.example/live/100.ts", 2.0),
                   101: current.segments[0], 102: current.segments[1]}
        original_deadline = None
        for _ in range(HLS_SAME_URI_404_MAX_RETRIES):
            segment, _ = recorder._recover_missing_segment(
                101, current, history, unavailable_uri=current.segments[0].uri, unavailable_status=404,
            )
            self.assertEqual(segment.uri, current.segments[0].uri)
            retry_state = recorder._same_uri_404_retries[101]
            if original_deadline is None:
                original_deadline = retry_state["recovery_deadline"]
                self.assertAlmostEqual(
                    original_deadline - retry_state["started_at"],
                    8.0,
                    places=3,
                )
            self.assertEqual(retry_state["recovery_deadline"], original_deadline)
        segment, _ = recorder._recover_missing_segment(
            101, current, history, unavailable_uri=current.segments[0].uri, unavailable_status=404,
        )
        self.assertEqual(segment.sequence, 102)
        self.assertEqual(recorder._gap_resume_payload["sequence"], 102)
        self.assertEqual(recorder._manifest.call_count, HLS_SAME_URI_404_MAX_RETRIES + 1)
        self.assertEqual(recorder.stop_event.wait.call_count, HLS_SAME_URI_404_MAX_RETRIES)
        self.assertLessEqual(sum(call.args[0] for call in recorder.stop_event.wait.call_args_list), 8.0)

    def test_same_uri_404_tail_finalizes_only_after_bounded_retries(self):
        current = self.playlist(101)
        recorder = self.make_recorder([current] * (HLS_SAME_URI_404_MAX_RETRIES + 1))
        history = {101: current.segments[0]}
        for _ in range(HLS_SAME_URI_404_MAX_RETRIES):
            segment, _ = recorder._recover_missing_segment(
                101, current, history, unavailable_uri=current.segments[0].uri,
                unavailable_status=404, allow_missing_tail=True,
            )
            self.assertIsNotNone(segment)
        segment, _ = recorder._recover_missing_segment(
            101, current, history, unavailable_uri=current.segments[0].uri,
            unavailable_status=404, allow_missing_tail=True,
        )
        # Exhausting the two immediate retries is not a broadcast-end signal.
        # The exact advertised sequence remains pending for bounded delayed retry.
        self.assertIsNotNone(segment)
        self.assertEqual(segment.sequence, 101)
        self.assertEqual(recorder.stop_event.wait.call_count, HLS_SAME_URI_404_MAX_RETRIES + 1)

    def test_endlist_gap_with_unanchored_epoch_fails_closed_without_authorizing_continuation(self):
        recorder = self.make_recorder([self.playlist(102, 103, endlist=True)])
        history = {100: Segment(100, "https://cdn.example/live/100.ts", 2.0)}
        with self.assertRaisesRegex(
            HlsEngineStreamIncomplete, "unanchored-window-without-overlap"
        ):
            recorder._recover_missing_segment(101, self.playlist(102, 103), history)
        gap_events = [
            call.args for call in recorder.diagnostics.write_event.call_args_list
            if call.args and call.args[0] == "sequence-gap-continuation-authorized"
        ]
        self.assertFalse(gap_events)
        self.assertNotIn(102, history)

    def test_410_same_uri_is_not_retried_for_internal_gap(self):
        current = self.playlist(101, 102)
        recorder = self.make_recorder([current])
        history = {100: Segment(100, "https://cdn.example/live/100.ts", 2.0),
                   101: current.segments[0], 102: current.segments[1]}
        segment, _ = recorder._recover_missing_segment(
            101, current, history, unavailable_uri=current.segments[0].uri, unavailable_status=410,
        )
        self.assertEqual(segment.sequence, 102)
        self.assertEqual(recorder._gap_resume_payload["sequence"], 102)
        self.assertEqual(recorder._manifest.call_count, 1)
        recorder.stop_event.wait.assert_not_called()

    def test_stale_history_does_not_authorize_unanchored_epoch_resume(self):
        current = self.playlist(104, 105)
        recorder = self.make_recorder([current])
        history = {101: Segment(101, "https://cdn.example/live/101.ts", 2.0)}
        with self.assertRaisesRegex(
            HlsEngineStreamIncomplete, "unanchored-window-without-overlap"
        ):
            recorder._recover_missing_segment(101, current, history)
        self.assertIsNone(recorder._gap_resume_payload)
        gap_events = [
            call.args for call in recorder.diagnostics.write_event.call_args_list
            if call.args and call.args[0] == "sequence-gap-continuation-authorized"
        ]
        self.assertFalse(gap_events)

    def test_segment_rejected_exception_exposes_exact_retry_sequence(self):
        rejected = HlsEngineSegmentRejected(1740, "invalid-ts-size-or-packet-alignment")
        self.assertEqual(rejected.sequence, 1740)
        self.assertIn("1740", str(rejected))

    def test_sequence_gap_exception_exposes_expected_sequence_for_ram_recovery(self):
        gap = HlsEngineSequenceGap(2009, 2029, unavailable_uri="https://cdn.example/2009.ts")
        self.assertEqual(gap.sequence, 2009)
        self.assertEqual(gap.expected_sequence, 2009)
        self.assertEqual(gap.latest_sequence, 2029)




class AppIncompleteRecordingPolicyTests(unittest.TestCase):
    def test_unrecoverable_hls_gap_preserves_partial_without_ffmpeg_fallback(self):
        app_path = Path(__file__).resolve().parents[2] / "app.py"
        app = app_path.read_text(encoding="utf-8")
        self.assertIn("HlsEngineStreamIncomplete", app)
        self.assertIn("except HlsEngineStreamIncomplete as _v205_exc:", app)
        self.assertIn("elif _v205_preserve_incomplete or _v206_no_ffmpeg_fallback:", app)
        self.assertIn("_hls_incomplete", app)
        self.assertIn(".partial.mp4", app)
        self.assertIn('ffmpeg_fallback=False; sequence_skip=False', app)
        self.assertIn("_v206_no_ffmpeg_fallback = True", app)
        self.assertIn("_v205_preserve_incomplete or _v206_no_ffmpeg_fallback", app)
        self.assertIn('"fallback=disabled; output=fragmented-mp4; reencode=False"', app)




class RecoveryBudgetAndRedactionTests(unittest.TestCase):
    def test_manifest_success_does_not_reset_segment_failure_budget(self):
        recorder = object.__new__(DedicatedHlsTsRecorder)
        recorder.stop_event = threading.Event()
        recorder.stop_event.wait = Mock(return_value=False)
        recorder.diagnostics = Mock()
        recorder.log = Mock()
        recorder.process = None
        recorder.output_handle = Mock()
        recorder.last_sequence = 500
        error = HlsEngineNetworkError("segment-network-retries-exhausted")
        with patch("hls_engine.engine.random.uniform", return_value=1.0):
            recorder._wait_for_network_recovery(error, phase="segment-download")
            recorder._reset_network_recovery("manifest-refresh")
            recorder._wait_for_network_recovery(error, phase="segment-download")
        self.assertEqual(recorder._network_recovery_state["segment-download"]["attempts"], 2)
        self.assertNotIn("manifest-refresh", recorder._network_recovery_state)

    def test_manifest_http_error_query_is_redacted(self):
        secret_url = "https://cdn.example/live/index.m3u8?token=SECRET&signature=PRIVATE"
        exc = HTTPError(secret_url, 403, "Forbidden", {}, None)
        summary = safe_hls_error_summary(exc)
        self.assertNotIn("SECRET", summary)
        self.assertNotIn("PRIVATE", summary)
        self.assertIn("<redacted>", summary)

    def test_urllib3_relative_request_target_query_is_redacted(self):
        summary = safe_hls_error_summary(
            RuntimeError("MaxRetryError: url: /live/segment.ts?token=SECRET&sig=PRIVATE")
        )
        self.assertNotIn("SECRET", summary)
        self.assertNotIn("PRIVATE", summary)
        self.assertIn("<redacted>", summary)


class FragmentedMp4StructureTests(unittest.TestCase):
    @staticmethod
    def box(kind: bytes, payload: bytes = b"") -> bytes:
        return (8 + len(payload)).to_bytes(4, "big") + kind + payload

    def test_valid_fragmented_mp4_structure(self):
        data = b"".join([
            self.box(b"ftyp", b"isom"), self.box(b"moov", b"init"),
            self.box(b"moof", b"fragment"), self.box(b"mdat", b"payload"),
            self.box(b"moof", b"fragment2"), self.box(b"mdat", b"payload2"),
        ])
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "valid.mp4"
            path.write_bytes(data)
            ok, reason = verify_fragmented_mp4_structure(path, min_fragments=2)
        self.assertTrue(ok, reason)
        self.assertIn("fragments=2", reason)

    def test_truncated_media_box_is_rejected(self):
        data = self.box(b"ftyp", b"isom") + self.box(b"moov", b"init")
        data += (100).to_bytes(4, "big") + b"moof" + b"tiny"
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "truncated.mp4"
            path.write_bytes(data)
            ok, reason = verify_fragmented_mp4_structure(path)
        self.assertFalse(ok)
        self.assertIn("box-exceeds-file", reason)

    def test_non_fragmented_mp4_is_rejected(self):
        data = self.box(b"ftyp") + self.box(b"moov") + self.box(b"mdat")
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "not-fragmented.mp4"
            path.write_bytes(data)
            ok, reason = verify_fragmented_mp4_structure(path)
        self.assertFalse(ok)
        self.assertIn("moof", reason)



class ManifestWatchHistoryTests(unittest.TestCase):
    URL = "https://cdn.example/live/index.m3u8"

    def test_background_manifest_history_restores_sequence_missed_by_foreground_poll(self):
        recorder = object.__new__(DedicatedHlsTsRecorder)
        first = Segment(100, "https://cdn.example/live/100.ts", 2.0)
        watched = SequenceGapRecoveryTests.playlist(100, 101, 102, 103, 104, 105)
        recorder._manifest_watch_state = {
            "lock": threading.RLock(),
            "history": {item.sequence: item for item in watched.segments},
            "playlist": watched,
        }
        history = {100: first, 106: Segment(106, "https://cdn.example/live/106.ts", 2.0)}
        latest = recorder._merge_manifest_watch_history(history)
        self.assertIsNotNone(latest)
        self.assertEqual(history[101].uri, "https://cdn.example/live/101.ts")
        self.assertEqual(history[105].sequence, 105)
        self.assertEqual(latest.segments[-1].sequence, 105)

    def test_manifest_watch_history_is_bounded_to_recent_segments(self):
        recorder = object.__new__(DedicatedHlsTsRecorder)
        playlist = SequenceGapRecoveryTests.playlist(*range(1, HLS_GAP_HISTORY_SEGMENTS + 40))
        recorder._manifest_watch_state = {
            "lock": threading.RLock(),
            "history": {item.sequence: item for item in playlist.segments},
            "playlist": playlist,
        }
        history = {}
        recorder._merge_manifest_watch_history(history)
        self.assertEqual(len(history), HLS_GAP_HISTORY_SEGMENTS)
        self.assertEqual(min(history), 40)
        self.assertEqual(max(history), HLS_GAP_HISTORY_SEGMENTS + 39)

    def test_manifest_watch_poll_interval_is_bounded_by_target_duration(self):
        self.assertGreaterEqual(HLS_MANIFEST_WATCH_MIN_INTERVAL_SECONDS, 0.5)
        self.assertLessEqual(HLS_MANIFEST_WATCH_MAX_INTERVAL_SECONDS, 1.5)
        self.assertEqual(HLS_GAP_MANIFEST_REFRESH_ATTEMPTS, 3)


class FailedKeepAliveRecoveryTests(unittest.TestCase):
    def test_retryable_transport_failure_discards_only_the_failed_host_pool(self):
        client = _PersistentHLSHTTPClient({}, threading.Event(), Mock())
        try:
            url = "https://cdn.example/live/index.m3u8"
            pool = client.pool_manager.connection_from_url(url)
            close = Mock(wraps=pool.close)
            pool.close = close
            self.assertTrue(client._discard_failed_pool(pool, url))
            close.assert_called_once()
            replacement = client.pool_manager.connection_from_url(url)
            self.assertIsNot(pool, replacement, "PoolManager returned the closed pool after recovery")
            self.assertIsNone(pool.pool, "Discarded urllib3 pool was not closed")
            other = client.pool_manager.connection_from_url("https://other.example/live/index.m3u8")
            self.assertIsNot(replacement, other)
        finally:
            client.close()




def _fragment_track_rows_for_test(path):
    data = Path(path).read_bytes()
    rows = []
    for moof in (box for box in _bmff_boxes(data) if box[0] == "moof"):
        traf = next(box for box in _bmff_children(data, moof) if box[0] == "traf")
        children = _bmff_children(data, traf)
        tfhd = next(box for box in children if box[0] == "tfhd")
        tfdt = next(box for box in children if box[0] == "tfdt")
        rows.append({
            "track_id": _bmff_read_tfhd(data, tfhd)["track_id"],
            "decode_time": _bmff_read_tfdt(data, tfdt),
        })
    return rows


class CompatibleFmp4EpochMergeTests(unittest.TestCase):
    @staticmethod
    def box(kind, payload=b""):
        return struct.pack(">I4s", 8 + len(payload), kind.encode("ascii")) + payload

    @classmethod
    def init_segment(cls, avcc_profile=b"\x64\x00\x1f", width=640, height=360, track_id=1):
        tkhd = bytearray(84)
        tkhd[0] = 0
        struct.pack_into(">I", tkhd, 12, int(track_id))
        struct.pack_into(">I", tkhd, 76, width << 16)
        struct.pack_into(">I", tkhd, 80, height << 16)
        mdhd = bytearray(20)
        struct.pack_into(">I", mdhd, 12, 1000)
        hdlr = b"\x00\x00\x00\x00" + b"\x00\x00\x00\x00" + b"vide" + b"\x00" * 12
        fixed_sample_entry = bytearray(78)
        struct.pack_into(">H", fixed_sample_entry, 6, 1)
        struct.pack_into(">H", fixed_sample_entry, 24, width)
        struct.pack_into(">H", fixed_sample_entry, 26, height)
        avcc = cls.box("avcC", b"\x01" + avcc_profile + b"\xff\xe1\x00\x00\x01\x00")
        sample_entry = cls.box("avc1", bytes(fixed_sample_entry) + avcc)
        stsd = cls.box("stsd", b"\x00\x00\x00\x00" + struct.pack(">I", 1) + sample_entry)
        stbl = cls.box("stbl", stsd)
        minf = cls.box("minf", stbl)
        mdia = cls.box("mdia", cls.box("mdhd", mdhd) + cls.box("hdlr", hdlr) + minf)
        trak = cls.box("trak", cls.box("tkhd", tkhd) + mdia)
        trex_payload = (
            b"\x00\x00\x00\x00" + struct.pack(">IIIII", int(track_id), 1, 1000, 0, 0)
        )
        mvex = cls.box("mvex", cls.box("trex", trex_payload))
        return cls.box("ftyp", b"isom\x00\x00\x02\x00isomiso6") + cls.box("moov", trak + mvex)

    @classmethod
    def fragment(cls, decode_time, sequence_number=1, *, default_base_is_moof=True, track_id=1):
        mfhd = cls.box("mfhd", b"\x00\x00\x00\x00" + struct.pack(">I", sequence_number))
        # mux.js 7.1.1 emits one traf per moof with the implicit first-traf
        # base (moof start); allow both source and normalized representations.
        tfhd_flags = 0x000008 | (0x020000 if default_base_is_moof else 0)
        tfhd_payload = (
            b"\x00" + tfhd_flags.to_bytes(3, "big")
            + struct.pack(">II", int(track_id), 1000)
        )
        tfhd = cls.box("tfhd", tfhd_payload)
        tfdt = cls.box("tfdt", b"\x00\x00\x00\x00" + struct.pack(">I", decode_time))
        trun_payload = b"\x00\x00\x00\x01" + struct.pack(">Ii", 1, 0)
        trun = cls.box("trun", trun_payload)
        traf = cls.box("traf", tfhd + tfdt + trun)
        moof = cls.box("moof", mfhd + traf)
        # The data offset is relative to the beginning of this moof.
        offset = len(moof) + 8
        trun_payload = b"\x00\x00\x00\x01" + struct.pack(">Ii", 1, offset)
        trun = cls.box("trun", trun_payload)
        traf = cls.box("traf", tfhd + tfdt + trun)
        moof = cls.box("moof", mfhd + traf)
        return moof + cls.box("mdat", b"sample-bytes")

    @classmethod
    def part(
        cls, folder, name, avcc_profile, decode_time, width=640, height=360,
        *, default_base_is_moof=True, track_id=1,
    ):
        path = Path(folder) / name
        path.write_bytes(
            cls.init_segment(avcc_profile, width=width, height=height, track_id=track_id)
            + cls.fragment(
                decode_time, default_base_is_moof=default_base_is_moof, track_id=track_id
            )
        )
        return path

    def merger(self, parts, output):
        return merge_compatible_fragmented_mp4_epochs(
            parts,
            output,
            verify_structure=lambda path, min_fragments=1: (path.is_file(), "synthetic-fixture"),
            preserve_source_parts=True,
        )

    def test_sps_change_uses_second_stsd_entry_without_changing_tfdt_or_payload(self):
        with tempfile.TemporaryDirectory() as folder:
            first = self.part(folder, "epoch-1.mp4", b"\x64\x00\x1f", 0)
            second = self.part(folder, "epoch-2.mp4", b"\x42\x00\x1e", 1000)
            original_second = second.read_bytes()
            output = Path(folder) / "joined.mp4"

            result = self.merger([first, second], output)

            self.assertTrue(result["success"], result)
            self.assertTrue(result["compatible"])
            self.assertTrue(first.is_file())
            self.assertTrue(second.is_file())
            data = output.read_bytes()
            top = list(_bmff_boxes(data))
            moov = next(box for box in top if box[0] == "moov")
            trak = next(box for box in _bmff_children(data, moov) if box[0] == "trak")
            mdia = _bmff_child(data, trak, "mdia")
            minf = _bmff_child(data, mdia, "minf")
            stbl = _bmff_child(data, minf, "stbl")
            stsd = _bmff_child(data, stbl, "stsd")
            stsd_payload = _bmff_payload(data, stsd)
            self.assertEqual(_bmff_u32(stsd_payload, 4), 2)

            moofs = [box for box in top if box[0] == "moof"]
            self.assertEqual(len(moofs), 2)
            tfdt_values = []
            mfhd_sequences = []
            for moof in moofs:
                moof_children = _bmff_children(data, moof)
                mfhd = next(box for box in moof_children if box[0] == "mfhd")
                mfhd_sequences.append(int.from_bytes(_bmff_payload(data, mfhd)[4:8], "big"))
                traf = next(box for box in moof_children if box[0] == "traf")
                children = _bmff_children(data, traf)
                tfhd = next(box for box in children if box[0] == "tfhd")
                tfdt = next(box for box in children if box[0] == "tfdt")
                tfdt_values.append(_bmff_read_tfdt(data, tfdt))
            self.assertEqual(mfhd_sequences, [1, 2])
            second_moof = moofs[1]
            second_traf = next(box for box in _bmff_children(data, second_moof) if box[0] == "traf")
            second_tfhd = next(box for box in _bmff_children(data, second_traf) if box[0] == "tfhd")
            self.assertEqual(_bmff_read_tfhd(data, second_tfhd)["description_index"], 2)
            self.assertEqual(tfdt_values, [0, 1000])
            second_mdat = top[top.index(second_moof) + 1]
            second_trun = next(box for box in _bmff_children(data, second_traf) if box[0] == "trun")
            trun_payload = _bmff_payload(data, second_trun)
            self.assertEqual(_bmff_i32_for_test(trun_payload, 8), second_moof[2] + 8)
            self.assertEqual(data[second_mdat[1] + 8:second_mdat[4]], b"sample-bytes")
            self.assertEqual(original_second[-len(b"sample-bytes"):], b"sample-bytes")

    def test_single_traf_implicit_moof_base_is_normalized_without_changing_media(self):
        with tempfile.TemporaryDirectory() as folder:
            first = self.part(
                folder, "epoch-1.mp4", b"\x64\x00\x1f", 0,
                default_base_is_moof=False,
            )
            second = self.part(
                folder, "epoch-2.mp4", b"\x42\x00\x1e", 1000,
                default_base_is_moof=False,
            )
            source_bytes = [first.read_bytes(), second.read_bytes()]
            source_mdat_payloads = []
            for raw in source_bytes:
                mdat = next(box for box in _bmff_boxes(raw) if box[0] == "mdat")
                source_mdat_payloads.append(_bmff_payload(raw, mdat))
            output = Path(folder) / "implicit-base-joined.mp4"

            result = self.merger([first, second], output)

            self.assertTrue(result["success"], result)
            self.assertTrue(result["compatible"])
            self.assertTrue(first.is_file())
            self.assertTrue(second.is_file())
            data = output.read_bytes()
            top = list(_bmff_boxes(data))
            moofs = [box for box in top if box[0] == "moof"]
            mdats = [box for box in top if box[0] == "mdat"]
            self.assertEqual(len(moofs), 2)
            self.assertEqual(len(mdats), 2)
            tfdt_values = []
            for moof in moofs:
                children = _bmff_children(data, moof)
                trafs = [box for box in children if box[0] == "traf"]
                self.assertEqual(len(trafs), 1, "implicit moof base is only accepted for one-traf moofs")
                traf_children = _bmff_children(data, trafs[0])
                tfhd = next(box for box in traf_children if box[0] == "tfhd")
                tfdt = next(box for box in traf_children if box[0] == "tfdt")
                tfhd_info = _bmff_read_tfhd(data, tfhd)
                self.assertIsNone(tfhd_info["base_offset"])
                self.assertTrue(tfhd_info["flags"] & 0x020000)
                tfdt_values.append(_bmff_read_tfdt(data, tfdt))
                trun = next(box for box in traf_children if box[0] == "trun")
                trun_payload = _bmff_payload(data, trun)
                self.assertEqual(
                    _bmff_i32_for_test(trun_payload, 8),
                    moof[2] + 8,
                    "trun data_offset must remain relative to the explicit moof base",
                )
            self.assertEqual(tfdt_values, [0, 1000])
            self.assertEqual(
                [_bmff_payload(data, box) for box in mdats],
                source_mdat_payloads,
                "mdat sample bytes changed during implicit-base normalization",
            )

    def test_multi_traf_implicit_base_is_rejected_and_preserves_source(self):
        with tempfile.TemporaryDirectory() as folder:
            source = self.part(
                folder, "epoch-multi-traf.mp4", b"\x64\x00\x1f", 0,
                default_base_is_moof=False,
            )
            original = source.read_bytes()
            top = list(_bmff_boxes(original))
            ftyp = next(box for box in top if box[0] == "ftyp")
            moov = next(box for box in top if box[0] == "moov")
            moof = next(box for box in top if box[0] == "moof")
            mdat = next(box for box in top if box[0] == "mdat")
            children = _bmff_children(original, moof)
            mfhd = next(box for box in children if box[0] == "mfhd")
            traf = next(box for box in children if box[0] == "traf")
            # Rebuild the moof with complete child boxes, including each
            # child's size/type header (payload-only concatenation is malformed).
            multi_traf_moof = self.box(
                "moof",
                original[mfhd[1]:mfhd[4]]
                + original[traf[1]:traf[4]]
                + original[traf[1]:traf[4]],
            )
            multi_traf = (
                self.box("ftyp", _bmff_payload(original, ftyp))
                + self.box("moov", _bmff_payload(original, moov))
                + multi_traf_moof
                + self.box("mdat", _bmff_payload(original, mdat))
            )
            source.write_bytes(multi_traf)
            preserved = source.read_bytes()
            output = Path(folder) / "must-not-merge.mp4"

            result = self.merger([source, source], output)

            self.assertFalse(result["success"], result)
            self.assertIn("implicit-tfhd-base-requires-single-traf-per-moof", result["reason"])
            self.assertTrue(source.is_file())
            self.assertEqual(source.read_bytes(), preserved)
            self.assertFalse(output.exists())

    def test_resolution_change_same_display_aspect_ratio_uses_multiple_sample_descriptions(self):
        with tempfile.TemporaryDirectory() as folder:
            first = self.part(folder, "epoch-1.mp4", b"\x64\x00\x1f", 0, width=640, height=360)
            second = self.part(folder, "epoch-2.mp4", b"\x42\x00\x1e", 1000, width=1280, height=720)
            before = (first.read_bytes(), second.read_bytes())
            output = Path(folder) / "joined.mp4"

            result = self.merger([first, second], output)

            self.assertTrue(result["success"], result)
            self.assertTrue(first.is_file())
            self.assertTrue(second.is_file())
            data = output.read_bytes()
            top = list(_bmff_boxes(data))
            moov = next(box for box in top if box[0] == "moov")
            trak = next(box for box in _bmff_children(data, moov) if box[0] == "trak")
            mdia = _bmff_child(data, trak, "mdia")
            minf = _bmff_child(data, mdia, "minf")
            stbl = _bmff_child(data, minf, "stbl")
            stsd = _bmff_child(data, stbl, "stsd")
            entries = list(_bmff_boxes(data, stsd[1] + stsd[3] + 8, stsd[4]))
            self.assertEqual(len(entries), 2)
            dimensions = []
            for entry in entries:
                payload = data[entry[1] + entry[3]:entry[4]]
                dimensions.append((
                    int.from_bytes(payload[24:26], "big"),
                    int.from_bytes(payload[26:28], "big"),
                ))
            self.assertEqual(dimensions, [(640, 360), (1280, 720)])
            tkhd = _bmff_child(data, trak, "tkhd")
            tkhd_payload = _bmff_payload(data, tkhd)
            self.assertEqual(_bmff_u32(tkhd_payload, 76), 1280 << 16)
            self.assertEqual(_bmff_u32(tkhd_payload, 80), 720 << 16)
            moofs = [box for box in top if box[0] == "moof"]
            self.assertEqual(len(moofs), 2)
            second_traf = next(box for box in _bmff_children(data, moofs[1]) if box[0] == "traf")
            second_tfhd = next(box for box in _bmff_children(data, second_traf) if box[0] == "tfhd")
            self.assertEqual(_bmff_read_tfhd(data, second_tfhd)["description_index"], 2)
            self.assertEqual(first.read_bytes(), before[0])
            self.assertEqual(second.read_bytes(), before[1])

    def test_pid_derived_track_id_changes_map_to_one_logical_video_track(self):
        with tempfile.TemporaryDirectory() as folder:
            first = self.part(
                folder, "epoch-1.mp4", b"\x64\x00\x1f", 0,
                width=640, height=360, track_id=1,
            )
            second = self.part(
                folder, "epoch-2.mp4", b"\x42\x00\x1e", 1000,
                width=1280, height=720, track_id=0x102,
            )
            third = self.part(
                folder, "epoch-3.mp4", b"\x64\x00\x1f", 2000,
                width=640, height=360, track_id=0x152,
            )
            before = [part.read_bytes() for part in (first, second, third)]
            output = Path(folder) / "pid-remapped-one-track.mp4"

            result = self.merger([first, second, third], output)

            self.assertTrue(result["success"], result)
            self.assertTrue(result["compatible"])
            self.assertEqual(
                [part.read_bytes() for part in (first, second, third)], before,
                "source Epoch fMP4 parts must remain byte-identical",
            )
            data = output.read_bytes()
            top = list(_bmff_boxes(data))
            moov = next(box for box in top if box[0] == "moov")
            trak = next(box for box in _bmff_children(data, moov) if box[0] == "trak")
            tkhd = _bmff_child(data, trak, "tkhd")
            tkhd_payload = _bmff_payload(data, tkhd)
            canonical_track_id = _bmff_u32(tkhd_payload, 12)
            self.assertEqual(canonical_track_id, 1)
            rows = []
            for moof in (box for box in top if box[0] == "moof"):
                traf = next(box for box in _bmff_children(data, moof) if box[0] == "traf")
                tfhd = next(box for box in _bmff_children(data, traf) if box[0] == "tfhd")
                rows.append(_bmff_read_tfhd(data, tfhd))
            self.assertEqual([row["track_id"] for row in rows], [1, 1, 1])
            self.assertEqual(
                [row["description_index"] or 1 for row in rows], [1, 2, 1]
            )
            self.assertEqual(
                [row["decode_time"] for row in _fragment_track_rows_for_test(output)],
                [0, 1000, 2000],
            )

    def test_display_aspect_ratio_change_is_incompatible_and_preserves_every_source(self):
        with tempfile.TemporaryDirectory() as folder:
            first = self.part(folder, "epoch-1.mp4", b"\x64\x00\x1f", 0, width=640, height=360)
            second = self.part(folder, "epoch-2.mp4", b"\x42\x00\x1e", 1000, width=1280, height=800)
            before = (first.read_bytes(), second.read_bytes())
            output = Path(folder) / "joined.mp4"

            result = self.merger([first, second], output)

            self.assertFalse(result["success"])
            self.assertFalse(result["compatible"])
            self.assertIn("display-aspect-ratio-changed", result["reason"])
            self.assertFalse(output.exists())
            self.assertEqual(first.read_bytes(), before[0])
            self.assertEqual(second.read_bytes(), before[1])

    def test_decode_time_overlap_is_rejected_and_forward_gap_is_preserved(self):
        with tempfile.TemporaryDirectory() as folder:
            first = self.part(folder, "epoch-1.mp4", b"\x64\x00\x1f", 0)
            overlap = self.part(folder, "overlap.mp4", b"\x42\x00\x1e", 900)
            rejected = self.merger([first, overlap], Path(folder) / "overlap-joined.mp4")
            self.assertFalse(rejected["success"])
            self.assertFalse(rejected["compatible"])
            self.assertIn("partial-decode-time-overlap", rejected["reason"])
            self.assertTrue(first.is_file())
            self.assertTrue(overlap.is_file())

        with tempfile.TemporaryDirectory() as folder:
            first = self.part(folder, "epoch-1.mp4", b"\x64\x00\x1f", 0)
            gap = self.part(folder, "gap.mp4", b"\x42\x00\x1e", 1500)
            output = Path(folder) / "gap-joined.mp4"
            merged = self.merger([first, gap], output)
            self.assertTrue(merged["success"], merged)
            data = output.read_bytes()
            top = list(_bmff_boxes(data))
            moofs = [box for box in top if box[0] == "moof"]
            second_traf = next(box for box in _bmff_children(data, moofs[1]) if box[0] == "traf")
            second_tfdt = next(box for box in _bmff_children(data, second_traf) if box[0] == "tfdt")
            self.assertEqual(_bmff_read_tfdt(data, second_tfdt), 1500)

    def test_exact_duplicate_fragment_is_not_silently_dropped(self):
        with tempfile.TemporaryDirectory() as folder:
            first = self.part(folder, "epoch-1.mp4", b"\x64\x00\x1f", 0)
            second = Path(folder) / "duplicate.mp4"
            second.write_bytes(first.read_bytes())
            before = (first.read_bytes(), second.read_bytes())
            output = Path(folder) / "duplicate-joined.mp4"

            result = self.merger([first, second], output)

            self.assertFalse(result["success"])
            self.assertFalse(result["compatible"])
            self.assertIn("exact-duplicate-fragment-source-preserved", result["reason"])
            self.assertFalse(output.exists())
            self.assertEqual(first.read_bytes(), before[0])
            self.assertEqual(second.read_bytes(), before[1])


def _bmff_i32_for_test(payload, offset):
    return struct.unpack_from(">i", payload, offset)[0]



if __name__ == "__main__":
    unittest.main(verbosity=2)
# V199 release source integration complete
