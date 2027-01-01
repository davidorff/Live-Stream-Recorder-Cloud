#!/usr/bin/env python3
"""V374 contracts for response-only HLS context recovery without changing capture policy."""
from __future__ import annotations

import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app.py").read_text(encoding="utf-8")
BACKGROUND = (ROOT / "edge_extension" / "background.js").read_text(encoding="utf-8")
MANIFEST = json.loads((ROOT / "edge_extension" / "manifest.json").read_text(encoding="utf-8"))
HLS_CONTEXT = (ROOT / "hls_browser_context.py").read_text(encoding="utf-8")


class V374MissavHlsContextContractTests(unittest.TestCase):
    def test_versioned_app_and_bridge_manifest(self):
        # This V374 contract suite also runs against cumulative successor overlays.
        if 'APP_VERSION = "V379"' in APP:
            expected_name = "LiveStream Recorder Bridge V379"
            expected_version = "0.61.0"
        elif 'APP_VERSION = "V377"' in APP:
            expected_name = "LiveStream Recorder Bridge V377"
            expected_version = "0.59.0"
        elif 'APP_VERSION = "V376"' in APP:
            expected_name = "LiveStream Recorder Bridge V376"
            expected_version = "0.58.0"
        elif 'APP_VERSION = "V375"' in APP:
            expected_name = "LiveStream Recorder Bridge V375"
            expected_version = "0.57.0"
        else:
            expected_name = "LiveStream Recorder Bridge V374"
            expected_version = "0.56.0"
        self.assertIn(f'APP_VERSION = "{expected_name.split()[-1]}"', APP)
        self.assertEqual(MANIFEST["name"], expected_name)
        self.assertEqual(MANIFEST["version"], expected_version)
        self.assertEqual(MANIFEST["action"]["default_title"], expected_name)
        self.assertNotIn("debugger", MANIFEST.get("permissions", []))
        self.assertNotIn("chrome.debugger", BACKGROUND)

    def test_fallback_is_only_for_response_only_hls(self):
        helper_start = BACKGROUND.index("function applyResponseOnlyHlsContextFallback(")
        helper_end = BACKGROUND.index("\nfunction sendDetected(", helper_start)
        helper = BACKGROUND[helper_start:helper_end]
        self.assertIn('observer !== "response-mime"', helper)
        self.assertIn('String(protocol || "").toLowerCase() !== "hls"', helper)
        self.assertIn("new URL(String(sourcePageUrl", helper)
        self.assertIn('["http:", "https:"]', helper)
        self.assertIn("page.origin +", helper)
        self.assertIn("effective.origin = page.origin", helper)
        self.assertIn("navigator.userAgent", helper)
        self.assertIn("effective.response_context_fallback_fields = fallbackFields", helper)
        self.assertNotIn("effective.cookie", helper)
        self.assertNotIn("effective.request_headers", helper)
        self.assertNotIn("authorization", helper.lower())

    def test_send_detected_uses_effective_context_without_changing_normal_path(self):
        start = BACKGROUND.index("function sendDetected(")
        end = BACKGROUND.index("// Observe request context for HLS", start)
        block = BACKGROUND[start:end]
        self.assertIn("const effectiveRequestInfo = applyResponseOnlyHlsContextFallback(", block)
        self.assertIn("requestContextFingerprint({...effectiveRequestInfo, ...playerFrameContext})", block)
        self.assertIn("...effectiveRequestInfo, ...playerFrameContext", block)
        self.assertIn('observer_source:String(effectiveRequestInfo.observer_source || "unknown")', block)
        self.assertIn('if (protocol === "hls")', block)
        self.assertIn("enqueueHlsBridgeDelivery(payload)", block)

    def test_python_accepts_only_safe_fallback_field_names(self):
        start = APP.index('_response_fallback_fields = obj.get("response_context_fallback_fields", [])')
        end = APP.index('if protocol == "hls":', start)
        block = APP[start:end]
        for field in ('"referer"', '"origin"', '"user_agent"'):
            self.assertIn(field, block)
        self.assertIn("str(field) for field in _response_fallback_fields", block)
        self.assertIn("sorted({", block)
        self.assertIn("response_fallback_fields=", APP)
        self.assertIn("response_fallback_scope=", APP)
        self.assertIn("header_values_logged=False", APP)
        self.assertIn("cookie_value_logged=False", APP)

    def test_context_cache_remains_document_player_and_resource_scoped(self):
        self.assertIn("frame_document_id", HLS_CONTEXT)
        self.assertIn("player_identity", HLS_CONTEXT)
        self.assertIn("allowed_resource_url_hashes", HLS_CONTEXT)
        self.assertIn("browser_cookie_scope_allows_url", HLS_CONTEXT)
        self.assertIn("def get(", HLS_CONTEXT)
        self.assertIn("if not allowed_hashes:", HLS_CONTEXT)
        self.assertIn("if not selected:", HLS_CONTEXT)

    def test_recording_engines_and_timestamp_policies_are_unchanged(self):
        self.assertIn("def _record_ram_hls_epoch_chain(", APP)
        self.assertIn("def _record_disk_hls_engine_chain(", APP)
        self.assertIn("def _probe_quality_candidates(", APP)
        self.assertIn("def _fetch_hls_manifest_text(", APP)
        self.assertIn("def _hls_http_status_from_exception_v368(", APP)
        self.assertIn("RAM_HLS_INITIAL_HTTP_400_CONTEXT_RETRY_V368", APP)
        self.assertIn("HLS_DISK_INITIAL_HTTP_400_CONTEXT_RETRY_V368", APP)
        self.assertIn("_wait_for_hls_request_context_refresh(", APP)
        self.assertIn("unknown_preserves_input_clock=True", APP)
        self.assertIn("source_pts_dts_mutated=False", APP)
        self.assertIn("explicit_gap_recorded=True", APP)
        worker_test = (ROOT / "hls_engine" / "tests" / "test_worker_roundtrip.py").read_text(encoding="utf-8").lower()
        self.assertIn("discontinuity", worker_test)


if __name__ == "__main__":
    unittest.main(verbosity=2)
