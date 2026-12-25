"""V352 direct filename synchronization, detected-only bulk start and raw MSE evidence contracts."""
import ast
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP_PATH = ROOT / "app.py"
APP = APP_PATH.read_text(encoding="utf-8")
TREE = ast.parse(APP, filename=str(APP_PATH))


def method_source(name):
    nodes = [n for n in ast.walk(TREE) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name]
    if len(nodes) != 1:
        raise AssertionError(f"expected one method {name}, found {len(nodes)}")
    return ast.get_source_segment(APP, nodes[0])


class DirectFilenameTests(unittest.TestCase):
    def test_publish_uses_latest_path_and_same_recorder_lock(self):
        src = method_source("_direct_download_worker")
        hs = src.index("def publish_direct_download_output():")
        he = src.index("\n        try:", hs)
        pub = src[hs:he]
        self.assertIn("self._output_path_lock_for_recorder(rec)", pub)
        self.assertIn("with output_path_lock:", pub)
        self.assertIn('requested_path = Path(rec.get("path") or final_path)', pub)
        self.assertIn("next_numbered_output_path(", pub)
        self.assertIn("os.rename(temp_path, target)", pub)
        self.assertIn('rec["path"] = target', pub)
        self.assertIn("temp_preserved={temp_path.exists()}", pub)
        self.assertEqual(src.count("publish_direct_download_output()"), 4)
        self.assertNotIn("os.replace(temp_path, final_path)", src)

    def test_finalizer_serializes_metadata_with_filename_edits(self):
        src = method_source("_direct_download_worker")
        fs = src.index(
            "output_path_lock = self._output_path_lock_for_recorder(rec)",
            src.index("DIRECT_COMPLETE")
        )
        fe = src.index('if completed:\n            latest_quality_path', fs)
        fin = src[fs:fe]
        self.assertIn("with output_path_lock:", fin)
        self.assertIn("with SHARED.lock:", fin)
        self.assertIn('latest_requested_path = Path(rec.get("path") or final_path)', fin)
        self.assertIn("filename_stem = Path(final_path if completed else latest_requested_path).stem", fin)
        self.assertIn("publish_error or fallback_reason", fin)
        self.assertIn("다운로드 원본 임시 파일을 보존했습니다", fin)
        fb = src.index("if not completed and not manual_stop and fallback_reason")
        fe2 = src.index("path_for_history", fb)
        self.assertIn("and not publish_error", src[fb:fe2])
        self.assertIn("temp_path.unlink()", src[fb:fe2], "legacy cleanup remains only in the fallback branch gated by not publish_error")

    def test_filename_edit_still_uses_recorder_path_lock(self):
        self.assertIn("self._output_path_lock_for_recorder(rec)", method_source("_commit_disk_filename_path"))
        self.assertIn('shared_rec["path"] = target', method_source("_commit_disk_filename_path_locked"))


class DetectedOnlyTests(unittest.TestCase):
    def test_bulk_start_selects_detected_rows_only(self):
        src = method_source("start_all_recording")
        self.assertIn('get("state") or "").strip().lower() == "detected"', src)
        self.assertNotIn("list(SHARED.urls.keys())", src)
        self.assertIn("현재 감지 상태인 스트림이 없습니다", src)


@unittest.skip("V362 intentionally disables browser MSE payload capture and recovery")
class MseRawEvidenceTests(unittest.TestCase):
    def test_capture_quotas_keep_transfer_memory_bounded(self):
        js = (ROOT / "edge_extension" / "mse_append_metadata_main.js").read_text(encoding="utf-8")
        bridge = (ROOT / "edge_extension" / "media_observer_bridge.js").read_text(encoding="utf-8")
        self.assertIn("MAX_CAPTURE_ITEM_BYTES_V342 = 8 * 1024 * 1024", js)
        self.assertIn("MAX_CAPTURE_TOTAL_BYTES_V342 = 8 * 1024 * 1024 * 1024", js)
        self.assertIn("MAX_CAPTURE_EVENTS_V342 = 100000", js)
        self.assertIn("MSE_PAYLOAD_MAX_PENDING_BYTES_V353 = 256 * 1024 * 1024", bridge)
        self.assertIn("MSE_PAYLOAD_MAX_CONCURRENT_TRANSFERS_V353 = 4", bridge)
        self.assertIn("_V342_MSE_PAYLOAD_MAX_TOTAL_BYTES = 8 * 1024 * 1024 * 1024", APP)
        self.assertIn("_V342_MSE_PAYLOAD_MAX_ITEMS = 100000", APP)

    def test_raw_append_parts_use_session_evidence_root_without_muxing(self):
        ps = APP.index("def _v342_mse_payload_paths")
        pe = APP.index("\n\ndef _v342_mse_status_key", ps)
        paths_src = APP[ps:pe]
        self.assertIn("HLS_SOURCE_EVIDENCE_SESSION_DIR", paths_src)
        self.assertIn('"mse_append_payload_v342"', paths_src)
        self.assertIn('f"source-{source_id:06d}"', paths_src)
        self.assertIn('f"buffer-{buffer_id:06d}"', paths_src)
        self.assertIn('".bin.json"', paths_src)
        self.assertNotIn('getattr(SHARED, "folder", None)', paths_src)
        self.assertIn("evidence_root=mse_evidence_root", APP)
        self.assertIn("mse_output_root = Path(", APP)
        ts = APP.index("def _v342_mse_transfer_chunk")
        te = APP.index("\n\ndef _v338_transfer_error_reply", ts)
        transfer = APP[ts:te]
        self.assertNotRegex(transfer, r"(?i)ffmpeg|remux|re-encode|mux")
        self.assertNotIn(".unlink(", transfer)


class VersionTests(unittest.TestCase):
    def test_desktop_and_edge_versions_align_without_cdp(self):
        manifest = json.loads((ROOT / "edge_extension" / "manifest.json").read_text(encoding="utf-8"))
        background = (ROOT / "edge_extension" / "background.js").read_text(encoding="utf-8")
        self.assertIn('APP_VERSION = "V363"', APP)
        self.assertEqual(manifest["version"], "0.52.98")
        self.assertEqual(manifest["name"], "LiveStream Recorder Bridge V363")
        self.assertEqual(manifest["action"]["default_title"], "Live Stream Recorder Bridge V363")
        self.assertNotIn("debugger", manifest["permissions"])
        self.assertNotIn("chrome.debugger", background)


if __name__ == "__main__":
    unittest.main(verbosity=2)
