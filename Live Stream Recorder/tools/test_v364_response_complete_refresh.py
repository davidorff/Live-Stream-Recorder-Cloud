import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from hls_browser_context import HlsBrowserContextCache


class ResponseCompleteContextRefreshV364Tests(unittest.TestCase):
    def setUp(self):
        self.cache = HlsBrowserContextCache(ttl_seconds=300.0)
        self.url = "https://media.example/chunk/opaque.ts?sig=private"
        self.base = {
            "raw_url": self.url, "browser_status": 200,
            "tab_id": 41, "frame_id": 7,
            "page_identity": "https://tvmon.example/watch/episode",
            "cookie": "session=secret", "cookie_host": "media.example",
            "referer": "https://tvmon.example/watch/episode",
            "origin": "https://tvmon.example", "user_agent": "TestBrowser/1.0",
            "request_headers": {"accept": "*/*"},
            "resource_type": "xmlhttprequest", "response_mime": "application/octet-stream",
            "response_size": 32768,
            "frame_url": "https://player.example/embed/episode",
            "parent_frame_url": "https://tvmon.example/watch/episode",
            "frame_document_id": "doc-exact", "now": 100.0,
        }
        self.assertTrue(self.cache.store(**self.base))

    def touch(self, **changes):
        values = {
            "raw_url": self.url, "browser_status": 200,
            "tab_id": 41, "frame_id": 7,
            "page_identity": "https://tvmon.example/watch/episode",
            "frame_document_id": "doc-exact",
            "resource_type": "xmlhttprequest", "response_size": 32768,
            "now": 111.0,
        }
        values.update(changes)
        return self.cache.touch(**values)

    def row(self):
        key = (41, 7, "https://tvmon.example/watch/episode")
        return self.cache._sessions[key]["entries"][0]

    def test_completion_refreshes_age_without_replacing_credentials(self):
        self.assertTrue(self.touch())
        row = self.row()
        self.assertEqual(row["last_seen"], 111.0)
        self.assertEqual(row["cookie"], "session=secret")
        self.assertEqual(row["request_headers"], {"accept": "*/*"})

    def test_wrong_document_does_not_refresh(self):
        self.assertFalse(self.touch(frame_document_id="other-document"))
        self.assertEqual(self.row()["last_seen"], 100.0)

    def test_wrong_response_size_does_not_refresh(self):
        self.assertFalse(self.touch(response_size=32784))
        self.assertEqual(self.row()["last_seen"], 100.0)

    def test_other_url_does_not_refresh(self):
        self.assertFalse(self.touch(raw_url="https://media.example/other.ts?sig=private"))

    def test_wrong_resource_type_or_denied_status_does_not_refresh(self):
        self.assertFalse(self.touch(resource_type="image"))
        self.assertFalse(self.touch(browser_status=403))


if __name__ == "__main__":
    unittest.main(verbosity=2)
