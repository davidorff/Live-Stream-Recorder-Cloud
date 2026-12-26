"""V349 active HLS VOD filename synchronization regression contracts."""
import ast
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP_PATH = ROOT / "app.py"
APP = APP_PATH.read_text(encoding="utf-8")
TREE = ast.parse(APP, filename=str(APP_PATH))


def method_source(name):
    matches = [
        node for node in ast.walk(TREE)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name
    ]
    if len(matches) != 1:
        raise AssertionError(f"expected one method named {name}, found {len(matches)}")
    return ast.get_source_segment(APP, matches[0])


class ActiveFilenameSynchronizationTests(unittest.TestCase):
    def test_recorder_has_one_shared_reentrant_path_lock(self):
        source = method_source("_output_path_lock_for_recorder")
        self.assertIn("with SHARED.lock:", source)
        self.assertIn("threading.RLock()", source)
        self.assertIn('rec["_output_path_lock"] = lock', source)

    def test_active_filename_edit_uses_the_recorder_path_lock(self):
        source = method_source("_commit_disk_filename_path")
        self.assertIn("self._output_path_lock_for_recorder(rec)", source)
        self.assertIn("with self._output_path_lock_for_recorder(rec):", source)
        self.assertIn("_commit_disk_filename_path_locked(url, filename, editor)", source)

        locked = method_source("_commit_disk_filename_path_locked")
        self.assertIn('shared_rec["path"] = target', locked)
        self.assertIn('"OUTPUT_FILENAME_PATH_UPDATED"', locked)

    def test_ytdlp_publication_reconciles_a_rename_during_copy(self):
        source = method_source("_hls_vod_mp4_worker")
        self.assertIn('output_path_lock = self._output_path_lock_for_recorder(rec)', source)
        self.assertIn('current_value = rec.get("path")', source)
        self.assertIn('refresh_final_path("yt-dlp-final-publish-start")', source)
        self.assertIn("requested_final_path = Path(rec.get(\"path\") or publish_path)", source)
        self.assertIn('"HLS_VOD_FINAL_PATH_SYNCED_AFTER_ACTIVE_RENAME"', source)
        self.assertIn('"HLS_VOD_FINAL_PATH_RENAME_OBSERVED"', source)
        self.assertIn('rec["path"] = final_path', source)
        self.assertIn('_sha256_file(final_path) == source_digest', source)

    def test_ffmpeg_output_rename_uses_latest_destination(self):
        source = method_source("_hls_vod_mp4_worker")
        self.assertRegex(
            source,
            re.compile(
                r'with output_path_lock:\s+'
                r'refresh_final_path\("yt-dlp-ffmpeg-fallback-final-publish"\)\s+'
                r'os\.replace\(temp_path, final_path\)\s+'
                r'rec\["path"\] = final_path',
            ),
        )
        self.assertRegex(
            source,
            re.compile(
                r'with output_path_lock:\s+'
                r'refresh_final_path\("ffmpeg-final-publish"\)\s+'
                r'os\.replace\(temp_path, final_path\)\s+'
                r'rec\["path"\] = final_path',
            ),
        )

    def test_manual_partial_recovery_retains_existing_path_and_syncs_name(self):
        source = method_source("_hls_vod_mp4_worker")
        self.assertEqual(source.count("align_partial_recovery_output("), 3)
        self.assertIn("recover_partial_ytdlp_hls_video(", source)
        self.assertIn('"HLS_VOD_PARTIAL_FILENAME_SYNCED"', source)
        self.assertIn('"HLS_VOD_PARTIAL_FILENAME_SYNC_FAILED"', source)

    def test_terminal_row_commit_is_serialized_with_filename_edits(self):
        source = method_source("_hls_vod_mp4_worker")
        finalizer = source[source.index("        finally:"):]
        self.assertIn('with output_path_lock:', finalizer)
        self.assertIn('refresh_final_path("hls-vod-terminal-state-commit")', finalizer)
        self.assertIn("SHARED.recorders.pop(url, None)", finalizer)
        self.assertIn('item["last_path"] = (str(final_path) if completed else', finalizer)

    def test_edge_bridge_and_v347_observer_policy_are_unchanged(self):
        manifest = (ROOT / "edge_extension" / "manifest.json").read_text(encoding="utf-8")
        background = (ROOT / "edge_extension" / "background.js").read_text(encoding="utf-8")
        self.assertNotIn('"debugger"', manifest)
        self.assertNotIn("chrome.debugger", background)
        self.assertIn('const HLS_BRIDGE_VERSION = "V365";', background)
        self.assertIn('APP_VERSION = "V365"', APP)


if __name__ == "__main__":
    unittest.main(verbosity=2)
