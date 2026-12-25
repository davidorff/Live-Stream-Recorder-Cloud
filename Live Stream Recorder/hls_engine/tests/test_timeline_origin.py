from __future__ import annotations

import struct
import tempfile
import unittest
from pathlib import Path

from hls_engine.disk_chain import (
    normalize_fragmented_mp4_timeline_origin,
    _bmff_boxes,
    _bmff_children,
    _bmff_payload,
    _bmff_read_tfdt,
    _bmff_read_tfhd,
)


class Fmp4TimelineOriginTests(unittest.TestCase):
    @staticmethod
    def box(kind: str, payload: bytes = b"") -> bytes:
        return struct.pack(">I4s", 8 + len(payload), kind.encode("ascii")) + payload

    @classmethod
    def track(cls, track_id: int, handler: str, timescale: int, sample_entry: bytes) -> bytes:
        tkhd = bytearray(84)
        tkhd[0] = 0
        struct.pack_into(">I", tkhd, 12, track_id)
        if handler == "vide":
            struct.pack_into(">I", tkhd, 76, 1280 << 16)
            struct.pack_into(">I", tkhd, 80, 720 << 16)
        mdhd = bytearray(20)
        struct.pack_into(">I", mdhd, 12, timescale)
        hdlr = b"\x00\x00\x00\x00" + b"\x00\x00\x00\x00" + handler.encode("ascii") + b"\x00" * 12
        stsd = cls.box("stsd", b"\x00\x00\x00\x00" + struct.pack(">I", 1) + sample_entry)
        stbl = cls.box("stbl", stsd)
        minf = cls.box("minf", stbl)
        mdia = cls.box("mdia", cls.box("mdhd", bytes(mdhd)) + cls.box("hdlr", hdlr) + minf)
        return cls.box("trak", cls.box("tkhd", bytes(tkhd)) + mdia)

    @classmethod
    def init_segment(cls) -> bytes:
        video_fixed = bytearray(78)
        struct.pack_into(">H", video_fixed, 6, 1)
        struct.pack_into(">H", video_fixed, 24, 1280)
        struct.pack_into(">H", video_fixed, 26, 720)
        avcc = cls.box("avcC", b"\x01\x64\x00\x1f\xff\xe1\x00\x00\x01\x00")
        video_entry = cls.box("avc1", bytes(video_fixed) + avcc)
        audio_entry = cls.box("mp4a", b"\x00" * 28)
        video = cls.track(256, "vide", 90000, video_entry)
        audio = cls.track(257, "soun", 48000, audio_entry)
        trex_video = cls.box(
            "trex", b"\x00\x00\x00\x00" + struct.pack(">IIIII", 256, 1, 180000, 0, 0)
        )
        trex_audio = cls.box(
            "trex", b"\x00\x00\x00\x00" + struct.pack(">IIIII", 257, 1, 96000, 0, 0)
        )
        mvex = cls.box("mvex", trex_video + trex_audio)
        ftyp = cls.box("ftyp", b"isom\x00\x00\x02\x00isomiso6")
        return ftyp + cls.box("moov", video + audio + mvex)

    @classmethod
    def fragment(
        cls,
        track_id: int,
        decode_time: int,
        duration: int,
        payload: bytes,
        *,
        tfdt_version: int,
        sequence: int,
    ) -> bytes:
        mfhd = cls.box("mfhd", b"\x00\x00\x00\x00" + struct.pack(">I", sequence))
        tfhd_flags = 0x020000 | 0x000008
        tfhd_payload = (
            b"\x00" + tfhd_flags.to_bytes(3, "big")
            + struct.pack(">II", track_id, duration)
        )
        tfhd = cls.box("tfhd", tfhd_payload)
        if tfdt_version == 1:
            tfdt_payload = b"\x01\x00\x00\x00" + struct.pack(">Q", decode_time)
        else:
            tfdt_payload = b"\x00\x00\x00\x00" + struct.pack(">I", decode_time)
        tfdt = cls.box("tfdt", tfdt_payload)
        trun_payload = b"\x00\x00\x00\x01" + struct.pack(">Ii", 1, 0)
        trun = cls.box("trun", trun_payload)
        traf = cls.box("traf", tfhd + tfdt + trun)
        moof = cls.box("moof", mfhd + traf)
        data_offset = len(moof) + 8
        trun_payload = b"\x00\x00\x00\x01" + struct.pack(">Ii", 1, data_offset)
        trun = cls.box("trun", trun_payload)
        traf = cls.box("traf", tfhd + tfdt + trun)
        moof = cls.box("moof", mfhd + traf)
        return moof + cls.box("mdat", payload)

    @classmethod
    def fixture(cls) -> bytes:
        video0 = 596646000
        audio0 = 318211264
        return (
            cls.init_segment()
            + cls.fragment(256, video0, 180000, b"video-sample-0", tfdt_version=1, sequence=1)
            + cls.fragment(257, audio0, 96000, b"audio-sample-0", tfdt_version=0, sequence=2)
            + cls.fragment(256, video0 + 180000, 180000, b"video-sample-1", tfdt_version=1, sequence=3)
            + cls.fragment(257, audio0 + 96000, 96000, b"audio-sample-1", tfdt_version=0, sequence=4)
        )

    @staticmethod
    def read_tracks(data: bytes):
        values = {}
        mdats = []
        for box in _bmff_boxes(data, 0, len(data)):
            if box[0] == "mdat":
                mdats.append(_bmff_payload(data, box))
            if box[0] != "moof":
                continue
            for traf in (child for child in _bmff_children(data, box) if child[0] == "traf"):
                children = _bmff_children(data, traf)
                tfhd = next(child for child in children if child[0] == "tfhd")
                tfdt = next(child for child in children if child[0] == "tfdt")
                track_id = _bmff_read_tfhd(data, tfhd)["track_id"]
                values.setdefault(track_id, []).append(_bmff_read_tfdt(data, tfdt))
        return values, mdats

    def test_common_wallclock_origin_preserves_av_offset_gaps_and_sample_payloads(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "delayed-start.mp4"
            original = self.fixture()
            path.write_bytes(original)
            before_values, before_mdats = self.read_tracks(original)
            before_size = len(original)

            result = normalize_fragmented_mp4_timeline_origin(
                path, verify_structure=lambda _path, min_fragments=1: (True, "fixture-structure")
            )

            self.assertTrue(result["success"], result)
            self.assertTrue(result["changed"], result)
            self.assertEqual(path.stat().st_size, before_size)
            after = path.read_bytes()
            after_values, after_mdats = self.read_tracks(after)
            self.assertEqual(after_values[256], [0, 180000])
            self.assertEqual(after_values[257], [64, 96064])
            self.assertEqual(
                after_values[256][1] - after_values[256][0],
                before_values[256][1] - before_values[256][0],
            )
            self.assertEqual(
                after_values[257][1] - after_values[257][0],
                before_values[257][1] - before_values[257][0],
            )
            before_av_offset = before_values[257][0] / 48000 - before_values[256][0] / 90000
            after_av_offset = after_values[257][0] / 48000 - after_values[256][0] / 90000
            self.assertAlmostEqual(after_av_offset, before_av_offset, places=8)
            self.assertEqual(after_mdats, before_mdats)
            self.assertEqual([box[0] for box in _bmff_boxes(after)], [box[0] for box in _bmff_boxes(original)])
            self.assertNotIn("elst", [box[0] for box in _bmff_boxes(after)])

    def test_normalization_is_idempotent(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "idempotent.mp4"
            path.write_bytes(self.fixture())
            first = normalize_fragmented_mp4_timeline_origin(
                path, verify_structure=lambda _path, min_fragments=1: (True, "fixture-structure")
            )
            self.assertTrue(first["success"], first)
            normalized = path.read_bytes()
            second = normalize_fragmented_mp4_timeline_origin(
                path, verify_structure=lambda _path, min_fragments=1: (True, "fixture-structure")
            )
            self.assertTrue(second["success"], second)
            self.assertFalse(second["changed"], second)
            self.assertEqual(path.read_bytes(), normalized)

    def test_verification_failure_keeps_original_file_untouched(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "failed-verify.mp4"
            original = self.fixture()
            path.write_bytes(original)
            result = normalize_fragmented_mp4_timeline_origin(
                path, verify_structure=lambda _path, min_fragments=1: (False, "intentional-test-failure")
            )
            self.assertFalse(result["success"], result)
            self.assertIn("intentional-test-failure", result["reason"])
            self.assertEqual(path.read_bytes(), original)


if __name__ == "__main__":
    unittest.main(verbosity=2)
