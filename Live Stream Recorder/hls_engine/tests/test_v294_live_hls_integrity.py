from __future__ import annotations

import threading
import unittest
from fractions import Fraction
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import sys

TEST_DIR = Path(__file__).resolve().parent
LSR_ROOT = TEST_DIR.parents[1]
sys.path.insert(0, str(LSR_ROOT))

from hls_engine import (
    DedicatedHlsTsRecorder,
    HlsEngineStreamIncomplete,
    MediaPlaylist,
    Segment,
    SingleFmp4OutputWriter,
    SingleMp4WriteError,
    parse_media_playlist,
)
from hls_engine.engine import _PersistentHLSHTTPClient
from hls_engine.final_verify import summarize_framemd5_lines


def make_playlist(
    media_sequence: int,
    *,
    discontinuity_sequence: int | None = None,
    count: int = 2,
    discontinuities_before: tuple[int, ...] = (),
) -> MediaPlaylist:
    lines = [
        "#EXTM3U",
        "#EXT-X-VERSION:3",
        "#EXT-X-TARGETDURATION:2",
        f"#EXT-X-MEDIA-SEQUENCE:{media_sequence}",
    ]
    if discontinuity_sequence is not None:
        lines.append(f"#EXT-X-DISCONTINUITY-SEQUENCE:{discontinuity_sequence}")
    for sequence in range(media_sequence, media_sequence + count):
        if sequence in discontinuities_before:
            lines.append("#EXT-X-DISCONTINUITY")
        lines.extend(("#EXTINF:2.0,", f"{sequence}.ts"))
    return parse_media_playlist(
        "http://127.0.0.1/live/index.m3u8",
        "\n".join(lines) + "\n",
    )


class ManifestEpochMappingTests(unittest.TestCase):
    def test_sliding_window_overlap_uses_one_consistent_epoch_offset(self):
        history = {
            100: Segment(100, "100.ts", 2.0, False, 7),
            101: Segment(101, "101.ts", 2.0, True, 8),
        }
        playlist = make_playlist(
            101, count=2, discontinuities_before=(102,)
        )
        DedicatedHlsTsRecorder._remember_playlist_segments(history, playlist)
        self.assertEqual(history[101].discontinuity_sequence, 8)
        self.assertEqual(history[102].discontinuity_sequence, 9)
        self.assertEqual(history[102].discontinuity_sequence, 9)

    def test_inconsistent_overlap_fails_closed(self):
        history = {
            100: Segment(100, "100.ts", 2.0, False, 7),
            101: Segment(101, "101.ts", 2.0, False, 8),
        }
        playlist = make_playlist(100, count=2)
        with self.assertRaisesRegex(HlsEngineStreamIncomplete, "overlap-conflict"):
            DedicatedHlsTsRecorder._remember_playlist_segments(history, playlist)

    def test_no_overlap_exact_next_sequence_inherits_last_confirmed_epoch(self):
        history = {100: Segment(100, "100.ts", 2.0, False, 12)}
        playlist = make_playlist(
            101, count=2, discontinuities_before=(102,)
        )
        DedicatedHlsTsRecorder._remember_playlist_segments(history, playlist)
        self.assertEqual(history[101].discontinuity_sequence, 12)
        self.assertEqual(history[102].discontinuity_sequence, 13)

    def test_no_overlap_exact_next_sequence_preserves_leading_discontinuity(self):
        history = {100: Segment(100, "100.ts", 2.0, False, 12)}
        playlist = make_playlist(101, count=2, discontinuities_before=(101,))
        DedicatedHlsTsRecorder._remember_playlist_segments(history, playlist)
        self.assertEqual(history[101].discontinuity_sequence, 13)
        self.assertEqual(history[102].discontinuity_sequence, 13)

    def test_no_overlap_with_skipped_sequence_fails_closed(self):
        history = {100: Segment(100, "100.ts", 2.0, False, 12)}
        playlist = make_playlist(102, count=1)
        with self.assertRaisesRegex(
            HlsEngineStreamIncomplete, "unanchored-window-without-overlap"
        ):
            DedicatedHlsTsRecorder._remember_playlist_segments(history, playlist)

    def test_explicit_discontinuity_sequence_cannot_regress(self):
        history = {100: Segment(100, "100.ts", 2.0, False, 12)}
        playlist = make_playlist(101, discontinuity_sequence=11, count=1)
        with self.assertRaisesRegex(HlsEngineStreamIncomplete, "regression"):
            DedicatedHlsTsRecorder._remember_playlist_segments(history, playlist)

    def test_existing_sequence_epoch_is_immutable_with_explicit_dsq(self):
        history = {100: Segment(100, "100.ts", 2.0, False, 12)}
        playlist = make_playlist(100, discontinuity_sequence=11, count=1)
        with self.assertRaisesRegex(HlsEngineStreamIncomplete, "immutable-sequence-conflict"):
            DedicatedHlsTsRecorder._remember_playlist_segments(history, playlist)


