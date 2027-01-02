"""V380 failure-preserving log aggregation at the final file-write boundary.

Only repetitive successful WebRTC heartbeat records are aggregated. Runtime event
creation, delivery, polling, detection, caches, and recording are not modified.
Unknown events and all abnormal states fail open to their original individual line.
"""
from __future__ import annotations

import threading
import time

from hls_diagnostic_policy_v371 import HlsDiagnosticLogDietV371


class FailurePreservingLogDietV380:
    _SUMMARY_EVENT = "WEBRTC_AUDIO_RTP_HEARTBEAT_SUMMARY_V380"

    def __init__(self):
        self._base = HlsDiagnosticLogDietV371()
        self._lock = threading.Lock()
        self._bucket = None
        self._groups = {}

    @staticmethod
    def _fields(detail):
        result = {}
        for part in str(detail or "").split(";"):
            if "=" in part:
                key, value = part.split("=", 1)
                result[key.strip().lower()] = value.strip()
        return result

    @staticmethod
    def _clean(value, limit=96):
        return str(value or "unknown").replace("\\r", " ").replace("\\n", " ").replace(";", ",")[:limit]

    def _flush_locked(self):
        output = []
        for job_id, group in sorted(self._groups.items(), key=lambda item: item[1]["first_seen"]):
            detail = (
                "aggregation=one-minute"
                f"; job={self._clean(job_id)}"
                f"; status=audio_rtp_heartbeat"
                f"; event_count={group['count']}"
                f"; duplicate_command_status_count={group['duplicate_command_count']}"
                f"; first_seen={self._clean(group['first_seen'], 40)}"
                f"; last_seen={self._clean(group['last_seen'], 40)}"
                "; source_events_processed=True"
                "; heartbeat_generation_and_delivery_unchanged=True"
                "; detection_and_recording_unchanged=True"
            )
            output.append((self._SUMMARY_EVENT, detail, group["first_seen"], ""))
        self._groups.clear()
        return output

    def process(self, event, detail, timestamp, host="", epoch=None):
        event = str(event or "")
        detail = str(detail or "")
        fields = self._fields(detail)

        # Preserve successful player milestones individually; V371 previously
        # aggregated these and could obscure the exact first transition.
        if event in {"BROWSER_PLAYER_STATE", "BROWSER_PLAYER_TRACE_REGISTRATION"}:
            return [(event, detail, timestamp, host)]

        status = fields.get("status", "").lower()
        heartbeat = (
            event == "WEBRTC_AUDIO_RTP_HEARTBEAT"
            and status == "audio_rtp_heartbeat"
            and fields.get("capture_not_blocked", "").lower() == "true"
        )
        duplicate_command = (
            event == "WEBRTC_COMMAND_STATUS"
            and status == "audio_rtp_heartbeat"
        )
        if not (heartbeat or duplicate_command):
            try:
                return self._base.process(event, detail, timestamp, host, epoch)
            except Exception:
                return [(event, detail, timestamp, host)]

        try:
            instant = float(time.time() if epoch is None else epoch)
        except (TypeError, ValueError, OverflowError):
            return [(event, detail, timestamp, host)]
        bucket = int(instant // 60)
        job_id = self._clean(fields.get("job", "unknown"), 32)
        output = []
        with self._lock:
            if self._bucket is None:
                self._bucket = bucket
            elif bucket > self._bucket:
                output.extend(self._flush_locked())
                self._bucket = bucket
            elif bucket < self._bucket:
                return output + [(event, detail, timestamp, host)]
            group = self._groups.get(job_id)
            if group is None:
                group = {
                    "count": 0,
                    "duplicate_command_count": 0,
                    "first_seen": str(timestamp or ""),
                    "last_seen": str(timestamp or ""),
                }
                self._groups[job_id] = group
            if heartbeat:
                group["count"] += 1
            if duplicate_command:
                group["duplicate_command_count"] += 1
            group["last_seen"] = str(timestamp or "")
        return output

    def flush(self):
        output = []
        try:
            output.extend(self._base.flush())
        except Exception:
            # Base policy summaries are best-effort; original events are already
            # fail-open in process() if the base policy itself raises.
            pass
        with self._lock:
            output.extend(self._flush_locked())
            self._bucket = None
        return output
