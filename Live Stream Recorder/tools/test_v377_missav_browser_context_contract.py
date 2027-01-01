#!/usr/bin/env python3
"""V377 contracts for restoring exact Edge browser request context to missav HLS."""
from __future__ import annotations
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app.py").read_text(encoding="utf-8")
BACKGROUND = (ROOT / "edge_extension" / "background.js").read_text(encoding="utf-8")
BRIDGE = (ROOT / "edge_extension" / "player_network_trace_bridge.js").read_text(encoding="utf-8")
MANIFEST = json.loads((ROOT / "edge_extension" / "manifest.json").read_text(encoding="utf-8"))

class V377MissavBrowserContextTests(unittest.TestCase):
    def test_version_identity(self):
        self.assertIn('APP_VERSION = "V378"', APP)
        self.assertIn('const HLS_BRIDGE_VERSION = "V378"', BACKGROUND)
        self.assertIn('const HLS_BRIDGE_MANIFEST_VERSION = "0.60.0"', BACKGROUND)
        self.assertEqual(MANIFEST["name"], "LiveStream Recorder Bridge V378")
        self.assertEqual(MANIFEST["version"], "0.60.0")
        self.assertEqual(MANIFEST["action"]["default_title"], "LiveStream Recorder Bridge V378")

    def test_isolated_world_user_agent_fallback(self):
        expression = 'user_agent:String(event.data.user_agent || (typeof navigator !== "undefined" ? navigator.userAgent : "")).slice(0,512)'
        source = 'user_agent_context_source:event.data.user_agent ? "main-world" : "isolated-frame"'
        self.assertEqual(BRIDGE.count(expression), 2)
        self.assertEqual(BRIDGE.count(source), 2)
        self.assertNotIn("cookie:", BRIDGE.lower())
        self.assertNotIn("authorization:", BRIDGE.lower())

    def test_cache_is_bounded_volatile_and_short_lived(self):
        self.assertIn("const missavManifestRequestContextV377 = new Map()", BACKGROUND)
        self.assertIn("MISSAV_MANIFEST_CONTEXT_TTL_V377_MS = 90 * 1000", BACKGROUND)
        self.assertIn("MISSAV_MANIFEST_CONTEXT_MAX_V377 = 192", BACKGROUND)
        self.assertIn("function isMissavManifestRequestScopeV377(details)", BACKGROUND)
        self.assertIn("browserContextAllowedForV377 = browserContextAllowed || isMissavManifestRequestScopeV377(details)", BACKGROUND)
        self.assertIn("pruneMissavManifestRequestContextV377()", BACKGROUND)
        self.assertNotIn("chrome.storage.local", BACKGROUND[BACKGROUND.index("const missavManifestRequestContextV377"):BACKGROUND.index("function rememberRequest(details, onReady)")])

    def test_exact_origin_and_document_scope(self):
        self.assertIn("missavManifestRequestContextKeyV377(tabId, frameId, documentId, requestUrl.href)", BACKGROUND)
        self.assertIn("getMissavManifestRequestContextV378(tabId, frameId, requestDocumentId, url, pageUrl)", BACKGROUND)
        self.assertIn('requestHost === "c.surrit.com"', BACKGROUND)
        self.assertIn('pageHost === "missav123.com"', BACKGROUND)
        self.assertIn('!["xmlhttprequest", "other"].includes(requestType)', BACKGROUND)
        self.assertIn('!["GET", "HEAD"].includes(method)', BACKGROUND)
        self.assertIn("rememberMissavManifestRequestContextV377(details, context, browserContextAllowedForV377)", BACKGROUND)

    def test_only_exact_observed_context_is_forwarded(self):
        start = BACKGROUND.index("const requestDocumentId = String(sender.documentId")
        end = BACKGROUND.index("const bodyVerified =", start)
        block = BACKGROUND[start:end]
        self.assertIn("getMissavManifestRequestContextV378(tabId, frameId, requestDocumentId, url, pageUrl)", block)
        self.assertIn("bridgeUserAgent || exactRequestUserAgent || registeredFrameUserAgent || runtimeUserAgent", block)
        self.assertIn("bridgeUserAgent || exactRequestUserAgent || registeredFrameUserAgent || runtimeUserAgent", block)
        self.assertNotIn("appendBuffer", block)
        self.assertNotIn("SourceBuffer", block)
        context_start = BACKGROUND.index("const contextFallbackFields = []", start)
        context_end = BACKGROUND.index('observer_source:"verified-manifest-response-body"', context_start)
        context_block = BACKGROUND[context_start:context_end]
        self.assertIn("request_headers:exactBrowserContext ? exactBrowserContext.request_headers : {}", context_block)
        self.assertIn('cookie:exactBrowserContext ? exactBrowserContext.cookie : ""', context_block)
        self.assertIn('cookie_host:exactBrowserContext ? exactBrowserContext.cookie_host : ""', context_block)
        self.assertIn("browser_request_context_source:exactBrowserContext", context_block)

    def test_diagnostics_record_source_not_secret_values(self):
        self.assertIn("HLS_BROWSER_REQUEST_CONTEXT_PROFILE_V378", APP)
        self.assertIn("user_agent_context_source={user_agent_context_source}", APP)
        self.assertIn("browser_request_context_source={browser_request_context_source}", APP)
        self.assertIn("header_values_logged=False", APP)
        self.assertIn("cookie_value_logged=False", APP)
        for value in ("main-world", "isolated-frame", "exact-webrequest", "extension-runtime", "unavailable",
                      "registered-frame", "same-document-fallback", "exact-webrequest-pre-registration", "unknown"):
            self.assertIn(f'"{value}"', APP)

    def test_existing_engine_and_privacy_policies_are_retained(self):
        self.assertIn("def _record_ram_hls_epoch_chain(", APP)
        self.assertIn("def _record_disk_hls_engine_chain(", APP)
        self.assertIn("unknown_preserves_input_clock=True", APP)
        self.assertIn("source_pts_dts_mutated=False", APP)
        self.assertIn("explicit_gap_recorded=True", APP)
        self.assertNotIn("chrome.debugger", BACKGROUND)
        self.assertNotIn("debugger", MANIFEST.get("permissions", []))
        self.assertNotIn("appendBuffer", BACKGROUND)

if __name__ == "__main__":
    unittest.main(verbosity=2)
