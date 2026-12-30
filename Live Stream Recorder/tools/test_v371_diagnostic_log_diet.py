#!/usr/bin/env python3
"""V371 diagnostic-log aggregation and protected event-flow contracts."""
from __future__ import annotations

import threading
import unittest
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from hls_diagnostic_policy_v371 import HlsDiagnosticLogDietV371


class DiagnosticLogDietTests(unittest.TestCase):
    def setUp(self):
        self.policy = HlsDiagnosticLogDietV371()

    def send(self, event, detail, epoch=120):
        return self.policy.process(
            event, detail, "2026-12-29 12:00:00", host="original-host", epoch=epoch
        )

    def test_successful_mse_append_start_is_summarized_with_sequence_and_byte_range(self):
        template = (
            "stage=sourcebuffer-append-start; host=media.example; source_id=1; "
            "buffer_id=7; append_sequence={seq}; mime_type=video/webm; "
            "input_bytes={size}; ready_state=open; duration_s=2.500; "
            "updating=True; mode=segments; timestamp_offset_s=0.000; "
            "append_window_start_s=0.000; append_window_end_s=-1.000; "
            "buffered_ranges=1; buffered_end_s=10.000; success=unknown; "
            "error_name=none; tab_id=4; frame_id=0"
        )
        self.assertEqual(self.send("HLS_MSE_APPEND_METADATA_V337", template.format(seq=10, size=100)), [])
        self.assertEqual(self.send("HLS_MSE_APPEND_METADATA_V337", template.format(seq=11, size=200)), [])
        flushed = self.send("APP_EXIT", "mainloop_exited=True", epoch=180)
        summary = next(row for row in flushed if row[0] == "HLS_MSE_APPEND_METADATA_SUMMARY_V371")
        self.assertIn("event_count=2", summary[1])
        self.assertIn("first_sequence=10", summary[1])
        self.assertIn("last_sequence=11", summary[1])
        self.assertIn("input_bytes_total=300", summary[1])
        self.assertIn("input_bytes_min=100", summary[1])
        self.assertIn("input_bytes_max=200", summary[1])
        self.assertIn("detection_cache_mse_lifecycle_and_recording_unchanged=True", summary[1])

    def test_mse_errors_lifecycle_and_failed_updateend_remain_individual(self):
        for stage, success, error in (
            ("media-source-buffer-created", "unknown", "none"),
            ("sourcebuffer-change-type", "unknown", "none"),
            ("sourcebuffer-append-error", "False", "QuotaExceededError"),
            ("sourcebuffer-append-updateend", "False", "none"),
        ):
            detail = (
                f"stage={stage}; host=media.example; source_id=1; buffer_id=7; "
                f"success={success}; error_name={error}; tab_id=4; frame_id=0"
            )
            records = self.send("HLS_MSE_APPEND_METADATA_V337", detail)
            self.assertEqual(len(records), 1, stage)
            self.assertEqual(records[0][0], "HLS_MSE_APPEND_METADATA_V337")

    def test_only_exact_safe_network_buckets_are_aggregated(self):
        base = (
            "event=network-error; page_host=page.example; resource_host=cdn.example; "
            "method=GET; resource_type=xmlhttprequest; http_status=0; "
            "mime=unknown; content_length=-1; duration_ms=7; from_cache=False; "
            "error=net::ERR_BLOCKED_BY_CLIENT; request_start_observed=False; "
            "worker_source_candidate_stored=False; "
            "worker_source_url_candidate_stored=False; "
            "hls_browser_context_refreshed=False; tab_id=5; frame_id=0; "
            "url_sha256=do-not-copy-this"
        )
        self.assertEqual(self.send("BROWSER_PLAYER_NETWORK", base), [])
        self.assertEqual(self.send("BROWSER_PLAYER_NETWORK", base), [])
        flushed = self.send("APP_TICK", "ok=True", epoch=180)
        summary = next(row for row in flushed if row[0] == "BROWSER_PLAYER_NETWORK_SUMMARY_V371")
        self.assertIn("event_count=2", summary[1])
        self.assertIn("net::ERR_BLOCKED_BY_CLIENT", summary[1])
        self.assertNotIn("do-not-copy-this", summary[1])
        self.assertNotIn("url_sha256", summary[1])

        manifest = base.replace("network-error", "response-complete").replace(
            "mime=unknown", "mime=application/vnd.apple.mpegurl"
        ).replace("http_status=0", "http_status=200").replace(
            "error=net::ERR_BLOCKED_BY_CLIENT", "error=none"
        )
        raw = self.send("BROWSER_PLAYER_NETWORK", manifest, epoch=180)
        self.assertEqual(raw[0][0], "BROWSER_PLAYER_NETWORK")

    def test_candidate_stored_network_event_is_never_aggregated(self):
        candidate = (
            "event=response-complete; resource_type=xmlhttprequest; http_status=200; "
            "mime=application/json; error=none; worker_source_candidate_stored=True; "
            "worker_source_url_candidate_stored=False"
        )
        records = self.send("BROWSER_PLAYER_NETWORK", candidate)
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0][0], "BROWSER_PLAYER_NETWORK")

    def test_player_stable_states_are_aggregated_but_waiting_and_pause_are_kept(self):
        detail = (
            "session=s-1; event=playing; page_host=video.example; source_kind=blob; "
            "media_host=cdn.example; media_extension=.m3u8; ready_state=4; "
            "network_state=1; paused=False; ended=False; seeking=False; "
            "media_error_code=0; media_error=none; current_time_s=12.500; "
            "duration_s=300.000; buffered_ranges=1; buffered_end_s=20.000; "
            "video_size=1920x1080; tab_id=3; frame_id=0"
        )
        self.assertEqual(self.send("BROWSER_PLAYER_STATE", detail), [])
        self.assertEqual(self.send("BROWSER_PLAYER_STATE", detail), [])
        waiting = detail.replace("event=playing", "event=waiting")
        raw = self.send("BROWSER_PLAYER_STATE", waiting)
        self.assertEqual(raw[0][0], "BROWSER_PLAYER_STATE")
        flushed = self.policy.flush()
        summary = next(row for row in flushed if row[0] == "BROWSER_PLAYER_STATE_SUMMARY_V371")
        self.assertIn("event_count=2", summary[1])
        self.assertIn("session=s-1", summary[1])
        self.assertEqual(self.policy.flush(), [])

    def test_frame_registration_keeps_first_identity_record_and_summarizes_repeats(self):
        detail = (
            "event=frame-register-accepted; page_host=video.example; "
            "frame_host=player.example; document_id_present=True; "
            "document_id_match=True; tab_id=12; frame_id=4; url_sha256=private-hash"
        )
        first = self.send("BROWSER_PLAYER_TRACE_REGISTRATION", detail)
        self.assertEqual(first[0][0], "BROWSER_PLAYER_TRACE_REGISTRATION")
        self.assertEqual(self.send("BROWSER_PLAYER_TRACE_REGISTRATION", detail), [])
        summary = next(
            row for row in self.policy.flush()
            if row[0] == "BROWSER_PLAYER_TRACE_REGISTRATION_SUMMARY_V371"
        )
        self.assertIn("event_count=1", summary[1])
        self.assertIn("page_host=video.example", summary[1])
        self.assertNotIn("private-hash", summary[1])

    def test_ram_layout_timing_is_aggregated(self):
        first = "elapsed_ms=90; rows_total=40; rows_checked=12; mode=visible-viewport-cached"
        second = "elapsed_ms=130; rows_total=42; rows_checked=13; mode=visible-viewport-cached"
        self.assertEqual(self.send("RAM_SAVE_BUTTON_LAYOUT_TIMING", first), [])
        self.assertEqual(self.send("RAM_SAVE_BUTTON_LAYOUT_TIMING", second), [])
        summary = next(
            row for row in self.policy.flush()
            if row[0] == "RAM_SAVE_BUTTON_LAYOUT_SUMMARY_V371"
        )
        self.assertIn("event_count=2", summary[1])
        self.assertIn("elapsed_ms_min=90", summary[1])
        self.assertIn("elapsed_ms_max=130", summary[1])

    def test_concurrent_events_are_not_lost_and_flush_is_idempotent(self):
        detail = "elapsed_ms=100; rows_total=10; rows_checked=5; mode=visible-viewport-cached"
        threads = [
            threading.Thread(
                target=lambda: [
                    self.send("RAM_SAVE_BUTTON_LAYOUT_TIMING", detail)
                    for _ in range(100)
                ]
            )
            for _ in range(6)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        summary = next(
            row for row in self.policy.flush()
            if row[0] == "RAM_SAVE_BUTTON_LAYOUT_SUMMARY_V371"
        )
        self.assertIn("event_count=600", summary[1])
        self.assertEqual(self.policy.flush(), [])

    def test_out_of_order_event_is_kept_raw(self):
        self.send("RAM_SAVE_BUTTON_LAYOUT_TIMING", "elapsed_ms=100; mode=viewport", epoch=180)
        records = self.send(
            "RAM_SAVE_BUTTON_LAYOUT_TIMING", "elapsed_ms=110; mode=viewport", epoch=120
        )
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0][0], "RAM_SAVE_BUTTON_LAYOUT_TIMING")


class SourceFlowContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = (ROOT / "app.py").read_text(encoding="utf-8")

    def test_version_and_log_only_policy_are_wired_inside_hls_diag(self):
        self.assertIn('APP_VERSION = "V372"', self.app)
        self.assertIn("from hls_diagnostic_policy_v371 import HlsDiagnosticLogDietV371", self.app)
        self.assertIn("_DIAGNOSTIC_LOG_DIET_V371 = HlsDiagnosticLogDietV371()", self.app)
        start = self.app.index("def hls_diag(")
        end = self.app.index("\ndef _process_session_id", start)
        block = self.app[start:end]
        self.assertIn("_DIAGNOSTIC_LOG_DIET_V371.process(", block)
        self.assertIn("f.writelines(lines_to_write)", block)
        self.assertLess(
            block.index("_BROWSER_PLAYER_NETWORK_LOG_DIET_V367.process("),
            block.index("_DIAGNOSTIC_LOG_DIET_V371.process("),
        )

    def test_network_candidate_cache_is_updated_before_diagnostic_compaction(self):
        route = self.app.index("diagnostic_event = (")
        cache_update = self.app.index(
            "BROWSER_PLAYER_WORKER_SOURCE_CACHE_V356.store(", route - 20000
        )
        log_write = self.app.index("hls_diag(" + chr(10) + "                    diagnostic_event", cache_update)
        reply = self.app.index('self._json_reply(200, {"ok": True})', log_write)
        self.assertLess(cache_update, log_write)
        self.assertIn("worker_source_candidate_stored=", self.app[log_write:reply])
        self.assertIn("worker_source_url_candidate_stored=", self.app[log_write:reply])

    def test_mse_lifecycle_and_status_updates_remain_after_the_log_call(self):
        anchor = self.app.index("stage not in allowed_stages")
        log_call = self.app.index("hls_diag(", anchor)
        event_name = self.app.index('"HLS_MSE_APPEND_METADATA_V337"', log_call)
        lifecycle = self.app.index("_V360_MSE_CAPTURE_LIFECYCLE.note(", event_name)
        status = self.app.index("_v342_mse_update_append_status(", lifecycle)
        self.assertLess(log_call, event_name)
        self.assertLess(event_name, lifecycle)
        self.assertLess(lifecycle, status)
        self.assertIn("if stage in lifecycle_stages:", self.app[event_name:lifecycle])

    def test_pending_summaries_flush_before_app_exit(self):
        flush = self.app.index("_DIAGNOSTIC_LOG_DIET_V371.flush()")
        exit_line = self.app.index('hls_diag("APP_EXIT"', flush)
        self.assertLess(flush, exit_line)

    def test_forbidden_capture_and_debugger_paths_stay_disabled(self):
        self.assertIn("HLS_MSE_PAYLOAD_CAPTURE_DISABLED_V362", self.app)
        self.assertIn("HLS_WORKER_PAYLOAD_CAPTURE_DISABLED_V362", self.app)
        self.assertNotIn("chrome.debugger", self.app)


if __name__ == "__main__":
    unittest.main(verbosity=2)
