from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import uuid
from pathlib import Path


TOOL_DIR = Path(__file__).resolve().parent
APP_DIR = TOOL_DIR.parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from vod_hls_output_validation import (  # noqa: E402
    recover_complete_png_transport_hls_vod_from_inventory,
)


def next_no_overwrite_path(path: Path, index: int = 1) -> Path:
    path = Path(path)
    if index <= 1:
        return path
    return path.with_name(f"{path.stem} ({index}){path.suffix}")


def copy_verified_no_overwrite(source: Path, destination: Path, expected_sha256: str) -> tuple[Path, int]:
    """Copy to a private temporary name, verify SHA-256, then rename without overwrite."""
    source = Path(source)
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    source_size = source.stat().st_size
    temp_path = destination.parent / (
        f".{destination.stem}.lsr-v293-copy-{uuid.uuid4().hex}.tmp"
    )
    digest = hashlib.sha256()
    copied = 0
    try:
        with source.open("rb") as src, temp_path.open("xb") as dst:
            while True:
                block = src.read(1024 * 1024)
                if not block:
                    break
                dst.write(block)
                digest.update(block)
                copied += len(block)
            dst.flush()
            os.fsync(dst.fileno())
        actual_sha256 = digest.hexdigest()
        if copied != source_size or actual_sha256 != expected_sha256:
            raise RuntimeError(
                "final-copy-size-or-sha256-mismatch:"
                f"source={source_size};copied={copied};sha256={actual_sha256}"
            )

        for index in range(1, 10000):
            candidate = next_no_overwrite_path(destination, index)
            try:
                # A hard-link create is atomic and fails if the destination exists
                # on both Windows and POSIX. The temporary file is in the same
                # destination directory, so it cannot cross a volume boundary.
                os.link(temp_path, candidate)
                temp_path.unlink()
                return candidate, copied
            except FileExistsError:
                continue
        raise FileExistsError("no-unused-output-name-available")
    except Exception:
        # Keep an incomplete copy as evidence, but never leave it under the final
        # .mp4 name or touch any pre-existing user output.
        if temp_path.exists():
            evidence_path = temp_path.with_suffix(".copy-incomplete")
            try:
                os.rename(temp_path, evidence_path)
            except OSError:
                pass
        raise


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Offline, no-reencode recovery of a previously downloaded SoccerFull "
            "TIKTIKPX PNG HLS stage. No network requests are made."
        )
    )
    parser.add_argument(
        "--stage",
        default=r"D:\Cache\.lsr_ytdlp_z9l3zofb",
        help="preserved yt-dlp stage folder (default: the 2026-12-14 Liverpool/Leeds stage)",
    )
    parser.add_argument(
        "--expected-fragments",
        type=int,
        required=True,
        help="exact fragment count from the source-job diagnostic log",
    )
    parser.add_argument(
        "--expected-duration",
        type=float,
        required=True,
        help="exact finite VOD duration in seconds from YTDLP_EXPECTED_VOD_DURATION",
    )
    parser.add_argument(
        "--output",
        default=r"D:\Liverpool-Leeds-recovered-V293.mp4",
        help="desired output MP4 path; existing files are never overwritten",
    )
    parser.add_argument("--ffmpeg", default=str(TOOL_DIR / "ffmpeg.exe"))
    parser.add_argument("--ffprobe", default=str(TOOL_DIR / "ffprobe.exe"))
    args = parser.parse_args()

    stage = Path(args.stage)
    output = Path(args.output)
    ffmpeg = Path(args.ffmpeg)
    ffprobe = Path(args.ffprobe)
    if not ffmpeg.is_file():
        print(f"ERROR: FFmpeg not found: {ffmpeg}", file=sys.stderr)
        return 2
    if not ffprobe.is_file():
        print(f"ERROR: FFprobe not found: {ffprobe}", file=sys.stderr)
        return 2
    if not stage.is_dir():
        print(f"ERROR: stage directory not found: {stage}", file=sys.stderr)
        return 2

    print("LSR V293 offline TIKTIKPX stage recovery")
    print(f"Stage: {stage}")
    print(f"Expected fragments: {args.expected_fragments}")
    print(f"Expected duration: {args.expected_duration:.3f} seconds")
    print(f"Desired output: {output}")
    print("Network: disabled")
    print("Original PNG fragments: read-only; cleanup: disabled")

    result = recover_complete_png_transport_hls_vod_from_inventory(
        stage,
        output,
        ffmpeg,
        ffprobe,
        expected_fragment_count=args.expected_fragments,
        expected_duration_seconds=args.expected_duration,
        timeout_seconds=max(300.0, min(1800.0, args.expected_duration * 0.5 + 180.0)),
    )
    if not result.get("valid"):
        print("RECOVERY FAILED; original stage and fragments were preserved.")
        print(str(result.get("reason") or "unknown error"))
        return 1

    source_mp4 = Path(result["output_path"])
    expected_sha256 = str(result["output_sha256"])
    try:
        final_path, copied_bytes = copy_verified_no_overwrite(
            source_mp4, output, expected_sha256
        )
    except Exception as exc:
        print("COPY FAILED; recovered stage MP4 and all source fragments were preserved.")
        print(f"{type(exc).__name__}: {str(exc)[:400]}")
        return 1

    report = {
        "version": "V293",
        "offline_network_requests": False,
        "stage": str(stage),
        "source_fragments_deleted": False,
        "stage_cleanup": False,
        "expected_fragment_count": int(args.expected_fragments),
        "expected_duration_seconds": float(args.expected_duration),
        "carrier_kinds": result.get("png_carrier_kinds") or [],
        "tiktikpx_fragment_count": int(result.get("tiktikpx_fragment_count", 0) or 0),
        "media_kind": result.get("media_kind"),
        "final_output": str(final_path),
        "final_output_bytes": copied_bytes,
        "final_output_sha256": expected_sha256,
        "full_av_decode": True,
        "duration_validation": result.get("validation", {}).get("duration_seconds"),
        "video_dimensions": result.get("validation", {}).get("video_dimensions"),
        "audio_stream_count": result.get("validation", {}).get("audio_stream_count"),
        "reencode": False,
    }
    report_path = stage / f"lsr_v293_offline_recovery_{uuid.uuid4().hex[:8]}.json"
    report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print("RECOVERY SUCCESS")
    print(f"Output: {final_path}")
    print(f"Bytes: {copied_bytes}")
    print(f"Duration: {report['duration_validation']}")
    print(f"Video: {report['video_dimensions']}")
    print(f"Audio streams: {report['audio_stream_count']}")
    print(f"SHA-256: {expected_sha256}")
    print(f"Report: {report_path}")
    print("Original stage and PNG fragments were not modified or deleted.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
