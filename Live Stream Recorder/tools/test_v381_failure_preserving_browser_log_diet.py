#!/usr/bin/env python3
"""V381 browser log-diet behavior and source-flow contracts."""
from __future__ import annotations

import unittest
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from hls_diagnostic_policy_v381 import FailurePreservingLogDietV381


class BrowserLogDietV381Tests(unittest.TestCase):
    def setUp(self):
        self.policy = FailurePreservingLogDietV381()

    @staticmethod
    def network_error_detail():
        return (
            "event=network-error; page_host=page.example; resource_host=cdn.example; "
            "method=GET; resource_type=xmlhttprequest; http_status=0; mime=unknown; "
            "content_length=-1; duration_ms=7; from_cache=False; "
            "error=net::ERR_BLOCKED_BY_CLIENT; request_start_observed=False; "
            "document_id_present=True; document_id_match=True; "
            "worker_source_candidate_stored=False; worker_source_url_candidate_stored=False; "
            "hls_browser_context_refreshed=False; tab_id=5; frame_id=0; "
            "url_sha256=do-not-copy-this"
        )

    @staticmethod
    def network_success_detail(event="response-complete", resource_type="xmlhttprequest", mime="application/json"):
        return (
            f"event={event}; page_host=page.example; resource_host=cdn.example; "
            f"method=GET; resource_type={resource_type}; http_status=200; mime={mime}; "
            "content_length=128; duration_ms=12; from_cache=False; error=none; "
            "request_start_observed=True; document_id_present=True; document_id_match=True; "
            "worker_source_candidate_stored=False; worker_source_url_candidate_stored=False; "
            "hls_browser_context_refreshed=False; tab_id=5; frame_id=0; "
            "url_sha256=do-not-copy-this"
        )

    @staticmethod
    def player_detail(event="playing", **overrides):
        fields = {
            "session": "s-1", "event": event, "page_host": "video.example",
            "source_kind": "blob", "media_host": "cdn.example",
            "media_extension": ".m3u8", "ready_state": "4", "network_state": "1",
            "paused": "False", "ended": "False", "seeking": "False",
            "media_error_code": "0", "media_error": "none", "current_time_s": "12.5",
            "duration_s": "300", "buffered_ranges": "1", "buffered_end_s": "20",
            "video_size": "1920x1080", "tab_id": "3", "frame_id": "0",
        }
        fields.update(overrides)
        return "; ".join(f"{key}={value}" for key, value in fields.items())

    def test_blocked_by_client_failures_remain_176_individual_records(self):
        detail = self.network_error_detail()
        for i in range(176):
            rows = self.policy.process(
                "BROWSER_PLAYER_NETWORK", detail, f"t{i}", host="page.example", epoch=1800000000
            )
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0][0], "BROWSER_PLAYER_NETWORK")
            self.assertEqual(rows[0][1], detail)
        summaries = self.policy.flush()
        self.assertFalse(any("BROWSER_PLAYER_NETWORK" in row[0] for row in summaries))

    def test_http_failures_and_timeouts_remain_individual(self):
        cases = (
            self.network_success_detail().replace("http_status=200", "http_status=403"),
            self.network_success_detail().replace("error=none", "error=net::ERR_TIMED_OUT"),
            self.network_success_detail(event="network-error"),
        )
        for detail in cases:
            rows = self.policy.process("BROWSER_PLAYER_NETWORK", detail, "t", epoch=1800000000)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0][0], "BROWSER_PLAYER_NETWORK")

    def test_successful_metadata_xhr_logs_first_event_and_summarizes_only_repeats(self):
        detail = self.network_success_detail()
        first = self.policy.process("BROWSER_PLAYER_NETWORK", detail, "first", epoch=1800000000)
        self.assertEqual(first[0][0], "BROWSER_PLAYER_NETWORK")
        for i in range(7):
            self.assertEqual(
                self.policy.process("BROWSER_PLAYER_NETWORK", detail, f"repeat-{i}", epoch=1800000000),
                [],
            )
        summary = next(row for row in self.policy.flush() if row[0] == "BROWSER_PLAYER_NETWORK_REPEAT_SUMMARY_V381")
        self.assertIn("event_count=7", summary[1])
        self.assertIn("first_occurrence_logged=True", summary[1])
        self.assertIn("summary_counts_repeats_only=True", summary[1])
        self.assertNotIn("url_sha256", summary[1])
        self.assertNotIn("do-not-copy-this", summary[1])

    def test_successful_script_responses_are_compacted_only_after_first_observation(self):
        detail = self.network_success_detail(
            event="response-headers", resource_type="script", mime="application/javascript; charset=utf-8"
        )
        first = self.policy.process("BROWSER_PLAYER_NETWORK", detail, "first", epoch=1800000000)
        self.assertEqual(first[0][0], "BROWSER_PLAYER_NETWORK")
        self.assertEqual(self.policy.process("BROWSER_PLAYER_NETWORK", detail, "again", epoch=1800000000), [])
        rows = self.policy.flush()
        summary = next(row for row in rows if row[0] == "BROWSER_PLAYER_NETWORK_REPEAT_SUMMARY_V381")
        self.assertIn("resource_type=script", summary[1])
        self.assertIn("event_count=1", summary[1])

    def test_media_candidate_context_and_document_mismatch_are_never_grouped(self):
        cases = (
            self.network_success_detail(resource_type="media", mime="video/mp2t"),
            self.network_success_detail().replace("worker_source_candidate_stored=False", "worker_source_candidate_stored=True"),
            self.network_success_detail().replace("hls_browser_context_refreshed=False", "hls_browser_context_refreshed=True"),
            self.network_success_detail().replace("document_id_match=True", "document_id_match=False"),
            self.network_success_detail().replace("document_id_present=True", "document_id_present=False"),
            self.network_success_detail().replace("request_start_observed=True", "request_start_observed=False"),
        )
        for detail in cases:
            rows = self.policy.process("BROWSER_PLAYER_NETWORK", detail, "t", epoch=1800000000)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0][0], "BROWSER_PLAYER_NETWORK")

    def test_first_player_success_is_immediate_repeats_are_summarized(self):
        detail = self.player_detail()
        first = self.policy.process("BROWSER_PLAYER_STATE", detail, "first", epoch=1800000000)
        self.assertEqual(first[0][0], "BROWSER_PLAYER_STATE")
        for i in range(12):
            self.assertEqual(
                self.policy.process("BROWSER_PLAYER_STATE", detail, f"repeat-{i}", epoch=1800000000),
                [],
            )
        summary = next(row for row in self.policy.flush() if row[0] == "BROWSER_PLAYER_STATE_REPEAT_SUMMARY_V381")
        self.assertIn("event_count=12", summary[1])
        self.assertIn("first_occurrence_logged=True", summary[1])
        self.assertIn("current_time_s_min=12.5", summary[1])

    def test_new_minute_keeps_a_new_first_player_milestone(self):
        detail = self.player_detail()
        first = self.policy.process("BROWSER_PLAYER_STATE", detail, "minute-1", epoch=1800000000)
        self.assertEqual(first[0][0], "BROWSER_PLAYER_STATE")
        self.policy.process("BROWSER_PLAYER_STATE", detail, "minute-1-repeat", epoch=1800000000)
        next_minute = self.policy.process(
            "BROWSER_PLAYER_STATE", detail, "minute-2", epoch=1800000060
        )
        self.assertTrue(any(row[0] == "BROWSER_PLAYER_STATE_REPEAT_SUMMARY_V381" for row in next_minute))
        self.assertTrue(any(row[0] == "BROWSER_PLAYER_STATE" for row in next_minute))

    def test_waiting_pause_seeking_and_media_errors_remain_individual(self):
        cases = (
            self.player_detail(event="waiting"),
            self.player_detail(event="pause", paused="True"),
            self.player_detail(event="playing", seeking="True"),
            self.player_detail(event="playing", media_error_code="2", media_error="network"),
            self.player_detail(event="playing", ended="True"),
        )
        for detail in cases:
            rows = self.policy.process("BROWSER_PLAYER_STATE", detail, "t", epoch=1800000000)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0][0], "BROWSER_PLAYER_STATE")

    def test_frame_registration_first_identity_is_preserved_and_repeats_compacted(self):
        detail = (
            "event=frame-register-accepted; page_host=video.example; "
            "frame_host=player.example; document_id_present=True; "
            "document_id_match=True; tab_id=12; frame_id=4; url_sha256=private-hash"
        )
        first = self.policy.process("BROWSER_PLAYER_TRACE_REGISTRATION", detail, "first", epoch=1800000000)
        self.assertEqual(first[0][0], "BROWSER_PLAYER_TRACE_REGISTRATION")
        self.assertEqual(self.policy.process("BROWSER_PLAYER_TRACE_REGISTRATION", detail, "again", epoch=1800000000), [])
        summary = next(row for row in self.policy.flush() if row[0] == "BROWSER_PLAYER_TRACE_REGISTRATION_SUMMARY_V371")
        self.assertIn("event_count=1", summary[1])
        self.assertNotIn("private-hash", summary[1])

    def test_frame_context_mismatch_is_kept_individual(self):
        detail = (
            "event=frame-register-accepted; page_host=video.example; "
            "document_id_present=True; document_id_match=False; tab_id=12; frame_id=4"
        )
        for _ in range(3):
            rows = self.policy.process("BROWSER_PLAYER_TRACE_REGISTRATION", detail, "t", epoch=1800000000)
            self.assertEqual(len(rows), 1)

    def test_only_healthy_webrtc_heartbeat_is_aggregated(self):
        good = "job=job12345; status=audio_rtp_heartbeat; capture_not_blocked=True; packets=100; error=none"
        for _ in range(5):
            self.assertEqual(self.policy.process("WEBRTC_AUDIO_RTP_HEARTBEAT", good, "t", epoch=1800000000), [])
        bad = (
            "job=job12345; status=audio_rtp_stalled; capture_not_blocked=True; error=timeout",
            "job=job12345; status=audio_rtp_heartbeat; capture_not_blocked=False; error=none",
        )
        for detail in bad:
            rows = self.policy.process("WEBRTC_AUDIO_RTP_HEARTBEAT", detail, "t", epoch=1800000000)
            self.assertEqual(len(rows), 1)
        summary = next(row for row in self.policy.flush() if row[0] == "WEBRTC_AUDIO_RTP_HEARTBEAT_SUMMARY_V381")
        self.assertIn("event_count=5", summary[1])

    def test_capacity_exhaustion_fails_open(self):
        self.policy._MAX_NORMAL_GROUPS = 1
        first = self.policy.process(
            "BROWSER_PLAYER_STATE", self.player_detail(session="s-1"), "first", epoch=1800000000
        )
        second = self.policy.process(
            "BROWSER_PLAYER_STATE", self.player_detail(session="s-2"), "second", epoch=1800000000
        )
        self.assertEqual(first[0][0], "BROWSER_PLAYER_STATE")
        self.assertEqual(second[0][0], "BROWSER_PLAYER_STATE")

        self.policy._MAX_HEARTBEAT_GROUPS = 1
        good = "status=audio_rtp_heartbeat; capture_not_blocked=True"
        self.assertEqual(self.policy.process(
            "WEBRTC_AUDIO_RTP_HEARTBEAT", f"job=j1; {good}", "t", epoch=1800000000
        ), [])
        over_capacity = self.policy.process(
            "WEBRTC_AUDIO_RTP_HEARTBEAT", f"job=j2; {good}", "t", epoch=1800000000
        )
        self.assertEqual(len(over_capacity), 1)

    def test_base_policy_exception_fails_open_for_current_event(self):
        def fail(*args, **kwargs):
            raise RuntimeError("synthetic-test-failure")
        self.policy._base.process = fail
        detail = "elapsed_ms=90; rows_total=40; rows_checked=12; mode=viewport"
        rows = self.policy.process("RAM_SAVE_BUTTON_LAYOUT_TIMING", detail, "t", epoch=1800000000)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][1], detail)

    def test_unknown_events_remain_individual(self):
        detail = "new_field=unknown; future_event=True"
        rows = self.policy.process("UNCLASSIFIED_FUTURE_EVENT", detail, "t", epoch=1800000000)
        self.assertEqual(rows, [("UNCLASSIFIED_FUTURE_EVENT", detail, "t", "")])


