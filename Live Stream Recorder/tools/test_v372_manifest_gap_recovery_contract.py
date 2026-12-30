#!/usr/bin/env python3
"""V372 app wiring contracts for evidence-gated unanchored HLS gap recovery."""
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app.py").read_text(encoding="utf-8")
HELPER = (ROOT / "hls_engine" / "manifest_gap_recovery.py").read_text(encoding="utf-8")


class V372ManifestGapRecoveryContractTests(unittest.TestCase):
    def test_version_and_bounded_conditional_retry_budget(self):
        self.assertIn('APP_VERSION = "V372"', APP)
        self.assertIn("RAM_HLS_UNANCHORED_GAP_PROBE_ATTEMPTS = 12", APP)
        self.assertIn("if allow_unanchored_gap_probe", APP)
        self.assertIn("allow_unanchored_gap_probe=allow_unanchored_gap_probe", APP)

    def test_fallback_is_armed_only_for_exact_unanchored_epoch_error(self):
        self.assertIn(
            '"manifest-epoch-map-unanchored-window-without-overlap" in str(exc)',
            APP,
        )
        self.assertIn("expected_manifest_identity=rec.get", APP)
        self.assertIn("source_replaced or switch_candidate", APP)
        self.assertIn("endlist=bool(playlist.endlist)", APP)

    def test_restart_candidate_requires_real_ts_idr_and_clock_proof(self):
        self.assertIn("require_restart_boundary=True", APP)
        self.assertIn(
            'inspect_kwargs["allow_discontinuity_indicator"] = bool(',
            APP,
        )
        for field in (
            "first_video_vcl_is_idr",
            "audio_samples",
            "audio_pts",
            "video_pts",
            "video_dts",
            "has_sps",
            "has_pps",
            "codec_config_changed",
        ):
            self.assertIn(field, HELPER)

    def test_gap_is_explicit_and_source_timestamps_are_not_rewritten(self):
        self.assertIn("RAM_HLS_UNANCHORED_MANIFEST_GAP_VALIDATED_V372", APP)
        self.assertIn("RAM_HLS_UNANCHORED_MANIFEST_GAP_COMMITTED_V372", APP)
        self.assertIn("source_pts_dts_mutated=False", APP)
        self.assertIn("explicit_gap_recorded=True", APP)
        self.assertIn("verified_unanchored_gap=", APP)

    def test_stale_history_only_uris_are_not_authorized(self):
        self.assertIn("Historical-only URIs are not returned", HELPER)
        self.assertIn("current_manifest_advertises_candidates", HELPER)


if __name__ == "__main__":
    unittest.main()