class SingleMp4SourceClockTests(unittest.TestCase):
    @staticmethod
    def writer(source_video_start: int, source_audio_start: int):
        writer = object.__new__(SingleFmp4OutputWriter)
        writer.current_initializer = {
            "tracks": {
                1: {"timescale": 90000, "handler": "vide"},
                2: {"timescale": 48000, "handler": "soun"},
            }
        }
        writer.current_track_map = {1: 1, 2: 2}
        writer.pending_epoch_fragments = [
            (
                b"source-fragment",
                {"source_starts": {1: source_video_start, 2: source_audio_start}},
            )
        ]
        writer.last_end_seconds = {1: Fraction(10, 1), 2: Fraction(10, 1)}
        writer.source_timeline_gaps = []
        writer.epoch_count = 2
        writer.diagnostic = None
        return writer

    def test_positive_epoch_gaps_are_preserved_without_any_tfdt_offset(self):
        writer = self.writer(990000, 528000)
        offsets = writer._epoch_offset_for_pending()
        self.assertEqual(offsets, {1: 0, 2: 0})
        self.assertEqual(len(writer.source_timeline_gaps), 2)
        self.assertTrue(all(item["gap_seconds"] == 1.0 for item in writer.source_timeline_gaps))

    def test_source_epoch_overlap_is_rejected_not_rebased(self):
        writer = self.writer(810000, 528000)
        with self.assertRaisesRegex(SingleMp4WriteError, "source-clock-overlap"):
            writer._epoch_offset_for_pending()

    def test_tfdt_rewrite_guard_rejects_nonzero_offsets(self):
        with self.assertRaisesRegex(SingleMp4WriteError, "tfdt-rebase-forbidden"):
            SingleFmp4OutputWriter._rewrite_tfdt(b"", None, {1: 1})

    def test_zero_tfdt_offsets_return_the_original_moof_bytes(self):
        data = b"0123456789"
        result = SingleFmp4OutputWriter._rewrite_tfdt(
            data, ("moof", 2, 0, 0, 8), {1: 0, 2: 0}
        )
        self.assertEqual(result, b"234567")


class _Diagnostics:
    def write_event(self, event: str, fields: dict) -> None:
        return None


class _KeepAliveHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_GET(self):
        body = b"ok"
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args):
        return None


class FreshTcpConnectionTests(unittest.TestCase):
    def test_each_forced_fresh_request_uses_isolated_new_tcp_connection(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), _KeepAliveHandler)
        server.daemon_threads = True
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        client = _PersistentHLSHTTPClient(
            {}, threading.Event(), _Diagnostics(), active_responses=[]
        )
        url = f"http://127.0.0.1:{server.server_port}/manifest.m3u8"
        try:
            for _ in range(2):
                payload, _ = client.request(
                    url, limit=1024, resource_kind="manifest",
                    force_fresh_connection=True,
                )
                metadata = client.get_last_response_metadata()
                self.assertEqual(payload, b"ok")
                self.assertIs(metadata.get("new_tcp_connection"), True, metadata)
                self.assertIs(metadata.get("connection_reused"), False, metadata)

            # The fresh requests must not have primed or cleared the persistent pool.
            payload, _ = client.request(url, limit=1024, resource_kind="manifest")
            first_persistent = client.get_last_response_metadata()
            self.assertEqual(payload, b"ok")
            self.assertIs(first_persistent.get("new_tcp_connection"), True, first_persistent)
            self.assertIs(first_persistent.get("connection_reused"), False, first_persistent)

            payload, _ = client.request(url, limit=1024, resource_kind="manifest")
            reused_persistent = client.get_last_response_metadata()
            self.assertEqual(payload, b"ok")
            self.assertIs(reused_persistent.get("connection_reused"), True, reused_persistent)
        finally:
            client.close()
            server.shutdown()
            server.server_close()
            thread.join(timeout=3)