class SourceFlowV381Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = (ROOT / "app.py").read_text(encoding="utf-8")

    def test_v381_policy_is_wired_only_at_the_diagnostic_write_boundary(self):
        self.assertIn("from hls_diagnostic_policy_v381 import FailurePreservingLogDietV381", self.app)
        self.assertIn("_DIAGNOSTIC_LOG_DIET_V381 = FailurePreservingLogDietV381()", self.app)
        start = self.app.index("def hls_diag(")
        end = self.app.index("\ndef _process_session_id", start)
        block = self.app[start:end]
        self.assertIn("_DIAGNOSTIC_LOG_DIET_V381.process(", block)
        self.assertIn("f.writelines(lines_to_write)", block)
        self.assertLess(
            block.index("_BROWSER_PLAYER_NETWORK_LOG_DIET_V367.process("),
            block.index("_DIAGNOSTIC_LOG_DIET_V381.process("),
        )

    def test_only_the_log_policy_reference_was_advanced_from_v380(self):
        self.assertIn('APP_VERSION = "V379"', self.app)
        self.assertNotIn("_DIAGNOSTIC_LOG_DIET_V380", self.app)
        self.assertIn("HLS_MSE_PAYLOAD_CAPTURE_DISABLED_V362", self.app)
        self.assertIn("HLS_WORKER_PAYLOAD_CAPTURE_DISABLED_V362", self.app)
        self.assertNotIn("chrome.debugger", self.app)

    def test_network_candidate_and_mse_lifecycle_event_flow_remain_in_original_order(self):
        route = self.app.index("diagnostic_event = (")
        cache_update = self.app.index("BROWSER_PLAYER_WORKER_SOURCE_CACHE_V356.store(", route - 20000)
        log_call = self.app.index('hls_diag(\n                    diagnostic_event', cache_update)
        reply = self.app.index('self._json_reply(200, {"ok": True})', log_call)
        self.assertLess(cache_update, log_call)
        self.assertLess(log_call, reply)
        self.assertIn("worker_source_candidate_stored=", self.app[log_call:reply])
        self.assertIn("worker_source_url_candidate_stored=", self.app[log_call:reply])

        anchor = self.app.index("stage not in allowed_stages")
        mse_log_call = self.app.index("hls_diag(", anchor)
        lifecycle = self.app.index("_V360_MSE_CAPTURE_LIFECYCLE.note(", mse_log_call)
        status = self.app.index("_v342_mse_update_append_status(", lifecycle)
        self.assertLess(mse_log_call, lifecycle)
        self.assertLess(lifecycle, status)

    def test_pending_summaries_flush_before_app_exit(self):
        flush = self.app.index("_DIAGNOSTIC_LOG_DIET_V381.flush()")
        exit_line = self.app.index('hls_diag("APP_EXIT"', flush)
        self.assertLess(flush, exit_line)


if __name__ == "__main__":
    unittest.main(verbosity=2)
