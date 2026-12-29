# -*- coding: utf-8 -*-
from pathlib import Path
import json
import unittest


ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app.py").read_text(encoding="utf-8")


class V361MseUiProgressContractTests(unittest.TestCase):
    def test_version_and_progress_tracker_are_wired(self):
        self.assertIn('APP_VERSION = "V371"', APP)
        self.assertIn("from mse_capture_ui_progress_v361 import MseCaptureUiProgressV361", APP)
        self.assertIn("_V361_MSE_UI_PROGRESS = MseCaptureUiProgressV361()", APP)
        self.assertIn("def _v361_publish_mse_capture_progress(", APP)

    def test_only_completed_payload_writes_update_separate_mse_counters(self):
        start = APP.index("def _v342_mse_transfer_chunk(")
        end = APP.index("def _v338_transfer_error_reply(", start)
        writer = APP[start:end]
        publish = writer.index("_v361_publish_mse_capture_progress(")
        payload_saved = writer.index('"HLS_MSE_APPEND_PAYLOAD_V342_SAVED"')
        self.assertGreater(publish, payload_saved)
        self.assertIn("mime_base", writer[publish:publish + 500])
        self.assertIn("input_bytes", writer[publish:publish + 500])

    def test_progress_is_scoped_to_exact_document_and_detached_owner(self):
        start = APP.index("def _v361_publish_mse_capture_progress(")
        end = APP.index("def _v342_mse_transfer_chunk(", start)
        helper = APP[start:end]
        self.assertIn("SHARED.recorders.get(active_row_key) is active_rec", helper)
        self.assertIn('candidate_item.get("tab_id", -1)', helper)
        self.assertIn('candidate_item.get("frame_id", -1)', helper)
        self.assertIn('candidate_item.get("frame_document_id")', helper)
        self.assertIn("len(matches) == 1", helper)
        self.assertIn("mse_capture_id", helper)

    def test_v362_ui_does_not_count_or_display_mse_append_as_recording_progress(self):
        start = APP.index("def _row_values(self, url, item):")
        end = APP.index("def refresh_row_values(", start)
        row_values = APP[start:end]
        self.assertIn(
            "V362: browser MSE append bytes are not recording progress and are not displayed.",
            row_values,
        )
        self.assertIn("size_text = format_size(size)", row_values)
        self.assertNotIn("mse_capture_bytes", row_values)
        self.assertNotIn("MSE 캡처", row_values)
        self.assertNotIn("format_size(mse_capture_bytes)", row_values)

    def test_ytdlp_download_counters_are_not_modified_by_mse_progress_helper(self):
        start = APP.index("def _v361_publish_mse_capture_progress(")
        end = APP.index("def _v342_mse_transfer_chunk(", start)
        helper = APP[start:end]
        for field in ('"downloaded_bytes"', '"total_size"', '"progress_percent"', '"ytdlp_reported_bytes"'):
            self.assertNotIn(field, helper)
        self.assertIn("SHARED.ui._post_refresh(row_key)", helper)

    def test_mse_metrics_survive_failed_finalization_and_state_serialization(self):
        marker = '"last_size": item.get("last_size", 0)'
        index = APP.index(marker)
        serializer = APP[index - 1800:index + 3600]
        for field in (
            '"mse_capture_id"',
            '"mse_capture_bytes"',
            '"mse_audio_bytes"',
            '"mse_video_bytes"',
            '"mse_capture_files"',
            '"mse_capture_state"',
        ):
            self.assertIn(field, serializer)
        self.assertIn('item["last_size"] = final_size if completed else partial_saved_size', APP)
        self.assertNotIn('item["mse_capture_bytes"] = 0', APP)

    def test_existing_no_cdp_403_and_no_fragment_skip_policies_remain(self):
        self.assertNotIn("chrome.debugger.attach", APP)
        manifest = json.loads((ROOT / "edge_extension" / "manifest.json").read_text(encoding="utf-8"))
        self.assertNotIn("debugger", manifest.get("permissions", []))
        self.assertIn("not-confirmed-404", APP)
        self.assertIn("fragment", APP.lower())


if __name__ == "__main__":
    unittest.main()
