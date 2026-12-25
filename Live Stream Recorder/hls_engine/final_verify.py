from __future__ import annotations

import os
import re
import subprocess
import time
from pathlib import Path
from queue import Empty, Queue
from threading import Thread
from typing import Iterable


def _windows_hidden_console_popen_options() -> dict:
    """Return Windows creation options that suppress a child console window."""
    if os.name != "nt":
        return {}
    startup = subprocess.STARTUPINFO()
    startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startup.wShowWindow = getattr(subprocess, "SW_HIDE", 0)
    return {
        "startupinfo": startup,
        "creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0),
    }


def summarize_framemd5_lines(
    lines: Iterable[str],
    *,
    minimum_duration_seconds: float = 2.0,
    minimum_frames: int = 30,
    max_candidates: int = 64,
) -> dict:
    """Find sustained identical decoded video pictures with advancing presentation time.

    A candidate is diagnostic evidence only: a static title card or a legitimate
    locked-off shot can also produce identical decoded frames. This function never
    modifies timestamps or media samples.
    """
    time_bases: dict[int, tuple[int, int]] = {}
    media_types: dict[int, str] = {}
    frame_count = 0
    missing_pts_frames = 0
    current_hash: str | None = None
    current_stream: int | None = None
    current_first_pts: int | None = None
    current_last_pts: int | None = None
    current_last_duration = 0
    current_frames = 0
    candidates: list[dict] = []
    longest_run_frames = 0
    longest_run_seconds = 0.0

    def finish_run() -> None:
        nonlocal current_hash, current_stream, current_first_pts, current_last_pts
        nonlocal current_last_duration, current_frames, longest_run_frames, longest_run_seconds
        if current_frames <= 0:
            return
        time_base = time_bases.get(int(current_stream)) if current_stream is not None else None
        duration_seconds = 0.0
        if (
            time_base is not None
            and current_first_pts is not None
            and current_last_pts is not None
            and time_base[1] > 0
        ):
            end_pts = current_last_pts + max(1, int(current_last_duration or 0))
            duration_seconds = max(
                0.0,
                float((end_pts - current_first_pts) * time_base[0] / time_base[1]),
            )
        longest_run_frames = max(longest_run_frames, current_frames)
        longest_run_seconds = max(longest_run_seconds, duration_seconds)
        if (
            current_frames >= max(2, int(minimum_frames))
            and duration_seconds >= max(0.0, float(minimum_duration_seconds))
            and current_hash
            and len(candidates) < max(1, int(max_candidates))
        ):
            candidates.append({
                "stream_index": current_stream,
                "frame_hash": current_hash,
                "frame_count": current_frames,
                "first_pts": current_first_pts,
                "last_pts": current_last_pts,
                "duration_seconds": round(duration_seconds, 6),
                "presentation_time_advanced": True,
                "interpretation": "repeated-frame-content-candidate-not-source-attribution",
            })
        current_hash = None
        current_stream = None
        current_first_pts = None
        current_last_pts = None
        current_last_duration = 0
        current_frames = 0

    for raw in lines:
        line = str(raw).strip()
        if not line:
            continue
        match = re.match(r"#tb\s+(\d+):\s*(\d+)/(\d+)", line)
        if match:
            time_bases[int(match.group(1))] = (
                int(match.group(2)), int(match.group(3))
            )
            continue
        match = re.match(r"#media_type\s+(\d+):\s*(\w+)", line)
        if match:
            media_types[int(match.group(1))] = match.group(2).lower()
            continue
        if line.startswith("#"):
            continue

        fields = [part.strip() for part in line.split(",")]
        if len(fields) < 6:
            continue
        try:
            stream_index = int(fields[0])
        except (TypeError, ValueError):
            continue
        if media_types.get(stream_index) != "video":
            continue
        frame_count += 1
        try:
            pts = int(fields[2]) if fields[2] not in ("", "N/A") else None
        except (TypeError, ValueError):
            pts = None
        try:
            duration = max(0, int(fields[3]))
        except (TypeError, ValueError):
            duration = 0
        frame_hash = fields[5].lower()

        if pts is None or stream_index not in time_bases:
            missing_pts_frames += 1
            finish_run()
            continue

        if (
            current_hash == frame_hash
            and current_stream == stream_index
            and current_last_pts is not None
            and pts > current_last_pts
        ):
            current_frames += 1
            current_last_pts = pts
            current_last_duration = duration
        else:
            finish_run()
            current_hash = frame_hash
            current_stream = stream_index
            current_first_pts = pts
            current_last_pts = pts
            current_last_duration = duration
            current_frames = 1

    finish_run()
    video_streams = [
        index for index, media_type in media_types.items()
        if media_type == "video"
    ]
    usable_time_bases = [
        index for index in video_streams
        if index in time_bases and time_bases[index][1] > 0
    ]
    return {
        "frame_count": frame_count,
        "missing_pts_frames": missing_pts_frames,
        "video_stream_count": len(video_streams),
        "video_time_base_available": bool(usable_time_bases),
        "longest_identical_frame_run": longest_run_frames,
        "longest_identical_frame_duration_seconds": round(longest_run_seconds, 6),
        "repeated_frame_candidates": candidates,
        "candidate_count": len(candidates),
        "threshold_duration_seconds": float(minimum_duration_seconds),
        "threshold_frames": int(minimum_frames),
        "scan_performed": True,
    }


