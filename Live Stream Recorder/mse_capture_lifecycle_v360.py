# -*- coding: utf-8 -*-
"""Exact-document MediaSource lifecycle tracking for deferred V360 MSE recovery."""
from __future__ import annotations

import re
import threading
import time


class MseCaptureLifecycleV360:
    """Track append-bearing MediaSource objects without reading media or browser payloads."""

    _APPEND_STAGES = frozenset({
        "sourcebuffer-append-start",
        "sourcebuffer-append-updateend",
        "sourcebuffer-append-error",
        "sourcebuffer-append-abort",
        "sourcebuffer-append-threw",
    })
    _SOURCE_STAGES = frozenset({
        "media-source-open",
        "media-source-ended",
        "media-source-closed",
    })
    _ALLOWED_STAGES = _APPEND_STAGES | _SOURCE_STAGES

    def __init__(self, clock=None, max_captures=256):
        self._clock = clock or time.monotonic
        self._max_captures = max(1, min(4096, int(max_captures)))
        self._lock = threading.RLock()
        self._captures = {}

    def note(self, capture_id, source_id, stage):
        capture_id = str(capture_id or "").strip().lower()
        stage = str(stage or "").strip().lower()
        if not re.fullmatch(r"[a-f0-9]{32}", capture_id):
            return False
        if type(source_id) is not int or not 1 <= source_id <= 1000000:
            return False
        if stage not in self._ALLOWED_STAGES:
            return False

        now = float(self._clock())
        with self._lock:
            capture = self._captures.setdefault(
                capture_id, {"sources": {}, "last_event_monotonic": now}
            )
            source = capture["sources"].setdefault(
                source_id, {"state": "unknown", "append_seen": False}
            )
            if stage in self._APPEND_STAGES:
                source["append_seen"] = True
            elif stage == "media-source-open":
                source["state"] = "open"
            elif stage == "media-source-ended":
                source["state"] = "ended"
            elif stage == "media-source-closed":
                source["state"] = "closed"
            capture["last_event_monotonic"] = now

            while len(self._captures) > self._max_captures:
                oldest = min(
                    self._captures,
                    key=lambda key: self._captures[key]["last_event_monotonic"],
                )
                if oldest == capture_id and len(self._captures) == 1:
                    break
                self._captures.pop(oldest, None)
        return True

    def snapshot(self, capture_id):
        capture_id = str(capture_id or "").strip().lower()
        with self._lock:
            capture = self._captures.get(capture_id)
            if not capture:
                return {
                    "source_count": 0,
                    "append_source_count": 0,
                    "terminal": False,
                    "terminal_reason": "",
                    "last_event_monotonic": 0.0,
                    "sources": {},
                }
            sources = {
                int(source_id): {
                    "state": str(source.get("state") or "unknown"),
                    "append_seen": source.get("append_seen") is True,
                }
                for source_id, source in capture["sources"].items()
            }
            append_sources = {
                source_id: source for source_id, source in sources.items()
                if source["append_seen"]
            }
            terminal = bool(append_sources) and all(
                source["state"] in ("ended", "closed")
                for source in append_sources.values()
            )
            terminal_reason = ""
            if terminal:
                terminal_reason = (
                    "media-source-closed"
                    if any(source["state"] == "closed" for source in append_sources.values())
                    else "media-source-ended"
                )
            return {
                "source_count": len(sources),
                "append_source_count": len(append_sources),
                "terminal": terminal,
                "terminal_reason": terminal_reason,
                "last_event_monotonic": float(capture["last_event_monotonic"]),
                "sources": sources,
            }

    def forget(self, capture_id):
        capture_id = str(capture_id or "").strip().lower()
        with self._lock:
            return self._captures.pop(capture_id, None) is not None
