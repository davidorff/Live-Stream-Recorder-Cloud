#!/usr/bin/env python3
"""V370 TIKTIKGF GIF carrier validation and complete HLS recovery integration."""
from __future__ import annotations

import gzip
import hashlib
import json
import math
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from vod_hls_gif_ts import (
    TIKTIKGF_MARKER,
    TiktikGifTsError,
    decode_tiktikgf_gif_ts_bytes,
    restore_tiktikgf_gif_ts_file,
)
import vod_hls_output_validation as output_validation


def _pack_codes_lsb(codes: list[int], code_size: int = 9) -> bytes:
    output = bytearray()
    accumulator = 0
    bit_count = 0
    for code in codes:
        accumulator |= int(code) << bit_count
        bit_count += code_size
        while bit_count >= 8:
            output.append(accumulator & 0xFF)
            accumulator >>= 8
            bit_count -= 8
    if bit_count:
        output.append(accumulator & 0xFF)
    return bytes(output)


def make_tiktikgf_gif(ts_bytes: bytes, width: int = 512) -> bytes:
    """Build a deterministic, single-frame GIF carrier fixture without Pillow."""
    compressed = gzip.compress(ts_bytes, mtime=0)
    stream = TIKTIKGF_MARKER + struct.pack(">I", len(compressed)) + compressed
    pixels = bytearray()
    for value in stream:
        if value == 0xFF:
            pixels.extend((0xFF, 0x01))
        elif value == 0x31:
            pixels.extend((0xFF, 0x02))
        else:
            pixels.append(value)

    height = math.ceil(len(pixels) / width)
    pixels.extend(b"\x00" * (width * height - len(pixels)))

    clear_code = 256
    end_code = 257
    codes = []
    for value in pixels:
        # A clear code per literal keeps this test encoder deliberately simple.
        codes.extend((clear_code, value))
    codes.append(end_code)
    image_data = _pack_codes_lsb(codes, 9)

    sub_blocks = bytearray()
    for offset in range(0, len(image_data), 255):
        block = image_data[offset:offset + 255]
        sub_blocks.append(len(block))
        sub_blocks.extend(block)
    sub_blocks.append(0)

    palette = b"".join(bytes((value, value, value)) for value in range(256))
    logical_screen = b"GIF89a" + struct.pack("<HHBBB", width, height, 0xF7, 0, 0)
    image_descriptor = b"," + struct.pack("<HHHHB", 0, 0, width, height, 0)
    return (
        logical_screen + palette + image_descriptor + b"\x08"
        + bytes(sub_blocks) + b";"
    )


def make_test_ts(packet_count: int = 12) -> bytes:
    packets = []
    for index in range(packet_count):
        packet = bytearray([0x47, 0x1F, 0xFF, 0x10 | (index & 0x0F)])
        packet.extend(bytes(((index + offset) & 0xFF) for offset in range(184)))
        packets.append(bytes(packet))
    return b"".join(packets)


def make_playlist(durations: list[float]) -> str:
    lines = [
        "#EXTM3U", "#EXT-X-VERSION:3", "#EXT-X-PLAYLIST-TYPE:VOD",
        "#EXT-X-TARGETDURATION:2",
    ]
    for index, duration in enumerate(durations):
        lines.extend((f"#EXTINF:{duration:.6f},", f"segment{index:03d}.ts"))
    lines.append("#EXT-X-ENDLIST")
    return "\n".join(lines) + "\n"


class TiktikGfDecoderTests(unittest.TestCase):
    def test_round_trip_restores_exact_ts_and_exclusive_file(self):
        ts_bytes = make_test_ts(64)
        gif = make_tiktikgf_gif(ts_bytes)
        self.assertEqual(decode_tiktikgf_gif_ts_bytes(gif), ts_bytes)

        with tempfile.TemporaryDirectory(prefix="lsr-v370-gif-restore-") as temp:
            source = Path(temp) / "source.gif"
            destination = Path(temp) / "restored.ts"
            source.write_bytes(gif)
            original_sha = hashlib.sha256(gif).hexdigest()
            report = restore_tiktikgf_gif_ts_file(source, destination)
            self.assertEqual(report["restored_bytes"], len(ts_bytes))
            self.assertEqual(report["source_sha256"], original_sha)
            self.assertEqual(hashlib.sha256(destination.read_bytes()).hexdigest(),
                             hashlib.sha256(ts_bytes).hexdigest())
            self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(), original_sha)
            with self.assertRaises(TiktikGifTsError):
                restore_tiktikgf_gif_ts_file(source, destination)

    def test_ordinary_gif_is_not_mistaken_for_transport(self):
        ordinary = make_tiktikgf_gif(make_test_ts(16)).replace(
            TIKTIKGF_MARKER, b"NOTMEDIA", 1
        )
        with self.assertRaises(TiktikGifTsError):
            decode_tiktikgf_gif_ts_bytes(ordinary)

    def test_truncated_gif_is_rejected(self):
        gif = make_tiktikgf_gif(make_test_ts(32))
        with self.assertRaises(TiktikGifTsError):
            decode_tiktikgf_gif_ts_bytes(gif[:-2])


class TiktikGfStageIntegrationTests(unittest.TestCase):
    def test_complete_gif_wrapped_vod_is_copy_remuxed_and_fully_decoded(self):
        ffmpeg = shutil.which("ffmpeg")
        ffprobe = shutil.which("ffprobe")
        if not ffmpeg or not ffprobe:
            self.skipTest("FFmpeg/FFprobe are not installed in this environment")

        with tempfile.TemporaryDirectory(prefix="lsr-v370-tiktikgf-integration-") as temp:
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
            self.assertEqual(generated_result.returncode, 0, generated_result.stderr[-1200:])
            segments = sorted(generated.glob("segment*.ts"))
            self.assertGreaterEqual(len(segments), 2)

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

                gif_path = stage / f"download.mp4.part-Frag{index}"
                gif_path.write_bytes(make_tiktikgf_gif(segment.read_bytes()))
                original_hashes[gif_path] = hashlib.sha256(gif_path.read_bytes()).hexdigest()

            (stage / "download.mp4").write_bytes(b"not-an-mp4-container:" + b"x" * 128)
            playlist = make_playlist(durations)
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
            self.assertEqual(result["tiktikgf_gif_fragment_count"], len(segments))
            self.assertGreater(result["tiktikgf_restored_ts_bytes"], 0)
            self.assertTrue(result["validation"]["full_av_decode"])
            self.assertTrue(result["validation"]["source_fragment_coverage_verified"])
            self.assertTrue(Path(result["output_path"]).is_file())
            self.assertTrue(result["stage_preserved"])
            self.assertFalse(result["source_fragments_deleted"])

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
            normalized_stage = Path(result["tiktikgf_normalized_stage_path"])
            self.assertTrue(normalized_stage.is_dir())
            self.assertEqual(
                len(list(normalized_stage.glob("download.mp4.part-Frag*"))),
                len(segments),
            )


if __name__ == "__main__":
    unittest.main(verbosity=2)
