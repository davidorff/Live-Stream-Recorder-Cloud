from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from hls_engine.engine import HlsDiagnosticRecorder


class V263Manifest304AggregationTests(unittest.TestCase):
    def _recorder(self, root: Path, events: list):
        return HlsDiagnosticRecorder(
            object(),
            lambda name, detail: events.append((name, json.loads(detail))),
            output_path=root / "recording.mp4",
            evidence_dir=root / "evidence",
            capture_id="v263-log-test",
        )

    def test_7178_normal_reused_manifest_304_polls_are_batched_and_summarized(self):
        with tempfile.TemporaryDirectory() as temp:
            events = []
            recorder = self._recorder(Path(temp), events)
            original_detail_size = 0
            for index in range(7178):
                fields = {
                    "resource_kind": "manifest", "request_host": "media.example.test",
                    "final_host": "media.example.test", "request_url_sha256": ("%064x" % index),
                    "status": 304, "bytes_read": 0, "connection_reused": True,
                    "new_tcp_connection": False, "force_fresh_connection": False,
                    "elapsed_ms": 2.5 + (index % 17), "headers_elapsed_ms": 1.2 + (index % 7),
                    "read_elapsed_ms": 0.1, "redirect_count": 0, "tls_verification": "required",
                }
                original_detail_size += len(json.dumps(fields, separators=(",", ":")))
                recorder.write_event("http-request-complete", fields)
            recorder.finish("completed")
            poll_events = [(name, payload) for name, payload in events
                           if name == "HLS_DEMUX_HTTP_MANIFEST_304_POLL_SUMMARY"]
            self.assertEqual(len(poll_events), 29)
            self.assertFalse(any(name == "HLS_DEMUX_HTTP_REQUEST_COMPLETE" for name, _ in events))
            self.assertEqual(sum(payload["request_count"] for _, payload in poll_events), 7178)
            self.assertTrue(all(payload["connection_reused"] is True for _, payload in poll_events))
            summary_size = sum(len(json.dumps(payload, separators=(",", ":"))) for _, payload in poll_events)
            self.assertLess(summary_size * 10, original_detail_size)

    def test_new_connections_unknown_reuse_and_forced_connections_remain_individual(self):
        with tempfile.TemporaryDirectory() as temp:
            events = []
            recorder = self._recorder(Path(temp), events)
            cases = [
                {"connection_reused": False, "new_tcp_connection": True, "force_fresh_connection": False},
                {"connection_reused": None, "new_tcp_connection": None, "force_fresh_connection": False},
                {"connection_reused": True, "new_tcp_connection": False, "force_fresh_connection": True},
            ]
            for index, additions in enumerate(cases):
                recorder.write_event("http-request-complete", {
                    "resource_kind": "manifest", "request_host": "media.example.test",
                    "status": 304, "bytes_read": 0, "elapsed_ms": 12 + index,
                    "headers_elapsed_ms": 5, "read_elapsed_ms": 0, **additions,
                })
            recorder.finish("completed")
            individual = [payload for name, payload in events if name == "HLS_DEMUX_HTTP_REQUEST_COMPLETE"]
            self.assertEqual(len(individual), 3)

    def test_slow_manifest_304_poll_remains_individual(self):
        with tempfile.TemporaryDirectory() as temp:
            events = []
            recorder = self._recorder(Path(temp), events)
            recorder.write_event("http-request-complete", {
                "resource_kind": "manifest", "request_host": "media.example.test",
                "status": 304, "bytes_read": 0,
                "connection_reused": True, "new_tcp_connection": False,
                "force_fresh_connection": False,
                "elapsed_ms": 2500, "headers_elapsed_ms": 2300, "read_elapsed_ms": 0,
            })
            recorder.finish("completed")
            details = [payload for name, payload in events if name == "HLS_DEMUX_HTTP_REQUEST_COMPLETE"]
            self.assertEqual(len(details), 1, "slow 304 requests remain individually diagnosable")

    def test_manifest_304_without_complete_latency_metrics_remains_individual(self):
        with tempfile.TemporaryDirectory() as temp:
            events = []
            recorder = self._recorder(Path(temp), events)
            recorder.write_event("http-request-complete", {
                "resource_kind": "manifest", "request_host": "media.example.test",
                "status": 304, "bytes_read": 0,
                "connection_reused": True, "new_tcp_connection": False,
                "force_fresh_connection": False, "elapsed_ms": 12,
            })
            recorder.finish("completed")
            details = [payload for name, payload in events if name == "HLS_DEMUX_HTTP_REQUEST_COMPLETE"]
            self.assertEqual(len(details), 1, "unknown latency metrics must not be summarized")

    def test_http_errors_retries_and_non_manifest_304_remain_detailed(self):
        with tempfile.TemporaryDirectory() as temp:
            events = []
            recorder = self._recorder(Path(temp), events)
            recorder.write_event("http-request-http-error", {"http_status": 404, "resource_kind": "manifest"})
            recorder.write_event("http-request-retry", {"attempt": 2, "http_status": 503})
            recorder.write_event("http-request-complete", {
                "resource_kind": "segment", "status": 304, "bytes_read": 0,
                "connection_reused": True, "new_tcp_connection": False, "force_fresh_connection": False,
            })
            names = [name for name, _ in events]
            self.assertIn("HLS_DEMUX_HTTP_REQUEST_HTTP_ERROR", names)
            self.assertIn("HLS_DEMUX_HTTP_REQUEST_RETRY", names)
            self.assertIn("HLS_DEMUX_HTTP_REQUEST_COMPLETE", names)


if __name__ == "__main__":
    unittest.main(verbosity=2)
