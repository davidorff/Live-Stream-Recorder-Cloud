#!/usr/bin/env python3
"""V368 contract: remove the manual YouTube metadata refresh menu only."""
from __future__ import annotations

import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP_PATH = ROOT / "app.py"
APP = APP_PATH.read_text(encoding="utf-8")
TREE = ast.parse(APP, filename=str(APP_PATH))


class ManualYouTubeRefreshRemovalTests(unittest.TestCase):
    def test_menu_entry_callback_and_enablement_logic_are_removed(self):
        menu_start = APP.index("self.context_menu = tk.Menu(self, tearoff=0)")
        menu_end = APP.index("    def open_hls_diagnostic_log(self):", menu_start)
        menu_block = APP[menu_start:menu_end]
        self.assertNotIn("YouTube 정보 다시 확인", menu_block)
        self.assertNotIn("youtube_recheck", menu_block)
        self.assertNotIn("youtube_retry_targets", APP)
        self.assertNotIn("YOUTUBE_INFO_MANUAL_RECHECK_REQUESTED_V366", APP)

        function_names = {
            node.name for node in ast.walk(TREE)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        }
        self.assertNotIn("recheck_youtube_metadata", function_names)

    def test_other_context_menu_commands_remain(self):
        for label in (
            "녹화 시작",
            "녹화 중단",
            "화질 조사",
            "주소 복사",
            "플레이어 목록에 추가",
            "플레이어에서 재생",
            "1080p로 받기",
            "720p로 받기",
            "480p로 받기",
            "360p로 받기",
            "원본 페이지로 바로가기",
            "파일 위치 바로가기",
            "RAM 녹화로 보내기",
        ):
            with self.subTest(label=label):
                self.assertIn(f'label="{label}"', APP)

    def test_automatic_youtube_metadata_probe_and_backoff_are_retained(self):
        for marker in (
            'APP_VERSION = "V368"',
            "def _queue_youtube_probe(",
            "self._queue_youtube_probe(",
            "youtube_probe_retry_policy_v366(",
            "youtube_probe_retry_after",
            "youtube_probe_failure_video_id",
            "youtube_probe_backoff_logged",
            "if retry_after > now and not explicit_user_request:",
            "load_youtube_probe_backoff_cache_v366(",
            "save_youtube_probe_backoff_cache_v366(",
        ):
            with self.subTest(marker=marker):
                self.assertIn(marker, APP)

        # The manual menu's cooldown-bypass call is intentionally gone.
        self.assertNotIn("self._queue_youtube_probe(url, force=True)", APP)

    def test_webrtc_and_diagnostic_features_are_still_wired(self):
        for marker in (
            "WEBRTC_BRIDGE_PROTOCOL",
            "_BROWSER_PLAYER_NETWORK_LOG_DIET_V367.process(",
            "HLS_MSE_PAYLOAD_CAPTURE_DISABLED_V362",
            "HLS_WORKER_PAYLOAD_CAPTURE_DISABLED_V362",
        ):
            self.assertIn(marker, APP)


if __name__ == "__main__":
    unittest.main(verbosity=2)
