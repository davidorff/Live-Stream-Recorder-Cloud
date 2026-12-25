"""Fail-closed recovery for PNG/iTXt-wrapped VOD MPEG-TS fragments.

Decoded payload bytes are concatenated unchanged. This module never remuxes,
retimes, re-encodes, skips fragment indexes, or modifies source fragments.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from .png_itxt import decode_png_itxt_segment


def _hidden_console_kwargs() -> dict:
    """Hide FFmpeg/FFprobe console windows on Windows."""
    if os.name != "nt":
        return {}
    startupinfo = subprocess.STARTUPINFO()
    startupinfo.dwFlags |= getattr(subprocess, "STARTF_USESHOWWINDOW", 1)
    startupinfo.wShowWindow = getattr(subprocess, "SW_HIDE", 0)
    return {
        "startupinfo": startupinfo,
        "creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0),
    }


def recover_png_itxt_fragment_run(
    fragments: list[tuple[int, Path]],
    *,
    stage_dir: Path,
    destination: Path,
    ffmpeg_path: Path,
    ffprobe_path: Path,
    environment: dict | None = None,
    timeout: int = 180,
) -> tuple[Path | None, str]:
    """Validate one contiguous numbered run and preserve its original TS bytes."""
    if len(fragments) < 2:
        return None, "png-itxt-run-too-short"
    ordered = sorted((int(index), Path(path)) for index, path in fragments)
    indexes = [index for index, _ in ordered]
    if indexes != list(range(indexes[0], indexes[-1] + 1)):
        return None, "png-itxt-fragment-index-gap"
    scratch = None
    created_destination = False
    try:
        payloads = [decode_png_itxt_segment(path.read_bytes()) for _, path in ordered]
        ts_bytes = b"".join(payloads)
        from .engine import MpegTsInspector

        inspector = MpegTsInspector()
        probe = inspector.inspect(ts_bytes)
        report = dict(inspector.last_report)
        if report.get("parse_state") != "ok":
            raise ValueError("mpegts-inspector-rejected-stream")
        if not (probe.has_sps and probe.has_pps and probe.has_idr):
            raise ValueError("h264-initialization-or-idr-missing")
        if probe.sample_rate <= 0 or probe.channels <= 0 or probe.audio_samples <= 0:
            raise ValueError("aac-audio-not-confirmed")

        fd, scratch_name = tempfile.mkstemp(
            prefix=".lsr-png-itxt-", suffix=".ts", dir=str(stage_dir)
        )
        scratch = Path(scratch_name)
        with os.fdopen(fd, "wb") as output:
            output.write(ts_bytes)
            output.flush()
            os.fsync(output.fileno())

        ffprobe = subprocess.run(
            [str(ffprobe_path), "-v", "error", "-show_entries",
             "stream=codec_type,codec_name,width,height", "-of", "json", str(scratch)],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace", timeout=30,
            **_hidden_console_kwargs(),
        )
        if ffprobe.returncode:
            raise ValueError("ffprobe-failed:" + (ffprobe.stderr or "")[-180:])
        streams = json.loads(ffprobe.stdout or "{}").get("streams") or []
        videos = [item for item in streams if item.get("codec_type") == "video"
                  and item.get("codec_name") == "h264"
                  and int(item.get("width") or 0) >= 160
                  and int(item.get("height") or 0) >= 90]
        audios = [item for item in streams if item.get("codec_type") == "audio"
                  and item.get("codec_name") == "aac"]
        if not videos or not audios:
            raise ValueError("ffprobe-h264-aac-streams-not-confirmed")

        decoded = subprocess.run(
            [str(ffmpeg_path), "-hide_banner", "-loglevel", "error", "-i", str(scratch),
             "-map", "0:v:0", "-map", "0:a:0", "-f", "null", "-"],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            timeout=timeout, env=environment, **_hidden_console_kwargs(),
        )
        if decoded.returncode:
            detail = (decoded.stderr or b"").decode("utf-8", "replace")[-180:]
            raise ValueError("full-av-decode-failed:" + detail)

        digest = hashlib.sha256(ts_bytes).hexdigest()
        destination = Path(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        with destination.open("xb") as output, scratch.open("rb") as source:
            created_destination = True
            shutil.copyfileobj(source, output, length=1024 * 1024)
            output.flush()
            os.fsync(output.fileno())
        check = hashlib.sha256()
        with destination.open("rb") as source:
            for block in iter(lambda: source.read(1024 * 1024), b""):
                check.update(block)
        if check.hexdigest() != digest:
            raise OSError("recovered-ts-sha256-mismatch")
        return destination, f"fragments={len(ordered)}; bytes={len(ts_bytes)}; sha256={digest}; full-av-decode=passed"
    except Exception as exc:
        if created_destination:
            try:
                Path(destination).unlink(missing_ok=True)
            except OSError:
                pass
        return None, f"{type(exc).__name__}:{str(exc)[:240]}"
    finally:
        if scratch is not None:
            try:
                scratch.unlink(missing_ok=True)
            except OSError:
                pass
