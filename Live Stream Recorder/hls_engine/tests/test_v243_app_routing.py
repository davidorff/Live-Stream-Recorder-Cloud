from __future__ import annotations

import ast
import re
import unittest
from pathlib import Path
from urllib.parse import urlsplit


TEST_DIR = Path(__file__).resolve().parent
LSR_ROOT = TEST_DIR.parents[1]
APP_PATH = LSR_ROOT / "app.py"


def load_app_routing_functions():
    source = APP_PATH.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(APP_PATH))
    selected = [
        node for node in tree.body
        if isinstance(node, ast.FunctionDef)
        and node.name in {"is_hls_vod_candidate", "is_realtime_ffmpeg_stream"}
    ]
    names = {node.name for node in selected}
    if names != {"is_hls_vod_candidate", "is_realtime_ffmpeg_stream"}:
        raise AssertionError("required HLS routing functions were not found in app.py")
    namespace = {
        "re": re,
        "urlsplit": urlsplit,
        # SoccerFull is not one of the application's older special-case VOD hosts.
        "is_known_hls_vod_url": lambda _value: False,
    }
    module = ast.Module(body=selected, type_ignores=[])
    exec(compile(module, str(APP_PATH), "exec"), namespace)
    return source, tree, namespace


class V243AppRoutingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.source, cls.tree, cls.functions = load_app_routing_functions()

    def test_soccerfull_txt_hls_candidate_is_inspected_and_endlist_selects_dedicated_path(self) -> None:
        item = {
            "protocol": "hls",
            "url": "https://soccerfull.net/fmrpl/example_iTXt_finished.txt",
            "hls_vod": False,
            "hls_playlist_endlist": True,
            "hls_vod_probe_result": "endlist",
            "hls_vod_checked": True,
        }
        self.assertTrue(self.functions["is_hls_vod_candidate"](item))
        self.assertFalse(item["hls_vod"], "ENDLIST alone must not be classified as PLAYLIST-TYPE:VOD")
        self.assertTrue(self.functions["is_realtime_ffmpeg_stream"](item))

    def test_ram_and_disk_vod_preflight_select_first_manifest_sequence(self) -> None:
        app_class = next(
            node for node in self.tree.body
            if isinstance(node, ast.ClassDef) and node.name == "App"
        )
        methods = {
            node.name: node for node in app_class.body
            if isinstance(node, ast.FunctionDef)
        }
        ram = ast.get_source_segment(self.source, methods["_probe_ram_hls_epoch_restart"])
        disk = ast.get_source_segment(self.source, methods["_record_disk_hls_engine_chain"])
        self.assertIn("initial_vod_start", ram)
        self.assertIn("playlist.segments[0].sequence", ram)
        self.assertIn("initial_vod_start", disk)
        self.assertIn("playlist.segments[0].sequence", disk)
        self.assertIn("required_sequence=None if initial_latest_start", ram)
        self.assertIn("required_sequence=(", disk)


if __name__ == "__main__":
    unittest.main()
