from __future__ import annotations

import ast
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
APP_PATH = PROJECT_ROOT / "app.py"


def load_policy():
    source = APP_PATH.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(APP_PATH))
    nodes = [
        node for node in tree.body
        if isinstance(node, ast.FunctionDef)
        and node.name == "_ytdlp_failed_stage_preservation_reason"
    ]
    if len(nodes) != 1:
        raise AssertionError("Expected exactly one failed-stage preservation policy function")
    module = ast.Module(body=nodes, type_ignores=[])
    namespace = {}
    exec(compile(module, str(APP_PATH), "exec"), namespace)
    return namespace[nodes[0].name]


class V357FailedYtdlpStagePreservationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.policy = staticmethod(load_policy())

    def decide(self, state=None, *, exists=True, scan_ok=True, size=0):
        return self.policy(
            state or {},
            stage_exists=exists,
            stage_payload_scan_ok=scan_ok,
            stage_payload_bytes=size,
        )

    def test_zero_byte_unavailable_fragment_stage_is_retained(self):
        self.assertEqual(self.decide({"ytdlp_unavailable_fragment": True}), "unavailable-fragment")

    def test_zero_byte_key_403_stage_is_retained(self):
        self.assertEqual(self.decide({"ytdlp_aes128_key_request_failed": True}), "aes128-key-request-failed")

    def test_zero_byte_unclassified_403_stage_is_retained(self):
        self.assertEqual(self.decide({"ytdlp_403_target_unresolved": True}), "unclassified-http-403")

    def test_stall_paths_are_retained(self):
        self.assertEqual(self.decide({"ytdlp_transfer_stalled": True}), "transfer-stalled")
        self.assertEqual(self.decide({"vod_ytdlp_stall_error": "stalled"}), "vod-ytdlp-stall")

    def test_scan_errors_and_nonempty_payloads_are_retained(self):
        self.assertEqual(self.decide(scan_ok=False), "stage-scan-error")
        self.assertEqual(self.decide(size=4096), "nonzero-exit-stage-payload")

    def test_empty_failed_stage_is_retained_even_without_payload_bytes(self):
        self.assertEqual(self.decide(size=0), "empty-failed-stage-retained")
        self.assertEqual(self.decide(size=None), "empty-failed-stage-retained")

    def test_absent_stage_is_not_reported_as_preserved(self):
        self.assertEqual(self.decide({"ytdlp_unavailable_fragment": True}, exists=False), "")

    def test_application_calls_policy_and_logs_preserved_state_distinctly(self):
        source = APP_PATH.read_text(encoding="utf-8")
        self.assertIn("_ytdlp_failed_stage_preservation_reason(", source)
        self.assertIn('"YTDLP_STAGE_PRESERVED_FOR_FALLBACK" if preserve_failed_stage', source)
        self.assertIn("failed_stage_auto_delete=False", source)
        self.assertIn('APP_VERSION = "V363"', source)


if __name__ == "__main__":
    unittest.main()
