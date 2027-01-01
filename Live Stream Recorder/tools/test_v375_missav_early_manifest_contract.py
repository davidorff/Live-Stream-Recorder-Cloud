#!/usr/bin/env python3
"""V375 contracts for early, body-verified missav HLS manifest detection."""
from __future__ import annotations
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app.py").read_text(encoding="utf-8")
BACKGROUND = (ROOT / "edge_extension" / "background.js").read_text(encoding="utf-8")
BRIDGE = (ROOT / "edge_extension" / "player_network_trace_bridge.js").read_text(encoding="utf-8")
EARLY = (ROOT / "edge_extension" / "missav_manifest_early_main.js").read_text(encoding="utf-8")
MANIFEST = json.loads((ROOT / "edge_extension" / "manifest.json").read_text(encoding="utf-8"))

class V375EarlyManifestContractTests(unittest.TestCase):
    def test_versioned_app_and_manifest(self):
        self.assertIn('APP_VERSION = "V377"', APP)
        self.assertEqual(MANIFEST["name"], "LiveStream Recorder Bridge V377")
        self.assertEqual(MANIFEST["version"], "0.59.0")
        matches = [
            row for row in MANIFEST["content_scripts"]
            if "missav_manifest_early_main.js" in row.get("js", [])
        ]
        self.assertEqual(len(matches), 1)
        row = matches[0]
        self.assertEqual(row["world"], "MAIN")
        self.assertEqual(row["run_at"], "document_start")
        self.assertTrue(row["all_frames"])
        self.assertTrue(any("missav123.com" in host for host in row["matches"]))

    def test_early_observer_checks_only_a_bounded_manifest_prefix(self):
        self.assertIn("const MAX_PREFIX_BYTES = 4096", EARLY)
        self.assertIn("function looksLikePlaylist(prefix)", EARLY)
        self.assertIn(r"/^#EXTM3U(?:\s|$)/i", EARLY)
        self.assertIn('source_type:"manifest-body-hls"', EARLY)
        self.assertIn('observer_scope:"missav-early-v375"', EARLY)
        self.assertIn("body_verified:true", EARLY)
        self.assertIn("reader.cancel()", EARLY)
        self.assertNotIn("body_b64", EARLY)
        self.assertNotIn("authorization:", EARLY.lower())
        self.assertNotIn("cookie:", EARLY.lower())
        self.assertNotIn("appendBuffer", EARLY)
        self.assertNotIn("sourcebuffer", EARLY.lower())

    def test_manifest_host_and_page_scope_exclude_ad_cdn(self):
        self.assertIn('host === "c.surrit.com"', EARLY)
        self.assertIn('host === "missav123.com"', EARLY)
        self.assertIn('sourceHostForScope === "c.surrit.com"', BACKGROUND)
        self.assertIn(r"missav123\.com", BACKGROUND)
        self.assertIn('candidate.observer_scope', BACKGROUND)

    def test_isolated_document_start_bridge_forwards_before_scope_activation(self):
        start = BRIDGE.index("const EARLY_HLS_MARKER_V375")
        end = BRIDGE.index("function stop()", start)
        early_listener = BRIDGE[start:end]
        self.assertIn("event.source !== window", early_listener)
        self.assertIn('type:"LSR_MEDIA_SOURCE_CANDIDATE"', early_listener)
        self.assertIn('observer_scope:"missav-early-v375"', early_listener)
        self.assertIn("chrome.runtime.sendMessage", early_listener)
        self.assertNotIn("scopeEnabledV350", early_listener)

    def test_background_accepts_only_verified_missav_scope_and_marks_frame_hls_recent(self):
        self.assertIn('"missav-early-v375","missav-worker-early-v376"', BACKGROUND)
        self.assertIn('candidate.body_verified !== true', BACKGROUND)
        self.assertIn("recentHlsDetectionByFrame.set(frameKey, Date.now())", BACKGROUND)
        self.assertIn('sourceType === ("manifest-body-" + protocol)', BACKGROUND)
        self.assertIn("enqueueHlsBridgeDelivery(payload)", BACKGROUND)
        self.assertNotIn("chrome.debugger", BACKGROUND)
        self.assertNotIn("debugger", MANIFEST.get("permissions", []))

    def test_existing_recording_and_timestamp_policies_remain_present(self):
        self.assertIn("def _record_ram_hls_epoch_chain(", APP)
        self.assertIn("def _record_disk_hls_engine_chain(", APP)
        self.assertIn("def _fetch_hls_manifest_text(", APP)
        self.assertIn("BROWSER_PLAYER_WORKER_SOURCE_CACHE_V356", APP)
        self.assertIn("BROWSER_PLAYER_WORKER_SOURCE_URL_CACHE_V363", APP)
        self.assertIn("unknown_preserves_input_clock=True", APP)
        self.assertIn("source_pts_dts_mutated=False", APP)
        self.assertIn("explicit_gap_recorded=True", APP)

if __name__ == "__main__":
    unittest.main(verbosity=2)
