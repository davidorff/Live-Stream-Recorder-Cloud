from __future__ import annotations

import unittest
from types import SimpleNamespace

from hls_engine.manifest_gap_recovery import (
    MAX_UNANCHORED_MANIFEST_GAP_SEGMENTS,
    is_restartable_muxed_ts_probe,
    manifest_resource_identity,
    select_unanchored_manifest_gap_candidates,
)


class ManifestResourceIdentityTests(unittest.TestCase):
    def test_query_and_fragment_rotation_do_not_change_media_manifest_identity(self):
        first = manifest_resource_identity(
            "https://CDN.example/live/variant/index.m3u8?token=old#part"
        )
        rotated = manifest_resource_identity(
            "https://cdn.example/live/variant/index.m3u8?token=new"
        )
        self.assertEqual(first, rotated)

    def test_host_or_path_change_is_a_different_manifest_identity(self):
        expected = manifest_resource_identity("https://cdn.example/live/index.m3u8")
        self.assertNotEqual(
            expected, manifest_resource_identity("https://other.example/live/index.m3u8")
        )
        self.assertNotEqual(
            expected, manifest_resource_identity("https://cdn.example/new/index.m3u8")
        )

    def test_invalid_or_credential_bearing_manifest_identity_is_rejected(self):
        self.assertEqual(manifest_resource_identity("file:///tmp/index.m3u8"), ("", "", None, ""))
        self.assertEqual(
            manifest_resource_identity("https://user:secret@cdn.example/live/index.m3u8"),
            ("", "", None, ""),
        )


class UnanchoredManifestGapSelectionTests(unittest.TestCase):
    URL = "https://cdn.example/live/variant/index.m3u8?token=current"
    IDENTITY = manifest_resource_identity(URL)

    @staticmethod
    def segments(*sequences):
        return [SimpleNamespace(sequence=value) for value in sequences]

    def select(self, preferred, sequences, **kwargs):
        args = {
            "expected_manifest_identity": self.IDENTITY,
            "current_manifest_url": self.URL,
            "source_replaced": False,
            "endlist": False,
        }
        args.update(kwargs)
        return select_unanchored_manifest_gap_candidates(
            preferred, self.segments(*sequences), **args
        )

    def test_sports_broadcast_gap_selects_nearest_current_segment(self):
        result = self.select(1789, [1793, 1794, 1795, 1796, 1797, 1798, 1799, 1800])
        self.assertTrue(result["ok"])
        self.assertEqual(result["candidate_sequences"], [1793, 1794, 1795, 1796, 1797])
        self.assertEqual(result["resume_sequence"], 1793)
        self.assertEqual(result["missing_from"], 1789)
        self.assertEqual(result["missing_through"], 1792)
        self.assertEqual(result["missing_count"], 4)

    def test_exact_expected_sequence_is_preferred_without_gap(self):
        result = self.select(1789, [1789, 1790, 1791])
        self.assertTrue(result["ok"])
        self.assertEqual(result["candidate_sequences"], [1789])
        self.assertEqual(result["missing_count"], 0)
        self.assertIsNone(result["missing_from"])

    def test_gap_above_eight_sequences_is_rejected(self):
        result = self.select(1789, [1798, 1799])
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "no-currently-advertised-candidate-within-gap-bound")

    def test_gap_bound_cannot_be_increased_by_caller(self):
        result = self.select(
            1789, [1798], max_missing_segments=MAX_UNANCHORED_MANIFEST_GAP_SEGMENTS + 1
        )
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "gap-boundary-out-of-range")

    def test_changed_manifest_identity_is_rejected(self):
        result = self.select(
            1789, [1793],
            current_manifest_url="https://cdn.example/live/new-variant/index.m3u8",
        )
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "media-manifest-identity-changed")

    def test_source_switch_and_endlist_are_rejected(self):
        source = self.select(1789, [1793], source_replaced=True)
        finite = self.select(1789, [1793], endlist=True)
        self.assertFalse(source["ok"])
        self.assertEqual(source["reason"], "source-replaced")
        self.assertFalse(finite["ok"])
        self.assertEqual(finite["reason"], "finite-playlist-not-live")

    def test_unknown_expected_identity_and_sequence_are_rejected(self):
        no_identity = self.select(1789, [1793], expected_manifest_identity=None)
        no_sequence = self.select(None, [1793])
        self.assertFalse(no_identity["ok"])
        self.assertFalse(no_sequence["ok"])

    def test_duplicate_or_out_of_order_playlist_sequences_are_rejected(self):
        duplicate = self.select(1789, [1793, 1793, 1794])
        unordered = self.select(1789, [1794, 1793, 1795])
        self.assertFalse(duplicate["ok"])
        self.assertFalse(unordered["ok"])


class RestartableTsProbeTests(unittest.TestCase):
    @staticmethod
    def probe(**overrides):
        values = {
            "video_pid": 256,
            "audio_pid": 257,
            "sample_rate": 48000,
            "channels": 2,
            "audio_samples": 1024,
            "audio_pts": 90000,
            "video_pts": 93000,
            "video_dts": 90000,
            "has_sps": True,
            "has_pps": True,
            "has_idr": True,
            "first_video_vcl_is_idr": True,
            "codec_config_changed": False,
        }
        values.update(overrides)
        return SimpleNamespace(**values)

    def test_complete_muxed_idr_audio_video_clock_probe_is_accepted(self):
        self.assertTrue(is_restartable_muxed_ts_probe(self.probe()))

    def test_non_idr_missing_codec_audio_or_clock_evidence_is_rejected(self):
        variants = (
            {"first_video_vcl_is_idr": False},
            {"has_idr": False},
            {"has_sps": False},
            {"has_pps": False},
            {"audio_samples": 0},
            {"audio_pts": None},
            {"video_pts": None},
            {"video_dts": None},
            {"codec_config_changed": True},
            {"video_pid": 257},
            {"channels": 0},
        )
        for override in variants:
            with self.subTest(override=override):
                self.assertFalse(is_restartable_muxed_ts_probe(self.probe(**override)))


if __name__ == "__main__":
    unittest.main()