class RepeatedFrameSummaryTests(unittest.TestCase):
    @staticmethod
    def frame_lines(hashes):
        lines = [
            "#tb 0: 1/25",
            "#media_type 0: video",
            "#codec_id 0: rawvideo",
            "#stream#, dts, pts, duration, size, hash",
        ]
        for pts, digest in enumerate(hashes):
            lines.append(f"0, {pts}, {pts}, 1, 4, {digest}")
        return lines

    def test_sustained_identical_decoded_frames_are_reported_as_candidates(self):
        report = summarize_framemd5_lines(
            self.frame_lines(["same-picture"] * 60),
            minimum_duration_seconds=2.0,
            minimum_frames=30,
        )
        self.assertEqual(report["frame_count"], 60)
        self.assertEqual(report["candidate_count"], 1)
        candidate = report["repeated_frame_candidates"][0]
        self.assertEqual(candidate["frame_count"], 60)
        self.assertEqual(candidate["duration_seconds"], 2.4)
        self.assertEqual(
            candidate["interpretation"],
            "repeated-frame-content-candidate-not-source-attribution",
        )

    def test_changing_decoded_frames_do_not_create_a_candidate(self):
        report = summarize_framemd5_lines(
            self.frame_lines([f"picture-{index}" for index in range(60)]),
            minimum_duration_seconds=2.0,
            minimum_frames=30,
        )
        self.assertEqual(report["candidate_count"], 0)
        self.assertEqual(report["longest_identical_frame_run"], 1)

class FinalizerPolicySourceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app_source = (LSR_ROOT / "app.py").read_text(encoding="utf-8")
        cls.disk_source = (LSR_ROOT / "hls_engine" / "disk_chain.py").read_text(encoding="utf-8")

    def test_disk_live_hls_fast_stop_gate_defers_expensive_audits(self):
        fast_start = self.app_source.index("HLS_V241_TIMELINE_ORIGIN_NORMALIZATION_SKIPPED")
        fast_end = self.app_source.index("except HlsEngineStreamIncomplete as _v205_exc:", fast_start)
        fast_gate = self.app_source[fast_start:fast_end]
        for token in (
            "verify_fragmented_mp4_structure(",
            "single-mp4-writer-close-unconfirmed",
            "single-mp4-writer-has-unresolved-pending-samples",
            "HLS_DEMUX_STOP_FAST_FINALIZE_READY",
            "verification-pending",
        ):
            self.assertIn(token, fast_gate)
        for forbidden in (
            "verify_remuxed_mp4(",
            "inspect_mp4_packet_timeline(",
            "inspect_repeated_video_frames(",
            "_sha256_file(",
        ):
            self.assertNotIn(forbidden, fast_gate)

    def test_background_live_hls_audit_keeps_all_quality_checks_and_sha256(self):
        start = self.app_source.index("def _start_live_hls_background_quality_verification(")
        end = self.app_source.find("\n    def ", start + 10)
        self.assertGreater(end, start)
        worker = self.app_source[start:end]
        for token in (
            "verify_fragmented_mp4_structure(",
            "verify_remuxed_mp4(",
            "inspect_mp4_packet_timeline(",
            "inspect_repeated_video_frames(",
            "_sha256_file(",
            "background-full-av-decode-failed",
            "background-packet-clock-scan-failed",
            "background-final-sha256-does-not-match-staged-source",
            "repeated-frame-scan-warning:",
            "quality-warning",
            "partial_rename=False",
        ):
            self.assertIn(token, worker)

    def test_ram_live_hls_publishes_fast_then_verifies_in_background(self):
        start = self.app_source.index("def _save_ram_parts_worker")
        end = self.app_source.find("\n    def ", start + 10)
        self.assertGreater(end, start)
        ram_source = self.app_source[start:end]
        self.assertIn("RAM_HLS_FAST_FINALIZE_STRUCTURE_READY", ram_source)
        self.assertIn("RAM_HLS_LIVE_OUTPUT_PUBLISHED_VERIFICATION_PENDING", ram_source)
        self.assertIn("live_hls_user_file_published", ram_source)
        self.assertIn("self._start_live_hls_background_quality_verification(", ram_source)
        self.assertIn("_live_copy_hasher", ram_source)
        self.assertIn("LIVE HLS RAM multi-epoch output is retained fail-closed", ram_source)
        self.assertIn("elif live_hls_integrity and live_hls_user_file_published:", ram_source)
        self.assertNotIn("verify_remuxed_mp4(", ram_source)
        self.assertNotIn("inspect_mp4_packet_timeline(", ram_source)
        self.assertNotIn("inspect_repeated_video_frames(", ram_source)

    def test_live_hls_stop_latency_is_measured_against_3s_target_and_5s_ceiling(self):
        self.assertIn("stop_to_fast_finalize_ms=", self.app_source)
        self.assertIn("HLS_STOP_TO_UI_COMPLETION_LATENCY", self.app_source)
        self.assertIn("HLS_STOP_LATENCY_REGRESSION_OVER_5S", self.app_source)
        self.assertIn("target_ms=3000; max_ms=5000", self.app_source)
        self.assertIn("regression-over-5000ms", self.app_source)
        ram_start = self.app_source.index("def _finish_ram_worker(")
        ram_end = self.app_source.find("\n    def ", ram_start + 10)
        self.assertGreater(ram_end, ram_start)
        ram_finish = self.app_source[ram_start:ram_end]
        self.assertIn("stop_finalize_ms=", ram_finish)
        self.assertIn("target_ms=3000; max_ms=5000", ram_finish)

    def test_ram_live_hls_never_uses_overwrite_publication_branch(self):
        start = self.app_source.index("def _save_ram_parts_worker")
        end = self.app_source.find("\n    def ", start + 10)
        self.assertGreater(end, start)
        ram_source = self.app_source[start:end]
        self.assertIn("if live_hls_integrity or not overwrite_existing:", ram_source)
        self.assertIn("if overwrite_existing and not live_hls_integrity:", ram_source)
        self.assertIn("os.O_EXCL", ram_source)

    def test_disk_live_hls_merge_never_targets_an_original_epoch_part(self):
        start = self.app_source.index("def _record_disk_hls_engine_chain")
        end = self.app_source.find("\n    def ", start + 10)
        self.assertGreater(end, start)
        disk_source = self.app_source[start:end]
        self.assertIn("merge_candidate = output_base.with_name(", disk_source)
        self.assertIn("existing,\n                merge_candidate,", disk_source)
        self.assertIn("overwrite_destination=False", disk_source)
        self.assertIn("replace_destination_part=False", disk_source)
        self.assertIn("preserve_source_parts=True", disk_source)

    def test_live_epoch_merge_does_not_normalize_tfdt_origin(self):
        start = self.disk_source.index("def merge_compatible_fragmented_mp4_epochs")
        next_function = self.disk_source.find("\ndef ", start + 10)
        self.assertGreater(next_function, start)
        merge_source = self.disk_source[start:next_function]
        self.assertNotIn("normalize_fragmented_mp4_timeline_origin(", merge_source)
        self.assertIn("source_tfdt_preserved=True", merge_source)
        self.assertIn("tfdt_rebase=False", merge_source)


class WorkerTimelineAccountingTests(unittest.TestCase):
    def test_forward_gaps_contribute_to_aggregate_timeline_issues(self):
        worker = TEST_DIR.parent / "remux_worker.js"
        source = worker.read_text(encoding="utf-8")
        self.assertIn(
            "timelineIssueCount += mediaDiagnostics.forwardGaps.length;",
            source,
        )
        self.assertIn("diagnosticForwardGapCount: timelineForwardGapCount", source)


if __name__ == "__main__":
    unittest.main(verbosity=2)
