from __future__ import annotations

import sys
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from hls_browser_context import (
    BROWSER_PLAYER_WORKER_SOURCE_CACHE_V356,
    BrowserPlayerWorkerSourceCacheV356,
    HlsBrowserContextCache,
)


PAGE = "tvmon1.com/ent/3695/406763046"
FRAME_URL = "https://bunny-video.example/embed/player"
PARENT_URL = "https://tvmon1.example/ent/3695/406763046"

# Byte counts observed in the 2026-12-24 V355 diagnostic session. No URL,
# response payload, cookie, or key material is included in this regression.
OBSERVED_DECRYPT_INPUT_SIZES = (
    2456224, 1435760, 1756688, 958624, 1255664, 1637296, 1207536, 1133648,
    852592, 1626592, 1903888, 1736192, 1604592, 1401744, 985888, 3130960,
    2517712, 2329328, 1435392, 2014624, 2426336, 2134000, 1706672,
)


class V356PageWorkerResponseCorrelationTests(unittest.TestCase):
    def setUp(self):
        self.cache = HlsBrowserContextCache(ttl_seconds=300)

    def store(
        self, *, url, size=1903888, status=200,
        resource_type="xmlhttprequest", document="doc-v356",
        page=PAGE, frame_url=FRAME_URL, parent_url=PARENT_URL, now=100.0,
    ):
        return self.cache.store(
            raw_url=url,
            browser_status=status,
            tab_id=996,
            frame_id=369,
            page_identity=page,
            resource_type=resource_type,
            response_mime="text/plain",
            response_size=size,
            frame_url=frame_url,
            parent_frame_url=parent_url,
            frame_document_id=document,
            now=now,
        )

    def match(
        self, *, document="doc-v356", size=1903888, now=105.0,
        page=PAGE, frame_url=FRAME_URL, parent_url=PARENT_URL,
        max_age_seconds=30.0,
    ):
        return self.cache.match_worker_response_v356(
            tab_id=996,
            frame_id=369,
            document_id=document,
            response_size=size,
            page_identity=page,
            frame_url=frame_url,
            parent_frame_url=parent_url,
            now=now,
            max_age_seconds=max_age_seconds,
        )

    def test_exact_document_match_remains_preferred(self):
        self.assertTrue(self.store(url="https://c10.example/response/exact"))
        result = self.match()
        self.assertEqual(result["status"], "unique-exact-document")
        self.assertTrue(result["identity_confirmed"])
        self.assertEqual(result["host"], "c10.example")
        self.assertEqual(result["match_basis"], "exact-page-frame-document-size")

    def test_unique_missing_document_uses_same_page_frame_and_player_only(self):
        self.assertTrue(self.store(
            url="https://c10.example/response/no-document", document=""
        ))
        result = self.match(document="active-document")
        self.assertEqual(result["status"], "unique-page-frame-missing-document")
        self.assertFalse(result["identity_confirmed"])
        self.assertEqual(result["host"], "c10.example")
        self.assertEqual(result["response_size"], 1903888)
        self.assertEqual(result["match_basis"],
                         "same-page-frame-player-size-unique-document-absent")
        for forbidden in ("url", "cookie", "cookie_host", "request_headers",
                          "response_body", "query", "document_id"):
            self.assertNotIn(forbidden, result)

    def test_different_nonempty_document_is_never_overridden(self):
        self.assertTrue(self.store(
            url="https://c10.example/response/old-document", document="old-document"
        ))
        result = self.match(document="new-document")
        self.assertEqual(result["status"], "document-mismatch")
        self.assertEqual(result["match_count"], 0)
        self.assertNotIn("host", result)

    def test_missing_document_candidate_must_be_unique(self):
        self.assertTrue(self.store(
            url="https://c10.example/response/a?sig=one", document=""
        ))
        self.assertTrue(self.store(
            url="https://c11.example/response/b?sig=two", document=""
        ))
        result = self.match(document="active-document")
        self.assertEqual(result["status"], "ambiguous-page-frame")
        self.assertEqual(result["match_count"], 2)
        self.assertNotIn("host", result)
        self.assertNotIn("url_fingerprint", result)

    def test_page_and_stable_player_identity_are_required_for_fallback(self):
        self.assertTrue(self.store(url="https://c10.example/response/other-page", document=""))
        wrong_page = self.match(document="active-document", page="other.example/watch")
        self.assertEqual(wrong_page["status"], "none")
        wrong_player = self.match(
            document="active-document",
            frame_url="https://different-player.example/embed",
        )
        self.assertEqual(wrong_player["status"], "none")

    def test_denied_non_xhr_wrong_size_and_expired_rows_are_rejected(self):
        self.assertTrue(self.store(
            url="https://c10.example/response/denied", document="", status=403
        ))
        self.assertEqual(self.match(document="active-document")["status"], "none")
        self.cache.clear()
        self.assertTrue(self.store(
            url="https://c10.example/response/media", document="",
            resource_type="media"
        ))
        self.assertEqual(self.match(document="active-document")["status"], "none")
        self.cache.clear()
        self.assertTrue(self.store(
            url="https://c10.example/response/old", document="", now=100.0
        ))
        self.assertEqual(
            self.match(document="active-document", now=140.0, max_age_seconds=30.0)["status"],
            "none",
        )
        self.assertEqual(
            self.match(document="active-document", size=1903889)["status"], "none"
        )

    def test_all_23_observed_worker_input_sizes_match_unique_page_frame_responses(self):
        for index, size in enumerate(OBSERVED_DECRYPT_INPUT_SIZES):
            self.assertTrue(self.store(
                url=f"https://c10.example/response/{index}",
                size=size,
                document="",
            ))
        for size in OBSERVED_DECRYPT_INPUT_SIZES:
            result = self.match(document="active-document", size=size)
            self.assertEqual(result["status"], "unique-page-frame-missing-document")
            self.assertFalse(result["identity_confirmed"])
            self.assertEqual(result["response_size"], size)
            self.assertEqual(result["host"], "c10.example")

    def test_pipeline_records_v356_without_relabeling_v355_object_identity(self):
        app = (PROJECT_ROOT / "app.py").read_text(encoding="utf-8")
        context = (PROJECT_ROOT / "hls_browser_context.py").read_text(encoding="utf-8")
        worker = (PROJECT_ROOT / "edge_extension" / "blob_worker_webcrypto_metadata_main.js").read_text(encoding="utf-8")
        manifest = (PROJECT_ROOT / "edge_extension" / "manifest.json").read_text(encoding="utf-8")
        background = (PROJECT_ROOT / "edge_extension" / "background.js").read_text(encoding="utf-8")
        self.assertIn('APP_VERSION = "V367"', app)
        # Current app architecture stores bounded response metadata here; the strict
        # V356 page/frame correlation matcher remains implemented and covered above in
        # HlsBrowserContextCache rather than being called through the old app-level API.
        self.assertIn("worker_source_candidate_stored = BROWSER_PLAYER_WORKER_SOURCE_CACHE_V356.store(", app)
        self.assertIn("worker_source_candidate_stored={worker_source_candidate_stored}", app)
        self.assertIn("document_id:String(record.row.document_id || \"\").slice(0,256)", background)
        self.assertIn("def match_worker_response_v356(", context)
        self.assertIn("workerSourceEvidenceV355", worker)
        self.assertIn("sanitize_worker_source_v355", app)
        self.assertIn("HLS_WORKER_PAYLOAD_CAPTURE_DISABLED_V362", app)
        self.assertIn('"0.54.0"', manifest)
        self.assertIn('"LiveStream Recorder Bridge V367"', manifest)
        self.assertNotIn("chrome.debugger", app)
        self.assertNotIn('"debugger"', manifest)




