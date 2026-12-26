import hashlib
import sys
import unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from hls_browser_context import BrowserPlayerWorkerSourceUrlCacheV363
class WorkerSourceFreshnessWindowV365Tests(unittest.TestCase):
    def setUp(self):
        self.cache = BrowserPlayerWorkerSourceUrlCacheV363(ttl_seconds=20.0, max_entries=64)
        self.base = {"tab_id":41,"frame_id":7,"document_id":"doc-exact","page_host":"tvmon1.com",
                     "frame_host":"bunny-video.com","method":"GET","resource_type":"xmlhttprequest",
                     "browser_status":200,"response_mime":"application/octet-stream","response_size":32768,
                     "document_id_present":True,"document_id_match":True,"request_start_observed":True,"now":100.0}
    def store(self,url,**changes):
        values=dict(self.base);values.update(changes);values["raw_url"]=url
        values["url_fingerprint"]=hashlib.sha256(url.encode("utf-8")).hexdigest()
        return self.cache.store(**values)
    def match(self,**changes):
        values={"tab_id":41,"frame_id":7,"document_id":"doc-exact","response_size":32768,
                "page_host":"tvmon1.com","frame_host":"bunny-video.com","now":119.5}
        values.update(changes);return self.cache.match(**values)
    def test_delayed_candidate_matches_inside_twenty_seconds(self):
        url="https://media.example/chunk.bin?sig=temporary";self.assertTrue(self.store(url))
        result=self.match();self.assertEqual(result["status"],"unique-exact-document-response-size")
        self.assertEqual(result["match_count"],1);self.assertEqual(result["source_url"],url)
        self.assertEqual(result["age_ms"],10000)  # Diagnostic age is intentionally capped at 10 seconds.
        self.assertFalse(result["body_identity_match"])
    def test_candidate_expires_after_twenty_second_ttl(self):
        self.assertTrue(self.store("https://media.example/chunk.bin?sig=temporary"))
        result=self.match(now=120.1);self.assertEqual(result["status"],"none")
        self.assertNotIn("source_url",result)
    def test_same_size_multiple_resources_remain_fail_closed(self):
        self.assertTrue(self.store("https://media.example/a.bin?sig=a",now=100.0))
        self.assertTrue(self.store("https://media.example/b.bin?sig=b",now=100.1))
        result=self.match(now=101.0);self.assertEqual(result["status"],"ambiguous")
        self.assertEqual(result["match_count"],2);self.assertNotIn("source_url",result)
    def test_other_document_does_not_match(self):
        self.assertTrue(self.store("https://media.example/chunk.bin?sig=a"))
        self.assertEqual(self.match(document_id="different-document")["status"],"none")
    def test_age_override_is_bounded_by_cache_ttl(self):
        self.assertTrue(self.store("https://media.example/chunk.bin?sig=a"))
        self.assertEqual(self.match(now=119.5,max_age_seconds=45.0)["status"],"unique-exact-document-response-size")
        self.assertEqual(self.match(now=120.1,max_age_seconds=45.0)["status"],"none")
if __name__ == "__main__":
    unittest.main(verbosity=2)
