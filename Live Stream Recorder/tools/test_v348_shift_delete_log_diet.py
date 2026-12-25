"""V348 log-compaction and Shift+Delete regression contracts."""
import ast
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from hls_diagnostic_compaction import (  # noqa: E402
    compact_hls_diag_detail_v348,
    diagnostic_compaction_schema_v348,
)


class DiagnosticCompactionTests(unittest.TestCase):
    def test_worker_defaults_are_omitted_but_all_variable_evidence_remains(self):
        detail = (
            "stage=blob-worker-decrypt-fulfilled; worker_type=dedicated; worker_mode=classic; "
            "host=bunny-video.com; reason=none; operation=decrypt; phase=fulfilled; "
            "algorithm=AES-CBC; format=unknown; input_bytes=381280; output_bytes=381264; "
            "iv_bytes=16; worker_sequence=0; worker_call_sequence=14; capture_enabled=True; "
            "capture_lease_active=True; extractable=False; decrypt_usage=False; success=True; "
            "error_name=none; source_modified=False; worker_arguments_changed=True; "
            "worker_options_forwarded_unchanged=True; worker_url_replaced=True; "
            "worker_location_semantics_changed=True; key_material_inspected=False; "
            "key_bytes_logged=False; key_bytes_transferred=False; request_response_body_logged=False; "
            "cdp_used=False; tab_id=996309299; frame_id=1707"
        )
        actual = compact_hls_diag_detail_v348("HLS_BLOB_WORKER_WEBCRYPTO_V336", detail)
        for key in (
            "worker_type=", "worker_mode=", "reason=", "error_name=", "extractable=",
            "source_modified=", "worker_arguments_changed=", "worker_options_forwarded_unchanged=",
            "worker_url_replaced=", "worker_location_semantics_changed=", "key_material_inspected=",
            "key_bytes_logged=", "key_bytes_transferred=", "request_response_body_logged=", "cdp_used=",
        ):
            self.assertNotIn(key, actual)
        for evidence in (
            "host=bunny-video.com", "operation=decrypt", "phase=fulfilled", "algorithm=AES-CBC",
            "input_bytes=381280", "output_bytes=381264", "iv_bytes=16", "worker_call_sequence=14",
            "capture_enabled=True", "capture_lease_active=True", "success=True",
            "tab_id=996309299", "frame_id=1707",
        ):
            self.assertIn(evidence, actual)

    def test_worker_nondefault_security_values_are_never_hidden(self):
        detail = (
            "stage=blob-worker-decrypt-rejected; worker_type=dedicated; worker_mode=classic; "
            "host=example.test; reason=none; operation=decrypt; phase=rejected; algorithm=AES-CBC; "
            "format=unknown; input_bytes=16; output_bytes=0; iv_bytes=16; worker_sequence=0; "
            "worker_call_sequence=8; capture_enabled=True; capture_lease_active=True; "
            "extractable=False; decrypt_usage=False; success=False; error_name=OperationError; "
            "source_modified=False; worker_arguments_changed=True; "
            "worker_options_forwarded_unchanged=True; worker_url_replaced=True; "
            "worker_location_semantics_changed=True; key_material_inspected=False; "
            "key_bytes_logged=True; key_bytes_transferred=False; request_response_body_logged=False; "
            "cdp_used=False; tab_id=1; frame_id=2"
        )
        actual = compact_hls_diag_detail_v348("HLS_BLOB_WORKER_WEBCRYPTO_V336", detail)
        self.assertIn("error_name=OperationError", actual)
        self.assertIn("success=False", actual)
        self.assertIn("key_bytes_logged=True", actual)

    def test_mse_only_omits_exact_defaults_and_retains_timeline_evidence(self):
        detail = (
            "stage=sourcebuffer-append-start; host=bunny-video.com; source_id=1; buffer_id=2; "
            "append_sequence=15; mime_type=video/mp4; input_bytes=310308; ready_state=open; "
            "duration_s=3646.389; updating=False; mode=segments; timestamp_offset_s=0.000; "
            "append_window_start_s=0.000; append_window_end_s=-1.000; buffered_ranges=1; "
            "buffered_end_s=28.033; success=unknown; error_name=none; payload_read=False; "
            "payload_copied=False; payload_logged=False; request_response_body_logged=False; "
            "key_bytes_logged=False; cdp_used=False; tab_id=996309299; frame_id=1707"
        )
        actual = compact_hls_diag_detail_v348("HLS_MSE_APPEND_METADATA_V337", detail)
        for key in (
            "source_id=", "updating=", "mode=", "timestamp_offset_s=", "append_window_start_s=",
            "append_window_end_s=", "error_name=", "payload_read=", "payload_copied=",
            "payload_logged=", "request_response_body_logged=", "key_bytes_logged=", "cdp_used=",
        ):
            self.assertNotIn(key, actual)
        for evidence in (
            "stage=sourcebuffer-append-start", "host=bunny-video.com", "buffer_id=2",
            "append_sequence=15", "mime_type=video/mp4", "input_bytes=310308", "ready_state=open",
            "duration_s=3646.389", "buffered_ranges=1", "buffered_end_s=28.033",
            "success=unknown", "tab_id=996309299", "frame_id=1707",
        ):
            self.assertIn(evidence, actual)

    def test_mse_nondefault_failure_values_are_retained(self):
        detail = (
            "stage=sourcebuffer-append-error; host=bunny-video.com; source_id=2; buffer_id=1; "
            "append_sequence=99; mime_type=video/mp4; input_bytes=65536; ready_state=closed; "
            "duration_s=10.000; updating=True; mode=sequence; timestamp_offset_s=1.250; "
            "append_window_start_s=2.000; append_window_end_s=9.000; buffered_ranges=0; "
            "buffered_end_s=0.000; success=False; error_name=QuotaExceededError; payload_read=False; "
            "payload_copied=False; payload_logged=False; request_response_body_logged=False; "
            "key_bytes_logged=False; cdp_used=False; tab_id=3; frame_id=4"
        )
        actual = compact_hls_diag_detail_v348("HLS_MSE_APPEND_METADATA_V337", detail)
        for evidence in (
            "source_id=2", "ready_state=closed", "updating=True", "mode=sequence",
            "timestamp_offset_s=1.250", "append_window_start_s=2.000",
            "append_window_end_s=9.000", "success=False", "error_name=QuotaExceededError",
        ):
            self.assertIn(evidence, actual)

    def test_ytdlp_progress_omits_only_equal_or_exact_zero_defaults(self):
        detail = (
            "job_id=abc12345; staged_bytes=1000; displayed_bytes=1000; aggregate_bytes=1000; "
            "fragment_bytes=0; final_media_bytes=0; phase=downloading; interval_kib_s=10.5; elapsed_s=5"
        )
        actual = compact_hls_diag_detail_v348("YTDLP_PROGRESS", detail)
        self.assertEqual(
            actual,
            "job_id=abc12345; staged_bytes=1000; interval_kib_s=10.5; elapsed_s=5",
        )

    def test_ytdlp_progress_preserves_divergence_and_finalization(self):
        detail = (
            "job_id=abc12345; staged_bytes=900; displayed_bytes=1000; aggregate_bytes=1100; "
            "fragment_bytes=261120; final_media_bytes=4096; phase=finalizing; "
            "interval_kib_s=0.0; elapsed_s=90"
        )
        actual = compact_hls_diag_detail_v348("YTDLP_PROGRESS", detail)
        self.assertEqual(actual, detail)

    def test_speed_sample_omits_only_fixed_mode_and_keeps_measurement(self):
        detail = "capture_id=123; mode=hls_vod_mp4; source=received-byte-counter; bytes=456; speed_Bps=0; sample_state=idle"
        actual = compact_hls_diag_detail_v348("SPEED_SAMPLE", detail)
        self.assertEqual(actual, "capture_id=123; source=received-byte-counter; bytes=456; speed_Bps=0; sample_state=idle")
        other_mode = detail.replace("hls_vod_mp4", "hls_live")
        self.assertEqual(compact_hls_diag_detail_v348("SPEED_SAMPLE", other_mode), other_mode)

    def test_other_event_families_are_byte_for_byte_unchanged(self):
        detail = "capture_id=123; mode=hls_vod_mp4; speed_Bps=0; sample_state=idle"
        self.assertEqual(compact_hls_diag_detail_v348("HLS_EDGE_BROWSER_HTTP_RESPONSE", detail), detail)

    def test_schema_documents_exact_omission_rules_and_unchanged_capture(self):
        schema = diagnostic_compaction_schema_v348()
        self.assertIn("omit_only_on_exact_default=True", schema)
        self.assertIn("key_bytes_logged:False", schema)
        self.assertIn("speed_sample_defaults=mode:hls_vod_mp4", schema)
        self.assertIn("cdp_used:False", schema)
        self.assertIn("nondefault_values_retained=True", schema)
        self.assertIn("event_generation_and_capture_cadence_unchanged=True", schema)

    def test_app_integrates_compaction_only_in_diagnostic_writer(self):
        app = (ROOT / "app.py").read_text(encoding="utf-8")
        self.assertIn("compact_hls_diag_detail_v348(event_text, safe_detail)", app)
        self.assertIn("HLS_DIAGNOSTIC_COMPACT_SCHEMA_V348", app)
        self.assertIn("recover_partial_ytdlp_hls_video(", app)

    def test_shift_delete_skips_partial_recovery_but_manual_stop_keeps_it(self):
        app = (ROOT / "app.py").read_text(encoding="utf-8")
        branch = app.index('elif manual_stop and not rec.get("ram_handoff_requested"):')
        end = app.index("\n                    else:\n                        stage_payload_bytes", branch)
        region = app[branch:end]
        self.assertIn('and not rec.get("recycle_delete_pending")', region)
        self.assertIn("recover_partial_ytdlp_hls_video(", region)
        self.assertIn('elif not rec.get("recycle_delete_pending"):', region)
        self.assertIn("YTDLP_PARTIAL_RECOVERY_SKIPPED_RECYCLE", region)
        self.assertIn("stage_inventory_scan=False", region)
        self.assertIn("stage_preserved_until_recycle=", region)

    def test_shift_delete_still_waits_for_closed_writer_and_recycles_stage(self):
        app = (ROOT / "app.py").read_text(encoding="utf-8")
        request = app.index('def delete_with_file(self):')
        wait = app.index('def _wait_for_recorders_before_delete', request)
        complete = app.index('def _complete_delete_with_file', wait)
        finish = app.index('def _finish_delete_with_file', complete)
        request_region = app[request:wait]
        wait_region = app[wait:complete]
        complete_region = app[complete:finish]
        self.assertIn('rec["recycle_delete_pending"] = True', request_region)
        self.assertIn("self.stop_urls(active, immediate=True)", request_region)
        self.assertIn("if not still_active:", wait_region)
        self.assertIn("writer_handles_released=True", wait_region)
        self.assertIn("if active:", complete_region)
        self.assertIn("move_many_to_recycle_bin(paths, allow_staging_directories=True)", complete_region)
        self.assertIn("YTDLP_PARTIAL_RECOVERY_SKIPPED_RECYCLE", app)

    def test_python_sources_parse(self):
        for path in (ROOT / "app.py", ROOT / "hls_diagnostic_compaction.py"):
            ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


if __name__ == "__main__":
    unittest.main(verbosity=2)
