"""Evidence-gated recovery for an unanchored live HLS manifest window."""
from __future__ import annotations
from urllib.parse import urlsplit

MAX_UNANCHORED_MANIFEST_GAP_SEGMENTS = 8
MAX_UNANCHORED_MANIFEST_CANDIDATES = 8

def manifest_resource_identity(value: str) -> tuple[str, str, int | None, str]:
    """Stable media-manifest identity, deliberately excluding volatile query data."""
    try:
        parts = urlsplit(str(value or "").strip())
        scheme, host, port, path = parts.scheme.lower(), (parts.hostname or "").lower(), parts.port, parts.path or "/"
    except (TypeError, ValueError):
        return ("", "", None, "")
    if scheme not in {"http", "https"} or not host or parts.username or parts.password:
        return ("", "", None, "")
    return (scheme, host, port, path)

def _normalize_identity(value) -> tuple[str, str, int | None, str]:
    if isinstance(value, str):
        return manifest_resource_identity(value)
    if not isinstance(value, (tuple, list)) or len(value) != 4:
        return ("", "", None, "")
    try:
        scheme, host = str(value[0] or "").lower(), str(value[1] or "").lower()
        port = None if value[2] in (None, "") else int(value[2])
        path = str(value[3] or "/")
    except (TypeError, ValueError, OverflowError):
        return ("", "", None, "")
    if scheme not in {"http", "https"} or not host or not path.startswith("/"):
        return ("", "", None, "")
    if port is not None and not (1 <= port <= 65535):
        return ("", "", None, "")
    return (scheme, host, port, path)

def _sequence(segment) -> int:
    value = segment.get("sequence") if isinstance(segment, dict) else getattr(segment, "sequence")
    return int(value)

# Historical-only URIs are not returned because stale URLs do not prove current media availability.
def select_unanchored_manifest_gap_candidates(
    preferred_sequence, segments, *, expected_manifest_identity,
    current_manifest_url, source_replaced: bool = False, endlist: bool = False,
    max_missing_segments: int = MAX_UNANCHORED_MANIFEST_GAP_SEGMENTS,
):
    """Select only current-playlist candidates behind a stable source and bounded gap.

    The caller must download and validate each candidate's TS bytes. Historical-only
    URIs are not returned because stale URLs do not prove current media availability.
    """
    if source_replaced:
        return {"ok": False, "reason": "source-replaced"}
    if endlist:
        return {"ok": False, "reason": "finite-playlist-not-live"}
    if preferred_sequence is None:
        return {"ok": False, "reason": "expected-sequence-unknown"}
    try:
        preferred, maximum_gap = int(preferred_sequence), int(max_missing_segments)
    except (TypeError, ValueError, OverflowError):
        return {"ok": False, "reason": "invalid-gap-boundary"}
    if preferred < 0 or maximum_gap < 1 or maximum_gap > MAX_UNANCHORED_MANIFEST_GAP_SEGMENTS:
        return {"ok": False, "reason": "gap-boundary-out-of-range"}
    expected = _normalize_identity(expected_manifest_identity)
    current = manifest_resource_identity(current_manifest_url)
    if (
        not expected[0] or not expected[1] or not expected[3]
        or not current[0] or not current[1] or not current[3]
    ):
        return {"ok": False, "reason": "manifest-identity-unavailable"}
    if expected != current:
        return {"ok": False, "reason": "media-manifest-identity-changed"}
    try:
        values = [_sequence(item) for item in (segments or ())]
    except (TypeError, ValueError, AttributeError, OverflowError):
        return {"ok": False, "reason": "playlist-sequence-invalid"}
    if not values:
        return {"ok": False, "reason": "playlist-empty"}
    if any(value < 0 for value in values):
        return {"ok": False, "reason": "playlist-sequence-negative"}
    if values != sorted(values) or len(values) != len(set(values)):
        return {"ok": False, "reason": "playlist-sequence-order-or-duplicate-invalid"}
    exact = [value for value in values if value == preferred]
    candidates = exact or [
        value for value in values
        if value > preferred and (value - preferred) <= maximum_gap
    ][:MAX_UNANCHORED_MANIFEST_CANDIDATES]
    if not candidates:
        return {
            "ok": False, "reason": "no-currently-advertised-candidate-within-gap-bound",
            "expected_sequence": preferred, "playlist_first": values[0],
            "playlist_last": values[-1], "max_missing_segments": maximum_gap,
        }
    resume = int(candidates[0])
    return {
        "ok": True, "candidate_sequences": [int(value) for value in candidates],
        "expected_sequence": preferred, "resume_sequence": resume,
        "missing_from": preferred if resume > preferred else None,
        "missing_through": resume - 1 if resume > preferred else None,
        "missing_count": resume - preferred if resume > preferred else 0,
        "same_media_manifest_identity": True, "source_replaced": False,
        "live_playlist": True, "current_manifest_advertises_candidates": True,
    }

def is_restartable_muxed_ts_probe(probe) -> bool:
    """Require muxed AVC/AAC, codec headers, first-VCL IDR and usable source clocks."""
    if probe is None:
        return False
    try:
        video_pid, audio_pid = int(getattr(probe, "video_pid")), int(getattr(probe, "audio_pid"))
        sample_rate, channels = int(getattr(probe, "sample_rate")), int(getattr(probe, "channels"))
        audio_samples = int(getattr(probe, "audio_samples"))
        audio_pts, video_pts, video_dts = getattr(probe, "audio_pts"), getattr(probe, "video_pts"), getattr(probe, "video_dts")
    except (TypeError, ValueError, AttributeError, OverflowError):
        return False
    if (
        video_pid < 0 or audio_pid < 0 or video_pid == audio_pid
        or sample_rate <= 0 or channels <= 0 or audio_samples <= 0
        or audio_pts is None or video_pts is None or video_dts is None
        or bool(getattr(probe, "codec_config_changed", False))
        or not bool(getattr(probe, "has_sps", False))
        or not bool(getattr(probe, "has_pps", False))
        or not bool(getattr(probe, "has_idr", False))
        or not bool(getattr(probe, "first_video_vcl_is_idr", False))
    ):
        return False
    try:
        int(audio_pts); int(video_pts); int(video_dts)
    except (TypeError, ValueError, OverflowError):
        return False
    return True
