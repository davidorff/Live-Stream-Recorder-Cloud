# -*- coding: utf-8 -*-
import hashlib
import json
import struct
import tempfile
import unittest
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mse_lossless_recovery import recover_mse_track_payloads_v359


CAPTURE_ID = "0123456789abcdef0123456789abcdef"


def box(kind, payload=b""):
    return struct.pack(">I4s", 8 + len(payload), kind.encode("ascii")) + payload


def init_segment():
    return box("ftyp", b"isom\x00\x00\x02\x00isomiso6") + box("moov", b"init")


def media_segment(payload=b"sample"):
    return box("moof", b"fragment") + box("mdat", payload)


def write_append(root, lane, sequence, payload, *, source=1, buffer=1, success=True):
    directory = (
        root / "mse_append_payload_v342" / CAPTURE_ID
        / f"source-{source:06d}" / f"buffer-{buffer:06d}"
    )
    directory.mkdir(parents=True, exist_ok=True)
    stem = f"append-{sequence:06d}"
    payload_path = directory / f"{stem}.bin"
    payload_path.write_bytes(payload)
    mime = "video/mp4" if lane == "video" else "audio/mp4"
    metadata = {
        "capture_version": "V342",
        "capture_id": CAPTURE_ID[:8],
        "source_id": source,
        "buffer_id": buffer,
        "append_sequence": sequence,
        "mime_type": mime,
        "mime_base": mime,
        "media_type": lane,
        "input_bytes": len(payload),
        "mode": "segments",
        "timestamp_offset_s": 0.0,
        "payload_file": payload_path.name,
        "complete": True,
        "payload_complete": True,
        "sha256": hashlib.sha256(payload).hexdigest(),
        "payload_sha256": hashlib.sha256(payload).hexdigest(),
        "append_result": "success" if success else "failed",
        "append_success": success,
    }
    (directory / f"{stem}.bin.json").write_text(
        json.dumps(metadata), encoding="utf-8"
    )