def inspect_repeated_video_frames(
    path: str | Path,
    *,
    ffmpeg_path: str | Path = "ffmpeg",
    timeout: int = 3600,
    minimum_duration_seconds: float = 2.0,
    minimum_frames: int = 30,
) -> tuple[bool, dict, str]:
    """Decode one video track to frame hashes and report long identical-picture runs."""
    media_path = Path(path)
    if not media_path.is_file() or media_path.stat().st_size <= 0:
        return False, {}, "source-missing-or-empty"

    command = [
        str(ffmpeg_path), "-hide_banner", "-nostdin", "-v", "error", "-xerror",
        "-i", str(media_path), "-map", "0:v:0", "-an", "-vsync", "0",
        "-f", "framemd5", "-",
    ]
    started = time.monotonic()
    try:
        process = subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
            **_windows_hidden_console_popen_options(),
        )
    except Exception as exc:
        return False, {}, f"spawn-{type(exc).__name__}:{str(exc)[:160]}"

    try:
        if process.stdout is None:
            raise OSError("framemd5-stdout-unavailable")
        deadline = started + max(1, int(timeout))
        sentinel = object()
        line_queue: Queue = Queue(maxsize=512)

        def pump_stdout() -> None:
            try:
                for line in process.stdout:
                    line_queue.put(line)
            finally:
                line_queue.put(sentinel)

        reader = Thread(
            target=pump_stdout,
            name="LSR-LIVE-HLS-FrameHashReader",
            daemon=True,
        )
        reader.start()

        def timed_lines():
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("framemd5-output-read-deadline-exceeded")
                try:
                    item = line_queue.get(timeout=remaining)
                except Empty as exc:
                    raise TimeoutError("framemd5-output-read-deadline-exceeded") from exc
                if item is sentinel:
                    break
                yield item

        report = summarize_framemd5_lines(
            timed_lines(),
            minimum_duration_seconds=minimum_duration_seconds,
            minimum_frames=minimum_frames,
        )
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("framemd5-process-deadline-exceeded")
        exit_code = process.wait(timeout=remaining)
        reader.join(timeout=max(0.1, deadline - time.monotonic()))
        if exit_code != 0:
            return False, report, f"framemd5-exit-{exit_code}"
        if report.get("frame_count", 0) <= 0 or not report.get("video_time_base_available"):
            return False, report, "framemd5-video-frame-clock-unavailable"
        report["elapsed_seconds"] = round(time.monotonic() - started, 3)
        return True, report, "decoded-video-frame-hash-scan-complete"
    except (subprocess.TimeoutExpired, TimeoutError):
        try:
            process.kill()
            process.wait()
        except Exception:
            pass
        return False, {}, "repeated-frame-scan-timeout"
    except Exception as exc:
        try:
            process.kill()
            process.wait()
        except Exception:
            pass
        return False, {}, f"framemd5-scan-{type(exc).__name__}:{str(exc)[:160]}"
