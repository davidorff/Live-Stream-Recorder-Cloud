"""V367 diagnostic-only compaction for browser network metadata.

This module must never be used as a network-event filter. It is called only after
the app has already processed the event and updated any HLS/Worker caches.
"""
from __future__ import annotations

import re
import threading


class BrowserPlayerNetworkLogDietV367:
    """Compact repetitive diagnostics without dropping detection or recorder events."""

    _PRIVACY_FLAGS = re.compile(
        r"full_url_logged=False;\s*query_values_logged=False;\s*headers_logged=False;\s*"
        r"cookie_values_logged=False;\s*authorization_logged=False;\s*body_logged=False;\s*"
        r"aes_key_bytes_logged=False;\s*network_metadata_only=True",
        re.IGNORECASE,
    )
    _STATIC_TYPES = frozenset({"image", "font", "stylesheet", "ping"})
    _EVENTS = frozenset({"response-headers", "response-complete"})
    _SUCCESS_STATUS = frozenset({200, 204, 304})

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._suppressed: dict[str, int] = {}

    @staticmethod
    def _fields(detail: str) -> dict[str, str]:
        fields: dict[str, str] = {}
        for part in str(detail or "").split(";"):
            if "=" not in part:
                continue
            key, value = part.split("=", 1)
            fields[key.strip().lower()] = value.strip()
        return fields

    def process(self, event: str, detail: str) -> tuple[bool, str]:
        """Return (write_line, compacted_detail) for an already-processed log event."""
        if str(event) != "BROWSER_PLAYER_NETWORK":
            return True, str(detail or "")

        text = str(detail or "")
        fields = self._fields(text)
        event_name = fields.get("event", "").lower()
        resource_type = fields.get("resource_type", "").lower()
        try:
            status = int(fields.get("http_status", "0"))
        except (TypeError, ValueError, OverflowError):
            status = 0

        if (
            event_name in self._EVENTS
            and resource_type in self._STATIC_TYPES
            and status in self._SUCCESS_STATUS
            and fields.get("error", "none").lower() in {"", "none"}
        ):
            with self._lock:
                self._suppressed[resource_type] = self._suppressed.get(resource_type, 0) + 1
            return False, text

        compacted = self._PRIVACY_FLAGS.sub("privacy=metadata-only", text, count=1)
        return True, compacted

    def flush_summary(self) -> str:
        """Return one aggregate summary line at shutdown; never exposes resource URLs."""
        with self._lock:
            counts = dict(self._suppressed)
            self._suppressed.clear()
        if not counts:
            return ""
        ordered = ";".join(f"{kind}:{counts[kind]}" for kind in sorted(counts))
        total = sum(counts.values())
        return (
            f"suppressed_successful_static_diagnostic_lines={total}; "
            f"resource_type_counts={ordered}; "
            "actual_network_events_processed=True; detection_and_cache_updates_unchanged=True; "
            "recording_path_unchanged=True; aggregate_only=True"
        )