class MseLosslessRecoveryTests(unittest.TestCase):
    def test_recovers_verified_audio_and_video_as_separate_track_files(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            video_bytes = init_segment() + media_segment(b"video-payload")
            audio_bytes = init_segment() + media_segment(b"audio-payload")
            # Match the observed browser layout: audio SourceBuffer 1, video SourceBuffer 2.
            write_append(root, "video", 1, init_segment(), buffer=2)
            write_append(root, "video", 2, media_segment(b"video-payload"), buffer=2)
            write_append(root, "audio", 1, init_segment(), buffer=1)
            write_append(root, "audio", 2, media_segment(b"audio-payload"), buffer=1)

            result = recover_mse_track_payloads_v359(root, CAPTURE_ID, "episode")
            self.assertEqual(result["status"], "trackwise-partial-recovery")
            self.assertFalse(result["complete_recording"])
            self.assertFalse(result["muxed_audio_video"])
            self.assertFalse(result["ffmpeg_used"])
            self.assertEqual(len([x for x in result["tracks"] if x["status"] == "box-framing-valid-track-candidate"]), 2)
            for row, expected in zip(sorted(result["tracks"], key=lambda x: x["lane"]), sorted(
                [("audio", audio_bytes), ("video", video_bytes)]
            )):
                self.assertEqual(row["lane"], expected[0])
                self.assertEqual(Path(row["path"]).read_bytes(), expected[1])
            manifest = json.loads(Path(result["manifest_path"]).read_text(encoding="utf-8"))
            self.assertFalse(manifest["complete_recording"])
            self.assertFalse(manifest["muxed_audio_video"])

    def test_stops_at_first_append_sequence_gap_without_skipping_later_append(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            first = init_segment()
            second = media_segment(b"contiguous")
            write_append(root, "video", 1, first)
            write_append(root, "video", 2, second)
            write_append(root, "video", 4, media_segment(b"must-not-be-included"))

            result = recover_mse_track_payloads_v359(root, CAPTURE_ID, "gap")
            video = next(x for x in result["tracks"] if x["lane"] == "video")
            self.assertEqual(video["status"], "box-framing-valid-track-candidate")
            self.assertEqual(video["last_sequence"], 2)
            self.assertEqual(video["sequence_stop_reason"], "append-sequence-gap-before-4")
            self.assertEqual(Path(video["path"]).read_bytes(), first + second)
            self.assertNotIn(b"must-not-be-included", Path(video["path"]).read_bytes())

    def test_hash_mismatch_is_not_recovered(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            write_append(root, "video", 1, init_segment())
            write_append(root, "video", 2, media_segment())
            path = next((root / "mse_append_payload_v342").rglob("append-000002.bin"))
            path.write_bytes(media_segment(b"tamper"))  # same length, different bytes: isolate SHA-256 validation
            result = recover_mse_track_payloads_v359(root, CAPTURE_ID, "tamper")
            self.assertEqual(result["status"], "unavailable")
            self.assertIn("payload-sha256-mismatch-at-2", result["reason"])

    def test_append_must_be_confirmed_success(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            write_append(root, "audio", 1, init_segment())
            write_append(root, "audio", 2, media_segment(), success=False)
            result = recover_mse_track_payloads_v359(root, CAPTURE_ID, "failed-append")
            self.assertEqual(result["status"], "unavailable")
            self.assertIn("append-not-verified-at-2", result["reason"])

    def test_invalid_box_framing_is_retained_as_unverified_not_published_as_track(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            write_append(root, "video", 1, init_segment())
            write_append(root, "video", 2, struct.pack(">I4s", 1000, b"mdat") + b"bad")
            result = recover_mse_track_payloads_v359(root, CAPTURE_ID, "invalid-box")
            self.assertEqual(result["status"], "unavailable")
            self.assertTrue(any(x["status"] == "unverified" for x in result["tracks"]))

    def test_missing_init_or_media_pair_is_not_called_recovered(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            write_append(root, "audio", 1, media_segment())
            result = recover_mse_track_payloads_v359(root, CAPTURE_ID, "no-init")
            self.assertEqual(result["status"], "unavailable")
            self.assertTrue(any(x["status"] == "unverified" for x in result["tracks"]))

    def test_invalid_capture_id_and_missing_capture_directory_are_safe(self):
        with tempfile.TemporaryDirectory() as temp:
            self.assertEqual(
                recover_mse_track_payloads_v359(temp, "../bad", "x")["reason"],
                "invalid-capture-id",
            )
            self.assertEqual(
                recover_mse_track_payloads_v359(temp, CAPTURE_ID, "x")["reason"],
                "capture-directory-not-found",
            )

    def test_evidence_and_recovery_outputs_use_separate_roots(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            output_root = base / "output"
            evidence_root = base / "appdata-session"
            write_append(evidence_root, "video", 1, init_segment())
            write_append(evidence_root, "video", 2, media_segment(b"video-payload"))
            result = recover_mse_track_payloads_v359(
                output_root, CAPTURE_ID, "split-roots", evidence_root=evidence_root
            )
            self.assertEqual(result["status"], "trackwise-partial-recovery")
            self.assertTrue(Path(result["manifest_path"]).is_relative_to(output_root))
            track = next(x for x in result["tracks"] if x["lane"] == "video")
            self.assertTrue(Path(track["path"]).is_relative_to(output_root))
            self.assertEqual(
                Path(track["path"]).read_bytes(),
                init_segment() + media_segment(b"video-payload"),
            )

    def test_existing_recovery_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            write_append(root, "video", 1, init_segment())
            write_append(root, "video", 2, media_segment())
            first = recover_mse_track_payloads_v359(root, CAPTURE_ID, "repeat")
            first_bytes = Path(first["tracks"][0]["path"]).read_bytes()
            first_manifest = Path(first["manifest_path"]).read_bytes()
            second = recover_mse_track_payloads_v359(root, CAPTURE_ID, "repeat")
            self.assertNotEqual(first["recovery_directory"], second["recovery_directory"])
            self.assertEqual(Path(first["tracks"][0]["path"]).read_bytes(), first_bytes)
            self.assertEqual(Path(first["manifest_path"]).read_bytes(), first_manifest)
            self.assertNotEqual(first["tracks"][0]["path"], second["tracks"][0]["path"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
