"""V381 failure-preserving browser diagnostic log diet.

Only final diagnostic-file writes are compacted. Failure events and first successful
milestones are written immediately; only repeated, explicitly allowlisted successes
are summarized. Runtime event creation, delivery, observers, caches and recording are
not changed.
"""
from __future__ import annotations

import threading
import time

from hls_diagnostic_policy_v371 import HlsDiagnosticLogDietV371


class FailurePreservingLogDietV381:
    _NORMAL_SUMMARIES = {
        "network": "BROWSER_PLAYER_NETWORK_REPEAT_SUMMARY_V381",
        "player": "BROWSER_PLAYER_STATE_REPEAT_SUMMARY_V381",
    }
    _MAX_NORMAL_GROUPS = 2048
    _MAX_HEARTBEAT_GROUPS = 1024
    _PLAYER_STAGES = {"playing", "canplay", "loadeddata"}
    _PLAYER_LABELS = (
        "session", "event", "page_host", "source_kind", "media_host",
        "media_extension", "ready_state", "network_state", "paused", "ended",
        "seeking", "media_error_code", "media_error", "video_size", "tab_id", "frame_id",
    )
    _PLAYER_METRICS = ("current_time_s", "duration_s", "buffered_ranges", "buffered_end_s")
    _NETWORK_LABELS = (
        "event", "page_host", "resource_host", "method", "resource_type",
        "http_status", "mime", "from_cache", "request_start_observed",
        "document_id_present", "document_id_match", "hls_browser_context_refreshed",
        "tab_id", "frame_id",
    )
    _NETWORK_METRICS = ("content_length", "duration_ms")
    _JS_MIMES = {
        "application/javascript", "text/javascript", "application/ecmascript",
        "text/ecmascript", "application/x-javascript",
    }
    _NONE_VALUES = {"", "none", "null", "false", "0", "unknown", "n/a"}

    def __init__(self):
        self._base = HlsDiagnosticLogDietV371()
        self._base_lock = threading.Lock()
        self._lock = threading.Lock()
        self._normal_bucket = None
        self._normal_groups = {}
        self._heartbeat_bucket = None
        self._heartbeat_groups = {}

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
        text = str(value if value is not None else "unknown")
        return text.replace("\r", " ").replace("\n", " ").replace(";", ",")[:limit]

    @staticmethod
    def _truth(value):
        return str(value or "").strip().lower() in {"true", "1", "yes"}

    @classmethod
    def _has_error(cls, value):
        return str(value or "").strip().lower() not in cls._NONE_VALUES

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
    def _format(value):
        rounded = round(float(value), 3)
        if abs(rounded - round(rounded)) < 0.0005:
            return str(int(round(rounded)))
        return f"{rounded:.3f}".rstrip("0").rstrip(".")

    @staticmethod
    def _raw(event, detail, timestamp, host):
        return [(event, detail, timestamp, host)]

    def _network_failure(self, fields):
        event_name = fields.get("event", "").lower()
        if event_name in {"network-error", "request-failed", "request-error", "timeout", "loading-failed"}:
            return True
        if self._has_error(fields.get("error", "none")):
            return True
        raw_status = fields.get("http_status", "")
        if raw_status:
            try:
                if int(raw_status) >= 400:
                    return True
            except (TypeError, ValueError, OverflowError):
                return True
        return False

    def _network_candidate(self, fields):
        """Allow only ordinary, successful script and metadata-XHR response records."""
        event_name = fields.get("event", "").lower()
        if event_name not in {"response-headers", "response-complete"}:
            return None
        try:
            status = int(fields.get("http_status", "0"))
        except (TypeError, ValueError, OverflowError):
            return None
        if status not in {200, 204, 304}:
            return None
        if self._has_error(fields.get("error", "none")):
            return None
        if fields.get("worker_source_candidate_stored", "").lower() != "false":
            return None
        if fields.get("worker_source_url_candidate_stored", "").lower() != "false":
            return None
        if self._truth(fields.get("hls_browser_context_refreshed")):
            return None
        # Missing or mismatched document context is evidence, not routine noise.
        if not self._truth(fields.get("request_start_observed")):
            return None
        if not self._truth(fields.get("document_id_present")):
            return None
        if not self._truth(fields.get("document_id_match")):
            return None

        resource_type = fields.get("resource_type", "").lower()
        mime = fields.get("mime", "").split(";", 1)[0].strip().lower()
        if resource_type == "xmlhttprequest":
            if event_name != "response-complete" or mime not in {"application/json", "text/html"}:
                return None
        elif resource_type == "script":
            if mime not in self._JS_MIMES:
                return None
        else:
            # Media, fetch/unknown types, manifests, and all other resources stay raw.
            return None
        return "network", self._NETWORK_LABELS, self._NETWORK_METRICS

    def _player_candidate(self, fields):
        event_name = fields.get("event", "").lower()
        if event_name not in self._PLAYER_STAGES:
            return None
        raw_error_code = fields.get("media_error_code", "0")
        try:
            if int(raw_error_code) != 0:
                return None
        except (TypeError, ValueError, OverflowError):
            return None
        if self._has_error(fields.get("media_error", "none")):
            return None
        if self._truth(fields.get("ended")) or self._truth(fields.get("seeking")):
            return None
        if event_name == "playing" and self._truth(fields.get("paused")):
            return None
        # Keep incomplete identity/context records individual.
        if not fields.get("session") or not fields.get("page_host") or fields.get("page_host") == "unknown":
            return None
        if not fields.get("tab_id") or not fields.get("frame_id"):
            return None
        return "player", self._PLAYER_LABELS, self._PLAYER_METRICS

    def _normal_records_locked(self):
        output = []
        groups = sorted(self._normal_groups.values(), key=lambda item: (item["first_seen"], item["kind"]))
        self._normal_groups.clear()
        for group in groups:
            # The first event was already written as an individual line.
            if group["repeat_count"] <= 0:
                continue
            parts = [
                "aggregation=one-minute",
                f"event_count={group['repeat_count']}",
                "first_occurrence_logged=True",
                "summary_counts_repeats_only=True",
                f"first_seen={self._clean(group['first_seen'], 40)}",
                f"last_seen={self._clean(group['last_seen'], 40)}",
            ]
            for name, value in group["labels"].items():
                if value != "unknown":
                    parts.append(f"{name}={value}")
            for name, stats in group["metrics"].items():
                parts.append(
                    f"{name}_min={self._format(stats['min'])}; "
                    f"{name}_max={self._format(stats['max'])}"
                )
            parts.extend((
                "log_write_aggregation_only=True",
                "event_generation_and_delivery_unchanged=True",
                "detection_and_recording_unchanged=True",
                "raw_url_body_cookie_key_and_media_payload_not_logged=True",
            ))
            output.append((
                self._NORMAL_SUMMARIES[group["kind"]],
                "; ".join(parts),
                group["first_seen"],
                "(summary)",
            ))
        return output

    def _aggregate_normal(self, kind, labels, metrics, event, detail, timestamp, host, fields, epoch):
        try:
            instant = float(time.time() if epoch is None else epoch)
            bucket = int(instant // 60)
        except (TypeError, ValueError, OverflowError):
            return self._raw(event, detail, timestamp, host)

        values = tuple(self._clean(fields.get(name, "unknown")) for name in labels)
        group_key = (kind, values)
        output = []
        with self._lock:
            if self._normal_bucket is None:
                self._normal_bucket = bucket
            elif bucket > self._normal_bucket:
                output.extend(self._normal_records_locked())
                self._normal_bucket = bucket
            elif bucket < self._normal_bucket:
                return output + self._raw(event, detail, timestamp, host)

            group = self._normal_groups.get(group_key)
            if group is None:
                # Capacity exhaustion is fail-open: do not replace originals with summaries.
                if len(self._normal_groups) >= self._MAX_NORMAL_GROUPS:
                    return output + self._raw(event, detail, timestamp, host)
                group = {
                    "kind": kind,
                    "labels": dict(zip(labels, values)),
                    "repeat_count": 0,
                    "first_seen": str(timestamp or ""),
                    "last_seen": str(timestamp or ""),
                    "metrics": {},
                }
                self._normal_groups[group_key] = group
                for name in metrics:
                    value = self._number(fields, name)
                    if value is not None:
                        group["metrics"][name] = {"min": value, "max": value}
                # First successful observation is never hidden in a pending summary.
                return output + self._raw(event, detail, timestamp, host)

            group["repeat_count"] += 1
            group["last_seen"] = str(timestamp or "")
            for name in metrics:
                value = self._number(fields, name)
                if value is None:
                    continue
                stats = group["metrics"].get(name)
                if stats is None:
                    group["metrics"][name] = {"min": value, "max": value}
                else:
                    stats["min"] = min(stats["min"], value)
                    stats["max"] = max(stats["max"], value)
        return output

    def _heartbeat_records_locked(self):
        output = []
        for job_id, group in sorted(self._heartbeat_groups.items(), key=lambda item: item[1]["first_seen"]):
            detail = (
                "aggregation=one-minute"
                f"; job={self._clean(job_id, 32)}"
                "; status=audio_rtp_heartbeat"
                f"; event_count={group['count']}"
                f"; duplicate_command_status_count={group['duplicate_command_count']}"
                f"; first_seen={self._clean(group['first_seen'], 40)}"
                f"; last_seen={self._clean(group['last_seen'], 40)}"
                "; source_events_processed=True"
                "; heartbeat_generation_and_delivery_unchanged=True"
                "; detection_and_recording_unchanged=True"
            )
            output.append(("WEBRTC_AUDIO_RTP_HEARTBEAT_SUMMARY_V381", detail, group["first_seen"], ""))
        self._heartbeat_groups.clear()
        return output

    def _process_heartbeat(self, event, detail, timestamp, host, fields, epoch):
        status = fields.get("status", "").lower()
        if self._has_error(fields.get("error", "none")):
            return self._raw(event, detail, timestamp, host)
        heartbeat = (
            event == "WEBRTC_AUDIO_RTP_HEARTBEAT"
            and status == "audio_rtp_heartbeat"
            and self._truth(fields.get("capture_not_blocked"))
        )
        duplicate_command = event == "WEBRTC_COMMAND_STATUS" and status == "audio_rtp_heartbeat"
        if not (heartbeat or duplicate_command):
            return self._raw(event, detail, timestamp, host)
        job_id = self._clean(fields.get("job", ""), 32)
        if not job_id or job_id == "unknown":
            return self._raw(event, detail, timestamp, host)
        try:
            bucket = int(float(time.time() if epoch is None else epoch) // 60)
        except (TypeError, ValueError, OverflowError):
            return self._raw(event, detail, timestamp, host)

        output = []
        with self._lock:
            if self._heartbeat_bucket is None:
                self._heartbeat_bucket = bucket
            elif bucket > self._heartbeat_bucket:
                output.extend(self._heartbeat_records_locked())
                self._heartbeat_bucket = bucket
            elif bucket < self._heartbeat_bucket:
                return output + self._raw(event, detail, timestamp, host)

            group = self._heartbeat_groups.get(job_id)
            if group is None:
                if len(self._heartbeat_groups) >= self._MAX_HEARTBEAT_GROUPS:
                    return output + self._raw(event, detail, timestamp, host)
                group = {
                    "count": 0,
                    "duplicate_command_count": 0,
                    "first_seen": str(timestamp or ""),
                    "last_seen": str(timestamp or ""),
                }
                self._heartbeat_groups[job_id] = group
            if heartbeat:
                group["count"] += 1
            if duplicate_command:
                group["duplicate_command_count"] += 1
            group["last_seen"] = str(timestamp or "")
        return output

    def _base_process(self, event, detail, timestamp, host, fields, epoch):
        try:
            with self._base_lock:
                # V371's bounded-group limit now fails open instead of forcing a
                # summary when a new group would exceed the available capacity.
                classified = self._base._classify(event, fields)
                if classified is not None:
                    kind, labels, _metrics = classified
                    try:
                        bucket = int(float(time.time() if epoch is None else epoch) // 60)
                    except (TypeError, ValueError, OverflowError):
                        return self._raw(event, detail, timestamp, host)
                    values = tuple(self._base._clean(fields.get(name, "unknown")) for name in labels)
                    group_key = (bucket, kind, values)
                    if (
                        group_key not in self._base._groups
                        and len(self._base._groups) >= self._base._MAX_GROUPS
                    ):
                        return self._raw(event, detail, timestamp, host)
                return self._base.process(event, detail, timestamp, host, epoch)
        except Exception:
            # Any policy exception is fail-open for the current source event.
            return self._raw(event, detail, timestamp, host)

    def process(self, event, detail, timestamp, host="", epoch=None):
        event = str(event or "")
        detail = str(detail or "")
        fields = self._fields(detail)

        if event in {"WEBRTC_AUDIO_RTP_HEARTBEAT", "WEBRTC_COMMAND_STATUS"}:
            status = fields.get("status", "").lower()
            if status == "audio_rtp_heartbeat" or event == "WEBRTC_AUDIO_RTP_HEARTBEAT":
                return self._process_heartbeat(event, detail, timestamp, host, fields, epoch)

        if event == "BROWSER_PLAYER_NETWORK":
            if self._network_failure(fields):
                return self._raw(event, detail, timestamp, host)
            candidate = self._network_candidate(fields)
            if candidate is None:
                # All non-allowlisted network observations remain individual.
                return self._raw(event, detail, timestamp, host)
            kind, labels, metrics = candidate
            return self._aggregate_normal(kind, labels, metrics, event, detail, timestamp, host, fields, epoch)

        if event == "BROWSER_PLAYER_STATE":
            candidate = self._player_candidate(fields)
            if candidate is None:
                # Waiting, pause, seeking, ended, errors and incomplete states stay raw.
                return self._raw(event, detail, timestamp, host)
            kind, labels, metrics = candidate
            return self._aggregate_normal(kind, labels, metrics, event, detail, timestamp, host, fields, epoch)

        if event == "BROWSER_PLAYER_TRACE_REGISTRATION":
            # An accepted frame registration is compacted only when its document
            # identity is present and matched. The V371 base writes first identity raw.
            if (
                fields.get("event", "").lower() != "frame-register-accepted"
                or not self._truth(fields.get("document_id_present"))
                or not self._truth(fields.get("document_id_match"))
            ):
                return self._raw(event, detail, timestamp, host)

        return self._base_process(event, detail, timestamp, host, fields, epoch)

    def flush(self):
        output = []
        try:
            with self._base_lock:
                output.extend(self._base.flush())
        except Exception as exc:
            output.append((
                "DIAGNOSTIC_LOG_DIET_BASE_FLUSH_FAILED_V381",
                f"error_type={type(exc).__name__}; current_source_events_fail_open=True",
                "",
                "(policy)",
            ))
        try:
            with self._lock:
                output.extend(self._normal_records_locked())
                output.extend(self._heartbeat_records_locked())
                self._normal_bucket = None
                self._heartbeat_bucket = None
        except Exception as exc:
            output.append((
                "DIAGNOSTIC_LOG_DIET_FLUSH_FAILED_V381",
                f"error_type={type(exc).__name__}; current_source_events_fail_open=True",
                "",
                "(policy)",
            ))
        return sorted(output, key=lambda item: (item[2] or "", item[0]))
