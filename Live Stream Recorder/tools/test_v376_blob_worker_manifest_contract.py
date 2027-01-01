#!/usr/bin/env python3
"""V376 contracts for body-verified HLS manifests inside missav Blob Workers."""
from __future__ import annotations
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app.py").read_text(encoding="utf-8")
BACKGROUND = (ROOT / "edge_extension" / "background.js").read_text(encoding="utf-8")
BRIDGE = (ROOT / "edge_extension" / "player_network_trace_bridge.js").read_text(encoding="utf-8")
WORKER = (ROOT / "edge_extension" / "blob_worker_webcrypto_metadata_main.js").read_text(encoding="utf-8")
MANIFEST = json.loads((ROOT / "edge_extension" / "manifest.json").read_text(encoding="utf-8"))

class V376BlobWorkerManifestContractTests(unittest.TestCase):
    def test_v376_versions_are_consistent(self):
        self.assertIn('APP_VERSION = "V376"', APP)
        self.assertIn('const HLS_BRIDGE_VERSION = "V376"', BACKGROUND)
        self.assertIn('const HLS_BRIDGE_MANIFEST_VERSION = "0.58.0"', BACKGROUND)
        self.assertEqual(MANIFEST["name"], "LiveStream Recorder Bridge V376")
        self.assertEqual(MANIFEST["version"], "0.58.0")
        self.assertEqual(MANIFEST["action"]["default_title"], "LiveStream Recorder Bridge V376")

    def test_worker_observer_is_inside_existing_blob_worker_bootstrap(self):
        self.assertIn("function buildBootstrapSource(sourceUrl, workerId)", WORKER)
        self.assertIn("PAGE_HOST_V376", WORKER)
        self.assertIn("inspectWorkerFetchHlsManifestV376", WORKER)
        self.assertIn("inspectWorkerXhrHlsManifestV376", WORKER)
        self.assertIn("worker-hls-manifest", WORKER)
        self.assertIn("inspectWorkerFetchHlsManifestV376(response,responseUrl)", WORKER)
        self.assertIn("inspectWorkerXhrHlsManifestV376(xhr,request,responseUrl,mime,value)", WORKER)

    def test_worker_checks_bounded_body_prefix_and_emits_metadata_only(self):
        self.assertIn("MAX_HLS_MANIFEST_PREFIX_V376 = 4096", WORKER)
        self.assertIn("MAX_HLS_MANIFEST_DECLARED_V376 = 2097152", WORKER)
        self.assertIn("response.clone()", WORKER)
        self.assertIn("reader.cancel()", WORKER)
        worker_template_normalized = WORKER.replace("\\\\", "\\").replace('\\\"', '"')
        self.assertIn(r"/^#EXTM3U(?:\s|$)/i", worker_template_normalized)
        self.assertIn(r"/mpegurl|vnd\.apple\.mpegurl/i", worker_template_normalized)
        self.assertIn(r"if (/^audio\//i.test(mime) && !mpegUrl)", worker_template_normalized)
        event_pos = worker_template_normalized.index("worker-hls-manifest")
        event_start = worker_template_normalized.rfind("port.postMessage({", 0, event_pos)
        event_end = worker_template_normalized.index("});", event_pos)
        self.assertGreaterEqual(event_start, 0)
        event_block = worker_template_normalized[event_start:event_end]
        for field in ("worker_id:WORKER_ID", "url,", "mime:", "source_type:", "body_verified:true"):
            self.assertIn(field, event_block)
        self.assertNotIn("body_b64", event_block)
        self.assertNotIn("payload:", event_block)
        self.assertIn('host === "c.surrit.com"', worker_template_normalized)
        self.assertIn('pageHost === "missav123.com"', worker_template_normalized)
        self.assertIn(r'/\.(?:ts|m4s|mp4|m4a|cmfv|cmfa|fmp4', worker_template_normalized)

    def test_worker_relay_and_isolated_bridge_validate_exact_scope(self):
        self.assertIn('__LSR_MISSAV_WORKER_HLS_MANIFEST_V376__', WORKER)
        self.assertIn('observer_scope:"missav-worker-early-v376"', WORKER)
        self.assertIn('WORKER_HLS_MARKER_V376', BRIDGE)
        self.assertIn('observer_scope !== "missav-worker-early-v376"', BRIDGE)
        self.assertIn('type:"LSR_MEDIA_SOURCE_CANDIDATE"', BRIDGE)
        self.assertIn('missav-worker-early-v376', BACKGROUND)
        self.assertIn('missavVerifiedScopes.has(observerScope)', BACKGROUND)
        self.assertIn('recentHlsDetectionByFrame.set(frameKey, Date.now())', BACKGROUND)

    def test_existing_privacy_and_recorder_policies_remain(self):
        self.assertNotIn("chrome.debugger", BACKGROUND)
        self.assertNotIn("debugger", MANIFEST.get("permissions", []))
        self.assertIn("def _record_ram_hls_epoch_chain(", APP)
        self.assertIn("def _record_disk_hls_engine_chain(", APP)
        self.assertIn("BROWSER_PLAYER_WORKER_SOURCE_CACHE_V356", APP)
        self.assertIn("BROWSER_PLAYER_WORKER_SOURCE_URL_CACHE_V363", APP)
        self.assertIn("unknown_preserves_input_clock=True", APP)
        self.assertIn("source_pts_dts_mutated=False", APP)
        self.assertIn("explicit_gap_recorded=True", APP)

if __name__ == "__main__":
    unittest.main(verbosity=2)
