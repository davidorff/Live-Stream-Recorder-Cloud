from __future__ import annotations

import hashlib
import io
import unittest
from unittest.mock import patch

from hls_engine import SingleFmp4OutputWriter, SingleMp4WriteError
from hls_engine import single_mp4


def valid_epoch_evidence(payload: bytes, sequence: int = 3765) -> dict:
    return {
        "sequence": sequence,
        "discontinuity_sequence": 9,
        "previous_discontinuity_sequence": 8,
        "source_ts_sha256": hashlib.sha256(payload).hexdigest(),
        "explicit_discontinuity": True,
        "first_video_vcl_is_idr": True,
        "video_pts": 135000,
        "video_dts": 135000,
        "audio_pts": 135360,
        "video_pid": 256,
        "audio_pid": 257,
        "sample_rate": 48000,
        "channels": 2,
        "reasons": ["source-timeline-reset", "explicit-discontinuity"],
    }


class EpochDuplicatePolicyTests(unittest.TestCase):
    def setUp(self):
        self.source_ts = b"verified-source-ts-payload-for-sequence-3165"
        self.source_sha = hashlib.sha256(self.source_ts).hexdigest()
        self.fragment = b"identical-fmp4-fragment"
        self.digest = hashlib.sha256(self.fragment).hexdigest()

    def writer_for_epoch(self, epoch: int = 2) -> SingleFmp4OutputWriter:
        writer = SingleFmp4OutputWriter(io.BytesIO(), header_reserve_bytes=65536)
        writer.epoch_count = epoch
        writer.current_initializer = {"tracks": {1: {"handler": "vide", "timescale": 90000}}}
        writer.current_track_map = {1: 1}
        writer.canonical_by_handler = {"vide": 1}
        writer.last_end_seconds = {1: single_mp4.Fraction(1200, 1)}
        writer._prepare_pair = lambda descriptor, offsets, **kwargs: (b"rewritten-fragment", self.digest)
        return writer

    def descriptor(self, payload: bytes, sequence: int) -> dict:
        return {
            "pair": self.fragment,
            "source_digest": self.digest,
            "source_segment_context": {
                "sequence": sequence,
                "source_ts_sha256": hashlib.sha256(payload).hexdigest(),
            },
        }

    def seed_previous_epoch(self, writer: SingleFmp4OutputWriter):
        writer.fragment_hashes_by_epoch[1] = {self.digest}
        writer.fragment_digest_records[self.digest] = [{
            "epoch": 1,
            "sequence": 3165,
            "source_ts_sha256": self.source_sha,
        }]
        writer.current_epoch_evidence = {
            **valid_epoch_evidence(self.source_ts),
            "epoch": 2,
            "track_configuration_verified": True,
            "track_count": 1,
            "track_handlers": ["vide"],
            "track_map": {1: 1},
        }

    def test_same_epoch_duplicate_remains_rejected(self):
        writer = self.writer_for_epoch(epoch=1)
        writer.fragment_hashes_by_epoch[1] = {self.digest}
        with self.assertRaisesRegex(SingleMp4WriteError, "exact-duplicate-source-fragment-preserved"):
            writer._write_pairs([self.descriptor(self.source_ts, 3165)], {1: 0})
        self.assertEqual(writer.sink.getvalue(), b"")
        self.assertEqual(writer.fragment_count, 0)

    def test_identical_ts_fragment_is_accepted_only_after_proven_new_epoch(self):
        writer = self.writer_for_epoch(epoch=2)
        self.seed_previous_epoch(writer)
        events = []
        writer.diagnostic = lambda event, detail: events.append((event, detail))
        written = writer._write_pairs(
            [self.descriptor(self.source_ts, 3765)],
            {1: 108000000},
        )
        self.assertGreater(written, 0)
        self.assertEqual(writer.fragment_count, 1)
        self.assertTrue(any(event == "HLS_FMP4_CROSS_EPOCH_IDENTICAL_SOURCE_FRAGMENT_ACCEPTED"
                            for event, _ in events))

    def test_new_epoch_duplicate_without_boundary_proof_fails_closed(self):
        writer = self.writer_for_epoch(epoch=2)
        writer.fragment_hashes_by_epoch[1] = {self.digest}
        writer.fragment_digest_records[self.digest] = [{
            "epoch": 1, "sequence": 3165, "source_ts_sha256": self.source_sha,
        }]
        with self.assertRaisesRegex(SingleMp4WriteError, "exact-duplicate-source-fragment-preserved"):
            writer._write_pairs([self.descriptor(self.source_ts, 3765)], {1: 108000000})
        self.assertEqual(writer.sink.getvalue(), b"")
        self.assertEqual(writer.fragment_count, 0)

    def test_new_epoch_duplicate_with_different_source_ts_hash_fails_closed(self):
        writer = self.writer_for_epoch(epoch=2)
        self.seed_previous_epoch(writer)
        different_ts = self.source_ts + b"different"
        with self.assertRaisesRegex(SingleMp4WriteError, "exact-duplicate-source-fragment-preserved"):
            writer._write_pairs([self.descriptor(different_ts, 3765)], {1: 108000000})
        self.assertEqual(writer.sink.getvalue(), b"")
        self.assertEqual(writer.fragment_count, 0)

    def test_epoch_authorization_requires_explicit_discontinuity_and_idr(self):
        writer = self.writer_for_epoch(epoch=2)
        evidence = valid_epoch_evidence(self.source_ts)
        self.assertTrue(writer.authorize_epoch_transition(evidence))
        invalid = dict(evidence, explicit_discontinuity=False)
        self.assertFalse(writer.authorize_epoch_transition(invalid))
        self.assertIsNone(writer.pending_epoch_authorization)
        invalid = dict(evidence, first_video_vcl_is_idr=False)
        self.assertFalse(writer.authorize_epoch_transition(invalid))

    def test_source_context_survives_deferred_sample_duration_resolution(self):
        writer = self.writer_for_epoch(epoch=1)
        writer.set_source_segment_context(3165, self.source_ts)
        fake_boxes = [("moof", 0, 4, 0, 4), ("mdat", 4, 4, 4, 8)]
        with patch.object(writer, "_box_list", return_value=fake_boxes), \
             patch.object(single_mp4.bmff, "_bmff_fragment_missing_single_video_duration", return_value={}), \
             patch.object(writer, "_describe_pair", return_value={"source_starts": {}}):
            resolved = writer._resolve_single_video_sample_duration_pairs([b"12345678"])
        self.assertEqual(len(resolved), 1)
        self.assertEqual(resolved[0]["source_segment_context"]["sequence"], 3165)
        self.assertEqual(
            resolved[0]["source_segment_context"]["source_ts_sha256"], self.source_sha
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
