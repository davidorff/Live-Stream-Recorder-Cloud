# -*- coding: utf-8 -*-
"""Bounded, exact-capture MSE byte counters for the LSR V361 UI."""
from __future__ import annotations

import re
import threading
import time


class MseCaptureUiProgressV361:
    """Count only fully persisted MSE append payloads, scoped to one capture ID."""

    def __init__(self, clock=None, max_captures=256):
        self._clock = clock or time.monotonic
        self._max_captures = max(1, min(4096, int(max_captures)))
        self._lock = threading.RLock()
        self._rows = {}

    def note(self, capture_id, mime_base, input_bytes):
        capture_id = str(capture_id or "").strip().lower()
        mime_base = str(mime_base or "").strip().lower()
        if not re.fullmatch(r"[a-f0-9]{32}", capture_id):
            return None
        if mime_base not in ("audio/mp4", "video/mp4"):
            return None
        if type(input_bytes) is not int or not 1 <= input_bytes <= 8 * 1024 * 1024:
            return None

        now = float(self._clock())
        with self._lock:
            row = self._rows.get(capture_id)
            if row is None:
                row = {
                    "capture_id": capture_id,
                    "total_bytes": 0,
                    "audio_bytes": 0,
                    "video_bytes": 0,
                    "append_files": 0,
                    "last_seen_monotonic": now,
                }
                self._rows[capture_id] = row
            row["total_bytes"] += input_bytes
            row["audio_bytes" if mime_base == "audio/mp4" else "video_bytes"] += input_bytes
            row["append_files"] += 1
            row["last_seen_monotonic"] = now

            while len(self._rows) > self._max_captures:
                oldest_id = min(
                    self._rows,
                    key=lambda key: self._rows[key]["last_seen_monotonic"],
                )
                if oldest_id == capture_id and len(self._rows) == 1:
                    break
                self._rows.pop(oldest_id, None)

            return {
                "capture_id": capture_id,
                "total_bytes": int(row["total_bytes"]),
                "audio_bytes": int(row["audio_bytes"]),
                "video_bytes": int(row["video_bytes"]),
                "append_files": int(row["append_files"]),
                "last_seen_monotonic": float(row["last_seen_monotonic"]),
            }

    def snapshot(self, capture_id):
        capture_id = str(capture_id or "").strip().lower()
        with self._lock:
            row = self._rows.get(capture_id)
            if row is None:
                return None
            return {
                "capture_id": capture_id,
                "total_bytes": int(row["total_bytes"]),
                "audio_bytes": int(row["audio_bytes"]),
                "video_bytes": int(row["video_bytes"]),
                "append_files": int(row["append_files"]),
                "last_seen_monotonic": float(row["last_seen_monotonic"]),
            }

    def forget(self, capture_id):
        capture_id = str(capture_id or "").strip().lower()
        with self._lock:
            return self._rows.pop(capture_id, None) is not None
