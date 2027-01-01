#!/usr/bin/env python3
"""V378 contracts for Missav pre-registration request context and passive pause/seek diagnostics."""
from __future__ import annotations
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app.py").read_text(encoding="utf-8")
BACKGROUND = (ROOT / "edge_extension" / "background.js").read_text(encoding="utf-8")
FRAME_BRIDGE = (ROOT / "edge_extension" / "player_network_trace_bridge.js").read_text(encoding="utf-8")
MEDIA_BRIDGE = (ROOT / "edge_extension" / "media_observer_bridge.js").read_text(encoding="utf-8")
PLAYER_STATE = (ROOT / "edge_extension" / "player_state_diagnostics_main.js").read_text(encoding="utf-8")
MANIFEST = json.loads((ROOT / "edge_extension" / "manifest.json").read_text(encoding="utf-8"))

class V378MissavPreRegistrationTests(unittest.TestCase):
    def test_versions(self):
        self.assertIn('APP_VERSION = "V378"', APP)
        self.assertIn('const HLS_BRIDGE_VERSION = "V378"', BACKGROUND)
        self.assertIn('const HLS_BRIDGE_MANIFEST_VERSION = "0.60.0"', BACKGROUND)
        self.assertEqual(MANIFEST["name"], "LiveStream Recorder Bridge V378")
        self.assertEqual(MANIFEST["version"], "0.60.0")

    def test_pre_registration_gate_is_user_selected_and_exactly_scoped(self):
        start = BACKGROUND.index("function v350ShouldObserveNetwork(details)")
        end = BACKGROUND.index("\nfunction v350TrimScopeFrames", start)
        gate = BACKGROUND[start:end]
        self.assertIn("if (row) return tabId === V350_ACTIVE_TAB_ID || row.recording_active === true", gate)
        self.assertIn("(tabId === V350_ACTIVE_TAB_ID || v350IntentActive(tabId)) &&", gate)
        self.assertIn("isMissavManifestRequestScopeV377(details)", gate)
        scope_start = BACKGROUND.index("function isMissavManifestRequestScopeV377(details)")
        scope_end = BACKGROUND.index("function rememberMissavManifestRequestContextV377", scope_start)
        scope = BACKGROUND[scope_start:scope_end]
        for token in ('requestHost === "c.surrit.com"', 'pageHost === "missav123.com"',
                      '["xmlhttprequest", "other"].includes(requestType)',
                      '["GET", "HEAD"].includes(method)', 'requestUrl.protocol === "https:"'):
            self.assertIn(token, scope)

    def test_registered_frame_retains_only_validated_user_agent(self):
        self.assertIn("row.user_agent = registeredUserAgent", BACKGROUND)
        self.assertIn('user_agent:String(navigator.userAgent||"").slice(0,512)', FRAME_BRIDGE)
        self.assertIn('typeof navigator !== "undefined" ? navigator.userAgent : ""', MEDIA_BRIDGE)
        self.assertIn("const registeredFrameUserAgent = scopeFrame", BACKGROUND)
        self.assertIn("? safeMissavUserAgentV377(scopeFrame.user_agent)", BACKGROUND)
        self.assertIn("observedRequestUserAgentSource", BACKGROUND)
        self.assertIn('exactRequestUserAgentSource === "exact-webrequest"', BACKGROUND)
        self.assertIn("registeredFrameUserAgent || exactRequestUserAgent || runtimeUserAgent", BACKGROUND)

    def test_worker_document_id_fallback_stays_bound_to_current_page_frame(self):
        start = BACKGROUND.index("function getMissavManifestRequestContextV378(")
        end = BACKGROUND.index("\nfunction rememberRequest(details, onReady)", start)
        block = BACKGROUND[start:end]
        for token in (
            "getMissavManifestRequestContextV377(tabId, frameId, documentId, url)",
            "currentFrame.document_id !== currentDocumentId",
            "![currentPageIdentity, pageOriginIdentity].includes(currentFrame.page_identity)",
            "row.tab_id) !== Number(tabId)",
            "row.frame_id) !== Number(frameId)",
            "row.url !== requestUrl.href",
            "seenAt < registeredAt - 8000",
            "now - seenAt > MISSAV_MANIFEST_CONTEXT_TTL_V377_MS",
            'cookie:""',
        ):
            self.assertIn(token, block)
        self.assertIn('browser_request_context_source:"exact-webrequest-pre-registration"', block)

    def test_recording_activation_refresh_uses_the_authenticated_frame_cookie_scope(self):
        start = BACKGROUND.index("function refreshMissavManifestContextForRecordingFrameV378(")
        end = BACKGROUND.index("\nfunction v350ScanTab", start)
        block = BACKGROUND[start:end]
        self.assertIn("tab_id:Number(tabId), frame_id:Number(frameId)", block)
        self.assertIn('document_id:String(documentId || "").slice(0,256)', block)
        self.assertIn("withCandidateCookieContext(row.url, context", block)
        self.assertIn("row.refresh_attempts || 0) >= 3", block)
        self.assertIn("now - Number(row.last_refresh_at) < 5000", block)
        self.assertIn("refreshMissavManifestContextForRecordingFrameV378(", BACKGROUND)
        self.assertIn("if(row.recording_active){", BACKGROUND)
        self.assertNotIn("cookie_value=", APP)

    def test_initial_http_403_retries_only_once_with_newer_same_player_context(self):
        start = APP.index('elif not preflight_ok and _hls_http_status_from_exception_v368(preflight_detail) == 403:')
        end = APP.index('emit(\n                "HLS_DISK_INITIAL_PREFLIGHT_RESULT"', start)
        block = APP[start:end]
        self.assertIn("retry_budget=1", block)
        self.assertIn("wait_seconds=5.0", block)
        self.assertIn("_wait_for_hls_request_context_refresh(", block)
        self.assertIn("_apply_hls_request_context_variant(rec, refreshed_context)", block)
        self.assertIn("preflight_ok, preflight_detail = probe_fresh_live_source(initial=True)", block)
        self.assertIn("no-newer-same-player-same-stream-browser-context", block)
        self.assertIn("retry_not_attempted=True", block)

    def test_python_reports_context_provenance_without_sensitive_values(self):
        self.assertIn("HLS_BROWSER_REQUEST_CONTEXT_PROFILE_V378", APP)
        self.assertIn("pre_registration_context={pre_registration_context}", APP)
        self.assertIn("request_header_names=", APP)
        self.assertIn("header_values_logged=False", APP)
        self.assertIn("cookie_value_logged=False", APP)
        self.assertIn('"exact-webrequest-pre-registration"', APP)
        self.assertIn('"registered-frame"', APP)
        self.assertNotIn("cookie_value=", APP)

    def test_play_seek_rate_events_are_passive_only(self):
        for stage in ('"play"', '"seeking"', '"seeked"', '"ratechange"'):
            self.assertIn(stage, PLAYER_STATE)
            self.assertIn(stage, BACKGROUND)
        self.assertNotIn("video.pause(", PLAYER_STATE)
        self.assertNotIn("video.play(", PLAYER_STATE)
        self.assertNotIn("video.currentTime =", PLAYER_STATE)
        self.assertIn("playback_rate:boundedNumber(video.playbackRate, 16, 1)", PLAYER_STATE)
        self.assertIn("default_playback_rate:boundedNumber(video.defaultPlaybackRate, 16, 1)", PLAYER_STATE)
        self.assertIn("playback_rate={playback_rate:.3f}", APP)
        self.assertIn("default_playback_rate={default_playback_rate:.3f}", APP)
        self.assertNotIn("chrome.debugger", BACKGROUND)
        self.assertNotIn("debugger", MANIFEST.get("permissions", []))

    def test_recording_engine_and_timestamp_policies_are_unchanged(self):
        self.assertIn("def _record_ram_hls_epoch_chain(", APP)
        self.assertIn("def _record_disk_hls_engine_chain(", APP)
        self.assertIn("unknown_preserves_input_clock=True", APP)
        self.assertIn("source_pts_dts_mutated=False", APP)
        self.assertIn("explicit_gap_recorded=True", APP)

if __name__ == "__main__":
    unittest.main(verbosity=2)
