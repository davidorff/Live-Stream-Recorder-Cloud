#!/usr/bin/env python3
"""V369 complete HLS fragment-stage reassembly contracts and FFmpeg integration."""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import vod_hls_output_validation as output_validation


def make_playlist(durations: list[float]) -> str:
    lines = [
        "#EXTM3U",
        "#EXT-X-VERSION:3",
        "#EXT-X-PLAYLIST-TYPE:VOD",
        "#EXT-X-TARGETDURATION:2",
    ]
    for index, duration in enumerate(durations):
        lines.extend((f"#EXTINF:{duration:.6f},", f"segment{index:03d}.ts"))
    lines.append("#EXT-X-ENDLIST")
    return "\n".join(lines) + "\n"


class CompleteStageRecoveryContractTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="lsr-v369-stage-recovery-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.stage = self.root / "stage"
        self.stage.mkdir()
        self.final = self.root / "final.mp4"
        self.ffmpeg = self.root / "ffmpeg"
        self.ffprobe = self.root / "ffprobe"
        self.playlist_url = "https://media.example.test/vod/index.m3u8"
        self.playlist = make_playlist([2.0, 2.0])

    def test_requires_the_selected_finite_playlist_duration_to_match(self):
        with patch("vod_hls_partial_merge.assemble_partial_output") as assemble:
            result = output_validation.recover_complete_native_hls_vod_from_stage(
                self.stage, self.final, self.ffmpeg, self.ffprobe,
                self.playlist, self.playlist_url,
                expected_duration_seconds=99.0,
            )
        self.assertFalse(result["valid"])
        self.assertIn("complete-hls-selected-playlist-duration-changed", result["reason"])
        self.assertTrue(result["stage_preserved"])
        self.assertFalse(result["source_fragments_deleted"])
        assemble.assert_not_called()

    def test_success_requires_exact_coverage_full_decode_and_matching_sha(self):
        output_path = self.stage / ".lsr_native_hls_complete_test.mp4"
        output_bytes = b"V369 validated MP4 bytes" * 512
        output_sha = hashlib.sha256(output_bytes).hexdigest()

        def fake_assemble(stage_dir, final_path, ffmpeg_path, ffprobe_path, **kwargs):
            self.assertEqual(Path(stage_dir), self.stage.resolve())
            self.assertTrue(kwargs["allow_complete"])
            self.assertEqual(kwargs["missing_fragments"], [])
            self.assertEqual(kwargs["source_fragment_count"], 2)
            self.assertEqual(kwargs["expected_fragment_count"], 2)
            self.assertEqual(kwargs["attempts"], [])
            self.assertEqual(
                kwargs["source_playlist_sha256"],
                hashlib.sha256(self.playlist.encode("utf-8")).hexdigest(),
            )
            self.assertEqual(Path(kwargs["complete_output_path"]).parent, self.stage.resolve())
            output_path.write_bytes(output_bytes)
            return {
                "output_path": str(output_path),
                "output_sha256": output_sha,
                "expected_fragment_count": 2,
                "source_fragment_count": 2,
                "received_fragment_indexes": [1, 2],
                "missing_fragments": [],
                "source_playlist_sha256": hashlib.sha256(self.playlist.encode("utf-8")).hexdigest(),
                "media_kind": "mpegts",
                "png_tiktikpx_restored_fragment_indexes": [],
                "png_transport_restored_in_memory_count": 0,
                "png_transport_restored_in_memory_bytes": 0,
                "joined_source_file_created": False,
                "candidate_published_by_hardlink": True,
                "derived_temp_files_removed_after_validation": 1,
            }

        report = {
            "valid": True,
            "status": "complete",
            "reason": "ok",
            "duration_seconds": 4.0,
            "expected_duration_seconds": 4.0,
            "duration_delta_seconds": 0.0,
            "duration_tolerance_seconds": 12.0,
            "video_dimensions": "160x90",
            "audio_stream_count": 1,
            "full_av_decode": True,
            "source_fragment_coverage_verified": True,
            "sha256": output_sha,
        }
        with patch(
            "vod_hls_partial_merge.assemble_partial_output",
            side_effect=fake_assemble,
        ) as assemble, patch.object(
            output_validation, "validate_complete_mp4", return_value=report
        ) as validate:
            result = output_validation.recover_complete_native_hls_vod_from_stage(
                self.stage, self.final, self.ffmpeg, self.ffprobe,
                self.playlist, self.playlist_url,
                expected_duration_seconds=4.0,
                timeout_seconds=300.0,
            )

        self.assertTrue(result["valid"], result.get("reason"))
        self.assertEqual(result["media_kind"], "mpegts")
        self.assertEqual(result["source_fragment_count"], 2)
        self.assertEqual(result["output_sha256"], output_sha)
        self.assertTrue(result["stage_preserved"])
        self.assertFalse(result["source_fragments_deleted"])
        self.assertFalse(result["reencode"])
        assemble.assert_called_once()
        validate.assert_called_once()
        self.assertEqual(
            validate.call_args.kwargs["source_fragment_coverage"]["received_fragment_indexes"],
            [1, 2],
        )
        self.assertTrue(output_path.is_file())

    def test_unexplained_missing_ordinal_fails_closed_and_preserves_originals(self):
        # Provide a first TS-looking fragment, but deliberately omit ordinal 2.
        # The assembler must reject the unexplained gap before launching FFmpeg.
        self.ffmpeg.write_bytes(b"stub ffmpeg")
        self.ffprobe.write_bytes(b"stub ffprobe")
        first = self.stage / "download.mp4.part-Frag1"
        packet = bytearray(b"\\x00" * 377)
        packet[0] = 0x47
        packet[188] = 0x47
        packet[376] = 0x47
        first.write_bytes(packet)
        first_digest = hashlib.sha256(first.read_bytes()).hexdigest()

        result = output_validation.recover_complete_native_hls_vod_from_stage(
            self.stage, self.final, self.ffmpeg, self.ffprobe,
            self.playlist, self.playlist_url,
            expected_duration_seconds=4.0,
        )

        self.assertFalse(result["valid"])
        self.assertIn("mpegts-unrecorded-fragment-gaps:2", result["reason"])
        self.assertTrue(result["stage_preserved"])
        self.assertFalse(result["source_fragments_deleted"])
        self.assertEqual(hashlib.sha256(first.read_bytes()).hexdigest(), first_digest)
        self.assertFalse(self.final.exists())

    def test_validation_failure_keeps_the_reassembled_stage_file(self):
        output_path = self.stage / ".lsr_native_hls_complete_preserved.mp4"
        output_bytes = b"candidate evidence" * 512
        output_sha = hashlib.sha256(output_bytes).hexdigest()

        def fake_assemble(*args, **kwargs):
            output_path.write_bytes(output_bytes)
            return {
                "output_path": str(output_path),
                "output_sha256": output_sha,
                "expected_fragment_count": 2,
                "source_fragment_count": 2,
                "received_fragment_indexes": [1, 2],
                "missing_fragments": [],
                "source_playlist_sha256": hashlib.sha256(self.playlist.encode("utf-8")).hexdigest(),
                "media_kind": "mpegts",
            }

        with patch(
            "vod_hls_partial_merge.assemble_partial_output",
            side_effect=fake_assemble,
        ), patch.object(
            output_validation,
            "validate_complete_mp4",
            return_value={"valid": False, "reason": "full-av-decode-failed"},
        ):
            result = output_validation.recover_complete_native_hls_vod_from_stage(
                self.stage, self.final, self.ffmpeg, self.ffprobe,
                self.playlist, self.playlist_url,
                expected_duration_seconds=4.0,
            )
        self.assertFalse(result["valid"])
        self.assertIn("complete-hls-final-mp4-validation-failed", result["reason"])
        self.assertTrue(result["stage_preserved"])
        self.assertFalse(result["source_fragments_deleted"])
        self.assertTrue(output_path.is_file())


