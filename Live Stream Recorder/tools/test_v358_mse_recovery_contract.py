# -*- coding: utf-8 -*-
"""V359 desktop integration, capture finalization and fast-retry policy contract."""
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app.py").read_text(encoding="utf-8")
HELPER = (ROOT / "mse_lossless_recovery.py").read_text(encoding="utf-8")


class V358MseRecoveryContractTests(unittest.TestCase):
    def test_desktop_version_and_recovery_helper_are_integrated(self):
        self.assertIn('APP_VERSION = "V369"', APP)
        self.assertIn("from mse_lossless_recovery import recover_mse_track_payloads_v359", APP)
        self.assertIn("def _v360_write_mse_recovery_snapshot(", APP)
        self.assertIn("recover_mse_track_payloads_v359(", APP)
        self.assertIn("HLS_MSE_TRACKWISE_RECOVERY_V360_FINALIZED", APP)
        self.assertIn("HLS_MSE_TRACKWISE_RECOVERY_V360_PARTIAL_FINALIZED", APP)
    def test_only_exact_poorgd_serial_endlist_uses_fast_fragment_budget(self):
        self.assertIn(
            "fragment_retry_limit = 2 if poorcdn_serial_fragment_mode else 32",
            APP,
        )
        self.assertIn('"--fragment-retries", str(fragment_retry_limit)', APP)
        self.assertIn('f"fragment_retries={fragment_retry_limit};', APP)
        self.assertIn("fragment_retry_limit}-attempts", APP)

    def test_track_candidates_are_never_called_complete_or_muxed(self):
        self.assertIn('"complete_recording": False', HELPER)
        self.assertIn('"muxed_audio_video": False', HELPER)
        self.assertIn('"duration_completeness_established": False', HELPER)
        self.assertIn('"ffmpeg_used": False', HELPER)
        self.assertIn('"reencoded": False', HELPER)
        self.assertIn('"source_payloads_modified": False', HELPER)
        self.assertIn("source_payloads_deleted=False", APP)

    def test_original_mse_evidence_paths_and_hashes_are_required(self):
        self.assertIn('"mse_append_payload_v342"', HELPER)
        self.assertIn('f"source-{source_id:06d}"', APP)
        self.assertIn('f"buffer-{buffer_id:06d}"', APP)
        self.assertIn('".bin.json"', APP)
        self.assertIn('"payload_complete") is not True', HELPER)
        self.assertIn('"append_success") is not True', HELPER)
        self.assertIn("_sha256_file(payload_path)", HELPER)
        self.assertIn("append-sequence-gap-before-", HELPER)
        self.assertIn("evidence_root=None", HELPER)
        self.assertIn("evidence_root=Path(evidence_root)", APP)
    def test_mse_upload_route_remains_disabled_under_v362(self):
        marker = 'if route == "/hls_mse_append_payload_v342":'
        self.assertIn(marker, APP)
        self.assertIn("HLS_MSE_PAYLOAD_CAPTURE_DISABLED_V362", APP)
        self.assertIn("request_rejected=True; payload_read=False; payload_saved=False", APP)
        self.assertIn('self._json_reply(410, {"ok": False, "error": "MSE payload capture disabled in V362"})', APP)

        positions = []
        cursor = 0
        while True:
            cursor = APP.find(marker, cursor)
            if cursor < 0:
                break
            positions.append(cursor)
            cursor += len(marker)
        self.assertGreaterEqual(len(positions), 2)
        for start in positions:
            end = APP.find(chr(10) + "            return", start)
            self.assertGreater(end, start)
            route_block = APP[start:end]
            self.assertIn("payload_read=False", route_block)
            self.assertIn("payload_saved=False", route_block)
            self.assertIn("self._json_reply(410", route_block)
            self.assertNotIn("self._read_local_json", route_block)
            self.assertNotIn("_v342_mse_transfer_chunk(", route_block)
    def test_late_append_status_does_not_downgrade_complete_payload(self):
        self.assertIn(
            'metadata["payload_complete"] = metadata.get("payload_complete") is True or metadata.get("complete") is True',
            APP,
        )
        self.assertIn('metadata["payload_sha256"] = str(', APP)
        status_fn = APP[APP.index("def _v342_mse_update_append_status"):APP.index("def _v342_mse_existing_transfer_ack")]
        self.assertIn("metadata.update(status)", status_fn)
        self.assertIn('"append_success": success if isinstance(success, bool) else None', status_fn)

    def test_nested_retry_policy_is_available_to_outer_finalizer(self):
        self.assertIn('rec["ytdlp_fragment_retry_limit"] = int(fragment_retry_limit)', APP)
        self.assertIn('rec["ytdlp_poorcdn_serial_fragment_mode"] = bool(poorcdn_serial_fragment_mode)', APP)
        self.assertIn('rec.get("ytdlp_fragment_retry_limit", 32)', APP)
        self.assertIn("retry_limit_for_error", APP)

    def test_browser_and_ytdlp_failure_policies_remain_separate(self):
        self.assertIn("YTDLP_REMOTE_FALLBACK_BLOCKED_UNAVAILABLE_FRAGMENT", APP)
        self.assertIn("sequence_skip=False", APP)
        self.assertIn("HLS_MSE_TRACKWISE_RECOVERY_V360_UNAVAILABLE", APP)
        self.assertNotIn("chrome.debugger", (ROOT / "edge_extension" / "background.js").read_text(encoding="utf-8"))
    def test_capture_waits_for_pending_mse_appends_before_recovery(self):
        self.assertIn("_V342_MSE_CAPTURE_LAST_ACTIVITY = {}", APP)
        self.assertIn("def _v360_mse_activity_snapshot(", APP)
        self.assertIn("_V342_MSE_PAYLOAD_TRANSFERS", APP)
        worker_start = APP.index("def _v360_mse_deferred_recovery_worker(")
        worker_end = APP.index("def _v360_start_deferred_mse_recovery(", worker_start)
        worker = APP[worker_start:worker_end]
        self.assertIn('lifecycle.get("terminal") is True', worker)
        self.assertIn("not in_flight", worker)
        self.assertIn("quiet_seconds >= _V360_MSE_TERMINAL_QUIET_SECONDS", worker)
        self.assertIn("HLS_MSE_DEFERRED_RECOVERY_V360_DRAIN_INCOMPLETE", worker)
        self.assertIn("time.sleep(_V360_MSE_RECOVERY_POLL_SECONDS)", worker)
        snapshot = APP[APP.index("def _v360_write_mse_recovery_snapshot("):worker_start]
        self.assertIn("recover_mse_track_payloads_v359(", snapshot)
        self.assertIn("source_payloads_modified=False", snapshot)
        self.assertIn("source_payloads_deleted=False", snapshot)

if __name__ == "__main__":
    unittest.main(verbosity=2)
