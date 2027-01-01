#!/usr/bin/env python3
"""V379 regression contracts for exact Missav manifest replay, UA and passive media diagnostics."""
from __future__ import annotations
import ast
import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app.py").read_text(encoding="utf-8")
BACKGROUND = (ROOT / "edge_extension" / "background.js").read_text(encoding="utf-8")
MEDIA_BRIDGE = (ROOT / "edge_extension" / "media_observer_bridge.js").read_text(encoding="utf-8")
PLAYER_STATE = (ROOT / "edge_extension" / "player_state_diagnostics_main.js").read_text(encoding="utf-8")
MANIFEST = json.loads((ROOT / "edge_extension" / "manifest.json").read_text(encoding="utf-8"))


def load_status_parser():
    tree = ast.parse(APP)
    node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_hls_http_status_from_exception_v368")
    isolated = ast.Module(body=[node], type_ignores=[])
    namespace = {"re": re}
    exec(compile(isolated, "app.py", "exec"), namespace)
    return namespace[node.name]


class V379MissavReplayTests(unittest.TestCase):
    def test_v379_version_and_manifest(self):
        self.assertIn('APP_VERSION = "V379"', APP)
        self.assertIn('const HLS_BRIDGE_VERSION = "V379"', BACKGROUND)
        self.assertIn('const HLS_BRIDGE_MANIFEST_VERSION = "0.61.0"', BACKGROUND)
        self.assertEqual(MANIFEST["name"], "LiveStream Recorder Bridge V379")
        self.assertEqual(MANIFEST["version"], "0.61.0")
        self.assertEqual(MANIFEST["action"]["default_title"], "LiveStream Recorder Bridge V379")

    def test_normal_edge_user_agent_is_not_filtered_as_newline(self):
        self.assertIn('not any(ch in user_agent for ch in "\\r\\n")', APP)
        self.assertNotIn('not any(ch in user_agent for ch in "\\\\r\\\\n")', APP)
        edge_ua = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/159.0.0.0 Safari/537.36 Edg/159.0.0.0"
        accepted = edge_ua[:1024] if not any(ch in edge_ua for ch in "\r\n") else ""
        self.assertEqual(accepted, edge_ua)
        self.assertEqual("bad\nua"[:1024] if not any(ch in "bad\nua" for ch in "\r\n") else "", "")

    def test_body_verified_manifest_has_bounded_exact_identity_cache(self):
        self.assertIn("const missavVerifiedManifestCandidatesV379 = new Map()", BACKGROUND)
        self.assertIn("MISSAV_VERIFIED_MANIFEST_TTL_V379_MS = 90 * 1000", BACKGROUND)
        self.assertIn("MISSAV_VERIFIED_MANIFEST_MAX_V379 = 96", BACKGROUND)
        self.assertIn("function rememberMissavVerifiedManifestCandidateV379(", BACKGROUND)
        block_start = BACKGROUND.index("function rememberMissavVerifiedManifestCandidateV379(")
        block_end = BACKGROUND.index("function replayMissavVerifiedManifestCandidatesAfterFrameRegisterV379(", block_start)
        block = BACKGROUND[block_start:block_end]
        for token in ("parsed.protocol !== \"https:\"", "host === \"c.surrit.com\"",
                      "sourceType || \"\") !== \"manifest-body-hls\"", "page_url_identity:pageIdentity",
                      "body_verified:true", "cookie", "pruneMissavVerifiedManifestCandidatesV379(now)"):
            if token == "cookie":
                self.assertNotIn("cookie:", block)
            else:
                self.assertIn(token, block)

    def test_replay_requires_same_tab_frame_document_and_page(self):
        start = BACKGROUND.index("function replayMissavVerifiedManifestCandidatesAfterFrameRegisterV379(")
        end = BACKGROUND.index("function missavManifestPageIdentityV378(", start)
        # Both helpers are adjacent to the original page identity declaration.
        block = BACKGROUND[start:end]
        for token in ("Number(row.tab_id) !== Number(tabId)", "Number(row.frame_id) !== Number(frameId)",
                      'String(row.document_id || "") !== doc', "row.page_url_identity !== pageIdentity",
                      "row.body_verified !== true", "row.replayed_after_register === true",
                      'cookie:""', 'pre_registration_context:true', 'sendDetected(details,context,"hls"'):
            self.assertIn(token, block)
        self.assertIn("replayMissavVerifiedManifestCandidatesAfterFrameRegisterV379(", BACKGROUND)

    def test_cookie_refresh_is_after_recording_and_exact_candidate_only(self):
        start = BACKGROUND.index("function refreshMissavManifestContextForRecordingFrameV379(")
        end = BACKGROUND.index("\nfunction v350ScanTab", start)
        block = BACKGROUND[start:end]
        self.assertIn("if (!frameRow || frameRow.recording_active !== true) return 0", block)
        self.assertIn("Number(row.tab_id) !== Number(tabId)", block)
        self.assertIn("Number(row.frame_id) !== Number(frameId)", block)
        self.assertIn('String(row.document_id || "") !== doc', block)
        self.assertIn("row.page_url_identity !== pageIdentity", block)
        self.assertIn("Number(row.refresh_attempts || 0) >= 3", block)
        self.assertIn("now - Number(row.last_refresh_at) < 5000", block)
        self.assertIn("withCandidateCookieContext(row.url, context", block)
        self.assertIn("refreshMissavManifestContextForRecordingFrameV379(", BACKGROUND)
        cookie_scope = BACKGROUND[BACKGROUND.index("function withCandidateCookieContext("):BACKGROUND.index("function observedMediaHintKey(")]
        self.assertIn("v350IsRecordingFrame({tabId:ready.tab_id,frameId:ready.frame_id,documentId:ready.document_id})", cookie_scope)

    def test_play_seek_ratechange_forwarded_through_every_bridge_layer(self):
        for stage in ('"play"', '"seeking"', '"seeked"', '"ratechange"'):
            self.assertIn(stage, PLAYER_STATE)
            self.assertIn(stage, MEDIA_BRIDGE)
            self.assertIn(stage, BACKGROUND)
        self.assertIn("playback_rate:bounded(raw.playback_rate,16)", MEDIA_BRIDGE)
        self.assertIn("default_playback_rate:bounded(raw.default_playback_rate,16)", MEDIA_BRIDGE)
        self.assertIn("playback_rate:bounded(d.playback_rate,16)", BACKGROUND)
        self.assertIn("default_playback_rate:bounded(d.default_playback_rate,16)", BACKGROUND)
        self.assertNotIn("video.pause(", PLAYER_STATE)
        self.assertNotIn("video.play(", PLAYER_STATE)
        self.assertNotIn("video.currentTime =", PLAYER_STATE)

    def test_http_status_parser_handles_engine_and_wrapper_tokens(self):
        parser = load_status_parser()
        self.assertEqual(parser("HTTPError:http-403 at https://c.surrit.com/path?token=<redacted>"), 403)
        self.assertEqual(parser("HTTP Error 403: Forbidden"), 403)
        self.assertEqual(parser("manifest-http-unexpected-status-403"), 403)
        self.assertEqual(parser("status=403"), 403)
        self.assertEqual(parser("unrelated id 403 in request"), 0)

    def test_initial_preflight_status_and_retry_reason_are_diagnostic(self):
        self.assertIn("HLS_DISK_INITIAL_PREFLIGHT_CLASSIFIED_V379", APP)
        self.assertIn("preflight_http_status_v379 = _hls_http_status_from_exception_v368(preflight_detail)", APP)
        self.assertIn("elif not preflight_ok and preflight_http_status_v379 == 403:", APP)
        self.assertIn("HLS_DISK_INITIAL_CONTEXT_RETRY_NOT_APPLICABLE_V379", APP)
        self.assertIn("retry_403_eligible=", APP)
        self.assertNotIn("cookie_value=", APP)

    def test_no_debugger_mse_recording_or_ad_promotion(self):
        self.assertNotIn("chrome.debugger", BACKGROUND)
        self.assertNotIn("debugger", MANIFEST.get("permissions", []))
        self.assertIn("body_verified === true", BACKGROUND)
        self.assertIn('String(sourceType || "") !== "manifest-body-hls"', BACKGROUND)


if __name__ == "__main__":
    unittest.main(verbosity=2)
