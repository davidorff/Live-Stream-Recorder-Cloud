#!/usr/bin/env python3
"""V367 WebRTC MAIN-world wiring and diagnostic-only log-diet contracts."""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from hls_diagnostic_policy_v367 import BrowserPlayerNetworkLogDietV367


class NetworkLogDietTests(unittest.TestCase):
    def setUp(self) -> None:
        self.policy = BrowserPlayerNetworkLogDietV367()

    def test_successful_static_response_diagnostics_are_suppressed(self):
        for resource_type in ("image", "font", "stylesheet", "ping"):
            for event_name in ("response-headers", "response-complete"):
                write_line, _ = self.policy.process(
                    "BROWSER_PLAYER_NETWORK",
                    f"event={event_name}; resource_type={resource_type}; http_status=200; error=none; url_sha256=abc",
                )
                self.assertFalse(write_line, (resource_type, event_name))

    def test_only_successful_static_response_log_lines_are_suppressed(self):
        keep = (
            ("network-error", "image", 0, "net::ERR_FAILED"),
            ("response-complete", "image", 403, "none"),
            ("response-complete", "image", 206, "none"),
            ("response-complete", "xmlhttprequest", 200, "none"),
            ("response-complete", "media", 200, "none"),
            ("response-complete", "websocket", 200, "none"),
            ("request-start", "stylesheet", 200, "none"),
        )
        for event_name, resource_type, status, error in keep:
            write_line, _ = self.policy.process(
                "BROWSER_PLAYER_NETWORK",
                f"event={event_name}; resource_type={resource_type}; http_status={status}; error={error}",
            )
            self.assertTrue(write_line, (event_name, resource_type, status, error))

    def test_privacy_flags_are_compacted_but_errors_remain(self):
        original = (
            "event=network-error; resource_type=xmlhttprequest; "
            "full_url_logged=False; query_values_logged=False; headers_logged=False; "
            "cookie_values_logged=False; authorization_logged=False; body_logged=False; "
            "aes_key_bytes_logged=False; network_metadata_only=True"
        )
        write_line, compacted = self.policy.process("BROWSER_PLAYER_NETWORK", original)
        self.assertTrue(write_line)
        self.assertIn("privacy=metadata-only", compacted)
        for flag in ("full_url_logged", "query_values_logged", "headers_logged",
                     "cookie_values_logged", "authorization_logged", "body_logged",
                     "aes_key_bytes_logged"):
            self.assertNotIn(flag, compacted)

    def test_non_network_diagnostics_are_untouched(self):
        text = "event=response-complete; resource_type=image; http_status=200"
        self.assertEqual(
            self.policy.process("BROWSER_PLAYER_TRACE_REGISTRATION", text),
            (True, text),
        )

    def test_suppression_is_aggregated_without_url_data(self):
        self.policy.process(
            "BROWSER_PLAYER_NETWORK",
            "event=response-complete; resource_type=image; http_status=200; url_sha256=secret-fingerprint",
        )
        summary = self.policy.flush_summary()
        self.assertIn("suppressed_successful_static_diagnostic_lines=1", summary)
        self.assertIn("image:1", summary)
        self.assertNotIn("secret-fingerprint", summary)
        self.assertEqual(self.policy.flush_summary(), "")


class SourceContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = (ROOT / "app.py").read_text(encoding="utf-8")
        cls.manifest = json.loads(
            (ROOT / "edge_extension" / "manifest.json").read_text(encoding="utf-8")
        )
        cls.bridge = (ROOT / "edge_extension" / "webrtc_bridge.js").read_text(encoding="utf-8")
        cls.main = (ROOT / "edge_extension" / "webrtc_page_main.js").read_text(encoding="utf-8")
        cls.background = (ROOT / "edge_extension" / "background.js").read_text(encoding="utf-8")

    def test_manifest_injects_main_world_hook_early_and_in_every_frame(self):
        self.assertEqual(self.manifest["version"], "0.54.0")
        entries = [
            item for item in self.manifest["content_scripts"]
            if "webrtc_page_main.js" in item.get("js", [])
        ]
        self.assertEqual(len(entries), 1)
        entry = entries[0]
        self.assertEqual(entry.get("world"), "MAIN")
        self.assertEqual(entry.get("run_at"), "document_start")
        self.assertIs(entry.get("all_frames"), True)
        self.assertIn("goststream.com", " ".join(entry.get("matches", [])))
        isolated = [
            item for item in self.manifest["content_scripts"]
            if "webrtc_bridge.js" in item.get("js", [])
        ]
        self.assertEqual(len(isolated), 1)
        self.assertEqual(isolated[0].get("world"), "ISOLATED")

    def test_main_world_handshake_and_lifecycle_stages_are_present(self):
        for marker in (
            "LSR_WEBRTC_BRIDGE_HELLO",
            'pageStatus("main_script_booted"',
            'pageStatus("peer_created"',
            '"track_received"',
            '"stream_url_found"',
            'pageStatus("track_ready"',
        ):
            self.assertIn(marker, self.main)

        for marker in (
            "mainWorldBootConfirmed",
            "LSR_WEBRTC_BRIDGE_HELLO",
            "main_script_booted",
            "bridge_started",
        ):
            self.assertIn(marker, self.bridge)

    def test_diagnostic_status_never_logs_stream_url_or_sdp(self):
        start = self.app.index('"WEBRTC_LIFECYCLE_STAGE_V367"')
        end = self.app.index('elif status in ("source_tab_closed", "source_page_navigated")', start)
        block = self.app[start:end]
        self.assertNotIn("stream_url}", block)
        self.assertNotIn("sdp=", block.lower())
        self.assertIn("raw_url_logged=False", block)
        self.assertIn("cookies_tokens_keys_and_media_payload_logged=False", block)

    def test_detection_and_recording_policies_are_retained(self):
        self.assertIn('APP_VERSION = "V368"', self.app)
        self.assertIn("HLS_MSE_PAYLOAD_CAPTURE_DISABLED_V362", self.app)
        self.assertIn("HLS_WORKER_PAYLOAD_CAPTURE_DISABLED_V362", self.app)
        self.assertIn('pageStatus("offscreen_required"', self.main)
        self.assertIn("WEBRTC_MEDIA_START_THRESHOLD_BYTES", self.main)
        self.assertIn("startRamOnRunningApp", self.background)
        self.assertIn('const HLS_BRIDGE_VERSION = "V367";', self.background)
        self.assertIn('const HLS_BRIDGE_MANIFEST_VERSION = "0.54.0";', self.background)
        self.assertNotIn("chrome.debugger", self.background)
        self.assertNotIn("debugger", self.manifest.get("permissions", []))

    def test_network_filter_is_applied_only_at_diagnostic_write(self):
        route = self.app.index('"BROWSER_PLAYER_NETWORK"')
        cache_write = self.app.index("BROWSER_PLAYER_WORKER_SOURCE_CACHE_V356.store(", route)
        log_call = self.app.index('hls_diag(\n                    diagnostic_event', cache_write)
        self.assertLess(cache_write, log_call)
        self.assertIn("_BROWSER_PLAYER_NETWORK_LOG_DIET_V367.process(", self.app)
        self.assertIn("BROWSER_PLAYER_NETWORK_PRIVACY_POLICY_V367", self.app)
        self.assertIn("BROWSER_PLAYER_NETWORK_LOG_DIET_SUMMARY_V367", self.app)


if __name__ == "__main__":
    unittest.main(verbosity=2)
