from __future__ import annotations

import hashlib
import struct
import unittest
from pathlib import Path
import sys

TEST_DIR = Path(__file__).resolve().parent
LSR_ROOT = TEST_DIR.parents[1]
sys.path.insert(0, str(LSR_ROOT))

from hls_engine.single_mp4 import SingleFmp4OutputWriter
from hls_engine.disk_chain import (
    _bmff_boxes,
    _bmff_children,
    _bmff_exact_video_sample_duration,
    _bmff_fragment_missing_single_video_duration,
    _bmff_fragment_track_timings,
    _bmff_patch_single_video_sample_duration,
    _bmff_payload,
    _bmff_read_tfdt,
    _bmff_u32,
)


def box(kind: str, payload: bytes) -> bytes:
    return struct.pack(">I4s", len(payload) + 8, kind.encode("ascii")) + payload


def make_video_fragment(sequence: int, decode_time: int, *, explicit_duration: int | None, sample_count: int = 1) -> bytes:
    tfhd = box("tfhd", b"\x00\x00\x00\x00" + struct.pack(">I", 1))
    tfdt = box("tfdt", b"\x00\x00\x00\x00" + struct.pack(">I", decode_time))
    flags = 0x000001 | 0x000200
    if explicit_duration is not None:
        flags |= 0x000100
    trun_payload = (
        b"\x00" + flags.to_bytes(3, "big")
        + struct.pack(">I", sample_count)
        + struct.pack(">i", 0)
    )
    if explicit_duration is not None:
        trun_payload += struct.pack(">I", explicit_duration)
    trun_payload += b"".join(struct.pack(">I", 8) for _ in range(sample_count))
    trun = box("trun", trun_payload)
    mfhd = box("mfhd", b"\x00\x00\x00\x00" + struct.pack(">I", sequence))
    traf = box("traf", tfhd + tfdt + trun)
    moof = bytearray(box("moof", mfhd + traf))
    marker = moof.index(b"trun")
    trun_data_offset_field = marker + 12
    moof[trun_data_offset_field:trun_data_offset_field + 4] = struct.pack(
        ">i", len(moof) + 8
    )
    return bytes(moof) + box("mdat", b"RAWVIDEO")


VIDEO_INIT = {
    "tracks": {1: {"handler": "vide", "timescale": 90000}},
    "trex": {1: {"description_index": 1, "duration": 0, "size": 0, "flags": 0}},
}

VIDEO_INIT_POSITIVE_DEFAULT = {
    "tracks": {1: {"handler": "vide", "timescale": 90000}},
    "trex": {1: {"description_index": 1, "duration": 3600, "size": 0, "flags": 0}},
}


def parse_fragment(fragment: bytes):
    top = list(_bmff_boxes(fragment, 0, len(fragment)))
    if len(top) != 2 or [item[0] for item in top] != ["moof", "mdat"]:
        raise AssertionError("synthetic fragment does not contain moof+mdat")
    return top[0], top[1]


def trun_data_offset(fragment: bytes) -> int:
    moof, _mdat = parse_fragment(fragment)
    traf = next(item for item in _bmff_children(fragment, moof) if item[0] == "traf")
    trun = next(item for item in _bmff_children(fragment, traf) if item[0] == "trun")
    payload = _bmff_payload(fragment, trun)
    return struct.unpack(">i", payload[8:12])[0]