class V356BrowserPlayerWorkerSourceCacheTests(unittest.TestCase):
    def setUp(self):
        self.cache = BrowserPlayerWorkerSourceCacheV356(ttl_seconds=120)

    def store(
        self, *, fingerprint, size=1903888, document="doc-v356",
        status=200, resource_type="xmlhttprequest", method="GET",
        document_present=True, document_match=True, request_start=True,
        event="response-complete", now=100.0,
    ):
        return self.cache.store(
            event=event, tab_id=996, frame_id=369, document_id=document,
            url_fingerprint=fingerprint,
            page_host="tvmon1.com", frame_host="bunny-video.com",
            resource_host="c10.mistyreef658.space", method=method,
            resource_type=resource_type, browser_status=status,
            response_mime="text/plain", response_size=size,
            document_id_present=document_present, document_id_match=document_match,
            request_start_observed=request_start, now=now,
        )

    def match(self, *, document="doc-v356", size=1903888, now=105.0,
              page_host="tvmon1.com", frame_host="bunny-video.com"):
        return self.cache.match(
            tab_id=996, frame_id=369, document_id=document,
            response_size=size, page_host=page_host, frame_host=frame_host,
            now=now, max_age_seconds=45.0,
        )

    def test_unique_response_requires_exact_registered_document_and_returns_weak_provenance(self):
        self.assertTrue(self.store(fingerprint="a" * 64))
        result = self.match()
        self.assertEqual(result["status"], "unique-exact-document-size-candidate")
        self.assertTrue(result["document_scope_confirmed"])
        self.assertFalse(result["body_identity_match"])
        self.assertEqual(result["host"], "c10.mistyreef658.space")
        self.assertEqual(result["response_size"], 1903888)
        self.assertEqual(result["candidate_source"], "browser-player-network-response-headers-or-complete")
        for forbidden in ("url", "document_id", "cookie", "request_headers", "response_body", "query"):
            self.assertNotIn(forbidden, result)

    def test_successful_response_headers_are_available_before_completion(self):
        self.assertTrue(self.store(
            fingerprint="f" * 64, event="response-headers"
        ))
        result = self.match()
        self.assertEqual(result["status"], "unique-exact-document-size-candidate")
        self.assertEqual(result["candidate_source"], "browser-player-network-response-headers-or-complete")

    def test_other_document_or_frame_never_matches(self):
        self.assertTrue(self.store(fingerprint="b" * 64, document="registered-doc"))
        self.assertEqual(self.match(document="different-doc")["status"], "none")
        self.assertEqual(self.match(frame_host="another-player.example")["status"], "none")

    def test_ambiguous_same_size_responses_fail_closed(self):
        self.assertTrue(self.store(fingerprint="c" * 64))
        self.assertTrue(self.store(fingerprint="d" * 64))
        result = self.match()
        self.assertEqual(result["status"], "ambiguous-exact-document")
        self.assertEqual(result["match_count"], 2)
        self.assertNotIn("host", result)

    def test_rejects_noncompletion_denied_nonxhr_wrong_method_and_unverified_document(self):
        invalid = [
            dict(event="frame-register-accepted"),
            dict(status=403),
            dict(resource_type="media"),
            dict(method="POST"),
            dict(document_present=False),
            dict(document_match=False),
            dict(request_start=False),
        ]
        for index, kwargs in enumerate(invalid):
            self.assertFalse(self.store(fingerprint=f"{index + 1:064x}", **kwargs))
        self.assertEqual(self.match()["status"], "none")

    def test_expired_and_wrong_size_candidates_are_not_used(self):
        self.assertTrue(self.store(fingerprint="e" * 64, now=100.0))
        self.assertEqual(self.match(now=151.0)["status"], "none")
        self.assertEqual(self.match(size=1903889)["status"], "none")

    def test_all_23_observed_worker_input_sizes_map_to_exact_document_xhr_candidates(self):
        for index, size in enumerate(OBSERVED_DECRYPT_INPUT_SIZES):
            self.assertTrue(self.store(
                fingerprint=f"{index + 1:064x}", size=size
            ))
        for size in OBSERVED_DECRYPT_INPUT_SIZES:
            result = self.match(size=size)
            self.assertEqual(result["status"], "unique-exact-document-size-candidate")
            self.assertTrue(result["document_scope_confirmed"])
            self.assertFalse(result["body_identity_match"])
            self.assertEqual(result["response_size"], size)


if __name__ == "__main__":
    unittest.main(verbosity=2)
