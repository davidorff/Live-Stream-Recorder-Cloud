#!/usr/bin/env python3
"""V368 regression contracts for browser-context races and one initial HLS HTTP 400 retry."""
from __future__ import annotations

import ast
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP_PATH = ROOT / "app.py"
APP = APP_PATH.read_text(encoding="utf-8")
APP_TREE = ast.parse(APP, filename=str(APP_PATH))
BACKGROUND = (ROOT / "edge_extension" / "background.js").read_text(encoding="utf-8")
MANIFEST = __import__("json").loads(
    (ROOT / "edge_extension" / "manifest.json").read_text(encoding="utf-8")
)
ENGINE = (ROOT / "hls_engine" / "engine.py").read_text(encoding="utf-8")


def _load_status_helper():
    node = next(
        item for item in APP_TREE.body
        if isinstance(item, ast.FunctionDef)
        and item.name == "_hls_http_status_from_exception_v368"
    )
    namespace = {"re": re}
    exec(compile(ast.Module(body=[node], type_ignores=[]), str(APP_PATH), "exec"), namespace)
    return namespace[node.name]


class _HttpError(Exception):
    def __init__(self, status: int):
        super().__init__("synthetic HTTP error")
        self.code = status


class _WrappedHlsError(Exception):
    pass


class HlsInitialHttp400ContextRetryTests(unittest.TestCase):
    def test_http_status_extractor_reads_wrapped_http_error_without_broad_retry(self):
        extract = _load_status_helper()
        wrapped = _WrappedHlsError("manifest-network-retries-exhausted-2-http-400")
        wrapped.__cause__ = _HttpError(400)
        self.assertEqual(extract(wrapped), 400)
        self.assertEqual(extract(_HttpError(403)), 403)
        self.assertEqual(extract("manifest-network-retries-exhausted-2-http-429"), 429)
        self.assertEqual(extract("no-http-status"), 0)

    def test_ram_start_retries_only_one_initial_http_400_with_new_context(self):
        start = APP.index("def _record_ram_hls_epoch_chain(")
        end = APP.index("def _record_disk_hls_engine_chain(", start)
        block = APP[start:end]
        self.assertIn("for initial_attempt in range(2):", block)
        self.assertIn("_hls_http_status_from_exception_v368(initial_exc) == 400", block)
        self.assertIn("_wait_for_hls_request_context_refresh(", block)
        self.assertIn("wait_seconds=2.5", block)
        self.assertIn("RAM_HLS_INITIAL_HTTP_400_CONTEXT_RETRY_V368", block)
        self.assertIn("retry_budget=1", block)
        self.assertIn("output_bytes=0", block)
        self.assertIn("retry_only_with_newer_same_stream_browser_context=True", block)
        self.assertIn("reason=no-newer-same-stream-browser-request-context", block)
        self.assertIn("zero_byte_recording_prevented=True", block)

    def test_disk_start_retries_only_one_initial_http_400_with_new_context(self):
        start = APP.index("def _record_disk_hls_engine_chain(")
        # This function is long and nested; use the next top-level method boundary.
        end = APP.find("\n    def ", start + 8)
        block = APP[start:end if end >= 0 else len(APP)]
        self.assertIn("_hls_http_status_from_exception_v368(preflight_detail) == 400", block)
        self.assertIn("_wait_for_hls_request_context_refresh(", block)
        self.assertIn("wait_seconds=2.5", block)
        self.assertIn("HLS_DISK_INITIAL_HTTP_400_CONTEXT_RETRY_V368", block)
        self.assertIn("retry_budget=1", block)
        self.assertIn("output_bytes=0", block)
        self.assertIn("retry_only_with_newer_same_stream_browser_context=True", block)
        self.assertIn("reason=no-newer-same-stream-browser-request-context", block)
        self.assertIn("close_current_session()", block)
        self.assertIn("mark_chain_incomplete(", block)

    def test_request_context_refresh_is_same_stream_fresh_and_bounded(self):
        start = APP.index("def _latest_hls_request_context_variant(")
        end = APP.index("\ndef _wait_for_hls_request_context_refresh(", start)
        block = APP[start:end]
        self.assertIn("stream_identity(variant_url) != wanted_identity", block)
        self.assertIn("last_seen <= float(since or 0) + 0.001", block)
        self.assertIn("now - last_seen > 90.0", block)
        self.assertIn("signed_url_expired(variant_url)", block)
        self.assertIn("_hls_request_context_differs(current, variant)", block)

        wait_start = APP.index("def _wait_for_hls_request_context_refresh(")
        wait_end = APP.index("\ndef _apply_hls_request_context_variant(", wait_start)
        wait_block = APP[wait_start:wait_end]
        self.assertIn("min(2.5, float(wait_seconds))", wait_block)
        self.assertIn("time.sleep(0.10)", wait_block)
        self.assertIn("wanted_identity = stream_identity(current_url)", wait_block)
        self.assertIn("for row_key, row in SHARED.urls.items():", wait_block)
        self.assertIn("same_hls_player_source_page_context(active_stream, row)", wait_block)
        self.assertIn("_source_variants(row, row_url)", wait_block)

    def test_selected_frame_nonsecret_headers_are_available_before_recording_poll(self):
        self.assertIn("const scopeFrame = v350FindScopeFrame(details);", BACKGROUND)
        self.assertIn("const browserContextAllowed = !!scopeFrame", BACKGROUND)
        self.assertIn("origin: browserContextAllowed ?", BACKGROUND)
        self.assertIn("user_agent: browserContextAllowed ?", BACKGROUND)
        self.assertIn("request_headers: browserContextAllowed ?", BACKGROUND)
        self.assertIn("const rawRequestCookie = recordingFrame && knownMediaPath", BACKGROUND)
        self.assertIn("cookie_lookup_attempted: recordingFrame && (knownMediaPath || !!rawRequestCookie)", BACKGROUND)
        self.assertIn('callback({...ready,cookie:"",cookie_host:"",cookie_source:"none"});', BACKGROUND)
        self.assertIn("Credential material remains unavailable until recording is active.", BACKGROUND)
        self.assertNotIn('callback({...ready,cookie:"",cookie_host:"",cookie_source:"none",request_headers:{}});', BACKGROUND)

    def test_browser_client_hint_headers_are_sanitized_and_forwardable(self):
        for header in (
            "sec-ch-ua", "sec-ch-ua-mobile", "sec-ch-ua-platform",
            "sec-ch-ua-full-version-list", "sec-ch-ua-platform-version",
            "sec-fetch-user", "priority",
        ):
            with self.subTest(header=header):
                self.assertIn(f'"{header}"', BACKGROUND)
                self.assertIn(f'"{header}":', APP)

        self.assertIn("def _emit_request_context_profile(", ENGINE)
        self.assertIn('"safe_extra_header_names": header_names', ENGINE)
        self.assertIn('"header_values_logged": False', ENGINE)
        self.assertIn('"cookie_value_logged": False', ENGINE)

    def test_release_keeps_bridge_identity_and_no_cdp(self):
        self.assertEqual(MANIFEST["name"], "LiveStream Recorder Bridge V368")
        self.assertEqual(MANIFEST["version"], "0.55.0")
        self.assertEqual(MANIFEST["action"]["default_title"], "LiveStream Recorder Bridge V368")
        self.assertNotIn("debugger", MANIFEST.get("permissions", []))
        self.assertNotIn("chrome.debugger", BACKGROUND)
        self.assertIn('const HLS_BRIDGE_VERSION = "V368";', BACKGROUND)
        self.assertIn('const HLS_BRIDGE_MANIFEST_VERSION = "0.55.0";', BACKGROUND)


if __name__ == "__main__":
    unittest.main(verbosity=2)
