"""V371 bounded, log-write-only aggregation for repetitive diagnostic events."""
from __future__ import annotations

import threading
import time
from collections import OrderedDict


class HlsDiagnosticLogDietV371:
    """Aggregate a narrow allowlist at the final diagnostic-file write boundary."""

    _MAX_GROUPS = 4096
    _MAX_FRAME_IDENTITIES = 4096
    _SUMMARY_EVENTS = {
        "mse": "HLS_MSE_APPEND_METADATA_SUMMARY_V371",
        "network": "BROWSER_PLAYER_NETWORK_SUMMARY_V371",
        "player": "BROWSER_PLAYER_STATE_SUMMARY_V371",
        "frame": "BROWSER_PLAYER_TRACE_REGISTRATION_SUMMARY_V371",
        "ram": "RAM_SAVE_BUTTON_LAYOUT_SUMMARY_V371",
    }

    def __init__(self):
        self._lock = threading.Lock()
        self._bucket = None
        self._groups = {}
        self._frame_seen = OrderedDict()

    @staticmethod
    def _fields(detail):
        result = {}
        for part in str(detail or "").split(";"):
            if "=" in part:
                key, value = part.split("=", 1)
                result[key.strip().lower()] = value.strip()
        return result

    @staticmethod
    def _clean(value, limit=128):
        return str(value if value is not None else "unknown").replace("\r", " ").replace("\n", " ").replace(";", ",")[:limit]

    @staticmethod
    def _number(fields, key):
        value = fields.get(key)
        if value in (None, ""):
            return None
        try:
            value = float(value)
        except (TypeError, ValueError, OverflowError):
            return None
        return value if value == value and abs(value) < 1e15 else None

    @staticmethod
    def _truth(value):
        return str(value or "").strip().lower() in {"true", "1", "yes"}

    def _classify(self, event, fields):
        if event == "HLS_MSE_APPEND_METADATA_V337":
            stage = fields.get("stage", "")
            if fields.get("error_name", "none").lower() not in {"", "none"}:
                return None
            if stage == "sourcebuffer-append-start":
                pass
            elif stage == "sourcebuffer-append-updateend" and self._truth(fields.get("success")):
                pass
            else:
                return None
            labels = (
                "stage", "host", "source_id", "buffer_id", "mime_type", "codecs",
                "ready_state", "mode", "updating", "success", "timestamp_offset_s",
                "append_window_start_s", "append_window_end_s", "tab_id", "frame_id",
            )
            return "mse", labels, (
                "append_sequence", "input_bytes", "duration_s", "buffered_ranges", "buffered_end_s"
            )

        if event == "BROWSER_PLAYER_NETWORK":
            if (
                fields.get("worker_source_candidate_stored", "").lower() != "false"
                or fields.get("worker_source_url_candidate_stored", "").lower() != "false"
            ):
                return None
            event_name = fields.get("event", "").lower()
            resource_type = fields.get("resource_type", "").lower()
            error = fields.get("error", "").lower()
            mime = fields.get("mime", "").split(";", 1)[0].strip().lower()
            try:
                status = int(fields.get("http_status", "0"))
            except (TypeError, ValueError, OverflowError):
                status = 0
            blocked_xhr = (
                event_name == "network-error"
                and resource_type == "xmlhttprequest"
                and error == "net::err_blocked_by_client"
            )
            metadata_xhr = (
                event_name == "response-complete"
                and resource_type == "xmlhttprequest"
                and status in {200, 204, 304}
                and mime in {"application/json", "text/html"}
                and error in {"", "none"}
            )
            if not (blocked_xhr or metadata_xhr):
                return None
            labels = (
                "event", "page_host", "resource_host", "method", "resource_type",
                "http_status", "mime", "error", "from_cache", "request_start_observed",
                "hls_browser_context_refreshed", "tab_id", "frame_id",
            )
            return "network", labels, ("content_length", "duration_ms")

        if event == "BROWSER_PLAYER_STATE":
            if fields.get("event", "").lower() not in {"playing", "canplay", "loadeddata"}:
                return None
            labels = (
                "session", "event", "page_host", "source_kind", "media_host",
                "media_extension", "ready_state", "network_state", "paused", "ended",
                "seeking", "media_error_code", "media_error", "video_size", "tab_id", "frame_id",
            )
            return "player", labels, (
                "current_time_s", "duration_s", "buffered_ranges", "buffered_end_s"
            )

        if event == "BROWSER_PLAYER_TRACE_REGISTRATION":
            if fields.get("event", "").lower() != "frame-register-accepted":
                return None
            return "frame", (
                "event", "page_host", "frame_host", "document_id_present",
                "document_id_match", "tab_id", "frame_id",
            ), ()

        if event == "RAM_SAVE_BUTTON_LAYOUT_TIMING":
            return "ram", ("mode",), ("elapsed_ms", "rows_total", "rows_checked")

        return None

    @staticmethod
    def _format(value):
        rounded = round(float(value), 3)
        if abs(rounded - round(rounded)) < 0.0005:
            return str(int(round(rounded)))
        return f"{rounded:.3f}".rstrip("0").rstrip(".")

    def _flush_locked(self):
        groups = list(self._groups.values())
        self._groups.clear()
        groups.sort(key=lambda item: (item["first_seen"], item["kind"]))
        output = []
        metric_names = {
            "duration_s": "duration_s",
            "buffered_ranges": "buffered_ranges",
            "buffered_end_s": "buffered_end_s",
            "content_length": "content_length",
            "duration_ms": "duration_ms",
            "current_time_s": "current_time_s",
            "elapsed_ms": "elapsed_ms",
            "rows_total": "rows_total",
            "rows_checked": "rows_checked",
        }
        for group in groups:
            parts = [
                "aggregation=one-minute",
                f"event_count={group['count']}",
                f"first_seen={self._clean(group['first_seen'], 40)}",
                f"last_seen={self._clean(group['last_seen'], 40)}",
            ]
            for name, value in group["labels"].items():
                if value != "unknown":
                    parts.append(f"{name}={value}")
            for name, stats in group["metrics"].items():
                if name == "append_sequence":
                    parts.append(
                        f"first_sequence={self._format(stats['min'])}; "
                        f"last_sequence={self._format(stats['max'])}"
                    )
                elif name == "input_bytes":
                    parts.append(
                        f"input_bytes_total={self._format(stats['sum'])}; "
                        f"input_bytes_min={self._format(stats['min'])}; "
                        f"input_bytes_max={self._format(stats['max'])}"
                    )
                else:
                    prefix = metric_names.get(name, name)
                    parts.append(
                        f"{prefix}_min={self._format(stats['min'])}; "
                        f"{prefix}_max={self._format(stats['max'])}"
                    )
            parts.extend((
                "log_write_aggregation_only=True",
                "event_generation_and_delivery_unchanged=True",
                "detection_cache_mse_lifecycle_and_recording_unchanged=True",
                "raw_url_body_cookie_key_and_media_payload_not_logged=True",
            ))
            output.append((
                self._SUMMARY_EVENTS[group["kind"]],
                "; ".join(parts),
                group["first_seen"],
                "(summary)",
            ))
        return output

    def process(self, event, detail, timestamp, host="", epoch=None):
        """Return records ready to write; an empty list means a pending summary."""
        event = str(event or "")
        detail = str(detail or "")
        timestamp = str(timestamp or "")
        try:
            instant = float(time.time() if epoch is None else epoch)
        except (TypeError, ValueError, OverflowError):
            instant = time.time()
        bucket = int(instant // 60)
        output = []
        with self._lock:
            if self._bucket is None:
                self._bucket = bucket
            elif bucket > self._bucket:
                output.extend(self._flush_locked())
                self._bucket = bucket
            elif bucket < self._bucket:
                return output + [(event, detail, timestamp, host)]

            fields = self._fields(detail)
            classified = self._classify(event, fields)
            if classified is None:
                return output + [(event, detail, timestamp, host)]
            kind, labels, metrics = classified
            values = tuple(self._clean(fields.get(name, "unknown")) for name in labels)

            if kind == "frame":
                if values not in self._frame_seen:
                    self._frame_seen[values] = None
                    if len(self._frame_seen) > self._MAX_FRAME_IDENTITIES:
                        self._frame_seen.popitem(last=False)
                    return output + [(event, detail, timestamp, host)]

            group_key = (bucket, kind, values)
            if group_key not in self._groups and len(self._groups) >= self._MAX_GROUPS:
                output.extend(self._flush_locked())
            group = self._groups.get(group_key)
            if group is None:
                group = {
                    "kind": kind,
                    "labels": dict(zip(labels, values)),
                    "count": 0,
                    "first_seen": timestamp,
                    "last_seen": timestamp,
                    "metrics": {},
                }
                self._groups[group_key] = group
            group["count"] += 1
            group["last_seen"] = timestamp
            for name in metrics:
                value = self._number(fields, name)
                if value is None:
                    continue
                stats = group["metrics"].get(name)
                if stats is None:
                    group["metrics"][name] = {"min": value, "max": value, "sum": value}
                else:
                    stats["min"] = min(stats["min"], value)
                    stats["max"] = max(stats["max"], value)
                    stats["sum"] += value
        return output

    def flush(self):
        """Flush every pending summary. Calling repeatedly is safe."""
        with self._lock:
            output = self._flush_locked()
            self._bucket = None
            return output