class CompleteStageRecoveryFfmpegIntegrationTests(unittest.TestCase):
    def test_native_ts_fragment_backups_rebuild_a_verified_mp4(self):
        ffmpeg = shutil.which("ffmpeg")
        ffprobe = shutil.which("ffprobe")
        if not ffmpeg or not ffprobe:
            self.skipTest("FFmpeg/FFprobe are not installed in this environment")

        with tempfile.TemporaryDirectory(prefix="lsr-v369-ffmpeg-integration-") as temp:
            root = Path(temp)
            generated = root / "segments"
            generated.mkdir()
            stage = root / "stage"
            stage.mkdir()
            source = generated / "segment%03d.ts"
            command = [
                ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
                "-f", "lavfi", "-i", "testsrc2=size=160x90:rate=10",
                "-f", "lavfi", "-i", "sine=frequency=997:sample_rate=48000",
                "-t", "4",
                "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                "-g", "10", "-keyint_min", "10", "-sc_threshold", "0", "-bf", "0",
                "-force_key_frames", "expr:gte(t,n_forced*1)",
                "-c:a", "aac", "-b:a", "96k", "-ac", "2",
                "-f", "segment", "-segment_time", "1", "-reset_timestamps", "0",
                "-segment_format", "mpegts", str(source),
            ]
            generated_result = subprocess.run(
                command, capture_output=True, text=True, timeout=90
            )
            self.assertEqual(
                generated_result.returncode, 0,
                generated_result.stderr[-1200:],
            )
            segments = sorted(generated.glob("segment*.ts"))
            self.assertGreaterEqual(len(segments), 2, "FFmpeg did not create multiple TS segments")

            durations = []
            original_hashes = {}
            for index, segment in enumerate(segments, start=1):
                probe = subprocess.run(
                    [
                        ffprobe, "-v", "error", "-show_entries", "format=duration",
                        "-of", "default=noprint_wrappers=1:nokey=1", str(segment),
                    ],
                    capture_output=True, text=True, timeout=30,
                )
                self.assertEqual(probe.returncode, 0, probe.stderr[-500:])
                duration = float((probe.stdout or "").strip())
                self.assertGreater(duration, 0)
                durations.append(duration)
                target = stage / f"download.mp4.part-Frag{index}"
                shutil.copyfile(segment, target)
                original_hashes[target] = hashlib.sha256(target.read_bytes()).hexdigest()

            playlist_lines = [
                "#EXTM3U", "#EXT-X-VERSION:3", "#EXT-X-PLAYLIST-TYPE:VOD",
                "#EXT-X-TARGETDURATION:2",
            ]
            for index, duration in enumerate(durations):
                playlist_lines.extend(
                    (f"#EXTINF:{duration:.6f},", f"segment{index:03d}.ts")
                )
            playlist_lines.append("#EXT-X-ENDLIST")
            playlist = "\n".join(playlist_lines) + "\n"

            # Simulate an exit-zero aggregate whose .mp4 filename hides its real type.
            (stage / "download.mp4").write_bytes(b"not-an-mp4-container:" + b"x" * 128)

            result = output_validation.recover_complete_native_hls_vod_from_stage(
                stage,
                root / "desired-output.mp4",
                ffmpeg,
                ffprobe,
                playlist,
                "https://media.example.test/vod/index.m3u8",
                expected_duration_seconds=sum(durations),
                timeout_seconds=300.0,
            )

            self.assertTrue(result["valid"], result.get("reason"))
            self.assertEqual(result["media_kind"], "mpegts")
            self.assertEqual(result["source_fragment_count"], len(segments))
            self.assertTrue(result["validation"]["full_av_decode"])
            self.assertTrue(result["validation"]["source_fragment_coverage_verified"])
            self.assertTrue(Path(result["output_path"]).is_file())
            final_probe = subprocess.run(
                [
                    ffprobe, "-v", "error", "-show_entries",
                    "format=format_name,duration:stream=codec_type",
                    "-of", "json", result["output_path"],
                ],
                capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(final_probe.returncode, 0, final_probe.stderr[-500:])
            metadata = json.loads(final_probe.stdout)
            self.assertIn("mp4", (metadata.get("format") or {}).get("format_name", ""))
            self.assertEqual(
                {item.get("codec_type") for item in metadata.get("streams", [])},
                {"video", "audio"},
            )
            for path, digest in original_hashes.items():
                self.assertTrue(path.is_file(), f"original fragment removed: {path.name}")
                self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), digest)
            self.assertTrue((stage / "download.mp4").is_file())