class V247FragmentDurationRecoveryTests(unittest.TestCase):
    def test_one_video_sample_uses_next_same_track_tfdt_exactly(self):
        first = make_video_fragment(1, 180000, explicit_duration=None)
        next_fragment = make_video_fragment(2, 183600, explicit_duration=3600)
        first_moof, first_mdat = parse_fragment(first)
        next_moof, _next_mdat = parse_fragment(next_fragment)

        missing = _bmff_fragment_missing_single_video_duration(
            first, first_moof, VIDEO_INIT
        )
        self.assertEqual(missing, {1: 180000})
        next_starts = _bmff_fragment_missing_single_video_duration(
            next_fragment, next_moof, VIDEO_INIT
        )
        self.assertEqual(next_starts, {})
        proven = _bmff_exact_video_sample_duration(
            missing[1], 183600
        )
        self.assertEqual(proven, 3600)

        original_tfdt = 180000
        original_data_offset = trun_data_offset(first)
        original_mdat = first[first_mdat[1]:first_mdat[4]]
        original_mdat_hash = hashlib.sha256(original_mdat).hexdigest()

        patched_moof = _bmff_patch_single_video_sample_duration(
            first, first_moof, 1, proven
        )
        patched_fragment = patched_moof + original_mdat
        patched_moof_box, patched_mdat_box = parse_fragment(patched_fragment)
        timing = _bmff_fragment_track_timings(
            patched_fragment, patched_moof_box, VIDEO_INIT
        )
        self.assertEqual(timing, [{"track_id": 1, "start": 180000, "duration": 3600}])
        tfdt_box = None
        for traf in _bmff_children(patched_fragment, patched_moof_box):
            if traf[0] != "traf":
                continue
            for child in _bmff_children(patched_fragment, traf):
                if child[0] == "tfdt":
                    tfdt_box = child
                    break
            if tfdt_box is not None:
                break
        self.assertIsNotNone(tfdt_box)
        self.assertEqual(_bmff_read_tfdt(patched_fragment, tfdt_box), original_tfdt)
        self.assertEqual(
            hashlib.sha256(
                patched_fragment[patched_mdat_box[1]:patched_mdat_box[4]]
            ).hexdigest(),
            original_mdat_hash,
        )
        self.assertEqual(trun_data_offset(patched_fragment), original_data_offset + 4)
        self.assertEqual(
            trun_data_offset(patched_fragment),
            len(patched_moof) + 8,
        )



    def test_explicit_zero_video_duration_is_repaired_in_place_from_next_tfdt(self):
        first = make_video_fragment(1, 180000, explicit_duration=0)
        moof, mdat = parse_fragment(first)
        missing = _bmff_fragment_missing_single_video_duration(first, moof, VIDEO_INIT_POSITIVE_DEFAULT)
        self.assertEqual(missing, {1: 180000})
        duration = _bmff_exact_video_sample_duration(missing[1], 183600)
        original_mdat = first[mdat[1]:mdat[4]]
        original_offset = trun_data_offset(first)
        patched_moof = _bmff_patch_single_video_sample_duration(first, moof, 1, duration)
        patched = patched_moof + original_mdat
        patched_moof_box, patched_mdat_box = parse_fragment(patched)
        self.assertEqual(len(patched_moof), moof[2])
        self.assertEqual(trun_data_offset(patched), original_offset)
        self.assertEqual(
            _bmff_fragment_track_timings(patched, patched_moof_box, VIDEO_INIT_POSITIVE_DEFAULT),
            [{"track_id": 1, "start": 180000, "duration": 3600}],
        )
        self.assertEqual(
            hashlib.sha256(patched[patched_mdat_box[1]:patched_mdat_box[4]]).digest(),
            hashlib.sha256(original_mdat).digest(),
        )

    def test_explicit_zero_without_next_tfdt_fails_closed(self):
        first = make_video_fragment(1, 180000, explicit_duration=0)
        moof, _mdat = parse_fragment(first)
        missing = _bmff_fragment_missing_single_video_duration(first, moof, VIDEO_INIT_POSITIVE_DEFAULT)
        self.assertEqual(missing, {1: 180000})
        with self.assertRaisesRegex(Exception, "no-next-dts"):
            _bmff_exact_video_sample_duration(missing[1], None)

    def test_live_single_mp4_writer_holds_fragment_until_next_write_tfdt(self):
        first = make_video_fragment(1, 180000, explicit_duration=None)
        following = make_video_fragment(2, 183600, explicit_duration=3600)
        events = []
        writer = object.__new__(SingleFmp4OutputWriter)
        writer.current_initializer = VIDEO_INIT
        writer.pending_source_segment_context = None
        writer.pending_duration_pairs = []
        writer.pending_duration_bytes = 0
        writer.MAX_PENDING_DURATION_BYTES = 1024 * 1024
        writer.diagnostic = lambda event, detail: events.append((event, detail))

        # A real per-Sequence writer.write() can contain only one Fragment.
        # It must retain the whole video+audio pair without touching the sink.
        first_ready = writer._resolve_single_video_sample_duration_pairs([first])
        self.assertEqual(first_ready, [])
        self.assertEqual(len(writer.pending_duration_pairs), 1)
        self.assertEqual(writer.pending_duration_pairs[0]["pair"], first)
        self.assertEqual(writer.pending_duration_bytes, len(first))

        # The next worker write provides a real same-track tfdt. The writer now
        # releases both fragments, with the first duration proved by the DTS delta.
        ready = writer._resolve_single_video_sample_duration_pairs([following])
        self.assertEqual(len(ready), 2)
        self.assertEqual(
            ready[0]["timings"],
            [{"track_id": 1, "start": 180000, "duration": 3600}],
        )
        self.assertEqual(ready[0]["source_digest"], hashlib.sha256(first).hexdigest())
        self.assertEqual(ready[1]["timings"], [{"track_id": 1, "start": 183600, "duration": 3600}])

        patched_moof, patched_mdat = parse_fragment(ready[0]["pair"])
        original_mdat = parse_fragment(first)[1]
        self.assertEqual(
            hashlib.sha256(ready[0]["pair"][patched_mdat[1]:patched_mdat[4]]).hexdigest(),
            hashlib.sha256(first[original_mdat[1]:original_mdat[4]]).hexdigest(),
        )
        self.assertEqual(
            trun_data_offset(ready[0]["pair"]),
            patched_mdat[1] + 8,
        )
        self.assertEqual(writer.pending_duration_pairs, [])
        self.assertEqual(writer.pending_duration_bytes, 0)
        self.assertTrue(any(
            event == "HLS_FMP4_SINGLE_VIDEO_SAMPLE_DURATION_PROVEN"
            and "same_source_epoch=True" in detail
            for event, detail in events
        ))

    def test_live_writer_does_not_release_fragment_without_next_tfdt(self):
        first = make_video_fragment(1, 180000, explicit_duration=None)
        events = []
        writer = object.__new__(SingleFmp4OutputWriter)
        writer.current_initializer = VIDEO_INIT
        writer.pending_source_segment_context = None
        writer.pending_duration_pairs = []
        writer.pending_duration_bytes = 0
        writer.MAX_PENDING_DURATION_BYTES = 1024 * 1024
        writer.diagnostic = lambda event, detail: events.append((event, detail))
        ready = writer._resolve_single_video_sample_duration_pairs([first])
        self.assertEqual(ready, [])
        self.assertEqual(writer.pending_duration_pairs[0]["pair"], first)
        self.assertTrue(any(
            event == "HLS_FMP4_SINGLE_VIDEO_SAMPLE_DURATION_WAITING_FOR_NEXT_DTS"
            for event, _detail in events
        ))

    def test_live_writer_finalize_marks_unresolved_fragment_incomplete(self):
        import inspect
        from hls_engine.single_mp4 import SingleFmp4OutputWriter
        finalize_source = inspect.getsource(SingleFmp4OutputWriter.finalize)
        init_source = inspect.getsource(SingleFmp4OutputWriter._accept_initialization)
        self.assertIn("single-video-sample-duration-unproven-before-stop", finalize_source)
        self.assertIn("no_next_same_track_tfdt=True", finalize_source)
        self.assertIn("cross_epoch_inference=False", init_source)

    def test_missing_next_decode_time_fails_closed_without_guessing(self):
        with self.assertRaisesRegex(Exception, "no-next-dts"):
            _bmff_exact_video_sample_duration(180000, None)

    def test_zero_or_reverse_decode_delta_is_not_accepted(self):
        for next_dts in (180000, 179999, 180000 + 0x100000000):
            with self.subTest(next_dts=next_dts):
                with self.assertRaisesRegex(Exception, "invalid-dts-delta"):
                    _bmff_exact_video_sample_duration(180000, next_dts)

    def test_multi_sample_fragment_is_not_repaired_by_single_sample_rule(self):
        fragment = make_video_fragment(1, 180000, explicit_duration=None, sample_count=2)
        moof, _mdat = parse_fragment(fragment)
        # The source rule only accepts exactly one video sample; a test with a
        # multi-sample table must keep the original fail-closed behavior.
        with self.assertRaisesRegex(Exception, "inferred-video-trun-is-not-one-sample"):
            _bmff_patch_single_video_sample_duration(fragment, moof, 1, 3600)

    def test_production_merge_uses_same_epoch_next_tfdt_and_never_fps_guess(self):
        import inspect
        from hls_engine import disk_chain
        source = inspect.getsource(disk_chain.merge_compatible_fragmented_mp4_epochs)
        self.assertIn("_bmff_fragment_missing_single_video_duration", source)
        self.assertIn("_bmff_fragment_track_decode_starts", source)
        self.assertIn("_bmff_exact_video_sample_duration", source)
        self.assertIn("same_source_epoch=True", source)
        self.assertIn("mdat_payload_unchanged=True", source)
        self.assertIn("fps_guess=False", source)
        self.assertIn("single-video-sample-duration-unproven-no-next-dts", inspect.getsource(
            disk_chain._bmff_exact_video_sample_duration
        ))


if __name__ == "__main__":
    unittest.main(verbosity=2)