class V369AppWiringTests(unittest.TestCase):
    def test_new_recovery_is_scoped_to_exit_zero_complete_vod_after_native_rejection(self):
        app = (ROOT / "app.py").read_text(encoding="utf-8")
        self.assertIn('APP_VERSION = "V369"', app)
        start = app.index('"YTDLP_COMPLETE_FRAGMENT_STAGE_RECOVERY_START_V369"')
        guard_start = app.rfind(
            "                if (\n                    candidate is None",
            0,
            start,
        )
        self.assertGreaterEqual(guard_start, 0)
        end = app.index('if candidate is not None:', start)
        guard = app[guard_start:start]
        body = app[start:end]
        self.assertIn("if code == 0 and not process_stopped:", app[:guard_start])
        for marker in (
            "candidate is None",
            "allow_404_recovery",
            "png_wrapper_groups == ()",
            "not attempt_is_continuation",
            "selected_expected_duration is not None",
            "bool(selected_text)",
            "bool(selected_url_for_duration)",
        ):
            self.assertIn(marker, guard)
        for marker in (
            "recover_complete_native_hls_vod_from_stage(",
            '"YTDLP_COMPLETE_FRAGMENT_STAGE_RECOVERY_OK_V369"',
            '"YTDLP_COMPLETE_FRAGMENT_STAGE_RECOVERY_REJECTED_V369"',
            "source_fragments_deleted=False",
            "reencode=False",
        ):
            self.assertIn(marker, body)

    def test_recovery_helper_contains_no_network_fetch_or_fragment_skip_path(self):
        helper_source = (
            ROOT / "vod_hls_output_validation.py"
        ).read_text(encoding="utf-8")
        start = helper_source.index("def recover_complete_native_hls_vod_from_stage(")
        block = helper_source[start:]
        self.assertIn("assemble_partial_output(", block)
        self.assertIn("missing_fragments=[]", block)
        self.assertIn("allow_complete=True", block)
        self.assertIn("source_fragment_coverage=assembled", block)
        self.assertIn("source_fragments_deleted", block)
        self.assertNotIn("urlopen(", block)
        self.assertNotIn("requests.get(", block)


if __name__ == "__main__":
    unittest.main(verbosity=2)
