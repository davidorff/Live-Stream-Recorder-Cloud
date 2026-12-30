"""Conservative transport-stream HLS reader for the LSR dedicated remux worker.

Only ordinary, muxed MPEG-TS HLS containing H.264 + ADTS AAC is accepted.
Encrypted, CMAF, byte-range, LL-HLS and separate-audio playlists remain
unsupported. Explicit EXT-X-DISCONTINUITY boundaries are accepted only when
the source codec initialization, DTS/PTS clocks, AAC timing, A/V synchronization
and persistent fMP4 worker all prove that one output can continue safely.
Incompatible source epochs are preserved separately; no FFmpeg capture fallback
or timestamp rewriting is used.
"""
from __future__ import annotations

import json
import gzip
import hashlib
from collections import deque
import errno
import math
import os
import random
import re
import socket
import ssl
import struct
import subprocess
import sys
import threading
import time
from fractions import Fraction
from dataclasses import dataclass
from pathlib import Path
from typing import Callable
from urllib.parse import urljoin, urlsplit, urlunsplit
from urllib.error import HTTPError

from .single_mp4 import SingleMp4TimelineBoundary
from .png_itxt import decode_png_itxt_segment

TS_PACKET_SIZE = 188
TS_CLOCK = 90_000
TS_WRAP = 1 << 33
TS_PCR_WRAP = (1 << 33) * 300
MAX_MANIFEST_BYTES = 512 * 1024
MAX_SEGMENT_BYTES = 64 * 1024 * 1024
OUTPUT_BATCH_END = 0xFFFFFFFF
OUTPUT_BATCH_REJECTED = 0xFFFFFFFE
OUTPUT_BATCH_AUDIO_EPOCH = 0xFFFFFFFD
AAC_SAMPLE_RATES = (
    96000, 88200, 64000, 48000, 44100, 32000, 24000,
    22050, 16000, 12000, 11025, 8000, 7350,
)


class HlsEngineUnsupported(RuntimeError):
    """The playlist or source is outside the engine's deliberately narrow profile."""


class HlsEngineFailure(RuntimeError):
    """The dedicated engine failed after it had started."""


class HlsEngineStreamIncomplete(HlsEngineFailure):
    """A live stream cannot be continued without silently omitting source media."""


class HlsEngineNetworkError(HlsEngineStreamIncomplete):
    """A transient transport failure remains after bounded per-request retries."""


class HlsEngineDiscontinuity(HlsEngineStreamIncomplete):
    """An explicit HLS boundary that cannot safely continue in the current MP4."""

    def __init__(self, sequence: int, previous_epoch: int, current_epoch: int,
                 explicit_marker: bool, *, compatible: bool = False,
                 reason: str = "") -> None:
        self.sequence = int(sequence)
        self.previous_epoch = int(previous_epoch)
        self.current_epoch = int(current_epoch)
        self.explicit_marker = bool(explicit_marker)
        self.compatible = bool(compatible)
        self.incompatible_epoch = not self.compatible
        self.reason = str(reason or "unverified-discontinuity-boundary")[:240]
        super().__init__(
            f"hls-discontinuity-before-sequence-{self.sequence}-"
            f"epoch-{self.previous_epoch}-to-{self.current_epoch}-"
            f"explicit-{self.explicit_marker}-compatible-{self.compatible}"
            + (f"-reason-{self.reason}" if self.reason else "")
        )


class HlsEngineSequenceGap(HlsEngineStreamIncomplete):
    """A missing source range; an explicit resume boundary may be authorized after validation."""

    def __init__(self, expected_sequence: int, latest_sequence: int,
                 unavailable_uri: str = "", reason: str = "",
                 resume_sequence: int | None = None) -> None:
        self.sequence = int(expected_sequence)
        self.expected_sequence = int(expected_sequence)
        self.latest_sequence = int(latest_sequence)
        self.unavailable_uri = str(unavailable_uri or "")
        self.reason = str(reason or "")
        self.resume_sequence = (
            int(resume_sequence) if resume_sequence is not None else None
        )
        self.continuation_allowed = bool(
            self.resume_sequence is not None and self.resume_sequence > self.expected_sequence
        )
        self.gap_start_sequence = self.expected_sequence
        self.gap_end_sequence = (
            self.resume_sequence - 1 if self.continuation_allowed else self.expected_sequence
        )
        super().__init__(
            f"live-segment-sequence-unrecoverable-{self.expected_sequence}-"
            f"to-{self.latest_sequence}"
            + (f"-resume-at-{self.resume_sequence}" if self.continuation_allowed else "")
            + (f"-{self.reason}" if self.reason else "")
        )


class HlsEngineSegmentRejected(HlsEngineStreamIncomplete):
    """A media segment could not be parsed; preserve the exact sequence for retry."""

    def __init__(self, sequence: int, reason: str) -> None:
        self.sequence = int(sequence)
        self.reason = str(reason or "")
        # The exact bad source sequence is isolated; the next advertised sequence
        # is the only permitted forward boundary after bounded same-sequence retries.
        self.resume_sequence = self.sequence + 1
        self.continuation_allowed = True
        self.gap_start_sequence = self.sequence
        self.gap_end_sequence = self.sequence
        super().__init__(
            f"live-segment-rejected-{self.sequence}-"
            f"{self.reason[:160]}"
        )


class HlsEngineTimelineRejected(HlsEngineSegmentRejected):
    """A source PTS/DTS or A/V clock gate rejected one exact segment boundary."""

    def __init__(self, sequence: int, reason: str, *, timeline_issue: str = "") -> None:
        super().__init__(sequence, reason)
        self.timeline_issue = str(timeline_issue or reason or "")[:240]


class HlsEngineAudioEpochBoundary(HlsEngineStreamIncomplete):
    """A positive AAC decode-time gap over 200 ms restarts at the exact source sequence."""

    def __init__(self, sequence: int, *, timeline_issue: str = "") -> None:
        self.sequence = int(sequence)
        self.resume_sequence = self.sequence
        self.continuation_allowed = False
        self.gap_start_sequence = None
        self.gap_end_sequence = None
        self.force_epoch_restart = True
        self.timeline_issue = str(timeline_issue or "forward-aac-gap-over-200ms")[:240]
        super().__init__(f"aac-forward-gap-new-epoch-same-source-sequence-{self.sequence}-{self.timeline_issue}")


@dataclass(frozen=True)
class Segment:
    sequence: int
    uri: str
    duration: float
    discontinuity_before: bool = False
    discontinuity_sequence: int = 0
    program_date_time: str | None = None
    key_state: str | None = None


@dataclass(frozen=True)
class MediaPlaylist:
    url: str
    target_duration: float
    media_sequence: int
    segments: tuple[Segment, ...]
    endlist: bool
    discontinuity_sequence: int | None = None
    version: int | None = None
    playlist_type: str | None = None
    source_sha256: str = ""
    tag_state_sha256: str = ""


def _playlist_endlist_reached(playlist: MediaPlaylist, cursor: int | None) -> bool:
    """Return true only when the finite playlist's last advertised sequence was consumed."""
    if not playlist or not playlist.endlist or cursor is None or not playlist.segments:
        return False
    try:
        return int(cursor) >= max(int(item.sequence) for item in playlist.segments)
    except (TypeError, ValueError, OverflowError):
        return False


@dataclass(frozen=True)
class TsProbe:
    video_pid: int
    audio_pid: int
    sample_rate: int
    channels: int
    sample_count: int
    audio_samples: int
    has_sps: bool
    has_pps: bool
    has_idr: bool
    audio_pts: int | None
    video_pts: int | None
    video_dts: int | None
    codec_config_changed: bool = False
    codec_config_change_reasons: tuple[str, ...] = ()
    first_video_vcl_is_idr: bool = False


def _attrs(text: str) -> dict[str, str]:
    result: dict[str, str] = {}
    pattern = r'([A-Z0-9-]+)\s*=\s*("(?:[^"\\]|\\.)*"|[^,]*)'
    for match in re.finditer(pattern, text or "", re.I):
        value = match.group(2).strip()
        if len(value) >= 2 and value[0] == value[-1] == '"':
            value = value[1:-1]
        result[match.group(1).upper()] = value
    return result


def _lines(text: str) -> list[str]:
    values = [line.strip() for line in str(text or "").replace("\r", "").split("\n")]
    return [line for line in values if line]


def _resolve_master(url: str, text: str, wanted_height: int | None) -> str:
    lines = _lines(text)
    audio_media = []
    for line in lines:
        if line.upper().startswith("#EXT-X-MEDIA:"):
            item = _attrs(line.split(":", 1)[1])
            if item.get("TYPE", "").upper() == "AUDIO" and item.get("URI"):
                audio_media.append(item)
    variants: list[tuple[int, int, str, dict[str, str]]] = []
    pending: dict[str, str] | None = None
    for line in lines:
        upper = line.upper()
        if upper.startswith("#EXT-X-STREAM-INF:"):
            pending = _attrs(line.split(":", 1)[1])
            continue
        if line.startswith("#") or pending is None:
            continue
        uri = urljoin(url, line)
        if not uri.startswith(("http://", "https://")):
            raise HlsEngineUnsupported("variant-uri-scheme-unsupported")
        codecs = pending.get("CODECS", "").lower()
        resolution = pending.get("RESOLUTION", "")
        match = re.fullmatch(r"\d+x(\d+)", resolution)
        height = int(match.group(1)) if match else 0
        bandwidth = int(pending.get("AVERAGE-BANDWIDTH") or pending.get("BANDWIDTH") or 0)
        if ("avc1" not in codecs and "avc3" not in codecs) or "mp4a.40." not in codecs:
            pending = None
            continue
        if pending.get("AUDIO"):
            group = pending["AUDIO"]
            if any(m.get("GROUP-ID") == group for m in audio_media):
                raise HlsEngineUnsupported("separate-audio-rendition-not-supported")
        variants.append((height, bandwidth, uri, pending))
        pending = None
    if not variants:
        raise HlsEngineUnsupported("no-muxed-h264-aac-variant-found")
    if wanted_height:
        exact = [item for item in variants if item[0] == wanted_height]
        if not exact:
            raise HlsEngineUnsupported(f"requested-height-{wanted_height}-not-found")
        variants = exact
    chosen = max(variants, key=lambda item: (item[0], item[1]))
    return chosen[2]


def parse_media_playlist(
    url: str, text: str, *, source_sha256: str | None = None,
) -> MediaPlaylist:
    lines = _lines(text)
    if not lines or not any(line.upper() == "#EXTM3U" for line in lines[:3]):
        raise HlsEngineUnsupported("not-an-hls-playlist")
    upper_text = "\n".join(lines).upper()
    if "#EXT-X-STREAM-INF:" in upper_text:
        raise HlsEngineUnsupported("master-playlist-not-resolved")
    forbidden = {
        "#EXT-X-MAP:": "fmp4-cmaf-not-supported",
        "#EXT-X-BYTERANGE:": "byterange-not-supported",
        "#EXT-X-PART:": "ll-hls-parts-not-supported",
        "#EXT-X-PRELOAD-HINT:": "ll-hls-preload-not-supported",
        "#EXT-X-SKIP:": "delta-playlist-not-supported",
        "#EXT-X-RENDITION-REPORT:": "rendition-report-not-supported",

        "#EXT-X-SESSION-KEY:": "session-key-encryption-not-supported",
    }
    for marker, reason in forbidden.items():
        if marker in upper_text:
            raise HlsEngineUnsupported(reason)
    if any(line.upper() == "#EXT-X-GAP" for line in lines):
        raise HlsEngineUnsupported("explicit-gap-segment-not-supported")
    for line in lines:
        if line.upper().startswith("#EXT-X-KEY:"):
            attrs = _attrs(line.split(":", 1)[1])
            if attrs.get("METHOD", "").upper() != "NONE":
                raise HlsEngineUnsupported("encrypted-hls-not-supported")
    if any(line.upper().startswith("#EXT-X-MEDIA:") for line in lines):
        raise HlsEngineUnsupported("external-rendition-tag-in-media-playlist")

    target_duration = 0.0
    media_sequence = 0
    playlist_version: int | None = None
    playlist_type: str | None = None
    pending_program_date_time: str | None = None
    active_key_state: str | None = None
    base_discontinuity_sequence: int | None = None
    active_discontinuity_sequence = 0
    pending_discontinuity = False
    pending_discontinuity_marker_seen = False
    pending_duration: float | None = None
    segments: list[Segment] = []
    endlist = False
    for line in lines:
        upper = line.upper()
        if upper.startswith("#EXT-X-DISCONTINUITY-SEQUENCE:"):
            if segments:
                raise HlsEngineUnsupported("late-discontinuity-sequence-tag")
            try:
                base_discontinuity_sequence = int(line.split(":", 1)[1])
            except ValueError as exc:
                raise HlsEngineUnsupported("invalid-discontinuity-sequence") from exc
            if base_discontinuity_sequence < 0:
                raise HlsEngineUnsupported("negative-discontinuity-sequence")
            active_discontinuity_sequence = base_discontinuity_sequence
        elif upper == "#EXT-X-DISCONTINUITY":
            if pending_discontinuity_marker_seen:
                raise HlsEngineUnsupported("duplicate-discontinuity-before-segment")
            pending_discontinuity_marker_seen = True
            # A marker before the first visible segment describes its epoch;
            # it is not an in-session boundary for a recorder starting now.
            pending_discontinuity = bool(segments)
            active_discontinuity_sequence += 1
        elif upper.startswith("#EXT-X-KEY:"):
            # Only METHOD=NONE is currently supported; retain its exact tag state
            # on every following Segment so a refresh cannot silently alter it.
            active_key_state = line.strip()
        elif upper.startswith("#EXT-X-VERSION:"):
            try:
                playlist_version = int(line.split(":", 1)[1])
            except ValueError as exc:
                raise HlsEngineUnsupported("invalid-hls-version") from exc
            if playlist_version < 1:
                raise HlsEngineUnsupported("invalid-hls-version")
        elif upper.startswith("#EXT-X-PLAYLIST-TYPE:"):
            playlist_type = line.split(":", 1)[1].strip().upper()
            if playlist_type not in ("VOD", "EVENT"):
                raise HlsEngineUnsupported("invalid-hls-playlist-type")
        elif upper.startswith("#EXT-X-PROGRAM-DATE-TIME:"):
            pending_program_date_time = line.split(":", 1)[1].strip()
            if not pending_program_date_time:
                raise HlsEngineUnsupported("empty-program-date-time")
        elif upper.startswith("#EXT-X-TARGETDURATION:"):
            try:
                target_duration = float(line.split(":", 1)[1])
            except ValueError as exc:
                raise HlsEngineUnsupported("invalid-target-duration") from exc
        elif upper.startswith("#EXT-X-MEDIA-SEQUENCE:"):
            try:
                media_sequence = int(line.split(":", 1)[1])
            except ValueError as exc:
                raise HlsEngineUnsupported("invalid-media-sequence") from exc
        elif upper.startswith("#EXTINF:"):
            try:
                pending_duration = float(line.split(":", 1)[1].split(",", 1)[0])
            except ValueError as exc:
                raise HlsEngineUnsupported("invalid-extinf-duration") from exc
            if not (0 < pending_duration <= 3600):
                raise HlsEngineUnsupported("extinf-duration-out-of-range")
        elif upper == "#EXT-X-ENDLIST":
            endlist = True
        elif line.startswith("#"):
            continue
        else:
            if endlist:
                raise HlsEngineUnsupported("media-segment-after-endlist")
            if pending_duration is None:
                raise HlsEngineUnsupported("segment-uri-without-extinf")
            segment_url = urljoin(url, line)
            if not segment_url.startswith(("http://", "https://")):
                raise HlsEngineUnsupported("segment-uri-scheme-unsupported")
            segments.append(Segment(
                media_sequence + len(segments), segment_url, pending_duration,
                pending_discontinuity, active_discontinuity_sequence,
                pending_program_date_time, active_key_state,
            ))
            pending_duration = None
            pending_discontinuity = False
            pending_discontinuity_marker_seen = False
            pending_program_date_time = None
    if pending_duration is not None:
        raise HlsEngineUnsupported("playlist-ended-mid-segment")
    if playlist_type == "VOD" and not endlist:
        raise HlsEngineUnsupported("vod-playlist-missing-endlist")
    if not segments or target_duration <= 0:
        raise HlsEngineUnsupported("empty-or-incomplete-media-playlist")
    return MediaPlaylist(
        url, target_duration, media_sequence, tuple(segments), endlist,
        base_discontinuity_sequence, playlist_version, playlist_type,
        str(source_sha256 or hashlib.sha256(text.encode("utf-8")).hexdigest()),
        hashlib.sha256(
            "\\n".join(
                line for line in lines
                if line.startswith("#") and not line.upper().startswith("#EXTINF:")
            ).encode("utf-8")
        ).hexdigest(),
    )


def select_initial_playlist_segment(playlist: MediaPlaylist,
                                    requested_sequence: int | None = None,
                                    *, allow_forward_skip: bool = False) -> Segment:
    """Choose a start segment; forward skipping is allowed only after explicit gap authorization."""
    segments = tuple(playlist.segments)
    if not segments:
        raise HlsEngineStreamIncomplete("initial-playlist-has-no-media-segments")
    if requested_sequence is None:
        # A complete VOD playlist is a finite source: begin at its first advertised
        # media sequence. Live playlists retain the established latest-segment start.
        return segments[0] if playlist.endlist or playlist.playlist_type == "VOD" else segments[-1]
    requested = int(requested_sequence)
    by_sequence = {int(item.sequence): item for item in segments}
    if requested in by_sequence:
        return by_sequence[requested]
    first_sequence = int(segments[0].sequence)
    last_sequence = int(segments[-1].sequence)
    if requested < first_sequence:
        if allow_forward_skip:
            return segments[0]
        raise HlsEngineStreamIncomplete(
            f"reconnect-boundary-sequence-expired-{requested}-before-{first_sequence}"
        )
    if requested > last_sequence:
        raise HlsEngineStreamIncomplete(
            f"reconnect-boundary-sequence-not-yet-published-{requested}-after-{last_sequence}"
        )
    raise HlsEngineStreamIncomplete(
        f"reconnect-boundary-sequence-missing-inside-window-{requested}"
    )


def _validate_segment_epoch(active_epoch: int, segment: Segment,
                            log: Callable[[str, str], None] | None = None) -> bool:
    """Return True for an explicit boundary candidate; media gates decide safe continuity.

    A playlist marker alone is not proof that codecs or timestamps changed. Keep the
    current worker/output alive and let the existing TS inspector, source A/V clock
    gate and persistent mux.js worker accept or reject the actual media. An epoch
    number change without its explicit marker remains fail-closed.
    """
    current_epoch = int(segment.discontinuity_sequence)
    boundary = bool(segment.discontinuity_before or current_epoch != int(active_epoch))
    if not boundary:
        return False
    explicit = bool(segment.discontinuity_before and current_epoch > int(active_epoch))
    if not explicit:
        if callable(log):
            log(
                "HLS_DEMUX_DISCONTINUITY_UNSAFE_BOUNDARY",
                f"sequence={segment.sequence}; previous_epoch={int(active_epoch)}; "
                f"current_epoch={current_epoch}; explicit_marker={segment.discontinuity_before}; "
                "action=reject-unmarked-or-nonadvancing-epoch; sequence_skip=False",
            )
        raise HlsEngineDiscontinuity(
            segment.sequence, int(active_epoch), current_epoch, segment.discontinuity_before,
            compatible=False, reason="unmarked-or-nonadvancing-epoch",
        )
    if callable(log):
        log(
            "HLS_DEMUX_DISCONTINUITY_CANDIDATE",
            f"sequence={segment.sequence}; previous_epoch={int(active_epoch)}; "
            f"current_epoch={current_epoch}; explicit_marker=True; "
            "action=keep-current-worker-and-output-pending-media-validation; "
            "same_worker=True; same_output=True; timestamp_mutation=False; "
            "aac_gap_recovery_200ms_preserved=True",
        )
    return True


def _read_pts(value: bytes) -> int:
    if len(value) < 5:
        raise HlsEngineUnsupported("truncated-pes-timestamp")
    return (((value[0] >> 1) & 0x07) << 30) | (value[1] << 22) | (((value[2] >> 1) & 0x7F) << 15) | (value[3] << 7) | ((value[4] >> 1) & 0x7F)


def _pes_header(payload: bytes) -> tuple[int | None, int | None, bytes]:
    if len(payload) < 9 or payload[:3] != b"\x00\x00\x01":
        return None, None, b""
    flags = (payload[7] >> 6) & 0x03
    header_size = 9 + payload[8]
    if header_size > len(payload):
        return None, None, b""
    pts = _read_pts(payload[9:14]) if flags in (2, 3) else None
    dts = _read_pts(payload[14:19]) if flags == 3 else pts
    return pts, dts, payload[header_size:]


def _parse_pat(section: bytes) -> int | None:
    if len(section) < 12 or section[0] != 0x00:
        return None
    end = len(section) - 4
    pos = 8
    while pos + 4 <= end:
        program = (section[pos] << 8) | section[pos + 1]
        pid = ((section[pos + 2] & 0x1F) << 8) | section[pos + 3]
        if program:
            return pid
        pos += 4
    return None


def _parse_pmt(section: bytes) -> tuple[int | None, int | None]:
    if len(section) < 16 or section[0] != 0x02:
        return None, None
    program_info_len = ((section[10] & 0x0F) << 8) | section[11]
    pos = 12 + program_info_len
    end = len(section) - 4
    video_pid = audio_pid = None
    while pos + 5 <= end:
        stream_type = section[pos]
        pid = ((section[pos + 1] & 0x1F) << 8) | section[pos + 2]
        info_len = ((section[pos + 3] & 0x0F) << 8) | section[pos + 4]
        if stream_type == 0x1B:
            video_pid = pid
        elif stream_type == 0x0F:
            audio_pid = pid
        elif stream_type in (0x24, 0x03, 0x04, 0x11, 0x81, 0x87):
            raise HlsEngineUnsupported(f"unsupported-pmt-stream-type-{stream_type:02x}")
        pos += 5 + info_len
    return video_pid, audio_pid


def _psi_sections(buffer: bytearray) -> list[bytes]:
    found = []
    while len(buffer) >= 3:
        if buffer[0] == 0xFF:
            buffer.clear()
            break
        section_length = ((buffer[1] & 0x0F) << 8) | buffer[2]
        total = 3 + section_length
        if section_length < 4 or total > 4096:
            buffer.clear()
            break
        if len(buffer) < total:
            break
        found.append(bytes(buffer[:total]))
        del buffer[:total]
    return found


def _adts_frames(data: bytes) -> list[tuple[int, int, int]]:
    frames = []
    pos = 0
    while pos + 7 <= len(data):
        if data[pos] != 0xFF or (data[pos + 1] & 0xF6) != 0xF0:
            pos += 1
            continue
        protection_absent = data[pos + 1] & 0x01
        header_size = 7 if protection_absent else 9
        profile = (data[pos + 2] >> 6) & 0x03
        if profile != 1:
            raise HlsEngineUnsupported(f"aac-profile-{profile}-not-supported")
        rate_index = (data[pos + 2] >> 2) & 0x0F
        if rate_index >= len(AAC_SAMPLE_RATES):
            raise HlsEngineUnsupported("invalid-adts-sample-rate-index")
        sample_rate = AAC_SAMPLE_RATES[rate_index]
        channels = ((data[pos + 2] & 0x01) << 2) | ((data[pos + 3] >> 6) & 0x03)
        frame_length = ((data[pos + 3] & 0x03) << 11) | (data[pos + 4] << 3) | ((data[pos + 5] >> 5) & 0x07)
        sample_count = ((data[pos + 6] & 0x03) + 1) * 1024
        if frame_length < header_size or frame_length > 8191:
            pos += 1
            continue
        if pos + frame_length > len(data):
            raise HlsEngineUnsupported("truncated-adts-frame")
        frames.append((sample_rate, channels, sample_count))
        pos += frame_length
    return frames




def _annexb_video_metrics(data: bytes) -> dict:
    """Count H.264 NALs/slice starts without decoding or altering the source bytes."""
    starts: list[tuple[int, int]] = []
    i = 0
    while i + 3 < len(data):
        if data[i:i + 4] == b"\x00\x00\x00\x01":
            starts.append((i, i + 4))
            i += 4
        elif data[i:i + 3] == b"\x00\x00\x01":
            starts.append((i, i + 3))
            i += 3
        else:
            i += 1
    counts: dict[str, int] = {}
    vcl = idr = frame_starts = 0
    slices = {"P": 0, "B": 0, "I": 0, "SP": 0, "SI": 0, "unknown": 0}
    idr_positions: list[int] = []
    total_nal_bytes = 0

    def read_ue(rbsp: bytes, bit_pos: int) -> tuple[int | None, int]:
        zeros = 0
        total_bits = len(rbsp) * 8
        while bit_pos < total_bits:
            bit = (rbsp[bit_pos // 8] >> (7 - (bit_pos % 8))) & 1
            bit_pos += 1
            if bit:
                break
            zeros += 1
            if zeros > 31:
                return None, bit_pos
        else:
            return None, bit_pos
        value = 0
        for _ in range(zeros):
            if bit_pos >= total_bits:
                return None, bit_pos
            value = (value << 1) | ((rbsp[bit_pos // 8] >> (7 - (bit_pos % 8))) & 1)
            bit_pos += 1
        return (1 << zeros) - 1 + value, bit_pos

    for n, (start, payload_at) in enumerate(starts):
        end = starts[n + 1][0] if n + 1 < len(starts) else len(data)
        nal = data[payload_at:end].rstrip(b"\x00")
        if not nal:
            continue
        nal_type = nal[0] & 0x1F
        counts[str(nal_type)] = counts.get(str(nal_type), 0) + 1
        total_nal_bytes += len(nal)
        if nal_type not in (1, 5):
            continue
        vcl += 1
        if nal_type == 5:
            idr += 1
            idr_positions.append(vcl)
        rbsp = bytearray()
        zeros = 0
        for value in nal[1:]:
            if zeros >= 2 and value == 3:
                zeros = 0
                continue
            rbsp.append(value)
            zeros = zeros + 1 if value == 0 else 0
        first_mb, bit_pos = read_ue(bytes(rbsp), 0)
        slice_type, _ = read_ue(bytes(rbsp), bit_pos)
        if first_mb == 0:
            frame_starts += 1
        if slice_type is None:
            slices["unknown"] += 1
        else:
            names = ("P", "B", "I", "SP", "SI")
            slices[names[slice_type % 5]] += 1

    return {
        "nal_counts": counts,
        "nal_bytes": total_nal_bytes,
        "vcl_nal_units": vcl,
        "idr_nal_units": idr,
        "approx_frame_starts": frame_starts,
        "slice_types": slices,
        "idr_vcl_positions": idr_positions[:32],
        "video_payload_sha256": hashlib.sha256(data).hexdigest() if data else "",
        "video_payload_bytes": len(data),
    }


def _pcr_metrics(values: list[int]) -> dict:
    if not values:
        return {"count": 0, "first": None, "last": None,
                "backward_steps": 0, "max_gap_ms": 0.0, "min_step_ms": None}
    steps = []
    backward = 0
    for previous, current in zip(values, values[1:]):
        delta = ((current - previous + TS_PCR_WRAP // 2) % TS_PCR_WRAP) - TS_PCR_WRAP // 2
        if delta < 0:
            backward += 1
        else:
            steps.append(delta)
    return {
        "count": len(values), "first": values[0], "last": values[-1],
        "backward_steps": backward,
        "max_gap_ms": round(max(steps, default=0) * 1000 / 27_000_000, 3),
        "min_step_ms": round(min(steps) * 1000 / 27_000_000, 3) if steps else None,
    }


def _pcr_metrics_by_pid(values_by_pid: dict[str, list[int]]) -> dict:
    """Evaluate PCR progression independently for each PID/clock domain."""
    by_pid = {str(pid): _pcr_metrics(values) for pid, values in values_by_pid.items() if values}
    valid_steps = [item["min_step_ms"] for item in by_pid.values() if item.get("min_step_ms") is not None]
    return {
        "count": sum(int(item.get("count") or 0) for item in by_pid.values()),
        "backward_steps": sum(int(item.get("backward_steps") or 0) for item in by_pid.values()),
        "max_gap_ms": max((float(item.get("max_gap_ms") or 0) for item in by_pid.values()), default=0.0),
        "min_step_ms": min(valid_steps) if valid_steps else None,
        "by_pid": by_pid,
    }


def _timestamp_metrics(values: list[int]) -> dict:
    if not values:
        return {"count": 0, "first": None, "last": None,
                "backward_steps": 0, "max_gap_ms": 0.0, "min_step_ms": None}
    steps = []
    backward = 0
    for previous, current in zip(values, values[1:]):
        delta = ((current - previous + TS_WRAP // 2) % TS_WRAP) - TS_WRAP // 2
        if delta < 0:
            backward += 1
        else:
            steps.append(delta)
    return {
        "count": len(values), "first": values[0], "last": values[-1],
        "backward_steps": backward,
        "max_gap_ms": round(max(steps, default=0) * 1000 / TS_CLOCK, 3),
        "min_step_ms": round(min(steps) * 1000 / TS_CLOCK, 3) if steps else None,
    }


class HlsDiagnosticRecorder:
    """Failure-focused HLS diagnostics; TS evidence is retained only on actual anomalies."""
    MAX_SAMPLE_BYTES = 64 * 1024 * 1024
    RING_SEGMENTS = 3

    def __init__(self, output_handle, log_callback, output_path: str | Path | None = None,
                 evidence_dir: str | Path | None = None, capture_id: str | None = None) -> None:
        self.log = log_callback
        self.lock = threading.RLock()
        self.output_name = Path(str(output_path or getattr(output_handle, "name", "recording.mp4"))).name
        self.evidence_dir = Path(evidence_dir) if evidence_dir else None
        self.capture_id = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(capture_id or ""))[:64].strip("._-")
        self.root: Path | None = None
        self.sample_bytes = 0
        self.samples_saved: set[int] = set()
        self.ring = deque(maxlen=self.RING_SEGMENTS)
        self.recent_video_hashes = deque(maxlen=3)
        self.segments = 0
        self.anomaly_counts: dict[str, int] = {}
        self.evidence_cap_reached = False
        self._normal_manifest_304_batch = {
            "count": 0, "elapsed_sum_ms": 0.0, "elapsed_max_ms": 0.0,
            "headers_sum_ms": 0.0, "headers_max_ms": 0.0,
            "read_sum_ms": 0.0, "read_max_ms": 0.0,
            "hosts": {}, "other_hosts": 0,
        }

    @staticmethod
    def _brief_metrics(metrics: dict | None) -> dict:
        """Keep transport/parser failure context; omit resolved A/V clock detail."""
        metrics = metrics if isinstance(metrics, dict) else {}
        keys = (
            "ts_bytes", "ts_packets", "parse_state", "video_pid", "audio_pid",
            "failure_reason", "failure_packet", "failure_pid",
            "packet_alignment_remainder", "minimum_size_bytes", "minimum_size_met",
        )
        return {key: metrics[key] for key in keys if key in metrics}

    def _emit(self, event: str, fields: dict | None = None) -> None:
        try:
            name = "HLS_DEMUX_" + re.sub(r"[^A-Z0-9_]+", "_", str(event).upper())[:42]
            detail = json.dumps(fields or {}, ensure_ascii=False, separators=(",", ":"))
            self.log(name, detail[:3000])
        except Exception:
            # Diagnostics must never interrupt recording.
            pass

    def _flush_normal_manifest_304_batch(self) -> None:
        """Emit one compact summary for a batch of strictly normal reused-connection 304 polls."""
        with self.lock:
            batch = self._normal_manifest_304_batch
            count = int(batch.get("count") or 0)
            if count <= 0:
                return
            hosts = sorted(batch.get("hosts", {}).items(), key=lambda item: (-int(item[1]), item[0]))
            self._emit("http-manifest-304-poll-summary", {
                "resource_kind": "manifest", "status": 304, "bytes_read": 0,
                "connection_reused": True, "new_tcp_connection": False,
                "request_count": count, "batch_size": 256,
                "elapsed_avg_ms": round(batch["elapsed_sum_ms"] / count, 2),
                "elapsed_max_ms": round(batch["elapsed_max_ms"], 2),
                "headers_avg_ms": round(batch["headers_sum_ms"] / count, 2),
                "headers_max_ms": round(batch["headers_max_ms"], 2),
                "read_avg_ms": round(batch["read_sum_ms"] / count, 2),
                "read_max_ms": round(batch["read_max_ms"], 2),
                "hosts": [{"host": host, "count": amount} for host, amount in hosts[:6]],
                "other_hosts": int(batch.get("other_hosts") or 0),
            })
            self._normal_manifest_304_batch = {
                "count": 0, "elapsed_sum_ms": 0.0, "elapsed_max_ms": 0.0,
                "headers_sum_ms": 0.0, "headers_max_ms": 0.0,
                "read_sum_ms": 0.0, "read_max_ms": 0.0,
                "hosts": {}, "other_hosts": 0,
            }

    @staticmethod
    def _within_ms_budget(fields: dict, key: str, maximum: float) -> bool:
        try:
            measured = float(fields[key])
        except (KeyError, TypeError, ValueError, OverflowError):
            return False
        return 0.0 <= measured <= maximum

    @staticmethod
    def _bounded_ms(value) -> float:
        try:
            number = float(value or 0)
            return round(number, 3) if 0 <= number < 1_000_000_000 else 0.0
        except (TypeError, ValueError, OverflowError):
            return 0.0

    def write_event(self, event: str, fields: dict | None = None) -> None:
        """Retain actionable HTTP evidence; batch only normal manifest 304 polling."""
        item = fields if isinstance(fields, dict) else {}
        if event in {"engine-config", "initial-playlist", "remux-segment-output"}:
            return
        if event == "http-request-complete":
            try:
                status = int(item.get("status") or 0)
                bytes_read = max(0, int(item.get("bytes_read") or 0))
            except (TypeError, ValueError, OverflowError):
                status = 0
                bytes_read = 0
            if status in (200, 206) and bytes_read > 0:
                return
            normal_304 = (
                item.get("resource_kind") == "manifest"
                and status == 304 and bytes_read == 0
                and item.get("connection_reused") is True
                and item.get("new_tcp_connection") is False
                and item.get("force_fresh_connection") is False
                and self._within_ms_budget(item, "elapsed_ms", 2000.0)
                and self._within_ms_budget(item, "headers_elapsed_ms", 1500.0)
                and self._within_ms_budget(item, "read_elapsed_ms", 500.0)
            )
            if normal_304:
                with self.lock:
                    batch = self._normal_manifest_304_batch
                    batch["count"] += 1
                    for source_key, sum_key, max_key in (
                        ("elapsed_ms", "elapsed_sum_ms", "elapsed_max_ms"),
                        ("headers_elapsed_ms", "headers_sum_ms", "headers_max_ms"),
                        ("read_elapsed_ms", "read_sum_ms", "read_max_ms"),
                    ):
                        measured = self._bounded_ms(item.get(source_key))
                        batch[sum_key] += measured
                        batch[max_key] = max(batch[max_key], measured)
                    host = str(item.get("request_host") or "").lower()[:120]
                    if host:
                        hosts = batch["hosts"]
                        if host in hosts:
                            hosts[host] += 1
                        elif len(hosts) < 8:
                            hosts[host] = 1
                        else:
                            batch["other_hosts"] += 1
                    if batch["count"] >= 256:
                        self._flush_normal_manifest_304_batch()
                return
        self._emit(event, item)

    def observe_segment(self, sequence: int, payload: bytes) -> None:
        # Retain only a short in-memory window; disk evidence is written on anomalies.
        with self.lock:
            self.ring.append((int(sequence), bytes(payload)))

    def _save_evidence(self, reason: str, triggering_segment: tuple[int, bytes] | None = None,
                       *, include_neighbors: bool = True) -> list[str]:
        if self.evidence_cap_reached:
            return []
        if not self.evidence_dir or not self.capture_id:
            self._emit("source-ts-evidence-unavailable", {
                "reason": "evidence-directory-or-capture-id-not-supplied",
                "sequence_window": [item[0] for item in self.ring],
            })
            return []
        saved = []
        try:
            self.root = self.evidence_dir / self.capture_id
            self.root.mkdir(parents=True, exist_ok=True)
        except Exception as exc:
            self._emit("source-ts-evidence-save-failed", {
                "error": f"{type(exc).__name__}:{str(exc)[:160]}",
            })
            return []
        with self.lock:
            if not include_neighbors and triggering_segment is not None:
                evidence_window = [(int(triggering_segment[0]), bytes(triggering_segment[1]))]
            else:
                evidence_window = list(self.ring)
                if triggering_segment is not None:
                    trigger_sequence, trigger_payload = triggering_segment
                    evidence_window = [item for item in evidence_window if item[0] != trigger_sequence]
                    evidence_window.append((int(trigger_sequence), bytes(trigger_payload)))
                evidence_window.sort(key=lambda item: item[0])
            if include_neighbors and triggering_segment is not None and len(evidence_window) > self.RING_SEGMENTS:
                trigger_index = next(
                    (index for index, item in enumerate(evidence_window)
                     if item[0] == int(triggering_segment[0])),
                    len(evidence_window) - 1,
                )
                start = max(0, min(trigger_index - 1, len(evidence_window) - self.RING_SEGMENTS))
                evidence_window = evidence_window[start:start + self.RING_SEGMENTS]
            for sequence, payload in evidence_window:
                if sequence in self.samples_saved:
                    continue
                try:
                    compressed = gzip.compress(payload, compresslevel=1, mtime=0)
                    if self.sample_bytes + len(compressed) > self.MAX_SAMPLE_BYTES:
                        if not self.evidence_cap_reached:
                            self.evidence_cap_reached = True
                            self._emit("source-ts-evidence-cap-reached", {
                                "sequence": sequence, "cap_bytes": self.MAX_SAMPLE_BYTES,
                                "used_bytes": self.sample_bytes,
                                "recording": self.output_name,
                                "evidence_files_saved": len(self.samples_saved),
                            })
                        break
                    target = self.root / f"segment_{sequence:012d}.ts.gz"
                    target.write_bytes(compressed)
                    self.sample_bytes += len(compressed)
                    self.samples_saved.add(sequence)
                    metadata = {
                        "sequence": sequence, "reason": reason,
                        "raw_bytes": len(payload), "gzip_bytes": len(compressed),
                        "sha256": hashlib.sha256(payload).hexdigest(),
                        "file": target.name, "recording": self.output_name,
                    }
                    with (self.root / "index.jsonl").open("a", encoding="utf-8", newline="\n") as index:
                        index.write(json.dumps(metadata, ensure_ascii=False, separators=(",", ":")) + "\n")
                    saved.append(str(target))
                except Exception as exc:
                    self._emit("source-ts-evidence-save-failed", {
                        "sequence": sequence,
                        "error": f"{type(exc).__name__}:{str(exc)[:160]}",
                    })
        return saved

    def record_anomaly(self, sequence: int, payload: bytes, *, reason: str,
                       metrics: dict | None = None, phase: str = "source-ts",
                       details: dict | None = None) -> None:
        """Keep detecting/saving every anomaly, but log repeated identical causes as counters."""
        reason_text = str(reason)[:360]
        occurrence = self.anomaly_counts.get(reason_text, 0) + 1
        self.anomaly_counts[reason_text] = occurrence
        evidence_files = self._save_evidence(
            reason_text, triggering_segment=(int(sequence), bytes(payload))
        )
        # First occurrence retains full evidence metadata. Repeats are summarized every
        # 256 hits; each TS anomaly is still detected and evidence is still captured
        # until the per-recording evidence cap is reached.
        if occurrence == 1:
            brief = self._brief_metrics(metrics)
            self._emit("media-timeline-anomaly", {
                "phase": phase, "sequence": int(sequence), "recording": self.output_name,
                "reason": reason_text, "occurrence": occurrence,
                "source_bytes": len(payload),
                "source_sha256": hashlib.sha256(payload).hexdigest(),
                "source_metrics": brief,
                "details": details or {},
                "evidence_files": [Path(item).name for item in evidence_files],
                "evidence_directory": str(self.root) if self.root else "",
            })
        elif occurrence % 256 == 0:
            self._emit("media-timeline-anomaly-repeat-summary", {
                "phase": phase, "recording": self.output_name,
                "reason": reason_text, "occurrences": occurrence,
                "last_sequence": int(sequence),
                "source_ts_evidence_count": len(self.samples_saved),
                "source_ts_evidence_bytes": self.sample_bytes,
                "evidence_cap_reached": self.evidence_cap_reached,
            })

    def record_codec_epoch_pending_segment(
        self,
        sequence: int,
        payload: bytes,
        *,
        reasons: tuple[str, ...] = (),
        first_video_vcl_is_idr: bool = False,
    ) -> str:
        """Persist every source TS held before a safe SPS/PPS IDR boundary."""
        if not self.evidence_dir or not self.capture_id:
            self._emit("codec-epoch-ts-preserve-failed", {
                "sequence": int(sequence),
                "reason": "evidence-directory-or-capture-id-not-supplied",
                "source_bytes": len(payload),
            })
            return ""
        raw = bytes(payload)
        digest = hashlib.sha256(raw).hexdigest()
        try:
            with self.lock:
                self.root = self.root or (self.evidence_dir / self.capture_id)
                pending_dir = self.root / "codec_epoch_pending"
                pending_dir.mkdir(parents=True, exist_ok=True)
                target = pending_dir / f"segment_{int(sequence):012d}.ts"
                if target.exists():
                    existing_digest = hashlib.sha256(target.read_bytes()).hexdigest()
                    if existing_digest != digest:
                        raise OSError("existing codec Epoch TS evidence has a different SHA-256")
                else:
                    temporary = target.with_name(target.name + ".tmp")
                    try:
                        with temporary.open("xb") as output:
                            output.write(raw)
                            output.flush()
                            os.fsync(output.fileno())
                        os.replace(temporary, target)
                    finally:
                        try:
                            temporary.unlink(missing_ok=True)
                        except OSError:
                            pass
                metadata = {
                    "sequence": int(sequence),
                    "reason": "h264-codec-config-transition-buffered-until-first-idr",
                    "source_bytes": len(raw),
                    "source_sha256": digest,
                    "codec_change_reasons": list(reasons),
                    "first_video_vcl_is_idr": bool(first_video_vcl_is_idr),
                    "file": target.name,
                }
                index_path = pending_dir / "index.jsonl"
                existing_rows = 0
                if index_path.is_file():
                    try:
                        with index_path.open("r", encoding="utf-8") as source:
                            existing_rows = sum(
                                1 for line in source
                                if line.strip() and f'"sequence":{int(sequence)}' in line
                            )
                    except OSError:
                        existing_rows = 0
                if not existing_rows:
                    with index_path.open("a", encoding="utf-8", newline="\n") as index:
                        index.write(json.dumps(metadata, ensure_ascii=False, separators=(",", ":")) + "\n")
                        index.flush()
                        os.fsync(index.fileno())
        except Exception as exc:
            self._emit("codec-epoch-ts-preserve-failed", {
                "sequence": int(sequence),
                "source_bytes": len(raw),
                "source_sha256": digest,
                "error_type": type(exc).__name__,
                "error": str(exc)[:180],
            })
            return ""
        self._emit("codec-epoch-ts-preserved", {
            "sequence": int(sequence),
            "source_bytes": len(raw),
            "source_sha256": digest,
            "reasons": list(reasons),
            "first_video_vcl_is_idr": bool(first_video_vcl_is_idr),
            "evidence_path": str(target),
            "persisted_before_worker_decision": True,
        })
        return str(target)

    def record_segment(self, sequence: int, payload: bytes, metrics: dict,
                       *, download_ms: float, remux_ms: float,
                       output_bytes: int, duration: float) -> None:
        """Detect real per-segment source anomalies; omit all normal checkpoints and sampling."""
        self.segments += 1
        metrics = metrics if isinstance(metrics, dict) else {}
        anomalies = []
        if int(metrics.get("audio_frames") or 0) <= 0:
            anomalies.append("no-complete-aac-frames")
        if int(metrics.get("audio_pes_count") or 0) <= 0:
            anomalies.append("no-audio-pes-pts")
        if int(metrics.get("video_pes_count") or 0) <= 0:
            anomalies.append("no-video-pes-pts-dts")
        if int(metrics.get("vcl_nal_units") or 0) <= 0:
            anomalies.append("no-h264-vcl-nal")
        if int(metrics.get("approx_frame_starts") or 0) <= 0:
            anomalies.append("no-h264-first-slice")
        for field in ("audio_pts", "video_pts", "video_dts", "pcr"):
            timeline = metrics.get(field) if isinstance(metrics.get(field), dict) else {}
            backward_steps = int(timeline.get("backward_steps") or 0)
            # H.264 PTS may move backward in packet/decode order when B-frames
            # are reordered for presentation. DTS is the monotonic decode clock;
            # only its regression is a transport/timeline anomaly.
            if backward_steps > 0 and field != "video_pts":
                anomalies.append(field + "-backward")
            max_gap = float(timeline.get("max_gap_ms") or 0)
            threshold = 3000 if field == "audio_pts" else 2000 if field == "pcr" else 1500
            if max_gap > threshold:
                anomalies.append(field + "-gap-over-" + str(threshold) + "ms")
        video_hash = str(metrics.get("video_payload_sha256") or "")
        if video_hash and video_hash in self.recent_video_hashes:
            anomalies.append("repeated-video-elementary-payload")
        av_offset = metrics.get("av_first_pts_offset_ms")
        if av_offset is not None and abs(float(av_offset)) > 500:
            anomalies.append("initial-av-pts-offset-over-500ms")
        if video_hash:
            self.recent_video_hashes.append(video_hash)
        if anomalies:
            self.record_anomaly(
                sequence, payload, reason=",".join(anomalies),
                metrics=metrics, phase="source-ts",
                details={
                    "duration_s": duration, "download_ms": round(download_ms, 2),
                    "remux_ms": round(remux_ms, 2), "output_bytes": output_bytes,
                },
            )

    def finish(self, status: str, result: dict | None = None,
               error: str | None = None) -> None:
        self._flush_normal_manifest_304_batch()
        self._emit("diagnostics-finish", {
            "status": status, "recording": self.output_name,
            "segments_observed": self.segments,
            "source_ts_evidence_count": len(self.samples_saved),
            "source_ts_evidence_bytes": self.sample_bytes,
            "source_ts_evidence_cap_reached": self.evidence_cap_reached,
            "anomaly_counts": dict(self.anomaly_counts),
            "anomaly_occurrences": sum(self.anomaly_counts.values()),
            "evidence_directory": str(self.root) if self.root else "",
            "result": result or {}, "error": error or "",
        })


class MpegTsInspector:
    """Validates TS packet structure and identifies a muxed AVC + ADTS AAC stream."""

    def __init__(self) -> None:
        self.pmt_pid: int | None = None
        self.video_pid: int | None = None
        self.audio_pid: int | None = None
        self.psi: dict[int, bytearray] = {}
        self.continuity: dict[int, tuple[int, bytes]] = {}
        self.last_audio_pts: int | None = None
        self.last_video_pts: int | None = None
        self.last_video_dts: int | None = None
        self.sample_rate: int | None = None
        self.channels: int | None = None
        self.sample_count: int | None = None
        self.has_sps = False
        self.has_pps = False
        self.has_idr = False
        self.video_sps_sha256: str | None = None
        self.video_pps_sha256: str | None = None
        self.last_report: dict = {}

    def begin_explicit_epoch(self) -> None:
        """Reset TS transport/PID parsing only; keep codec profile for compatibility checks."""
        self.pmt_pid = None
        self.video_pid = None
        self.audio_pid = None
        self.psi.clear()
        self.continuity.clear()
        # Keep previous source A/V clocks: they are the cross-epoch continuity
        # gate and must detect timestamp resets instead of silently re-basing.
        self.has_sps = False
        self.has_pps = False
        self.has_idr = False
        self.last_report = {"parse_state": "new-explicit-hls-epoch"}

    def inspect(
        self,
        data: bytes,
        *,
        allow_discontinuity_indicator: bool = False,
        allow_codec_config_change: bool = False,
        allow_segment_boundary_counter_reset: bool = False,
    ) -> TsProbe:
        actual_bytes = len(data) if data else 0
        packet_count = actual_bytes // TS_PACKET_SIZE
        alignment_remainder = actual_bytes % TS_PACKET_SIZE
        minimum_size = TS_PACKET_SIZE * 8
        alignment_ok = bool(data) and actual_bytes >= minimum_size and alignment_remainder == 0
        self.last_report = {
            "ts_bytes": actual_bytes,
            "ts_packets": packet_count,
            "packet_alignment_remainder": alignment_remainder,
            "minimum_size_bytes": minimum_size,
            "minimum_size_met": actual_bytes >= minimum_size,
            "video_pid": self.video_pid,
            "audio_pid": self.audio_pid,
            "audio_pes_count": 0,
            "video_pes_count": 0,
            "parse_state": "inspecting" if alignment_ok else "rejected",
        }
        if not alignment_ok:
            self.last_report.update({
                "failure_reason": "invalid-ts-size-or-packet-alignment",
                "failure_packet": packet_count,
            })
            raise HlsEngineUnsupported("invalid-ts-size-or-packet-alignment")
        audio_payload = bytearray()
        video_payload = bytearray()
        codec_change_reasons: list[str] = []
        first_video_vcl_is_idr = False
        first_video_vcl_seen = False
        segment_audio_pts = segment_video_pts = segment_video_dts = None
        audio_pts_values: list[int] = []
        video_pts_values: list[int] = []
        video_dts_values: list[int] = []
        packet_counts: dict[str, int] = {}
        pcr_values: dict[str, list[int]] = {}
        pcr_pid_counts: dict[str, int] = {}
        seen_payload_pids_this_segment: set[int] = set()
        segment_boundary_counter_resets: list[dict] = []
        self.last_report = {
            "ts_bytes": len(data), "ts_packets": len(data) // TS_PACKET_SIZE,
            "video_pid": self.video_pid, "audio_pid": self.audio_pid,
            "audio_pes_count": 0, "video_pes_count": 0,
            "parse_state": "inspecting",
        }
        for packet_index, offset in enumerate(range(0, len(data), TS_PACKET_SIZE)):
            packet = data[offset:offset + TS_PACKET_SIZE]
            if packet[0] != 0x47 or packet[1] & 0x80:
                self.last_report.update({"parse_state": "rejected",
                    "failure_reason": "transport-sync-or-tei-error", "failure_packet": packet_index,
                    "failure_sync_byte": packet[0], "failure_tei": bool(packet[1] & 0x80)})
                raise HlsEngineUnsupported("transport-sync-or-tei-error")
            pid = ((packet[1] & 0x1F) << 8) | packet[2]
            pusi = bool(packet[1] & 0x40)
            afc = (packet[3] >> 4) & 0x03
            cc = packet[3] & 0x0F
            if afc == 0:
                raise HlsEngineUnsupported("invalid-adaptation-control")
            pos = 4
            if afc & 0x02:
                if pos >= TS_PACKET_SIZE:
                    raise HlsEngineUnsupported("truncated-adaptation-field")
                adaptation_length = packet[pos]
                if pos + 1 + adaptation_length > TS_PACKET_SIZE:
                    raise HlsEngineUnsupported("adaptation-field-exceeds-transport-packet")
                if adaptation_length:
                    adaptation_flags = packet[pos + 1]
                    if adaptation_flags & 0x80:
                        if allow_discontinuity_indicator:
                            # An explicit Manifest boundary authorizes resetting this
                            # PID's TS continuity state; it does not authorize timestamp
                            # rewriting or accepting incompatible elementary streams.
                            self.continuity.pop(pid, None)
                            self.psi.pop(pid, None)
                            indicators = self.last_report.setdefault(
                                "transport_discontinuity_indicators", []
                            )
                            if len(indicators) < 16:
                                indicators.append(pid)
                        else:
                            self.last_report.update({
                                "parse_state": "rejected",
                                "failure_reason": f"transport-discontinuity-indicator-pid-{pid:04x}",
                                "failure_packet": packet_index, "failure_pid": pid,
                                "adaptation_flags": adaptation_flags,
                            })
                            raise HlsEngineUnsupported(f"transport-discontinuity-indicator-pid-{pid:04x}")
                    if adaptation_flags & 0x10 and adaptation_length >= 7:
                        pcr = packet[pos + 2:pos + 8]
                        pcr_base = ((pcr[0] << 25) | (pcr[1] << 17) |
                                    (pcr[2] << 9) | (pcr[3] << 1) | (pcr[4] >> 7))
                        pcr_extension = ((pcr[4] & 0x01) << 8) | pcr[5]
                        pcr_pid = str(pid)
                        pcr_values.setdefault(pcr_pid, []).append(pcr_base * 300 + pcr_extension)
                        pcr_pid_counts[pcr_pid] = pcr_pid_counts.get(pcr_pid, 0) + 1
                pos += 1 + adaptation_length
            packet_counts[str(pid)] = packet_counts.get(str(pid), 0) + 1
            has_payload = bool(afc & 0x01) and pos < TS_PACKET_SIZE
            if not has_payload or pid == 0x1FFF:
                continue
            payload = packet[pos:]
            first_payload_for_pid = pid not in seen_payload_pids_this_segment
            seen_payload_pids_this_segment.add(pid)
            previous = self.continuity.get(pid)
            if previous:
                prev_cc, prev_packet = previous
                expected = (prev_cc + 1) & 0x0F
                if cc == prev_cc and packet == prev_packet:
                    continue
                if cc != expected:
                    if pid in (0, self.pmt_pid) and pusi:
                        # PAT/PMT are repeated service-information tables. A new
                        # section start can safely reacquire the complete table even
                        # when the previous segment ended with a different counter.
                        # Never join a partial PSI section across that reset.
                        self.psi.pop(pid, None)
                        reacquired = self.last_report.setdefault(
                            "reacquired_psi_counter_resets", []
                        )
                        if len(reacquired) < 8:
                            reacquired.append({
                                "pid": pid, "previous_cc": prev_cc,
                                "current_cc": cc, "expected_cc": expected,
                            })
                    elif (
                        allow_segment_boundary_counter_reset
                        and first_payload_for_pid
                        and pid in (self.video_pid, self.audio_pid)
                        and pusi
                        and payload.startswith(b"\x00\x00\x01")
                    ):
                        # Allow a counter reset only at the first PES packet for a
                        # media PID in this fetched HLS segment. All later packets
                        # retain strict continuity validation.
                        segment_boundary_counter_resets.append({
                            "pid": pid, "previous_cc": prev_cc,
                            "current_cc": cc, "expected_cc": expected,
                            "packet_index": packet_index,
                        })
                        self.last_report["segment_boundary_counter_resets"] = (
                            segment_boundary_counter_resets[:8]
                        )
                    elif pid not in (0, self.pmt_pid, self.video_pid, self.audio_pid):
                        # SDT/NIT and other non-media service-information PIDs do
                        # not feed the H.264/AAC remux. Their repetition counters
                        # are diagnostic only; do not abort an otherwise valid segment.
                        ignored = self.last_report.setdefault(
                            "ignored_non_media_continuity_gaps", []
                        )
                        if len(ignored) < 8:
                            ignored.append({
                                "pid": pid, "previous_cc": prev_cc,
                                "current_cc": cc, "expected_cc": expected,
                            })
                    else:
                        self.last_report.update({"parse_state": "rejected",
                            "failure_reason": f"transport-continuity-counter-gap-pid-{pid:04x}",
                            "failure_packet": packet_index, "failure_pid": pid,
                            "previous_cc": prev_cc, "current_cc": cc, "expected_cc": expected})
                        raise HlsEngineUnsupported(f"transport-continuity-counter-gap-pid-{pid:04x}")
            self.continuity[pid] = (cc, packet)

            if pid == 0 or (self.pmt_pid is not None and pid == self.pmt_pid):
                current = self.psi.setdefault(pid, bytearray())
                if pusi:
                    pointer = payload[0] if payload else 0
                    payload = payload[1 + pointer:]
                    current.clear()
                current.extend(payload)
                for section in _psi_sections(current):
                    if pid == 0:
                        self.pmt_pid = _parse_pat(section) or self.pmt_pid
                    else:
                        self.video_pid, self.audio_pid = _parse_pmt(section)
                continue

            if pid not in (self.video_pid, self.audio_pid):
                continue
            if pusi:
                pts, dts, elementary = _pes_header(payload)
                if pid == self.audio_pid and pts is not None:
                    audio_pts_values.append(pts)
                    if segment_audio_pts is None:
                        segment_audio_pts = pts
                    self.last_report["audio_pes_count"] = int(self.last_report["audio_pes_count"]) + 1
                if pid == self.video_pid:
                    if pts is not None:
                        video_pts_values.append(pts)
                        if segment_video_pts is None:
                            segment_video_pts = pts
                    if dts is not None:
                        video_dts_values.append(dts)
                        if segment_video_dts is None:
                            segment_video_dts = dts
                    if pts is not None or dts is not None:
                        self.last_report["video_pes_count"] = int(self.last_report["video_pes_count"]) + 1
                payload = elementary
            if pid == self.audio_pid:
                audio_payload.extend(payload)
            elif pid == self.video_pid:
                video_payload.extend(payload)

        if self.video_pid is None or self.audio_pid is None:
            self.last_report.update({"parse_state": "rejected",
                "failure_reason": "pmt-does-not-expose-muxed-avc-adts-aac",
                "pid_packet_counts": packet_counts})
            raise HlsEngineUnsupported("pmt-does-not-expose-muxed-avc-adts-aac")
        if segment_boundary_counter_resets:
            self.last_report["segment_boundary_counter_resets"] = segment_boundary_counter_resets[:8]
            self.last_report["segment_boundary_counter_reset_policy"] = (
                "first-payload-packet-per-media-pid-must-be-pusi-pes;subsequent-packets-strict"
            )
        frames = _adts_frames(bytes(audio_payload))
        total_audio_samples = sum(frame[2] for frame in frames)
        segment_sample_rate = None
        segment_channels = None
        for sample_rate, channels, sample_count in frames:
            if sample_count != 1024:
                raise HlsEngineUnsupported(f"aac-frame-sample-count-{sample_count}-not-supported")
            if channels <= 0:
                raise HlsEngineUnsupported("aac-channel-configuration-unsupported")
            if segment_sample_rate is not None and sample_rate != segment_sample_rate:
                raise HlsEngineUnsupported("aac-sample-rate-changed-within-segment")
            if segment_channels is not None and channels != segment_channels:
                raise HlsEngineUnsupported("aac-channel-count-changed-within-segment")
            segment_sample_rate = sample_rate
            segment_channels = channels
            if self.sample_rate is not None and sample_rate != self.sample_rate:
                raise HlsEngineUnsupported("aac-sample-rate-changed")
            if self.channels is not None and channels != self.channels:
                if not allow_codec_config_change:
                    raise HlsEngineUnsupported("aac-channel-count-changed")
                if "aac-channel-count-changed" not in codec_change_reasons:
                    codec_change_reasons.append("aac-channel-count-changed")
            self.sample_rate, self.channels, self.sample_count = sample_rate, channels, sample_count

        # Annex-B NAL scanning: fingerprint codec initialization data so a new
        # HLS epoch cannot silently replace SPS/PPS while the MP4 init segment stays fixed.
        vdata = bytes(video_payload)
        starts: list[tuple[int, int]] = []
        i = 0
        while i + 4 < len(vdata):
            if vdata[i:i + 4] == b"\x00\x00\x00\x01":
                starts.append((i, i + 4))
                i += 4
            elif vdata[i:i + 3] == b"\x00\x00\x01":
                starts.append((i, i + 3))
                i += 3
            else:
                i += 1
        for index, (start, payload_start) in enumerate(starts):
            end = starts[index + 1][0] if index + 1 < len(starts) else len(vdata)
            if payload_start >= end:
                continue
            nal_type = vdata[payload_start] & 0x1F
            nal_bytes = vdata[payload_start:end]
            if nal_type == 7:
                fingerprint = hashlib.sha256(nal_bytes).hexdigest()
                if self.video_sps_sha256 and fingerprint != self.video_sps_sha256:
                    if not allow_codec_config_change:
                        raise HlsEngineUnsupported("h264-sps-changed")
                    codec_change_reasons.append("h264-sps-changed")
                self.video_sps_sha256 = fingerprint
                self.has_sps = True
            elif nal_type == 8:
                fingerprint = hashlib.sha256(nal_bytes).hexdigest()
                if self.video_pps_sha256 and fingerprint != self.video_pps_sha256:
                    if not allow_codec_config_change:
                        raise HlsEngineUnsupported("h264-pps-changed")
                    codec_change_reasons.append("h264-pps-changed")
                self.video_pps_sha256 = fingerprint
                self.has_pps = True
            elif nal_type == 5:
                self.has_idr = True
            if 1 <= nal_type <= 5 and not first_video_vcl_seen:
                # The first VCL picture is the actual safe remux-worker boundary.
                # A later IDR in the same TS segment cannot make leading P/B samples
                # decodable in a fresh MP4 init segment.
                first_video_vcl_seen = True
                first_video_vcl_is_idr = nal_type == 5

        if segment_audio_pts is not None:
            self.last_audio_pts = segment_audio_pts
        if segment_video_pts is not None:
            self.last_video_pts = segment_video_pts
        if segment_video_dts is not None:
            self.last_video_dts = segment_video_dts
        video_metrics = _annexb_video_metrics(bytes(video_payload))
        self.last_report.update({
            "parse_state": "ok", "video_pid": self.video_pid, "audio_pid": self.audio_pid,
            "pid_packet_counts": packet_counts,
            "audio_payload_bytes": len(audio_payload), "video_payload_bytes": len(video_payload),
            "audio_frames": len(frames), "audio_samples": total_audio_samples,
            "codec_config_changed": bool(codec_change_reasons),
            "codec_config_change_reasons": sorted(set(codec_change_reasons)),
            "first_video_vcl_is_idr": bool(first_video_vcl_is_idr),
            "audio_sample_rate": self.sample_rate, "audio_channels": self.channels,
            "audio_pts": _timestamp_metrics(audio_pts_values),
            "video_pts": _timestamp_metrics(video_pts_values),
            "video_dts": _timestamp_metrics(video_dts_values),
            "pcr": _pcr_metrics_by_pid(pcr_values),
            "pcr_pid_counts": pcr_pid_counts,
            "av_first_pts_offset_ms": round((((segment_video_pts - segment_audio_pts + TS_WRAP // 2) % TS_WRAP) - TS_WRAP // 2) * 1000 / TS_CLOCK, 3)
                if segment_audio_pts is not None and segment_video_pts is not None else None,
            **video_metrics,
        })
        return TsProbe(
            self.video_pid, self.audio_pid,
            self.sample_rate or 0, self.channels or 0, self.sample_count or 0, total_audio_samples,
            self.has_sps, self.has_pps, self.has_idr,
            segment_audio_pts, segment_video_pts, segment_video_dts,
            bool(codec_change_reasons), tuple(sorted(set(codec_change_reasons))),
            bool(first_video_vcl_is_idr),
        )




# Keep the HLS transport self-contained in the portable application. The project
# already ships urllib3 under vendor/; do not require a machine-wide pip install.
_VENDOR_DIR = Path(__file__).resolve().parents[1] / "vendor"
if _VENDOR_DIR.is_dir() and str(_VENDOR_DIR) not in sys.path:
    sys.path.insert(0, str(_VENDOR_DIR))
try:
    import urllib3 as _hls_urllib3
    from urllib3.util import Timeout as _HlsHttpTimeout
    from urllib3.connection import HTTPConnection as _HlsBaseHTTPConnection
    from urllib3.connection import HTTPSConnection as _HlsBaseHTTPSConnection
    from urllib3.connectionpool import HTTPConnectionPool as _HlsBaseHTTPConnectionPool
    from urllib3.connectionpool import HTTPSConnectionPool as _HlsBaseHTTPSConnectionPool
except Exception:
    _hls_urllib3 = None
    _HlsHttpTimeout = None
    _HlsBaseHTTPConnection = None
    _HlsBaseHTTPSConnection = None
    _HlsBaseHTTPConnectionPool = None
    _HlsBaseHTTPSConnectionPool = None

HLS_CONNECT_TIMEOUT_SECONDS = 12.0
HLS_TLS_HANDSHAKE_TIMEOUT_SECONDS = 15.0
HLS_READ_TIMEOUT_SECONDS = 35.0
HLS_POOL_TIMEOUT_SECONDS = 4.0
HLS_MANIFEST_REQUEST_ATTEMPTS = 5
HLS_SEGMENT_REQUEST_ATTEMPTS = 5
HLS_REQUEST_RETRY_BASE_SECONDS = 0.45
HLS_REQUEST_RETRY_MAX_SECONDS = 4.0
HLS_SESSION_RECOVERY_WINDOW_SECONDS = 300.0
HLS_SESSION_RECOVERY_MAX_ATTEMPTS = 24
HLS_GAP_MANIFEST_REFRESH_ATTEMPTS = 3
HLS_SAME_URI_404_MAX_RETRIES = 2
HLS_SAME_URI_404_RETRY_BASE_SECONDS = 0.45
HLS_SAME_URI_404_WAIT_RETRY_SECONDS = 1.0
HLS_MANIFEST_404_RECOVERY_WINDOW_SECONDS = 90.0
HLS_MANIFEST_404_RECOVERY_MAX_ATTEMPTS = 32
HLS_MANIFEST_404_RETRY_BASE_SECONDS = 1.0
HLS_MANIFEST_404_RETRY_MAX_SECONDS = 4.0
HLS_ENDLIST_404_RECOVERY_WINDOW_SECONDS = 3.0
HLS_ENDLIST_404_UNCHANGED_MANIFEST_MAX_POLLS = 0
HLS_ENDLIST_404_MANIFEST_POLL_MIN_SECONDS = 0.0
HLS_ENDLIST_404_MANIFEST_POLL_MAX_SECONDS = 0.0
HLS_TRANSIENT_SEGMENT_RECOVERY_MIN_SECONDS = 5.0
HLS_TRANSIENT_SEGMENT_RECOVERY_MAX_SECONDS = 15.0
HLS_TRANSIENT_SEGMENT_RECOVERY_TARGET_MULTIPLIER = 4.0
HLS_TRANSIENT_MANIFEST_POLL_MIN_SECONDS = 0.5
HLS_TRANSIENT_MANIFEST_POLL_MAX_SECONDS = 1.0
HLS_TRANSIENT_SEGMENT_CANDIDATE_MAX_RETRIES = 8
HLS_TS_ALIGNMENT_RETRY_MAX_RETRIES = 2
HLS_TS_ALIGNMENT_RETRY_BASE_SECONDS = 0.5
HLS_GAP_HISTORY_SEGMENTS = 256
HLS_PREFLIGHT_RECOVERY_WINDOW_SECONDS = 300.0
HLS_MANIFEST_WATCH_MIN_INTERVAL_SECONDS = 0.75
HLS_MANIFEST_WATCH_MAX_INTERVAL_SECONDS = 1.25


def _hls_transient_recovery_window_seconds(target_duration: float | None) -> float:
    """Bound live publication recovery to 5-15 seconds, scaled by HLS target duration."""
    try:
        duration = float(target_duration or 0.0)
    except (TypeError, ValueError):
        duration = 0.0
    if not math.isfinite(duration) or duration <= 0:
        return HLS_TRANSIENT_SEGMENT_RECOVERY_MIN_SECONDS
    scaled = duration * HLS_TRANSIENT_SEGMENT_RECOVERY_TARGET_MULTIPLIER
    return min(
        HLS_TRANSIENT_SEGMENT_RECOVERY_MAX_SECONDS,
        max(HLS_TRANSIENT_SEGMENT_RECOVERY_MIN_SECONDS, scaled),
    )


def _hls_transient_manifest_poll_seconds(target_duration: float | None) -> float:
    """Poll live manifests every 0.5-1.0 seconds without busy-looping."""
    try:
        duration = float(target_duration or 0.0)
    except (TypeError, ValueError):
        duration = 0.0
    if not math.isfinite(duration) or duration <= 0:
        duration = 3.0
    return min(
        HLS_TRANSIENT_MANIFEST_POLL_MAX_SECONDS,
        max(HLS_TRANSIENT_MANIFEST_POLL_MIN_SECONDS, duration * 0.25),
    )


def _hls_sequence_gap_recovery_window_seconds(
    target_duration: float | None, *, endlist: bool = False,
    unavailable_status: int | None = None,
) -> float:
    """Do not wait for URI rotation after a fixed ENDLIST playlist returns 404."""
    if bool(endlist) and int(unavailable_status or 0) == 404:
        return HLS_ENDLIST_404_RECOVERY_WINDOW_SECONDS
    if int(unavailable_status or 0) == 404:
        return _hls_transient_recovery_window_seconds(target_duration)
    return _hls_transient_recovery_window_seconds(target_duration)


def _hls_sequence_gap_manifest_poll_seconds(
    target_duration: float | None, *, endlist: bool = False,
    unavailable_status: int | None = None,
) -> float:
    """Permit bounded retries, but never poll ENDLIST waiting for URI rotation."""
    if bool(endlist) and int(unavailable_status or 0) == 404:
        return 0.0
    if int(unavailable_status or 0) == 404:
        return HLS_MANIFEST_404_RETRY_BASE_SECONDS
    return _hls_transient_manifest_poll_seconds(target_duration)


def safe_hls_error_summary(exc: BaseException, max_length: int = 400) -> str:
    """Describe an HLS exception without exposing signed URL query parameters."""
    if isinstance(exc, HTTPError):
        try:
            parts = urlsplit(str(exc.url))
            safe_url = f"{parts.scheme}://{parts.netloc}{parts.path}"
            if parts.query:
                safe_url += "?<redacted>"
            summary = f"http-{int(exc.code)} at {safe_url}"
        except Exception:
            summary = f"http-{getattr(exc, 'code', 'unknown')}"
    else:
        summary = str(exc)
        # urllib3/MaxRetryError can contain absolute or relative request targets.
        summary = re.sub(
            r"""(?i)(https?://[^\s"'<>?#]+)\?[^\s"'<>#]+""",
            r"\1?<redacted>",
            summary,
        )
        summary = re.sub(
            r"""(?i)(\burl\s*[:=]\s*['"]?[^\s'"?,;]+)\?[^\s'" ,;)>]+""",
            r"\1?<redacted>",
            summary,
        )
        summary = re.sub(
            r"""(?i)([?&](?:token|auth|authorization|signature|sig|key|access_token|refresh_token|session|sessionid|jwt|expires|policy)=)[^&\s'"]+""",
            r"\1<redacted>",
            summary,
        )
    return summary[:max(40, int(max_length))]


def _transport_error_class(exc: BaseException) -> str:
    """Return a safe category only; never echo exception text containing URLs."""
    parts = []
    current = exc
    for _ in range(5):
        if current is None:
            break
        parts.append(str(current).lower())
        current = getattr(current, "reason", None) or getattr(current, "__cause__", None)
    detail = " ".join(parts)
    if "certificate verify failed" in detail or "hostname mismatch" in detail:
        return "tls-certificate-verification-failed"
    if "handshake" in detail and ("timed out" in detail or "timeout" in detail):
        return "tls-handshake-timeout"
    if "timed out" in detail or "timeout" in detail:
        return "socket-or-read-timeout"
    if "connection reset" in detail or "forcibly closed" in detail:
        return "connection-reset"
    if "connection refused" in detail:
        return "connection-refused"
    if "name or service not known" in detail or "temporary failure in name resolution" in detail:
        return "dns-temporary-failure"
    if "remote end closed" in detail or "server disconnected" in detail:
        return "remote-connection-closed"
    return type(exc).__name__


def _is_retryable_transport_error(exc: BaseException) -> bool:
    """Retry transport interruptions, but never retry certificate/hostname failures."""
    chain = []
    current = exc
    for _ in range(5):
        if current is None:
            break
        chain.append(current)
        current = getattr(current, "reason", None) or getattr(current, "__cause__", None)
    if any(isinstance(item, (ssl.SSLCertVerificationError, ssl.CertificateError)) for item in chain):
        return False
    detail = " ".join(str(item).lower() for item in chain)
    if any(token in detail for token in (
        "certificate verify failed", "hostname mismatch", "self signed certificate",
        "certificate has expired", "unknown ca",
    )):
        return False
    transient_errnos = {
        errno.ETIMEDOUT, errno.ECONNRESET, errno.ECONNABORTED,
        errno.ECONNREFUSED, errno.EHOSTUNREACH, errno.ENETUNREACH,
        errno.EPIPE, errno.EAI_AGAIN if hasattr(errno, "EAI_AGAIN") else -1,
    }
    for item in chain:
        if isinstance(item, (socket.timeout, TimeoutError, ConnectionResetError,
                             ConnectionAbortedError, ConnectionRefusedError, BrokenPipeError)):
            return True
        if isinstance(item, OSError) and getattr(item, "errno", None) in transient_errnos:
            return True
        if _hls_urllib3 is not None:
            errors = _hls_urllib3.exceptions
            retry_types = tuple(
                cls for cls in (
                    getattr(errors, "ConnectTimeoutError", None),
                    getattr(errors, "ReadTimeoutError", None),
                    getattr(errors, "ProtocolError", None),
                    getattr(errors, "NewConnectionError", None),
                    getattr(errors, "NameResolutionError", None),
                    getattr(errors, "EmptyPoolError", None),
                    getattr(errors, "PoolError", None),
                ) if isinstance(cls, type)
            )
            if retry_types and isinstance(item, retry_types):
                return True
        if isinstance(item, ssl.SSLError) and (
            "handshake operation timed out" in detail or "timed out" in detail
        ):
            return True
    return any(token in detail for token in (
        "handshake operation timed out", "connection reset", "connection refused",
        "temporarily unavailable", "temporary failure in name resolution",
        "remote end closed connection", "server disconnected", "timed out",
    ))



if _hls_urllib3 is not None and _HlsBaseHTTPConnectionPool is not None:
    class _LSRHTTPConnection(_HlsBaseHTTPConnection):
        """Record TCP connection duration and connection reuse generation."""

        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self._lsr_tcp_connect_ms = None
            self._lsr_tls_handshake_ms = None
            self._lsr_connect_generation = 0
            self._lsr_tcp_attempt_generation = 0
            self._lsr_tcp_connect_success = False
            self._lsr_request_count = 0

        def _new_conn(self):
            started = time.perf_counter()
            self._lsr_tcp_attempt_generation += 1
            self._lsr_tcp_connect_success = False
            try:
                sock = super()._new_conn()
                self._lsr_tcp_connect_success = True
                return sock
            finally:
                self._lsr_tcp_connect_ms = round((time.perf_counter() - started) * 1000, 2)

        def connect(self):
            previous = self._lsr_connect_generation
            completed = False
            try:
                result = super().connect()
                completed = True
                return result
            finally:
                if completed and self._lsr_connect_generation == previous:
                    self._lsr_connect_generation += 1

    class _LSRHTTPSConnection(_HlsBaseHTTPSConnection):
        """Apply a distinct TLS timeout after TCP connect and record connect timings."""

        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self._lsr_tcp_connect_ms = None
            self._lsr_tls_handshake_ms = None
            self._lsr_connect_generation = 0
            self._lsr_tcp_attempt_generation = 0
            self._lsr_tcp_connect_success = False
            self._lsr_request_count = 0

        def _new_conn(self):
            started = time.perf_counter()
            self._lsr_tcp_attempt_generation += 1
            self._lsr_tcp_connect_success = False
            try:
                sock = super()._new_conn()
                self._lsr_tcp_connect_success = True
                # urllib3 applies HLS_CONNECT_TIMEOUT_SECONDS to TCP setup.
                # Once TCP is established, give TLS handshake its own timeout.
                sock.settimeout(HLS_TLS_HANDSHAKE_TIMEOUT_SECONDS)
                return sock
            finally:
                self._lsr_tcp_connect_ms = round((time.perf_counter() - started) * 1000, 2)

        def connect(self):
            started = time.perf_counter()
            previous = self._lsr_connect_generation
            completed = False
            try:
                result = super().connect()
                completed = True
                return result
            finally:
                elapsed = (time.perf_counter() - started) * 1000
                if self._lsr_tcp_connect_ms is not None:
                    self._lsr_tls_handshake_ms = round(
                        max(0.0, elapsed - self._lsr_tcp_connect_ms), 2
                    )
                if completed and self._lsr_connect_generation == previous:
                    self._lsr_connect_generation += 1

    class _LSRPoolMetricsMixin:
        """Record real urllib3 connection creation/reuse and header-wait timing."""

        def _make_request(self, conn, method, url, *args, **kwargs):
            before_generation = int(getattr(conn, "_lsr_connect_generation", 0) or 0)
            before_attempt = int(getattr(conn, "_lsr_tcp_attempt_generation", 0) or 0)
            before_requests = int(getattr(conn, "_lsr_request_count", 0) or 0)
            # Clear previous connection timing so a keep-alive request cannot
            # inherit the setup metrics from the connection's first request.
            conn._lsr_tcp_connect_ms = None
            conn._lsr_tls_handshake_ms = None
            conn._lsr_tcp_connect_success = False
            started = time.perf_counter()
            try:
                response = super()._make_request(conn, method, url, *args, **kwargs)
            except BaseException:
                after_attempt = int(getattr(conn, "_lsr_tcp_attempt_generation", 0) or 0)
                new_attempt = after_attempt > before_attempt
                self._lsr_last_request_metrics = {
                    "new_tcp_connection": bool(new_attempt and getattr(conn, "_lsr_tcp_connect_success", False)),
                    "connection_reused": bool(not new_attempt and before_generation > 0 and before_requests > 0),
                    "tcp_connect_ms": getattr(conn, "_lsr_tcp_connect_ms", None) if new_attempt else None,
                    "tls_handshake_and_verify_ms": getattr(conn, "_lsr_tls_handshake_ms", None) if new_attempt and self.scheme == "https" else None,
                    "request_and_headers_ms": round((time.perf_counter() - started) * 1000, 2),
                    "connection_generation": int(getattr(conn, "_lsr_connect_generation", 0) or 0),
                    "request_count_on_connection": before_requests + 1,
                    "request_failed_before_headers": True,
                }
                try:
                    conn._lsr_request_count = before_requests + 1
                except Exception:
                    pass
                raise
            else:
                after_generation = int(getattr(conn, "_lsr_connect_generation", 0) or 0)
                after_attempt = int(getattr(conn, "_lsr_tcp_attempt_generation", 0) or 0)
                new_attempt = after_attempt > before_attempt
                new_tcp = bool(new_attempt and getattr(conn, "_lsr_tcp_connect_success", False))
                self._lsr_last_request_metrics = {
                    "new_tcp_connection": new_tcp,
                    "connection_reused": bool(not new_attempt and before_generation > 0 and before_requests > 0),
                    "tcp_connect_ms": getattr(conn, "_lsr_tcp_connect_ms", None) if new_attempt else None,
                    "tls_handshake_and_verify_ms": getattr(conn, "_lsr_tls_handshake_ms", None) if new_attempt and self.scheme == "https" else None,
                    "request_and_headers_ms": round((time.perf_counter() - started) * 1000, 2),
                    "connection_generation": after_generation,
                    "request_count_on_connection": before_requests + 1,
                    "request_failed_before_headers": False,
                }
                try:
                    conn._lsr_request_count = before_requests + 1
                except Exception:
                    pass
                return response

    class _LSRHTTPConnectionPool(_LSRPoolMetricsMixin, _HlsBaseHTTPConnectionPool):
        ConnectionCls = _LSRHTTPConnection

    class _LSRHTTPSConnectionPool(_LSRPoolMetricsMixin, _HlsBaseHTTPSConnectionPool):
        ConnectionCls = _LSRHTTPSConnection


class _PersistentHLSHTTPClient:
    """Per-recording urllib3 pool with strict TLS verification and bounded retries."""

    REDIRECT_CODES = {301, 302, 303, 307, 308}
    RETRYABLE_HTTP_CODES = {408, 425, 429, 500, 502, 503, 504}

    def __init__(self, context: dict, stop_event: threading.Event, diagnostics,
                 active_responses: list | None = None) -> None:
        if _hls_urllib3 is None or _HlsHttpTimeout is None:
            raise HlsEngineFailure("vendored-urllib3-unavailable")
        self.context = dict(context or {})
        self.stop_event = stop_event
        self.diagnostics = diagnostics
        self.active_responses = active_responses
        self._request_local = threading.local()
        self.closed = False
        self.pool_manager = None
        ca_bundle = Path(__file__).resolve().parents[1] / "certs" / "cacert.pem"
        tls_options = {
            "num_pools": 16,
            "maxsize": 2,
            "block": True,
            "cert_reqs": ssl.CERT_REQUIRED,
        }
        if ca_bundle.is_file():
            tls_options["ca_certs"] = str(ca_bundle)
        # PoolManager keys each HTTP(S) pool by scheme, host and port. Separate
        # recording sessions avoid unrelated channels contending for one pool.
        self._pool_options = dict(tls_options)
        self._pool_classes_by_scheme = {
            "http": _LSRHTTPConnectionPool,
            "https": _LSRHTTPSConnectionPool,
        }
        self.pool_manager = self._new_pool_manager()
        self.cookie = str(self.context.get("cookie") or "")
        self.cookie_host = str(self.context.get("cookie_host") or "").lower()
        self.user_agent = str(self.context.get("user_agent") or "Mozilla/5.0")[:1024]
        self.referer = str(self.context.get("referer") or self.context.get("page_url") or "")
        self.origin = str(self.context.get("origin") or "")
        self.extra_headers = {}
        for name, value in (self.context.get("request_headers") or {}).items():
            lower = str(name).lower()
            if lower not in {
                "cookie", "authorization", "origin", "referer", "user-agent",
                "range", "accept-encoding", "connection", "host",
            }:
                self.extra_headers[str(name)] = str(value)
        self._request_context_profile_emitted = False

    def _new_pool_manager(self):
        """Create a recording-scoped pool with identical TLS and connection metrics."""
        manager = _hls_urllib3.PoolManager(**dict(self._pool_options))
        manager.pool_classes_by_scheme = dict(self._pool_classes_by_scheme)
        return manager

    def get_last_response_metadata(self) -> dict:
        """Return the last response metadata for this worker thread only."""
        value = getattr(self._request_local, "last_response_metadata", None)
        return dict(value) if isinstance(value, dict) else {}

    def _emit_request_context_profile(self, resource_kind: str, request_host: str) -> None:
        """Emit one metadata-only profile of the headers used for the first HLS manifest."""
        if resource_kind != "manifest" or self._request_context_profile_emitted:
            return
        self._request_context_profile_emitted = True
        header_names = sorted(str(name).lower() for name in self.extra_headers)
        self._emit("http-request-context-profile", {
            "resource_kind": resource_kind,
            "request_host": str(request_host or "").lower(),
            "user_agent_present": bool(self.user_agent),
            "referer_present": bool(self.referer),
            "origin_present": bool(self.origin),
            "cookie_present": bool(self.cookie and self.cookie_host == str(request_host or "").lower()),
            "safe_extra_header_names": header_names,
            "client_hints_present": any(name.startswith("sec-ch-ua") for name in header_names),
            "accept_encoding": "identity",
            "header_values_logged": False,
            "cookie_value_logged": False,
        })

    def _emit(self, event: str, fields: dict) -> None:
        try:
            self.diagnostics.write_event(event, fields)
        except Exception:
            pass

    @staticmethod
    def _close_response(response, fully_consumed: bool = False) -> None:
        # urllib3 response ownership can be cleared during concurrent stop/retry;
        # cleanup must remain idempotent when a caller has no live response object.
        if response is None:
            return
        try:
            if not fully_consumed:
                response.close()
        except Exception:
            pass
        try:
            response.release_conn()
        except Exception:
            try:
                response.close()
            except Exception:
                pass

    def _headers_for_hop(self, target_host: str, *, initial_host: str,
                         previous_host: str, initial: bool,
                         cookie_allowed: bool, origin_allowed: bool,
                         extras_allowed: bool) -> dict:
        headers = {
            "Accept": "application/vnd.apple.mpegurl, application/x-mpegURL, */*",
            "Accept-Encoding": "identity",
            "User-Agent": self.user_agent,
        }
        if self.referer.startswith(("http://", "https://")):
            headers["Referer"] = self.referer[:2048]
        if self.origin.startswith(("http://", "https://")) and (initial or origin_allowed):
            headers["Origin"] = self.origin[:1024]
        if extras_allowed:
            headers.update(self.extra_headers)
        if (
            cookie_allowed and self.cookie and target_host and target_host == self.cookie_host
            and len(self.cookie) <= 16384 and not any(ch in self.cookie for ch in "\r\n")
        ):
            headers["Cookie"] = self.cookie
        return headers

    def _discard_failed_pool(self, pool, url: str, *, pool_manager=None) -> bool:
        """Remove and close only this URL's failed pool from the owning manager."""
        manager = pool_manager if pool_manager is not None else self.pool_manager
        if manager is None:
            return False
        parts = urlsplit(url)
        scheme = parts.scheme.lower()
        host = (parts.hostname or "").lower()
        try:
            port = parts.port or (443 if scheme == "https" else 80)
        except ValueError:
            return False
        if not scheme or not host:
            return False

        pools = manager.pools
        removed = False
        # PoolManager's RecentUsedContainer uses this same RLock for lookup and
        # deletion. Remove by object identity so a concurrently-created fresh
        # pool for this host is never accidentally closed.
        try:
            with pools.lock:
                for key in list(pools._container.keys()):
                    if (
                        getattr(key, "key_scheme", None) == scheme
                        and getattr(key, "key_host", None) == host
                        and getattr(key, "key_port", None) == port
                        and pools._container.get(key) is pool
                    ):
                        del pools[key]
                        removed = True
                        break
        except Exception:
            return False

        if not removed:
            return False
        try:
            pool.close()
        except Exception:
            pass
        return True

    def _request_once(self, url: str, *, limit: int, resource_kind: str,
                      force_fresh_connection: bool = False,
                      request_headers: dict[str, str] | None = None) -> tuple[bytes, str]:
        if self.closed or self.pool_manager is None:
            raise HlsEngineFailure("hls-http-pool-closed")
        if not force_fresh_connection:
            return self._request_once_with_manager(
                self.pool_manager, url, limit=limit, resource_kind=resource_kind,
                force_fresh_connection=False, request_headers=request_headers,
            )

        # A forced-fresh probe must not borrow or evict a healthy connection from
        # the persistent recording pool. Use an isolated, one-request PoolManager.
        isolated_manager = self._new_pool_manager()
        self._emit("http-fresh-connection-pool-created", {
            "resource_kind": resource_kind,
            "request_host": (urlsplit(url).hostname or "").lower(),
            "persistent_pool_touched": False,
            "isolated_manager": True,
        })
        try:
            result = self._request_once_with_manager(
                isolated_manager, url, limit=limit, resource_kind=resource_kind,
                force_fresh_connection=True, request_headers=request_headers,
            )
            metrics = self.get_last_response_metadata()
            if (
                metrics.get("new_tcp_connection") is not True
                or metrics.get("connection_reused") is not False
            ):
                self._emit("http-fresh-connection-not-proven", {
                    "resource_kind": resource_kind,
                    "request_host": (urlsplit(url).hostname or "").lower(),
                    "new_tcp_connection": metrics.get("new_tcp_connection"),
                    "connection_reused": metrics.get("connection_reused"),
                    "persistent_pool_touched": False,
                })
                raise HlsEngineNetworkError(
                    "force-fresh-request-did-not-prove-new-tcp-connection"
                )
            self._emit("http-fresh-connection-proven", {
                "resource_kind": resource_kind,
                "request_host": (urlsplit(url).hostname or "").lower(),
                "new_tcp_connection": True,
                "connection_reused": False,
                "connection_generation": metrics.get("connection_generation"),
                "persistent_pool_touched": False,
            })
            return result
        finally:
            try:
                isolated_manager.clear()
            finally:
                self._emit("http-fresh-connection-pool-cleared", {
                    "resource_kind": resource_kind,
                    "request_host": (urlsplit(url).hostname or "").lower(),
                    "persistent_pool_touched": False,
                })

    def _request_once_with_manager(self, pool_manager, url: str, *, limit: int,
                      resource_kind: str, force_fresh_connection: bool = False,
                      request_headers: dict[str, str] | None = None) -> tuple[bytes, str]:
        if self.closed or pool_manager is None:
            raise HlsEngineFailure("hls-http-pool-closed")
        if self.stop_event.is_set():
            raise HlsEngineFailure("stop-requested-before-http-request")

        request_started = time.perf_counter()
        original_host = (urlsplit(url).hostname or "").lower()
        self._emit_request_context_profile(resource_kind, original_host)
        current_url = url
        previous_host = original_host
        cookie_allowed = bool(self.cookie and self.cookie_host and original_host == self.cookie_host)
        origin_allowed = True
        extras_allowed = True
        redirect_count = 0
        last_pool_stats = {}

        for hop in range(9):
            if self.stop_event.is_set():
                raise HlsEngineFailure("stop-requested-before-http-request")
            parts = urlsplit(current_url)
            current_host = (parts.hostname or "").lower()
            if parts.scheme.lower() not in ("http", "https") or not current_host:
                raise HlsEngineUnsupported("hls-resource-url-scheme-or-host-unsupported")
            headers = self._headers_for_hop(
                current_host,
                initial_host=original_host,
                previous_host=previous_host,
                initial=(hop == 0),
                cookie_allowed=cookie_allowed,
                origin_allowed=origin_allowed,
                extras_allowed=extras_allowed,
            )
            if hop == 0 and isinstance(request_headers, dict):
                for header_name, header_value in request_headers.items():
                    if str(header_name).lower() in ("if-none-match", "if-modified-since"):
                        value = str(header_value).strip()
                        if value and len(value) <= 1024 and not any(ch in value for ch in "\r\n"):
                            headers[str(header_name)] = value
            if force_fresh_connection:
                headers.update({
                    "Cache-Control": "no-cache, no-store, max-age=0",
                    "Pragma": "no-cache",
                    "Connection": "close",
                })
            pool = pool_manager.connection_from_url(current_url)
            before_connections = int(getattr(pool, "num_connections", 0) or 0)
            before_requests = int(getattr(pool, "num_requests", 0) or 0)
            headers_started = time.perf_counter()
            try:
                response = pool_manager.request(
                    "GET",
                    current_url,
                    headers=headers,
                    redirect=False,
                    retries=False,
                    preload_content=False,
                    decode_content=False,
                    timeout=_HlsHttpTimeout(
                        connect=HLS_CONNECT_TIMEOUT_SECONDS,
                        read=HLS_READ_TIMEOUT_SECONDS,
                    ),
                    pool_timeout=HLS_POOL_TIMEOUT_SECONDS,
                )
            except Exception as exc:
                failed_metrics = dict(getattr(pool, "_lsr_last_request_metrics", {}) or {})
                pool_discarded = False
                if _is_retryable_transport_error(exc):
                    # A reused keep-alive socket may have been silently closed by
                    # the CDN while idle. Close only this host's pool so the next
                    # bounded retry must establish a fresh TCP/TLS connection.
                    pool_discarded = self._discard_failed_pool(pool, current_url, pool_manager=pool_manager)
                self._emit("http-request-header-failure", {
                    "resource_kind": resource_kind,
                    "request_host": original_host,
                    "request_url_sha256": hashlib.sha256(url.encode("utf-8", "replace")).hexdigest(),
                    "error_class": _transport_error_class(exc),
                    "tcp_connect_ms": failed_metrics.get("tcp_connect_ms"),
                    "tls_handshake_and_verify_ms": failed_metrics.get("tls_handshake_and_verify_ms"),
                    "new_tcp_connection": failed_metrics.get("new_tcp_connection"),
                    "connection_reused": failed_metrics.get("connection_reused"),
                    "request_and_headers_ms": failed_metrics.get("request_and_headers_ms"),
                    "request_failed_before_headers": True,
                    "failed_host_pool_discarded": pool_discarded,
                    "fresh_connection_on_retry": pool_discarded,
                })
                raise
            headers_elapsed_ms = round((time.perf_counter() - headers_started) * 1000, 2)
            connection_metrics = dict(getattr(pool, "_lsr_last_request_metrics", {}) or {})
            status = int(response.status or 0)
            response_headers = response.headers
            if status in self.REDIRECT_CODES:
                location = response_headers.get("Location")
                if not location:
                    self._close_response(response, fully_consumed=False)
                    raise HTTPError(current_url, status, "redirect-without-location", response_headers, None)
                next_url = urljoin(current_url, str(location))
                next_parts = urlsplit(next_url)
                next_host = (next_parts.hostname or "").lower()
                if next_parts.scheme.lower() not in ("http", "https") or not next_host:
                    self._close_response(response, fully_consumed=False)
                    raise HlsEngineUnsupported("hls-redirect-target-unsupported")
                self._close_response(response, fully_consumed=False)
                if next_host != current_host:
                    # Match the prior scoped redirect handler: never forward
                    # captured Origin or arbitrary headers across CDN hosts.
                    origin_allowed = False
                    extras_allowed = False
                    if next_host != self.cookie_host:
                        cookie_allowed = False
                previous_host = current_host
                current_url = next_url
                redirect_count += 1
                continue

            if status >= 400:
                reason = str(getattr(response, "reason", "") or f"HTTP {status}")[:120]
                self._emit("http-request-http-error", {
                    "resource_kind": resource_kind,
                    "request_host": original_host,
                    "final_host": current_host,
                    "request_url_sha256": hashlib.sha256(url.encode("utf-8", "replace")).hexdigest(),
                    "http_status": status,
                    "retryable_http_status": status in self.RETRYABLE_HTTP_CODES,
                    "headers_elapsed_ms": headers_elapsed_ms,
                    "tcp_connect_ms": connection_metrics.get("tcp_connect_ms"),
                    "tls_handshake_and_verify_ms": connection_metrics.get("tls_handshake_and_verify_ms"),
                    "new_tcp_connection": connection_metrics.get("new_tcp_connection"),
                    "connection_reused": connection_metrics.get("connection_reused"),
                })
                self._close_response(response, fully_consumed=False)
                raise HTTPError(current_url, status, reason, response_headers, None)

            if self.active_responses is not None:
                self.active_responses.append(response)
            body = bytearray()
            fully_consumed = False
            body_error = None
            chunk_count = 0
            last_chunk_bytes = 0
            read_started = time.perf_counter()
            declared_length_raw = response_headers.get("Content-Length")
            declared_length = None
            try:
                if declared_length_raw is not None:
                    declared_length = int(declared_length_raw)
                    if declared_length > limit:
                        raise HlsEngineUnsupported("resource-exceeds-size-limit")
            except (TypeError, ValueError):
                declared_length = None
            transfer_encoding = str(response_headers.get("Transfer-Encoding") or "")
            try:
                for chunk in response.stream(amt=256 * 1024, decode_content=False):
                    if self.stop_event.is_set():
                        raise HlsEngineFailure("stop-requested-during-http-read")
                    if not chunk:
                        continue
                    chunk_count += 1
                    last_chunk_bytes = len(chunk)
                    body.extend(chunk)
                    if len(body) > limit:
                        raise HlsEngineUnsupported("resource-exceeds-size-limit")
                response_metadata = {
                    "status": status,
                    "new_tcp_connection": connection_metrics.get("new_tcp_connection"),
                    "connection_reused": connection_metrics.get("connection_reused"),
                    "tcp_connect_ms": connection_metrics.get("tcp_connect_ms"),
                    "tls_handshake_and_verify_ms": connection_metrics.get("tls_handshake_and_verify_ms"),
                    "etag": str(response_headers.get("ETag") or "")[:1024],
                    "last_modified": str(response_headers.get("Last-Modified") or "")[:256],
                    "content_length_bytes": declared_length,
                    "content_length_header_present": declared_length_raw is not None,
                    "transfer_encoding": transfer_encoding,
                    "bytes_read": len(body),
                    "body_length_matches_content_length": (
                        len(body) == declared_length if declared_length is not None else None
                    ),
                    "response_chunks": chunk_count,
                    "last_chunk_bytes": last_chunk_bytes,
                    "force_fresh_connection": bool(force_fresh_connection),
                }
                self._request_local.last_response_metadata = response_metadata
                if declared_length is not None and len(body) != declared_length:
                    message = (
                        f"hls-http-body-length-mismatch-content-length-{declared_length}-"
                        f"received-{len(body)}"
                    )
                    self._emit("http-body-length-mismatch", {
                        "resource_kind": resource_kind,
                        "request_host": original_host,
                        "final_host": current_host,
                        **response_metadata,
                        "action": "discard-response-and-retry-same-resource",
                    })
                    protocol_error = _hls_urllib3.exceptions.ProtocolError(message)
                    body_error = protocol_error
                    raise protocol_error
                fully_consumed = True
            except Exception as exc:
                body_error = exc
                existing_metadata = getattr(self._request_local, "last_response_metadata", None)
                if not isinstance(existing_metadata, dict) or not existing_metadata:
                    self._request_local.last_response_metadata = {
                        "status": status,
                        "content_length_bytes": declared_length,
                        "content_length_header_present": declared_length_raw is not None,
                        "transfer_encoding": transfer_encoding,
                        "bytes_read": len(body),
                        "body_length_matches_content_length": (
                            len(body) == declared_length if declared_length is not None else None
                        ),
                        "response_chunks": chunk_count,
                        "last_chunk_bytes": last_chunk_bytes,
                        "force_fresh_connection": bool(force_fresh_connection),
                        "body_read_error": f"{type(exc).__name__}:{str(exc)[:180]}",
                    }
                raise
            finally:
                self._close_response(response, fully_consumed=fully_consumed)
                if self.active_responses is not None:
                    try:
                        self.active_responses.remove(response)
                    except ValueError:
                        pass
                if body_error is not None and _is_retryable_transport_error(body_error):
                    # An interrupted response body must never return a possibly
                    # half-broken keep-alive socket to the pool.
                    self._discard_failed_pool(pool, current_url, pool_manager=pool_manager)
                    self._emit("http-body-host-pool-discarded", {
                        "resource_kind": resource_kind,
                        "request_host": original_host,
                        "final_host": current_host,
                        "connection_reused": connection_metrics.get("connection_reused"),
                        "error_class": _transport_error_class(body_error),
                        "retry_on_fresh_connection": True,
                    })

            read_elapsed_ms = round((time.perf_counter() - read_started) * 1000, 2)
            pool_connections = int(getattr(pool, "num_connections", 0) or 0)
            pool_requests = int(getattr(pool, "num_requests", 0) or 0)
            reused = bool(
                before_connections > 0 and pool_connections == before_connections
                and pool_requests > before_requests
            )
            last_pool_stats = {
                "connection_count": pool_connections,
                "request_count": pool_requests,
                "connection_reused_inferred": reused,
            }
            final_url = current_url
            self._emit("http-request-complete", {
                "resource_kind": resource_kind,
                "request_host": original_host,
                "final_host": (urlsplit(final_url).hostname or "").lower(),
                "request_url_sha256": hashlib.sha256(url.encode("utf-8", "replace")).hexdigest(),
                "status": status,
                "bytes_read": len(body),
                "content_length_bytes": declared_length,
                "content_length_header_present": declared_length_raw is not None,
                "transfer_encoding": transfer_encoding,
                "response_chunks": chunk_count,
                "last_chunk_bytes": last_chunk_bytes,
                "body_length_matches_content_length": (
                    len(body) == declared_length if declared_length is not None else None
                ),
                "force_fresh_connection": bool(force_fresh_connection),
                "limit_bytes": limit,
                "headers_elapsed_ms": headers_elapsed_ms,
                "tcp_connect_ms": connection_metrics.get("tcp_connect_ms"),
                "tls_handshake_and_verify_ms": connection_metrics.get("tls_handshake_and_verify_ms"),
                "new_tcp_connection": connection_metrics.get("new_tcp_connection"),
                "connection_reused": connection_metrics.get("connection_reused"),
                "request_and_headers_ms": connection_metrics.get("request_and_headers_ms"),
                "read_elapsed_ms": read_elapsed_ms,
                "elapsed_ms": round((time.perf_counter() - request_started) * 1000, 2),
                "redirect_count": redirect_count,
                "pool": last_pool_stats,
                "tls_verification": "required",
                "tls_handshake_metric": "connection setup after TCP; includes TLS wrap/verification and urllib3 ALPN probe overhead",
            })
            return bytes(body), final_url

        raise HlsEngineFailure("too-many-hls-http-redirects")

    def request(self, url: str, *, limit: int, resource_kind: str,
                force_fresh_connection: bool = False,
                request_headers: dict[str, str] | None = None) -> tuple[bytes, str]:
        self._request_local.last_response_metadata = {}
        max_attempts = (
            HLS_MANIFEST_REQUEST_ATTEMPTS if resource_kind == "manifest"
            else HLS_SEGMENT_REQUEST_ATTEMPTS if resource_kind == "segment"
            else 3
        )
        for attempt in range(1, max_attempts + 1):
            last_error = None
            try:
                return self._request_once(
                    url, limit=limit, resource_kind=resource_kind,
                    force_fresh_connection=force_fresh_connection,
                    request_headers=request_headers,
                )
            except HTTPError as exc:
                last_error = exc
                status = int(getattr(exc, "code", 0) or 0)
                retryable = status in self.RETRYABLE_HTTP_CODES
                error_class = f"http-{status}"
            except HlsEngineFailure:
                raise
            except Exception as exc:
                last_error = exc
                retryable = _is_retryable_transport_error(exc)
                error_class = _transport_error_class(exc)
                status = 0

            if not retryable:
                raise last_error
            if attempt >= max_attempts:
                self._emit("http-request-retries-exhausted", {
                    "resource_kind": resource_kind,
                    "request_host": (urlsplit(url).hostname or "").lower(),
                    "request_url_sha256": hashlib.sha256(url.encode("utf-8", "replace")).hexdigest(),
                    "attempts": attempt,
                    "error_class": error_class,
                    "http_status": status or None,
                })
                raise HlsEngineNetworkError(
                    f"{resource_kind}-network-retries-exhausted-{attempt}-{error_class}"
                ) from last_error
            base = min(
                HLS_REQUEST_RETRY_BASE_SECONDS * (2 ** (attempt - 1)),
                HLS_REQUEST_RETRY_MAX_SECONDS,
            )
            delay = base * random.uniform(0.8, 1.2)
            self._emit("http-request-retry", {
                "resource_kind": resource_kind,
                "request_host": (urlsplit(url).hostname or "").lower(),
                "request_url_sha256": hashlib.sha256(url.encode("utf-8", "replace")).hexdigest(),
                "attempt": attempt,
                "max_attempts": max_attempts,
                "error_class": error_class,
                "http_status": status or None,
                "backoff_seconds": round(delay, 3),
                "pool_reset": bool(not isinstance(last_error, HTTPError)
                                   and _is_retryable_transport_error(last_error)),
            })
            # The failed host pool is closed in _request_once for transport errors.
            # Retryable HTTP status responses remain on their valid keep-alive pool.
            if not isinstance(last_error, HTTPError) and _is_retryable_transport_error(last_error):
                self._emit("http-connection-discard-policy", {
                    "resource_kind": resource_kind,
                    "request_host": (urlsplit(url).hostname or "").lower(),
                    "failed_connection_discarded_by_urllib3": False,
                    "failed_host_pool_closed_explicitly": True,
                    "healthy_other_host_pools_retained": True,
                })
            if self.stop_event.wait(delay):
                raise HlsEngineFailure("stop-requested-during-http-retry")
        raise HlsEngineNetworkError(f"{resource_kind}-network-retries-exhausted")

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        manager = self.pool_manager
        self.pool_manager = None
        if manager is not None:
            try:
                manager.clear()
            except Exception:
                pass
        self._emit("http-pool-closed", {"reason": "recording-session-finished"})


class DedicatedHlsTsRecorder:
    """Downloads live TS segments and streams them through one persistent Deno worker."""

    def __init__(
        self,
        *,
        manifest_url: str,
        context: dict,
        output_handle,
        stop_event: threading.Event,
        deno_path: str | Path,
        worker_bundle: str | Path,
        opener_factory: Callable[[str], object],
        log: Callable[[str, str], None],
        requested_height: int | None = None,
        active_responses: list | None = None,
        process_callback: Callable[[subprocess.Popen | None], None] | None = None,
        output_path: str | Path | None = None,
        diagnostic_evidence_dir: str | Path | None = None,
        diagnostic_capture_id: str | None = None,
        start_sequence: int | None = None,
        allow_forward_gap_resume: bool = False,
        prefetched_segment: dict | None = None,
        epoch_output_factory: Callable[[int, str], object] | None = None,
        resource_refresh_callback: Callable[[dict, int, str], list[dict]] | None = None,
        resource_switch_commit_callback: Callable[[dict, str], bool] | None = None,
    ) -> None:
        self.manifest_url = manifest_url
        self.context = dict(context or {})
        self.output_handle = output_handle
        self.stop_event = stop_event
        self.deno_path = str(deno_path)
        self.worker_bundle = str(worker_bundle)
        self.opener_factory = opener_factory
        self.log = log
        self.requested_height = requested_height
        self.start_sequence = int(start_sequence) if start_sequence is not None else None
        self.allow_forward_gap_resume = bool(allow_forward_gap_resume)
        self.prefetched_segment = dict(prefetched_segment) if isinstance(prefetched_segment, dict) else None
        self.epoch_output_factory = epoch_output_factory
        self.resource_refresh_callback = resource_refresh_callback
        self.resource_switch_commit_callback = resource_switch_commit_callback
        if self.prefetched_segment is not None:
            self.prefetched_segment["sequence"] = int(self.prefetched_segment.get("sequence", -1))
            self.prefetched_segment["uri"] = str(self.prefetched_segment.get("uri") or "")
            self.prefetched_segment["payload"] = bytes(self.prefetched_segment.get("payload") or b"")
        self.active_responses = active_responses
        self.process_callback = process_callback
        self.inspector = MpegTsInspector()
        self.diagnostics = HlsDiagnosticRecorder(
            output_handle, log, output_path=output_path,
            evidence_dir=diagnostic_evidence_dir, capture_id=diagnostic_capture_id,
        )
        self.http_client = _PersistentHLSHTTPClient(
            self.context, self.stop_event, self.diagnostics, active_responses=self.active_responses,
        )
        self._network_recovery_state: dict[str, dict[str, float | int]] = {}
        # Only successfully parsed manifests are eligible for HTTP 304 reuse.
        self._validated_manifest_cache: dict[str, dict[str, object]] = {}
        # One forced manifest refresh maximum for each exact VOD sequence after HTTP 403.
        self._vod_403_refresh_attempts: dict[int, str] = {}
        self._force_fresh_sequence_once: int | None = None
        self._vod_403_pending_retry: dict | None = None
        self.worker_segment_index = 0
        self.worker_sources: dict[int, tuple[int, bytes]] = {}
        self.worker_output_window = {
            "segments": 0, "video_samples": 0, "audio_samples": 0,
            "video_keyframes": 0, "output_bytes": 0, "elapsed_ms": 0,
        }
        self.remux_worker_epoch_count = 0
        self.sequence_cursor: int | None = None
        self._pending_codec_segments: list[tuple[Segment, bytes, TsProbe, float, dict]] = []
        self._pending_codec_bytes = 0
        self._pending_codec_reasons: tuple[str, ...] = ()
        self.diagnostics.write_event("engine-config", {
            "engine": "dedicated-hls-ts-muxjs",
            "muxjs_version": "7.1.1",
            "deno_path": self.deno_path,
            "worker_bundle": self.worker_bundle,
            "requested_height": requested_height,
            "start_sequence": self.start_sequence,
            "manifest_host": urlsplit(self.manifest_url).hostname or "",
            "manifest_url_sha256": hashlib.sha256(self.manifest_url.encode("utf-8", "replace")).hexdigest(),
            "timeline_gate": "existing-v199-boundary-gates-preserved",
        })
        self.process: subprocess.Popen | None = None
        # Set only after the worker explicitly sends OUTPUT_BATCH_REJECTED.
        # Its subsequent exit code 3 is then an intentional epoch boundary.
        self._worker_expected_reject_exit = False
        self.stderr_thread: threading.Thread | None = None
        self.last_sequence: int | None = None
        self.last_segment_duration: float | None = None
        self.last_av_offset: int | None = None
        self.last_audio_pts: int | None = None
        self.last_audio_duration: Fraction | None = None
        self.last_video_dts: int | None = None
        self.initialized = False
        self.recorded_segment_count = 0
        self.preflight_skipped_segments = 0
        self.audio_gap_pending = False
        self.source_audio_missing_sequences: set[int] = set()
        self.source_audio_clock_unknown_sequences: set[int] = set()
        self.source_audio_forward_gap_sequences: set[int] = set()
        self.source_video_forward_gap_sequences: set[int] = set()
        self.source_av_offset_shift_sequences: set[int] = set()
        self._same_uri_404_retries: dict[int, dict[str, object]] = {}
        self._gap_resume_payload: dict | None = None
        self.sequence_gaps: list[dict[str, int | str]] = []

    def _request(self, url: str, *, limit: int, resource_kind: str = "resource",
                 force_fresh_connection: bool = False,
                 request_headers: dict[str, str] | None = None) -> tuple[bytes, str]:
        """Fetch one complete HLS resource through the recording's persistent host pools."""
        if self.stop_event.is_set():
            raise HlsEngineFailure("stop-requested-before-http-request")
        payload, final_url = self.http_client.request(
            url, limit=limit, resource_kind=resource_kind,
            force_fresh_connection=force_fresh_connection,
            request_headers=request_headers,
        )
        # This path is reachable only for a URI obtained from a parsed HLS media
        # playlist. Never discover or fetch arbitrary page images as media.
        if resource_kind == "segment" and urlsplit(url).path.lower().endswith(".image"):
            payload = decode_png_itxt_segment(payload)
        return payload, final_url


    def _try_same_manifest_cache_bust_refresh(
        self,
        expected_sequence: int,
        unavailable_uri: str,
        *,
        manifest_url: str = "",
    ) -> tuple[Segment | None, MediaPlaylist | None]:
        """Refresh this same manifest path, accepting only a validated replacement for the exact Sequence."""
        if self.stop_event.is_set():
            return None, None
        source_url = str(manifest_url or self.manifest_url or "").strip()
        try:
            parts = urlsplit(source_url)
        except Exception:
            return None, None
        if parts.scheme.lower() not in ("http", "https") or not parts.netloc or not parts.path:
            return None, None
        # Never rewrite signed/custom query strings. The sole accepted existing
        # query is our own numeric cache-buster from an earlier recovery poll.
        if parts.query and not re.fullmatch(r"__lsr_refresh=\d+", parts.query):
            self.log(
                "HLS_DEMUX_SAME_MANIFEST_CACHE_BUST_SKIPPED",
                f"sequence={expected_sequence}; reason=source-manifest-has-existing-query; "
                "signed-query-preserved=True; same_sequence_required=True",
            )
            return None, None

        attempts = getattr(self, "_same_manifest_cache_bust_attempts", None)
        if not isinstance(attempts, dict):
            attempts = {}
            self._same_manifest_cache_bust_attempts = attempts
        prior = attempts.get(int(expected_sequence), {})
        if not isinstance(prior, dict) or str(prior.get("uri") or "") != str(unavailable_uri):
            prior = {"uri": str(unavailable_uri), "count": 0}
        count = int(prior.get("count", 0) or 0)
        if count >= 3:
            return None, None
        count += 1
        attempts[int(expected_sequence)] = {"uri": str(unavailable_uri), "count": count}

        request_url = urlunsplit((
            parts.scheme, parts.netloc, parts.path,
            f"__lsr_refresh={time.time_ns()}", parts.fragment,
        ))
        old_cache = self._validated_manifest_cache
        self._validated_manifest_cache = dict(old_cache)
        stage = "manifest-fetch"
        try:
            self.log(
                "HLS_DEMUX_SAME_MANIFEST_CACHE_BUST_ATTEMPT",
                f"sequence={expected_sequence}; attempt={count}/3; "
                f"manifest_host={(parts.hostname or '').lower()}; "
                "same_manifest_path=True; cache_control_no_cache=True; "
                "conditional_validators=False; same_sequence_required=True; "
                "same_active_recorder=True; sequence_skip=False",
            )
            candidate_playlist, _candidate_text = self._manifest(
                request_url, force_fresh=True
            )
            resolved_manifest_url = str(candidate_playlist.url or request_url)
            resolved_parts = urlsplit(resolved_manifest_url)
            if (
                resolved_parts.scheme.lower(),
                resolved_parts.netloc.lower(),
                resolved_parts.path,
            ) != (
                parts.scheme.lower(),
                parts.netloc.lower(),
                parts.path,
            ):
                raise HlsEngineFailure(
                    "same-manifest-cache-bust-resolved-to-different-resource-authority"
                )

            stage = "exact-sequence-lookup"
            candidate_segment = next(
                (
                    item for item in candidate_playlist.segments
                    if int(item.sequence) == int(expected_sequence)
                ),
                None,
            )
            if candidate_segment is None:
                raise HlsEngineSegmentRejected(
                    int(expected_sequence),
                    "cache-busted-same-manifest-does-not-advertise-exact-sequence",
                )
            if str(candidate_segment.uri) == str(unavailable_uri):
                raise HlsEngineSegmentRejected(
                    int(expected_sequence),
                    "cache-busted-same-manifest-retains-the-same-404-uri",
                )

            stage = "exact-sequence-ts-fetch"
            payload, _final_url = self._request(
                candidate_segment.uri,
                limit=MAX_SEGMENT_BYTES,
                resource_kind="segment",
                force_fresh_connection=True,
            )
            stage = "ts-structure-validation"
            probe = MpegTsInspector().inspect(
                payload,
                allow_discontinuity_indicator=bool(candidate_segment.discontinuity_before),
                allow_codec_config_change=True,
            )
            if (
                probe.video_pid is None or probe.audio_pid is None
                or int(probe.sample_count or 0) <= 0
                or int(probe.audio_samples or 0) <= 0
            ):
                raise HlsEngineSegmentRejected(
                    int(expected_sequence),
                    "cache-busted-exact-sequence-is-not-validated-muxed-h264-aac",
                )

            self._gap_resume_payload = {
                "sequence": int(candidate_segment.sequence),
                "uri": str(candidate_segment.uri),
                "duration": float(candidate_segment.duration),
                "discontinuity_before": bool(candidate_segment.discontinuity_before),
                "discontinuity_sequence": int(candidate_segment.discontinuity_sequence),
                "manifest_url": resolved_manifest_url,
                "manifest_url_sha256": hashlib.sha256(
                    resolved_manifest_url.encode("utf-8", "replace")
                ).hexdigest(),
                "payload": bytes(payload),
            }
            attempts.pop(int(expected_sequence), None)
            self.log(
                "HLS_DEMUX_SAME_MANIFEST_CACHE_BUST_VALIDATED",
                f"sequence={expected_sequence}; attempt={count}/3; "
                f"payload_bytes={len(payload)}; video_pid={probe.video_pid}; "
                f"audio_pid={probe.audio_pid}; manifest_endlist={bool(candidate_playlist.endlist)}; "
                "same_manifest_authority=True; same_active_recorder=True; "
                "exact_sequence=True; uri_changed=True; same_worker_session=True; "
                "source_pts_dts_mutated=False; sequence_skip=False",
            )
            return candidate_segment, candidate_playlist
        except Exception as exc:
            self._validated_manifest_cache = old_cache
            self.log(
                "HLS_DEMUX_SAME_MANIFEST_CACHE_BUST_REJECTED",
                f"sequence={expected_sequence}; attempt={count}/3; stage={stage}; "
                f"reason={type(exc).__name__}:{safe_hls_error_summary(exc, 180)}; "
                "candidate_payload_consumed=False; same_active_recorder=True; "
                "sequence_skip=False",
            )
            return None, None

    def _try_same_player_resource_refresh(
        self,
        expected_sequence: int,
        unavailable_uri: str,
        *,
        manifest_url: str = "",
    ) -> tuple[Segment | None, MediaPlaylist | None]:
        """Check the current manifest before considering a rotated URL from the same browser player."""
        if self.stop_event.is_set():
            return None, None
        refreshed_segment, refreshed_playlist = self._try_same_manifest_cache_bust_refresh(
            int(expected_sequence),
            str(unavailable_uri),
            manifest_url=str(manifest_url or self.manifest_url or ""),
        )
        if refreshed_segment is not None and refreshed_playlist is not None:
            return refreshed_segment, refreshed_playlist

        callback = self.resource_refresh_callback
        if not callable(callback) or self.stop_event.is_set():
            return None, None
        try:
            candidates = callback(dict(self.context), int(expected_sequence), str(unavailable_uri))
        except Exception as exc:
            self.log(
                "HLS_DEMUX_SAME_PLAYER_RESOURCE_CANDIDATE_ENUMERATION_FAILED",
                f"sequence={expected_sequence}; error={type(exc).__name__}:{str(exc)[:180]}; "
                "same_worker=True; candidate_rejected=True",
            )
            return None, None
        if not isinstance(candidates, (list, tuple)):
            return None, None

        for candidate_value in list(candidates)[-8:]:
            if self.stop_event.is_set():
                return None, None
            if not isinstance(candidate_value, dict):
                continue
            candidate_context = dict(candidate_value)
            candidate_url = str(candidate_context.get("url") or "").strip()
            if (
                not candidate_context.get("_lsr_player_source_switch")
                or not candidate_url.startswith(("http://", "https://"))
                or candidate_url == str(self.manifest_url)
            ):
                continue

            old_url = str(self.manifest_url)
            old_context = self.context
            old_client = self.http_client
            old_cache = self._validated_manifest_cache
            candidate_client = _PersistentHLSHTTPClient(
                candidate_context, self.stop_event, self.diagnostics,
                active_responses=self.active_responses,
            )
            self.context = candidate_context
            self.http_client = candidate_client
            self._validated_manifest_cache = {}
            stage = "manifest-fetch"
            committed = False
            try:
                candidate_playlist, _candidate_text = self._manifest(
                    candidate_url, force_fresh=True
                )
                stage = "sequence-lookup"
                candidate_segment = next(
                    (
                        item for item in candidate_playlist.segments
                        if int(item.sequence) == int(expected_sequence)
                    ),
                    None,
                )
                if candidate_segment is None:
                    raise HlsEngineSegmentRejected(
                        int(expected_sequence),
                        "same-player-resource-does-not-advertise-exact-sequence",
                    )
                if str(candidate_segment.uri) == str(unavailable_uri):
                    raise HlsEngineSegmentRejected(
                        int(expected_sequence),
                        "same-player-resource-still-advertises-the-same-404-uri",
                    )
                stage = "same-sequence-ts-fetch"
                payload, _final_url = self._request(
                    candidate_segment.uri,
                    limit=MAX_SEGMENT_BYTES,
                    resource_kind="segment",
                    force_fresh_connection=True,
                )
                stage = "ts-structure-validation"
                probe = MpegTsInspector().inspect(
                    payload,
                    allow_discontinuity_indicator=bool(candidate_segment.discontinuity_before),
                    allow_codec_config_change=True,
                )
                if (
                    probe.video_pid is None or probe.audio_pid is None
                    or int(probe.sample_count or 0) <= 0
                    or int(probe.audio_samples or 0) <= 0
                ):
                    raise HlsEngineSegmentRejected(
                        int(expected_sequence),
                        "same-player-resource-exact-sequence-is-not-validated-muxed-h264-aac",
                    )

                stage = "owner-commit"
                commit = self.resource_switch_commit_callback
                if callable(commit) and commit(candidate_context, old_url) is False:
                    raise HlsEngineFailure("same-player-resource-owner-changed-before-commit")

                resolved_manifest_url = str(candidate_playlist.url or candidate_url)
                self.manifest_url = candidate_url
                self._gap_resume_payload = {
                    "sequence": int(candidate_segment.sequence),
                    "uri": str(candidate_segment.uri),
                    "duration": float(candidate_segment.duration),
                    "discontinuity_before": bool(candidate_segment.discontinuity_before),
                    "discontinuity_sequence": int(candidate_segment.discontinuity_sequence),
                    "manifest_url": resolved_manifest_url,
                    "manifest_url_sha256": hashlib.sha256(
                        resolved_manifest_url.encode("utf-8", "replace")
                    ).hexdigest(),
                    "payload": bytes(payload),
                }
                self._validated_manifest_cache = dict(self._validated_manifest_cache)
                old_client.close()
                committed = True
                self.log(
                    "HLS_DEMUX_SAME_PLAYER_RESOURCE_REFRESH_VALIDATED",
                    f"sequence={expected_sequence}; uri_sha256="
                    f"{hashlib.sha256(str(candidate_segment.uri).encode('utf-8','replace')).hexdigest()[:16]}; "
                    f"payload_bytes={len(payload)}; video_pid={probe.video_pid}; "
                    f"audio_pid={probe.audio_pid}; manifest_endlist={bool(candidate_playlist.endlist)}; "
                    "same_browser_player_owner_revalidated=True; exact_sequence=True; "
                    "same_worker_session=True; same_recorder=True; "
                    "source_pts_dts_mutated=False; sequence_skip=False",
                )
                return candidate_segment, candidate_playlist
            except Exception as exc:
                self.log(
                    "HLS_DEMUX_SAME_PLAYER_RESOURCE_REFRESH_REJECTED",
                    f"sequence={expected_sequence}; stage={stage}; "
                    f"reason={type(exc).__name__}:{safe_hls_error_summary(exc, 180)}; "
                    "candidate_payload_consumed=False; sequence_skip=False",
                )
            finally:
                if not committed:
                    self.context = old_context
                    self.http_client = old_client
                    self._validated_manifest_cache = old_cache
                    try:
                        candidate_client.close()
                    except Exception:
                        pass
        return None, None

    def _fetch_manifest_document(
        self,
        url: str,
        *,
        force_fresh: bool = False,
    ) -> tuple[bytes, str, dict[str, object] | None]:
        cached = self._validated_manifest_cache.get(str(url))
        conditional = {}
        if force_fresh:
            # A segment 404 must be checked against a new manifest body, not a cached
            # 304 representation. Use no-cache headers and a fresh TCP connection.
            conditional["Cache-Control"] = "no-cache"
            conditional["Pragma"] = "no-cache"
        elif cached:
            if cached.get("etag"):
                conditional["If-None-Match"] = str(cached["etag"])
            elif cached.get("last_modified"):
                conditional["If-Modified-Since"] = str(cached["last_modified"])
        raw, final_url = self._request(
            url, limit=MAX_MANIFEST_BYTES, resource_kind="manifest",
            force_fresh_connection=force_fresh,
            request_headers=conditional or None,
        )
        metadata = self.http_client.get_last_response_metadata()
        status = int(metadata.get("status") or 0)
        if status == 304:
            if force_fresh:
                raise HlsEngineNetworkError("manifest-http-304-after-unconditional-refresh")
            if not cached or not isinstance(cached.get("raw"), bytes):
                raise HlsEngineNetworkError("manifest-http-304-without-validated-cache")
            return bytes(cached["raw"]), str(cached["final_url"]), None
        if status != 200:
            raise HlsEngineNetworkError(f"manifest-http-unexpected-status-{status}")
        if not raw:
            raise HlsEngineNetworkError("manifest-empty-response-without-304-cache")
        cache_candidate = {
            "raw": bytes(raw), "final_url": str(final_url),
            "etag": str(metadata.get("etag") or ""),
            "last_modified": str(metadata.get("last_modified") or ""),
        }
        return bytes(raw), str(final_url), cache_candidate

    def _manifest(
        self,
        url: str,
        *,
        force_fresh: bool = False,
    ) -> tuple[MediaPlaylist, str]:
        request_url = str(url)
        raw, final_url, cache_candidate = self._fetch_manifest_document(
            request_url, force_fresh=force_fresh
        )
        text = raw.decode("utf-8-sig", errors="strict")
        if "#EXT-X-STREAM-INF:" in text.upper():
            # Cache a master only after it resolves to a supported muxed variant.
            media_url = _resolve_master(final_url, text, self.requested_height)
            if cache_candidate is not None:
                self._validated_manifest_cache[request_url] = cache_candidate
                self._validated_manifest_cache[str(final_url)] = cache_candidate
            request_url = str(media_url)
            raw, final_url, cache_candidate = self._fetch_manifest_document(
                request_url, force_fresh=force_fresh
            )
            text = raw.decode("utf-8-sig", errors="strict")
        playlist = None
        retry_delays = (0.5, 1.0, 2.0, 3.0)
        expected_identity = self._manifest_retry_identity(final_url)
        for retry_index in range(len(retry_delays) + 1):
            try:
                playlist = parse_media_playlist(
                    final_url, text, source_sha256=hashlib.sha256(raw).hexdigest(),
                )
                break
            except HlsEngineUnsupported as exc:
                playlist_markers = {
                    line.strip().upper() for line in text.splitlines()
                    if line.strip()
                }
                finite_playlist = (
                    "#EXT-X-ENDLIST" in playlist_markers
                    or "#EXT-X-PLAYLIST-TYPE:VOD" in playlist_markers
                )
                if (
                    str(exc) != "empty-or-incomplete-media-playlist"
                    or finite_playlist
                    or retry_index >= len(retry_delays)
                ):
                    raise
                delay = retry_delays[retry_index]
                self.log(
                    "HLS_LIVE_MANIFEST_INCOMPLETE_RETRY",
                    f"attempt={retry_index + 1}; delay_seconds={delay}; manifest_identity={expected_identity}; worker_reused=True; writer_reused=True",
                )
                time.sleep(delay)
                raw, refreshed_url, refreshed_cache = self._fetch_manifest_document(
                    request_url, force_fresh=True,
                )
                refreshed_text = raw.decode("utf-8-sig", errors="strict")
                refreshed_identity = self._manifest_retry_identity(refreshed_url)
                if refreshed_identity != expected_identity:
                    raise HlsEngineUnsupported("live-manifest-retry-identity-changed") from exc
                if "#EXT-X-STREAM-INF:" in refreshed_text.upper():
                    raise HlsEngineUnsupported("live-manifest-retry-unexpected-master-playlist") from exc
                text = refreshed_text
                final_url = refreshed_url
                cache_candidate = refreshed_cache
                self.log(
                    "HLS_LIVE_MANIFEST_INCOMPLETE_RETRY_RESULT",
                    f"attempt={retry_index + 1}; bytes={len(raw)}; body_sha256={hashlib.sha256(raw).hexdigest()}; identity_unchanged=True",
                )
        if playlist is None:
            raise HlsEngineUnsupported("empty-or-incomplete-media-playlist")
        if cache_candidate is not None:
            # Cache only after the full body passed HLS parsing. Keep both the
            # requested and redirected final URL identities for later 304 reuse.
            self._validated_manifest_cache[request_url] = cache_candidate
            self._validated_manifest_cache[str(final_url)] = cache_candidate
        return playlist, text

    @staticmethod
    def _manifest_retry_identity(url: str) -> tuple[str, str, str]:
        """Identify the same media manifest while allowing signed query rotation."""
        parsed = urlsplit(str(url))
        if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
            return ("", "", "")
        return (parsed.scheme.lower(), parsed.netloc.rsplit("@", 1)[-1].lower(), parsed.path or "/")

    def _start_worker(self) -> None:
        if not Path(self.worker_bundle).is_file():
            raise HlsEngineUnsupported("bundled-remux-worker-not-found")
        self.process = subprocess.Popen(
            [self.deno_path, "run", "--quiet", "--no-prompt", self.worker_bundle],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            bufsize=0,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0,
        )
        self.stderr_thread = threading.Thread(
            target=self._drain_stderr, name="LSR-HLS-Remux-Log", daemon=True
        )
        self.stderr_thread.start()
        if self.process_callback:
            try:
                self.process_callback(self.process)
            except Exception:
                pass

    def _rotate_remux_worker_epoch(
        self,
        sequence: int,
        reasons: tuple[str, ...],
        *,
        boundary_evidence: dict | None = None,
    ) -> None:
        """Restart mux.js state only; retain the one MP4 output handle for the full job."""
        previous_epoch = int(self.remux_worker_epoch_count)
        retained_handle = self.output_handle
        epoch_authorized = False
        authorizer = getattr(retained_handle, "authorize_epoch_transition", None)
        if callable(authorizer) and isinstance(boundary_evidence, dict):
            try:
                epoch_authorized = bool(authorizer(boundary_evidence))
            except Exception as exc:
                self.log(
                    "HLS_DEMUX_OUTPUT_EPOCH_DUPLICATE_POLICY_AUTHORIZATION_FAILED",
                    f"sequence={int(sequence)}; error={type(exc).__name__}; "
                    "cross_epoch_duplicate_allowed=False",
                )
        self.log(
            "HLS_DEMUX_OUTPUT_EPOCH_DUPLICATE_POLICY",
            f"sequence={int(sequence)}; reasons={','.join(reasons)}; "
            f"explicit_boundary_evidence={bool(boundary_evidence)}; "
            f"authorized={epoch_authorized}; "
            "same_epoch_duplicate_rejected=True; "
            "cross_epoch_duplicate_requires_same_source_ts_sha256=True",
        )
        self._close_worker()
        if retained_handle is None or not callable(getattr(retained_handle, "write", None)):
            raise HlsEngineStreamIncomplete(
                f"single-mp4-output-handle-unavailable-at-sequence-{int(sequence)}"
            )
        # The next worker emits a fresh ftyp/moov initialization followed by media.
        # SingleFmp4OutputWriter consumes the initialization and extends stsd in the
        # same destination; the output handle itself is never replaced per Epoch.
        self.output_handle = retained_handle
        self.worker_segment_index = 0
        self.worker_sources.clear()
        self.worker_output_window = {
            "segments": 0, "video_samples": 0, "audio_samples": 0,
            "video_keyframes": 0, "output_bytes": 0, "elapsed_ms": 0,
        }
        self._start_worker()
        self.remux_worker_epoch_count += 1
        watcher_state = getattr(self, "_manifest_watch_state", None)
        watcher_thread = getattr(self, "_manifest_watch_thread", None)
        self.log(
            "HLS_DEMUX_CODEC_EPOCH_WORKER_ROTATED",
            f"sequence={int(sequence)}; reasons={','.join(reasons)}; "
            f"previous_worker_epoch={previous_epoch}; new_worker_epoch={self.remux_worker_epoch_count}; "
            "same_recorder=True; same_http_client=True; "
            f"manifest_watcher_alive={bool(watcher_thread and watcher_thread.is_alive())}; "
            f"manifest_watcher_state_retained={bool(watcher_state)}; "
            "output_handle_retained=True; one_mp4_file=True; "
            "source_timestamps_mutated=False; ffmpeg_fallback=False",
        )

    def _drain_stderr(self) -> None:
        proc = self.process
        if not proc or not proc.stderr:
            return
        last_worker_info: dict[str, str] = {}
        for raw in iter(proc.stderr.readline, b""):
            line = raw.decode("utf-8", "replace").strip()
            if not line:
                continue
            try:
                item = json.loads(line)
                event = str(item.pop("event", "WORKER_LOG"))[:60]
                if event == "demux":
                    level = str(item.get("level") or "info").lower()
                    if level not in {"warn", "warning", "error", "fatal"}:
                        continue
                if event == "fragment-diagnostics":
                    diagnostics = item.get("diagnostics") or {}
                    issues = diagnostics.get("issues") or []
                    if not issues:
                        continue
                    worker_index = int(item.get("inputSegment") or 0)
                    source = self.worker_sources.get(worker_index)
                    if source:
                        sequence, payload = source
                        self.diagnostics.record_anomaly(
                            sequence, payload, reason="muxjs-fragment-timeline:" + ",".join(map(str, issues)),
                            phase="muxjs-output", details={
                                "fragment": item.get("fragment"),
                                "issues": issues,
                                "tracks": diagnostics.get("tracks", [])[:4],
                            },
                        )
                    self.log("HLS_DEMUX_FRAGMENT_ANOMALY",
                             json.dumps(item, ensure_ascii=False, separators=(",", ":"))[:1400])
                    continue
                if event == "fragment-diagnostics-error":
                    worker_index = int(item.get("inputSegment") or 0)
                    source = self.worker_sources.get(worker_index)
                    if source:
                        sequence, payload = source
                        self.diagnostics.record_anomaly(
                            sequence, payload, reason="muxjs-fragment-diagnostics-error",
                            phase="muxjs-output", details=item,
                        )
                    self.log("HLS_DEMUX_FRAGMENT_DIAGNOSTICS_ERROR",
                             json.dumps(item, ensure_ascii=False, separators=(",", ":"))[:900])
                    continue
                if event == "segment-timeline-rejected":
                    worker_index = int(item.get("index") or 0)
                    source = self.worker_sources.get(worker_index)
                    if source:
                        sequence, payload = source
                        issues = item.get("issues") or []
                        self.diagnostics.record_anomaly(
                            sequence, payload,
                            reason="muxjs-output-timeline-rejected:" + ",".join(map(str, issues)),
                            phase="muxjs-output-gate",
                            details={
                                "worker_segment": worker_index,
                                "issues": issues,
                                "output_bytes_withheld": item.get("outputBytesWithheld"),
                                "source_batch_written": item.get("sourceBatchWritten"),
                            },
                        )
                    self.log(
                        "HLS_DEMUX_OUTPUT_TIMELINE_REJECTED",
                        json.dumps(item, ensure_ascii=False, separators=(",", ":"))[:1400],
                    )
                    continue
                if event == "segment-remuxed":
                    worker_index = int(item.get("index") or 0)
                    source = self.worker_sources.get(worker_index)
                    issues = item.get("timelineIssues") or []
                    if issues:
                        if source:
                            sequence, payload = source
                            self.diagnostics.record_anomaly(
                                sequence, payload, reason="muxjs-output-timeline:" + ",".join(map(str, issues)),
                                phase="muxjs-output", details={
                                    "output_video_samples": item.get("outputVideoSamples"),
                                    "output_audio_samples": item.get("outputAudioSamples"),
                                    "output_video_keyframes": item.get("outputVideoKeyframes"),
                                },
                            )
                    window = self.worker_output_window
                    window["segments"] += 1
                    window["video_samples"] += int(item.get("outputVideoSamples") or 0)
                    window["audio_samples"] += int(item.get("outputAudioSamples") or 0)
                    window["video_keyframes"] += int(item.get("outputVideoKeyframes") or 0)
                    window["output_bytes"] += int(item.get("outputBytes") or 0)
                    window["elapsed_ms"] += int(item.get("elapsedMs") or 0)
                    if issues:
                        self.log("HLS_DEMUX_OUTPUT_CHECKPOINT",
                                 json.dumps({
                                     "worker_segment": item.get("index"),
                                     "source_sequence": source[0] if source else None,
                                     "source_bytes": len(source[1]) if source else None,
                                     "window_segments": window["segments"],
                                     "video_samples": window["video_samples"],
                                     "audio_samples": window["audio_samples"],
                                     "video_keyframes": window["video_keyframes"],
                                     "output_bytes": window["output_bytes"],
                                     "elapsed_ms": window["elapsed_ms"],
                                     "last_segment_video_samples": item.get("outputVideoSamples"),
                                     "last_segment_audio_samples": item.get("outputAudioSamples"),
                                     "timeline_issues": issues,
                                 }, ensure_ascii=False, separators=(",", ":"))[:1600])
                        self.worker_output_window = {
                            "segments": 0, "video_samples": 0, "audio_samples": 0,
                            "video_keyframes": 0, "output_bytes": 0, "elapsed_ms": 0,
                        }
                    continue
                if event in {"trackinfo", "init-track-map"}:
                    signature = json.dumps(item, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
                    if last_worker_info.get(event) == signature:
                        continue
                    last_worker_info[event] = signature
                if event in {"trackinfo", "init-track-map", "init-track-map-error",
                             "segment-rejected", "worker-finish", "worker-failed"}:
                    self.log("HLS_DEMUX_" + event.upper().replace("-", "_"),
                             json.dumps(item, ensure_ascii=False, separators=(",", ":"))[:1000])
            except Exception:
                self.log("HLS_DEMUX_WORKER_STDERR", line[:800])

    @staticmethod
    def _write_all(stream, data: bytes) -> None:
        view = memoryview(data)
        offset = 0
        while offset < len(view):
            written = stream.write(view[offset:])
            if not written:
                raise HlsEngineFailure("remux-worker-input-pipe-write-failed")
            offset += written

    @staticmethod
    def _read_exact(stream, length: int) -> bytes:
        result = bytearray()
        while len(result) < length:
            block = stream.read(length - len(result))
            if not block:
                raise HlsEngineFailure("remux-worker-closed-output-pipe")
            result.extend(block)
        return bytes(result)

    def _send_segment(self, segment: Segment, payload: bytes, *, audio_missing: bool = False) -> int:
        assert self.process and self.process.stdin and self.process.stdout
        self.worker_segment_index += 1
        self.worker_sources[self.worker_segment_index] = (int(segment.sequence), bytes(payload))
        source_context_setter = getattr(self.output_handle, "set_source_segment_context", None)
        if callable(source_context_setter):
            source_context_setter(int(segment.sequence), payload)
        try:
            # The high bit marks an inspected video-present TS segment with no AAC frames.
            # The original transport-stream payload remains byte-for-byte unchanged.
            input_word = len(payload) | (0x80000000 if audio_missing else 0)
            self._write_all(self.process.stdin, struct.pack("<I", input_word))
            self._write_all(self.process.stdin, payload)
            self.process.stdin.flush()
            emitted = 0
            while True:
                header = self._read_exact(self.process.stdout, 4)
                length = struct.unpack("<I", header)[0]
                if length == OUTPUT_BATCH_END:
                    break
                if length == OUTPUT_BATCH_AUDIO_EPOCH:
                    raise HlsEngineAudioEpochBoundary(
                        int(segment.sequence),
                        timeline_issue="worker-detected-forward-aac-decode-gap-over-200ms",
                    )
                if length == OUTPUT_BATCH_REJECTED:
                    self._worker_expected_reject_exit = True
                    self.log(
                        "HLS_DEMUX_REMUX_BATCH_REJECTED_RECOVERABLE",
                        f"sequence={int(segment.sequence)}; worker_exit_expected=3; "
                        "output_batch_withheld=True; source_ts_preserved=True; "
                        "wait_for_next_safe_idr=True; same_recorder=True; same_output_handle=True",
                    )
                    raise HlsEngineTimelineRejected(
                        int(segment.sequence),
                        "muxjs-fmp4-track-decode-timeline-boundary",
                        timeline_issue="worker-withheld-entire-output-batch-before-stdout",
                    )
                if not 0 < length <= MAX_SEGMENT_BYTES * 4:
                    raise HlsEngineFailure("invalid-remux-output-frame-size")
                chunk = self._read_exact(self.process.stdout, length)
                self.output_handle.write(chunk)
                emitted += length
        except Exception as exc:
            original_exc = exc
            if isinstance(exc, SingleMp4TimelineBoundary):
                exc = HlsEngineTimelineRejected(
                    int(segment.sequence),
                    "single-mp4-writer-decode-overlap-exceeds-worker-policy",
                    timeline_issue=str(original_exc)[:240],
                )
            timeline_rejected = isinstance(exc, HlsEngineTimelineRejected)
            self.diagnostics.record_anomaly(
                segment.sequence, payload,
                reason=(
                    f"hls-output-timeline-rejected:{getattr(exc, 'timeline_issue', '')}"
                    if timeline_rejected else
                    f"muxjs-worker-output-failure:{type(exc).__name__}:{str(exc)[:180]}"
                ),
                phase="muxjs-output-gate" if timeline_rejected else "muxjs-output-failure",
                metrics=self.inspector.last_report,
                details={
                    "worker_segment": self.worker_segment_index,
                    "worker_alive": bool(self.process and self.process.poll() is None),
                    "output_batch_withheld": timeline_rejected,
                    "single_mp4_batch_atomic": True,
                },
            )
            if exc is not original_exc:
                raise exc from original_exc
            raise
        if emitted <= 0:
            reason = "muxjs-produced-no-video-fmp4-output" if audio_missing else "muxjs-produced-no-fmp4-output"
            self.diagnostics.record_anomaly(
                segment.sequence, payload, reason=reason,
                phase="muxjs-output", metrics=self.inspector.last_report,
                details={"audio_missing": bool(audio_missing), "video_present": True},
            )
            raise HlsEngineFailure(f"segment-{segment.sequence}-produced-no-fmp4-output")
        self.output_handle.flush()
        self.diagnostics.write_event("remux-segment-output", {
            "sequence": segment.sequence, "input_bytes": len(payload), "output_bytes": emitted,
            "audio_missing": bool(audio_missing), "worker_alive": self.process.poll() is None,
        })
        for worker_index in list(self.worker_sources):
            if worker_index < self.worker_segment_index - 8:
                self.worker_sources.pop(worker_index, None)
        return emitted

    def _probe_forward_resume_after_invalid_ts_segment(
        self,
        rejected_segment: Segment,
        rejected_playlist: MediaPlaylist,
        history: dict[int, Segment],
    ) -> HlsEngineSequenceGap | None:
        """Wait for a later live TS segment and validate it before same-session resume.

        A short manifest window is not evidence that the stream ended. Keep the
        existing Recorder/HTTP client/Manifest watcher alive for a bounded
        TARGETDURATION-aware interval, retrying each candidate URI over a fresh
        connection. A later sequence is accepted only after its actual bytes pass
        an independent TS inspection; its exact bytes are then handed to run().
        """
        rejected_sequence = int(rejected_segment.sequence)
        original_parts = urlsplit(str(rejected_playlist.url or self.manifest_url))
        recovery_window = _hls_transient_recovery_window_seconds(rejected_playlist.target_duration)
        poll_interval = _hls_transient_manifest_poll_seconds(rejected_playlist.target_duration)
        recovery_started = time.monotonic()
        recovery_deadline = recovery_started + recovery_window
        seen_candidates: set[tuple[int, str]] = set()
        candidate_attempts: dict[tuple[int, str], int] = {}
        candidate_last_attempt: dict[tuple[int, str], float] = {}
        candidate_limit = 12
        refresh_index = 0
        current_playlist = rejected_playlist

        while not self.stop_event.is_set() and time.monotonic() < recovery_deadline:
            refresh_index += 1
            try:
                refreshed_playlist, _manifest_text = self._manifest(
                    current_playlist.url or rejected_playlist.url
                )
            except Exception as exc:
                elapsed = max(0.0, time.monotonic() - recovery_started)
                self.log(
                    "HLS_DEMUX_INVALID_TS_FORWARD_PROBE_FAILED",
                    f"rejected_sequence={rejected_sequence}; refresh={refresh_index}; "
                    f"elapsed_s={elapsed:.2f}; recovery_window_s={recovery_window:.2f}; "
                    f"reason=manifest-refresh-failed; error={type(exc).__name__}; "
                    "same_recorder=True; same_http_client=True; forward_resume_pending=True",
                )
                remaining = max(0.0, recovery_deadline - time.monotonic())
                if remaining <= 0 or self.stop_event.wait(min(poll_interval, remaining)):
                    break
                continue

            if refreshed_playlist.endlist:
                later_sequences = [
                    int(item.sequence) for item in refreshed_playlist.segments
                    if int(item.sequence) > rejected_sequence
                ]
                if not later_sequences:
                    self.log(
                        "HLS_DEMUX_INVALID_TS_FORWARD_PROBE_ENDLIST_PENDING",
                        f"rejected_sequence={rejected_sequence}; "
                        f"last_advertised_sequence={max((int(item.sequence) for item in refreshed_playlist.segments), default=None)}; "
                        "no_later_segment_to_resume=True; "
                        "source_end_confirmed=False; unsafe_sequence_not_finalized=True",
                    )
                    return None
                self.log(
                    "HLS_DEMUX_INVALID_TS_FORWARD_PROBE_ENDLIST_RECOVERY",
                    f"rejected_sequence={rejected_sequence}; later_candidates={len(later_sequences)}; "
                    "same_finite_playlist=True; candidate_ts_validation_required=True",
                )

            refreshed_parts = urlsplit(str(refreshed_playlist.url or ""))
            same_source = (
                original_parts.scheme.lower(), original_parts.netloc.lower(), original_parts.path
            ) == (
                refreshed_parts.scheme.lower(), refreshed_parts.netloc.lower(), refreshed_parts.path
            )
            if not same_source:
                self.log(
                    "HLS_DEMUX_INVALID_TS_FORWARD_PROBE_STOPPED",
                    f"rejected_sequence={rejected_sequence}; reason=source-identity-changed; "
                    f"old_host={original_parts.hostname or ''}; new_host={refreshed_parts.hostname or ''}; "
                    "sequence_skip=False; forward_resume_authorized=False",
                )
                return None

            current_playlist = refreshed_playlist
            self._remember_playlist_segments(history, refreshed_playlist)
            self._publish_manifest_to_watcher(refreshed_playlist)
            latest_sequence = max(
                [rejected_sequence] + list(history.keys())
                + [int(item.sequence) for item in refreshed_playlist.segments]
            )
            candidates = sorted(
                (item for item in refreshed_playlist.segments if int(item.sequence) > rejected_sequence),
                key=lambda item: int(item.sequence),
            )[:candidate_limit]

            for candidate in candidates:
                candidate_sequence = int(candidate.sequence)
                candidate_uri = str(candidate.uri or "").strip()
                identity = (candidate_sequence, candidate_uri)
                if not candidate_uri:
                    continue
                seen_candidates.add(identity)
                attempts_for_candidate = int(candidate_attempts.get(identity, 0))
                if attempts_for_candidate >= HLS_TRANSIENT_SEGMENT_CANDIDATE_MAX_RETRIES:
                    continue
                now = time.monotonic()
                previous_attempt = candidate_last_attempt.get(identity)
                if previous_attempt is not None and now - previous_attempt < poll_interval:
                    continue
                if self.stop_event.is_set():
                    return None
                candidate_attempts[identity] = attempts_for_candidate + 1
                candidate_last_attempt[identity] = now
                try:
                    payload, _final_url = self._request(
                        candidate_uri,
                        limit=MAX_SEGMENT_BYTES,
                        resource_kind="segment",
                        force_fresh_connection=True,
                    )
                except Exception as request_exc:
                    self.log(
                        "HLS_DEMUX_INVALID_TS_FORWARD_CANDIDATE_RETRY",
                        f"rejected_sequence={rejected_sequence}; candidate_sequence={candidate_sequence}; "
                        f"attempt={attempts_for_candidate + 1}/"
                        f"{HLS_TRANSIENT_SEGMENT_CANDIDATE_MAX_RETRIES}; "
                        f"reason=request-{type(request_exc).__name__}; "
                        "same_uri=True; fresh_connection=True; retry_pending=True",
                    )
                    continue

                try:
                    # Never reuse the main inspector: a discarded candidate must not
                    # alter PID/continuity/PTS state for the active recording session.
                    candidate_probe = MpegTsInspector().inspect(
                        payload,
                        allow_discontinuity_indicator=bool(candidate.discontinuity_before),
                        allow_codec_config_change=True,
                    )
                    video_usable = bool(
                        candidate_probe.video_pid is not None
                        and candidate_probe.video_pts is not None
                        and candidate_probe.video_dts is not None
                    )
                    audio_usable = bool(
                        candidate_probe.audio_samples <= 0
                        or (
                            candidate_probe.sample_rate in AAC_SAMPLE_RATES
                            and candidate_probe.sample_count == 1024
                            and candidate_probe.audio_pts is not None
                        )
                    )
                    usable_av = bool(
                        candidate_probe.video_pid is not None
                        and candidate_probe.audio_pid is not None
                        and video_usable
                        and audio_usable
                    )
                    if not usable_av:
                        raise HlsEngineUnsupported(
                            "forward-candidate-muxed-h264-aac-not-confirmed"
                        )
                except Exception as inspect_exc:
                    self.log(
                        "HLS_DEMUX_INVALID_TS_FORWARD_CANDIDATE_RETRY",
                        f"rejected_sequence={rejected_sequence}; candidate_sequence={candidate_sequence}; "
                        f"attempt={attempts_for_candidate + 1}/"
                        f"{HLS_TRANSIENT_SEGMENT_CANDIDATE_MAX_RETRIES}; "
                        f"bytes={len(payload)}; reason={type(inspect_exc).__name__}:"
                        f"{str(inspect_exc)[:120]}; same_uri=True; fresh_connection=True; "
                        "retry_pending=True",
                    )
                    continue

                gap = HlsEngineSequenceGap(
                    rejected_sequence,
                    latest_sequence,
                    unavailable_uri=rejected_segment.uri,
                    reason="invalid-ts-payload-forward-resume-validated",
                    resume_sequence=candidate_sequence,
                )
                # Cache these exact bytes for run(); no second GET and no new Worker.
                self._gap_resume_payload = {
                    "sequence": candidate_sequence,
                    "uri": str(candidate.uri),
                    "duration": float(candidate.duration),
                    "discontinuity_before": bool(candidate.discontinuity_before),
                    "discontinuity_sequence": int(candidate.discontinuity_sequence),
                    "manifest_url": str(refreshed_playlist.url or self.manifest_url),
                    "manifest_url_sha256": hashlib.sha256(
                        str(refreshed_playlist.url or self.manifest_url).encode("utf-8", "replace")
                    ).hexdigest(),
                    "payload": bytes(payload),
                }
                if not isinstance(getattr(self, "sequence_gaps", None), list):
                    self.sequence_gaps = []
                gap_record = {
                    "missing_from_sequence": int(gap.gap_start_sequence),
                    "missing_through_sequence": int(gap.gap_end_sequence),
                    "resume_sequence": candidate_sequence,
                    "reason": "invalid-ts-payload-forward-resume-validated",
                }
                self.sequence_gaps.append(gap_record)
                if len(self.sequence_gaps) > 128:
                    del self.sequence_gaps[:-128]
                elapsed = max(0.0, time.monotonic() - recovery_started)
                self.diagnostics.write_event("sequence-gap-continuation-authorized", {
                    "expected_sequence": rejected_sequence,
                    "resume_sequence": candidate_sequence,
                    "missing_from_sequence": int(gap.gap_start_sequence),
                    "missing_through_sequence": int(gap.gap_end_sequence),
                    "latest_sequence_seen": latest_sequence,
                    "resume_payload_bytes": len(payload),
                    "recovery_elapsed_seconds": round(elapsed, 3),
                    "recovery_window_seconds": recovery_window,
                    "action": "consume-ts-validated-payload-in-current-recorder",
                    "same_worker_session": True,
                    "same_http_client": True,
                    "same_mp4_output": True,
                    "manifest_watcher_restart": False,
                    "source_pts_dts_mutated": False,
                    "ffmpeg_fallback": False,
                })
                self.log(
                    "HLS_DEMUX_INVALID_TS_FORWARD_RESUME_VALIDATED",
                    f"rejected_sequence={rejected_sequence}; resume_sequence={candidate_sequence}; "
                    f"missing_from={gap.gap_start_sequence}; missing_through={gap.gap_end_sequence}; "
                    f"latest_sequence={latest_sequence}; bytes={len(payload)}; "
                    f"video_pid={candidate_probe.video_pid}; audio_pid={candidate_probe.audio_pid}; "
                    f"audio_sample_rate={candidate_probe.sample_rate}; "
                    f"audio_samples={candidate_probe.audio_samples}; "
                    f"audio_missing={candidate_probe.audio_samples <= 0}; "
                    f"source_pts={candidate_probe.video_pts}; source_dts={candidate_probe.video_dts}; "
                    f"same_source_identity=True; candidate_fully_inspected=True; "
                    f"recovery_elapsed_s={elapsed:.2f}; same_worker=True; same_mp4_output=True; "
                    "worker_restart=False; second_network_fetch=False; "
                    "silent_skip=False; timestamp_mutation=False; reencode=False",
                )
                return gap

            elapsed = max(0.0, time.monotonic() - recovery_started)
            self.log(
                "HLS_DEMUX_INVALID_TS_FORWARD_SCAN",
                f"rejected_sequence={rejected_sequence}; refresh={refresh_index}; "
                f"latest_sequence={latest_sequence}; candidates_checked={len(seen_candidates)}; "
                f"candidate_attempts={sum(candidate_attempts.values())}; "
                f"newer_manifest_candidates={len(candidates)}; elapsed_s={elapsed:.2f}; "
                f"recovery_window_s={recovery_window:.2f}; "
                "same_source_identity=True; only_inspected_candidate_may_resume=True; "
                "same_recorder=True; same_http_client=True; worker_restart=False",
            )
            remaining = max(0.0, recovery_deadline - time.monotonic())
            if remaining <= 0 or self.stop_event.wait(min(poll_interval, remaining)):
                break

        elapsed = max(0.0, time.monotonic() - recovery_started)
        self.log(
            "HLS_DEMUX_INVALID_TS_RECOVERY_WINDOW_EXHAUSTED",
            f"rejected_sequence={rejected_sequence}; refreshes={refresh_index}; "
            f"elapsed_s={elapsed:.2f}; recovery_window_s={recovery_window:.2f}; "
            f"validated_candidates={sum(candidate_attempts.values())}; "
            "same_worker_preserved_until_deadline=True; "
            "incomplete_output_preserved=True; no_ffmpeg_fallback=True",
        )
        return None

    def _inspect_segment_with_alignment_retry(
        self,
        segment: Segment,
        payload: bytes,
        playlist: MediaPlaylist,
        history: dict[int, Segment],
        *,
        download_ms: float,
        allow_discontinuity_indicator: bool = False,
    ) -> tuple[TsProbe, bytes, Segment, MediaPlaylist, float]:
        """Inspect one exact sequence; re-fetch only a packet-misaligned body.

        This is deliberately narrower than general TS recovery: only an input
        length that is not a multiple of 188 bytes (or is too short to contain
        eight TS packets) is eligible. Clock, continuity, codec and PES failures
        remain hard failures and are never hidden by retrying or changing sequence.
        """
        current_segment = segment
        current_playlist = playlist
        current_payload = bytes(payload)
        total_download_ms = float(download_ms)
        retries = 0

        while True:
            self.diagnostics.observe_segment(current_segment.sequence, current_payload)
            try:
                probe = self.inspector.inspect(
                    current_payload,
                    allow_discontinuity_indicator=allow_discontinuity_indicator,
                    allow_codec_config_change=True,
                    allow_segment_boundary_counter_reset=True,
                )
                boundary_resets = (getattr(self.inspector, "last_report", {}) or {}).get(
                    "segment_boundary_counter_resets", []
                )
                if not isinstance(boundary_resets, (list, tuple)):
                    boundary_resets = []
                boundary_resets = [item for item in boundary_resets if isinstance(item, dict)]
                if boundary_resets:
                    reset_summary = ",".join(
                        f"pid-{int(item.get('pid', 0)):04x}:{int(item.get('previous_cc', 0))}"
                        f"->{int(item.get('current_cc', 0))}"
                        for item in boundary_resets[:4]
                    )
                    self.log(
                        "HLS_DEMUX_SEGMENT_BOUNDARY_COUNTER_RESET_ACCEPTED",
                        f"sequence={current_segment.sequence}; resets={reset_summary}; "
                        "first_media_pid_packet_only=True; pes_start_required=True; "
                        "subsequent_packets_still_strict=True; source_pts_dts_mutated=False; "
                        "sequence_skip=False; reencode=False",
                    )
                if retries:
                    self.log(
                        "HLS_DEMUX_SEGMENT_TS_ALIGNMENT_RECOVERED",
                        f"sequence={current_segment.sequence}; retries={retries}; "
                        f"final_bytes={len(current_payload)}; "
                        f"packet_remainder={len(current_payload) % TS_PACKET_SIZE}; "
                        "same_sequence=True; skipped_segments=False",
                    )
                return probe, current_payload, current_segment, current_playlist, total_download_ms
            except Exception as exc:
                is_alignment_error = (
                    isinstance(exc, HlsEngineUnsupported)
                    and str(exc) == "invalid-ts-size-or-packet-alignment"
                )
                metrics = getattr(self.inspector, "last_report", {})
                metrics = dict(metrics) if isinstance(metrics, dict) else {}
                http_metadata = {}
                getter = getattr(getattr(self, "http_client", None), "get_last_response_metadata", None)
                if callable(getter):
                    try:
                        candidate_metadata = getter()
                        if isinstance(candidate_metadata, dict):
                            http_metadata = dict(candidate_metadata)
                    except Exception:
                        http_metadata = {}

                if (
                    is_alignment_error
                    and retries < HLS_TS_ALIGNMENT_RETRY_MAX_RETRIES
                    and not self.stop_event.is_set()
                ):
                    retry_number = retries + 1
                    remainder = len(current_payload) % TS_PACKET_SIZE
                    details = {
                        "validation_attempt": retries + 1,
                        "retry_number": retry_number,
                        "retry_limit": HLS_TS_ALIGNMENT_RETRY_MAX_RETRIES,
                        "input_bytes": len(current_payload),
                        "packet_size": TS_PACKET_SIZE,
                        "packet_alignment_remainder": remainder,
                        "same_sequence": True,
                        "request_uri_sha256": hashlib.sha256(
                            current_segment.uri.encode("utf-8", "replace")
                        ).hexdigest(),
                        "http_response": http_metadata,
                    }
                    self.diagnostics.record_anomaly(
                        current_segment.sequence, current_payload,
                        reason="source-ts-invalid-size-or-packet-alignment-retry",
                        metrics=metrics,
                        phase="source-ts-alignment-retry",
                        details=details,
                    )
                    delay = HLS_TS_ALIGNMENT_RETRY_BASE_SECONDS * retry_number
                    self.log(
                        "HLS_DEMUX_SEGMENT_TS_ALIGNMENT_RETRY",
                        f"sequence={current_segment.sequence}; retry={retry_number}/"
                        f"{HLS_TS_ALIGNMENT_RETRY_MAX_RETRIES}; input_bytes={len(current_payload)}; "
                        f"packet_remainder={remainder}; delay_s={delay:.2f}; "
                        "same_uri=True; same_sequence=True; cache_bypass=True; sequence_skip=False",
                    )
                    if self.stop_event.wait(delay):
                        raise HlsEngineFailure("stop-requested-during-ts-alignment-retry") from exc

                    retry_started = time.perf_counter()
                    # Confirm the failed sequence is still present in a newly fetched
                    # current playlist before requesting any representation again.
                    try:
                        refreshed_playlist, _ = self._manifest(current_playlist.url)
                    except Exception as refresh_exc:
                        self.log(
                            "HLS_DEMUX_SEGMENT_TS_ALIGNMENT_RETRY_ABORTED",
                            f"sequence={current_segment.sequence}; reason=manifest-refresh-failed; "
                            f"error={type(refresh_exc).__name__}; no-sequence-skip=True",
                        )
                        # Do not unwind the active Recorder because one Manifest
                        # refresh failed while confirming a corrupt TS response. Exhaust
                        # the short same-sequence retry slot and continue into the shared
                        # bounded forward-publication recovery below.
                        retries = HLS_TS_ALIGNMENT_RETRY_MAX_RETRIES
                        continue
                    current_candidate = next(
                        (item for item in refreshed_playlist.segments
                         if int(item.sequence) == int(current_segment.sequence)),
                        None,
                    )
                    if current_candidate is None:
                        current_sequences = [
                            int(item.sequence) for item in refreshed_playlist.segments
                        ]
                        latest = max(
                            [max(history, default=current_segment.sequence - 1)]
                            + current_sequences
                        )
                        self.log(
                            "HLS_DEMUX_SEGMENT_TS_ALIGNMENT_RETRY_ABORTED",
                            f"sequence={current_segment.sequence}; reason=exact-sequence-not-currently-advertised; "
                            f"current_first={min(current_sequences) if current_sequences else None}; "
                            f"current_last={max(current_sequences) if current_sequences else None}; "
                            "no-sequence-skip=True",
                        )
                        # The live window rolled while this TS was being published.
                        # Do not inspect the same failed payload again: enter the bounded
                        # forward probe now and validate the next advertised TS in an
                        # isolated inspector before it is handed back to this Recorder.
                        forward_gap = self._probe_forward_resume_after_invalid_ts_segment(
                            current_segment, refreshed_playlist, history,
                        )
                        if forward_gap is not None:
                            raise forward_gap from exc
                        current_sequences = [
                            int(item.sequence) for item in refreshed_playlist.segments
                        ]
                        latest = max(
                            [max(history, default=current_segment.sequence - 1)]
                            + current_sequences
                        )
                        raise HlsEngineSequenceGap(
                            current_segment.sequence,
                            latest,
                            unavailable_uri=current_segment.uri,
                            reason="invalid-ts-payload-exact-sequence-expired",
                        ) from exc
                    self._remember_playlist_segments(history, refreshed_playlist)
                    self._publish_manifest_to_watcher(refreshed_playlist)
                    previous_uri = current_segment.uri
                    current_segment = current_candidate
                    current_playlist = refreshed_playlist
                    if current_segment.uri != previous_uri:
                        self.log(
                            "HLS_DEMUX_SEGMENT_TS_ALIGNMENT_URI_REFRESHED",
                            f"sequence={current_segment.sequence}; previous_uri_changed=True; "
                            "same_sequence=True; current_manifest_advertised=True",
                        )
                    try:
                        retry_payload, _final_url = self._request(
                            current_segment.uri,
                            limit=MAX_SEGMENT_BYTES,
                            resource_kind="segment",
                            force_fresh_connection=True,
                        )
                    except HTTPError as http_exc:
                        status = int(getattr(http_exc, "code", 0) or 0)
                        if status not in (401, 403, 404, 410):
                            raise
                        current_segment, current_playlist = self._recover_missing_segment(
                            current_segment.sequence,
                            current_playlist,
                            history,
                            unavailable_uri=current_segment.uri,
                            unavailable_status=status,
                            allow_missing_tail=status in (404, 410),
                        )
                        if current_segment is None:
                            latest = max(history, default=segment.sequence)
                            raise HlsEngineSequenceGap(
                                segment.sequence,
                                latest,
                                unavailable_uri=segment.uri,
                                reason=f"segment-expired-during-ts-alignment-retry-http-{status}",
                            ) from http_exc
                        if int(current_segment.sequence) > int(segment.sequence):
                            # _recover_missing_segment already downloaded and validated
                            # the first later TS payload. Bubble only its explicit
                            # boundary; run() consumes the cached bytes in this Recorder.
                            latest = max(history, default=int(current_segment.sequence))
                            raise HlsEngineSequenceGap(
                                int(segment.sequence),
                                latest,
                                unavailable_uri=segment.uri,
                                reason=f"segment-expired-during-ts-alignment-retry-http-{status}",
                                resume_sequence=int(current_segment.sequence),
                            ) from http_exc
                        cached_retry = getattr(self, "_gap_resume_payload", None)
                        if (
                            isinstance(cached_retry, dict)
                            and int(cached_retry.get("sequence", -1)) == int(current_segment.sequence)
                        ):
                            if str(cached_retry.get("uri") or "") != str(current_segment.uri):
                                raise HlsEngineFailure(
                                    "alignment-retry-cached-payload-sequence-uri-mismatch"
                                ) from http_exc
                            active_manifest_url = str(current_playlist.url or self.manifest_url)
                            expected_manifest_url = str(cached_retry.get("manifest_url") or "")
                            if expected_manifest_url:
                                expected_parts = urlsplit(expected_manifest_url)
                                active_parts = urlsplit(active_manifest_url)
                                same_manifest_identity = (
                                    expected_parts.scheme.lower(), expected_parts.netloc.lower(),
                                    expected_parts.path,
                                ) == (
                                    active_parts.scheme.lower(), active_parts.netloc.lower(),
                                    active_parts.path,
                                )
                            else:
                                expected_manifest_sha256 = str(
                                    cached_retry.get("manifest_url_sha256") or ""
                                )
                                active_manifest_sha256 = hashlib.sha256(
                                    active_manifest_url.encode("utf-8", "replace")
                                ).hexdigest()
                                same_manifest_identity = bool(
                                    not expected_manifest_sha256
                                    or expected_manifest_sha256 == active_manifest_sha256
                                )
                            if not same_manifest_identity:
                                raise HlsEngineFailure(
                                    "alignment-retry-cached-payload-manifest-identity-mismatch"
                                ) from http_exc
                            retry_payload = bytes(cached_retry.get("payload") or b"")
                            if not retry_payload:
                                raise HlsEngineFailure(
                                    "alignment-retry-cached-payload-is-empty"
                                ) from http_exc
                            self._gap_resume_payload = None
                            self.log(
                                "HLS_DEMUX_GAP_RESUME_PAYLOAD_CONSUMED",
                                f"sequence={int(current_segment.sequence)}; bytes={len(retry_payload)}; "
                                "manifest_identity_checked=True; segment_uri_checked=True; "
                                "second_network_fetch=False; same_recorder=True; "
                                "gap_source=alignment-retry-same-sequence-uri-refresh",
                            )
                        else:
                            retry_payload, _final_url = self._request(
                                current_segment.uri,
                                limit=MAX_SEGMENT_BYTES,
                                resource_kind="segment",
                                force_fresh_connection=True,
                            )
                    total_download_ms += (time.perf_counter() - retry_started) * 1000
                    current_payload = bytes(retry_payload)
                    retries = retry_number
                    continue

                details = {
                    "input_bytes": len(current_payload),
                    "packet_size": TS_PACKET_SIZE,
                    "packet_alignment_remainder": len(current_payload) % TS_PACKET_SIZE,
                    "alignment_retries": retries,
                    "alignment_retry_limit": HLS_TS_ALIGNMENT_RETRY_MAX_RETRIES,
                    "http_response": http_metadata,
                }
                self.diagnostics.record_anomaly(
                    current_segment.sequence,
                    current_payload,
                    reason=f"source-ts-inspection-rejected:{type(exc).__name__}:{str(exc)[:200]}",
                    metrics=metrics,
                    phase="source-ts-rejected",
                    details=details,
                )
                if is_alignment_error and not self.stop_event.is_set():
                    forward_gap = self._probe_forward_resume_after_invalid_ts_segment(
                        current_segment, current_playlist, history,
                    )
                    if forward_gap is not None:
                        raise forward_gap from exc

                raise HlsEngineSegmentRejected(
                    current_segment.sequence,
                    f"{type(exc).__name__}:{str(exc)[:160]}",
                ) from exc

    def _segment_has_safe_output_epoch_start(self, probe: TsProbe) -> bool:
        """Require a first-VCL IDR with SPS and PPS actually present in this TS segment."""
        report = getattr(self.inspector, "last_report", {}) or {}
        nal_counts = report.get("nal_counts") if isinstance(report, dict) else None
        if not isinstance(nal_counts, dict):
            return False

        def count_nal(nal_type: int) -> int:
            return int(nal_counts.get(str(nal_type), nal_counts.get(nal_type, 0)) or 0)

        return bool(
            probe.first_video_vcl_is_idr
            and count_nal(7) > 0
            and count_nal(8) > 0
        )

    def _queue_pending_epoch_segment(
        self,
        segment: Segment,
        payload: bytes,
        probe: TsProbe,
        download_ms: float,
        *,
        reason: str = "",
    ) -> tuple[int, int]:
        """Persist exact TS input until a decoder-safe IDR can start the next output Epoch."""
        if not self._pending_codec_reasons:
            initial_reasons = tuple(probe.codec_config_change_reasons or ())
            self._pending_codec_reasons = initial_reasons or ((str(reason),) if reason else ())
        elif reason and reason not in self._pending_codec_reasons:
            self._pending_codec_reasons = tuple(self._pending_codec_reasons) + (str(reason),)

        self._pending_codec_segments.append((
            segment, bytes(payload), probe, float(download_ms),
            dict(self.inspector.last_report or {}),
        ))
        self._pending_codec_bytes += len(payload)
        self.sequence_cursor = int(segment.sequence)
        self.last_segment_duration = float(segment.duration)
        evidence_path = self.diagnostics.record_codec_epoch_pending_segment(
            segment.sequence,
            payload,
            reasons=self._pending_codec_reasons,
            first_video_vcl_is_idr=probe.first_video_vcl_is_idr,
        )
        if not evidence_path:
            self.log(
                "HLS_DEMUX_OUTPUT_EPOCH_SOURCE_TS_PRESERVE_FAILED",
                f"sequence={segment.sequence}; bytes={len(payload)}; "
                "action=stop-incomplete-without-dropping-source-payload",
            )
            raise HlsEngineStreamIncomplete(
                f"output-epoch-source-ts-evidence-write-failed-at-sequence-{segment.sequence}"
            )
        pending_count = len(self._pending_codec_segments)
        pending_bytes = int(self._pending_codec_bytes)
        if pending_count > 12 or pending_bytes > 64 * 1024 * 1024:
            self.log(
                "HLS_DEMUX_OUTPUT_EPOCH_WAIT_LIMIT_REACHED",
                f"sequence={segment.sequence}; pending_segments={pending_count}; "
                f"pending_bytes={pending_bytes}; "
                "all_buffered_ts_payloads_preserved_as_evidence=True; "
                "action=stop-incomplete-without-worker-rotation",
            )
            raise HlsEngineStreamIncomplete(
                f"output-epoch-idr-not-found-within-buffer-limit-at-sequence-{segment.sequence}"
            )
        return pending_count, pending_bytes

    def _validate_segment_timeline(self, probe: TsProbe, segment: Segment) -> None:
        """Compare observed source clocks without estimating missing media duration."""
        if probe.video_pts is None or probe.video_dts is None:
            raise HlsEngineUnsupported("segment-missing-video-pts-or-dts")
        if probe.video_pid is None or probe.audio_pid is None:
            raise HlsEngineUnsupported("segment-missing-muxed-video-or-audio-pid")

        tolerance = TS_CLOCK * Fraction(1, 5)
        audio_forward_gap = False
        video_forward_gap = False

        if probe.audio_samples <= 0:
            if not self.initialized:
                raise HlsEngineUnsupported("segment-has-no-complete-adts-aac-frames")
            self.audio_gap_pending = True
            self.source_audio_missing_sequences.add(int(segment.sequence))
            self.log(
                "HLS_DEMUX_SOURCE_AUDIO_GAP_PRESERVED",
                f"sequence={segment.sequence}; audio_samples=0; video_pts_dts_present=True; "
                "audio_clock_advanced=False; extinf_used_as_audio_duration=False; "
                "synthetic_audio=False; timestamp_mutation=False",
            )
        elif probe.sample_rate <= 0:
            raise HlsEngineUnsupported("segment-aac-sample-rate-unavailable")
        elif probe.audio_pts is None:
            self.audio_gap_pending = True
            self.source_audio_clock_unknown_sequences.add(int(segment.sequence))
            self.log(
                "HLS_DEMUX_SOURCE_AUDIO_CLOCK_UNAVAILABLE",
                f"sequence={segment.sequence}; audio_samples={probe.audio_samples}; "
                "observed_audio_duration_not_advanced=True; "
                "timestamp_mutation=False",
            )
        else:
            if self.last_audio_pts is not None and self.last_audio_duration is not None:
                delta = (probe.audio_pts - self.last_audio_pts) % TS_WRAP
                if delta > TS_WRAP // 2:
                    raise HlsEngineUnsupported("aac-segment-boundary-backward-or-reset")
                residual = Fraction(delta, 1) - self.last_audio_duration
                if residual > tolerance:
                    audio_forward_gap = True
                    self.source_audio_forward_gap_sequences.add(int(segment.sequence))
                    self.log(
                        "HLS_DEMUX_SOURCE_TIMELINE_GAP_PRESERVED",
                        f"sequence={segment.sequence}; track=aac; "
                        f"gap_ms={float(residual * 1000 / TS_CLOCK):.3f}; "
                        f"after_observed_audio_gap={bool(self.audio_gap_pending)}; "
                        "timestamp_mutation=False; sequence_skip=False",
                    )
                elif residual < -tolerance:
                    raise HlsEngineUnsupported("aac-segment-boundary-overlap-over-200ms")
            audio_forward_gap = audio_forward_gap or bool(self.audio_gap_pending)
            self.last_audio_pts = probe.audio_pts
            self.last_audio_duration = Fraction(probe.audio_samples * TS_CLOCK, probe.sample_rate)
            self.audio_gap_pending = False

        if self.last_video_dts is not None and self.last_segment_duration is not None:
            video_delta = (probe.video_dts - self.last_video_dts) % TS_WRAP
            if video_delta > TS_WRAP // 2:
                raise HlsEngineUnsupported("h264-dts-segment-boundary-backward-or-reset")
            expected_video_delta = Fraction(str(self.last_segment_duration)) * TS_CLOCK
            residual = Fraction(video_delta, 1) - expected_video_delta
            if residual > tolerance:
                video_forward_gap = True
                self.source_video_forward_gap_sequences.add(int(segment.sequence))
                self.log(
                    "HLS_DEMUX_SOURCE_TIMELINE_GAP_PRESERVED",
                    f"sequence={segment.sequence}; track=h264-dts; "
                    f"gap_ms={float(residual * 1000 / TS_CLOCK):.3f}; "
                    "timestamp_mutation=False; sequence_skip=False",
                )
            elif residual < -tolerance:
                raise HlsEngineUnsupported("h264-dts-segment-boundary-overlap-over-200ms")
        self.last_video_dts = probe.video_dts

        if probe.audio_samples > 0 and probe.audio_pts is not None:
            offset = ((probe.video_pts - probe.audio_pts + TS_WRAP // 2) % TS_WRAP) - TS_WRAP // 2
            if self.last_av_offset is not None and abs(offset - self.last_av_offset) > tolerance:
                shift_ms = float(Fraction(offset - self.last_av_offset, 1) * 1000 / TS_CLOCK)
                self.source_av_offset_shift_sequences.add(int(segment.sequence))
                self.log(
                    "HLS_DEMUX_SOURCE_AV_OFFSET_SHIFT_PRESERVED",
                    f"sequence={segment.sequence}; shift_ms={shift_ms:.3f}; "
                    f"audio_gap={audio_forward_gap}; video_gap={video_forward_gap}; "
                    "source_pts_dts_preserved=True; automatic_resync=False; "
                    "audio_offset_recovery_grace=False; timestamp_mutation=False",
                )
            self.last_av_offset = offset

    @staticmethod
    def _remember_playlist_segments(history: dict[int, Segment], playlist: MediaPlaylist) -> None:
        """Map playlist epochs only when overlap, DSQ, or exact sequence adjacency proves identity."""
        incoming = tuple(playlist.segments)
        if not incoming:
            raise HlsEngineStreamIncomplete("manifest-epoch-map-empty-playlist")

        overlaps = [
            (item, history.get(int(item.sequence)))
            for item in incoming
            if int(item.sequence) in history
        ]
        epoch_offset = 0
        if playlist.discontinuity_sequence is None:
            if overlaps:
                offsets = {
                    int(previous.discontinuity_sequence) - int(item.discontinuity_sequence)
                    for item, previous in overlaps
                }
                if len(offsets) != 1:
                    raise HlsEngineStreamIncomplete(
                        "manifest-epoch-map-overlap-conflict"
                    )
                epoch_offset = next(iter(offsets))
            elif history:
                high_sequence = max(int(value) for value in history)
                first_sequence = int(incoming[0].sequence)
                if first_sequence != high_sequence + 1:
                    raise HlsEngineStreamIncomplete(
                        "manifest-epoch-map-unanchored-window-without-overlap"
                    )
                # When the first visible segment is preceded by an explicit
                # discontinuity marker, it belongs to the next source epoch even
                # though the marker is at the beginning of this sliding window.
                first_epoch = int(history[high_sequence].discontinuity_sequence)
                if int(incoming[0].discontinuity_sequence) > 0:
                    first_epoch += 1
                epoch_offset = first_epoch - int(incoming[0].discontinuity_sequence)
            # With no prior history, the first observed playlist establishes the
            # local epoch origin. Subsequent playlists must prove their mapping.
        else:
            # EXT-X-DISCONTINUITY-SEQUENCE is an absolute epoch anchor. Verify any
            # surviving overlap instead of allowing it to be silently rewritten.
            epoch_offset = 0

        prior_high_sequence = max((int(value) for value in history), default=None)
        prior_high_epoch = (
            int(history[prior_high_sequence].discontinuity_sequence)
            if prior_high_sequence is not None else None
        )
        for item in incoming:
            sequence = int(item.sequence)
            previous = history.get(sequence)
            epoch = int(item.discontinuity_sequence) + epoch_offset
            if previous is not None:
                if epoch != int(previous.discontinuity_sequence):
                    raise HlsEngineStreamIncomplete(
                        f"manifest-epoch-map-immutable-sequence-conflict-{sequence}"
                    )
                explicit = bool(previous.discontinuity_before)
            else:
                explicit = bool(item.discontinuity_before)
                if prior_high_sequence is not None and sequence > prior_high_sequence:
                    if prior_high_epoch is not None and epoch < prior_high_epoch:
                        raise HlsEngineStreamIncomplete(
                            f"manifest-epoch-map-regression-at-sequence-{sequence}"
                        )
            history[sequence] = Segment(
                item.sequence, item.uri, item.duration, explicit, epoch,
                item.program_date_time, item.key_state,
            )

        complete_playlist = bool(playlist.endlist or playlist.playlist_type == "VOD")
        if not complete_playlist and len(history) > HLS_GAP_HISTORY_SEGMENTS:
            for sequence in sorted(history)[:len(history) - HLS_GAP_HISTORY_SEGMENTS]:
                history.pop(sequence, None)

    def _reset_network_recovery(self, phase: str | None = None) -> None:
        state = getattr(self, "_network_recovery_state", None)
        if state is None:
            state = {}
            self._network_recovery_state = state
        if phase is None:
            state.clear()
        else:
            state.pop(phase, None)

    def _wait_for_network_recovery(self, error: HlsEngineNetworkError, *, phase: str) -> bool:
        now = time.monotonic()
        state = getattr(self, "_network_recovery_state", None)
        if state is None:
            state = {}
            self._network_recovery_state = state
        phase_state = state.get(phase)
        if phase_state is None:
            phase_state = {"started": now, "attempts": 0}
            state[phase] = phase_state
        phase_state["attempts"] = int(phase_state["attempts"]) + 1
        attempts = int(phase_state["attempts"])
        elapsed = now - float(phase_state["started"])
        if (
            elapsed >= HLS_SESSION_RECOVERY_WINDOW_SECONDS
            or attempts > HLS_SESSION_RECOVERY_MAX_ATTEMPTS
        ):
            if phase == "segment-download":
                expected_sequence = int(getattr(self, "last_sequence", 0) or 0) + 1
                watch_state = getattr(self, "_manifest_watch_state", None) or {}
                watch_history = watch_state.get("history", {}) or {}
                latest_sequence = max([expected_sequence, *watch_history.keys()])
                raise HlsEngineSequenceGap(
                    expected_sequence, latest_sequence,
                    reason=f"segment-network-recovery-exhausted-{attempts}-attempts",
                ) from error
            raise HlsEngineStreamIncomplete(
                f"network-session-recovery-exhausted-phase-{phase}-"
                f"attempts-{attempts}-elapsed-{int(elapsed)}s"
            ) from error
        base = min(0.75 * (2 ** (attempts - 1)), 12.0)
        delay = base * random.uniform(0.85, 1.15)
        self.diagnostics.write_event("network-session-recovery-wait", {
            "phase": phase,
            "attempt": attempts,
            "elapsed_seconds": round(elapsed, 2),
            "backoff_seconds": round(delay, 3),
            "last_sequence": self.last_sequence,
            "same_worker_session": bool(self.process and self.process.poll() is None),
            "same_output_handle": not bool(getattr(self.output_handle, "closed", False)),
        })
        self.log(
            "HLS_DEMUX_NETWORK_RECOVERY_WAIT",
            f"phase={phase}; attempt={attempts}; "
            f"backoff_s={delay:.2f}; last_sequence={self.last_sequence}; "
            "action=keep-existing-hls-worker-and-output",
        )
        return not self.stop_event.wait(delay)

    def _start_manifest_watcher(self, playlist: MediaPlaylist, first_segment: Segment) -> None:
        """Keep a rolling URI history while a segment request or remux handoff is busy."""
        if getattr(self, "_manifest_watch_thread", None) is not None:
            return
        interval = max(
            HLS_MANIFEST_WATCH_MIN_INTERVAL_SECONDS,
            min(HLS_MANIFEST_WATCH_MAX_INTERVAL_SECONDS, playlist.target_duration * 0.4),
        )
        state = {
            "lock": threading.RLock(),
            "stop": threading.Event(),
            "history": {int(first_segment.sequence): first_segment},
            "playlist": playlist,
            "interval": interval,
            "last_success": time.monotonic(),
        }
        self._manifest_watch_state = state

        def watch() -> None:
            delay = interval
            consecutive_errors = 0
            while not state["stop"].wait(delay):
                if self.stop_event.is_set():
                    break
                try:
                    with state["lock"]:
                        watch_url = str(state["playlist"].url)
                    refreshed, _ = self._manifest(watch_url)
                    if self.stop_event.is_set():
                        break
                    with state["lock"]:
                        before = max(state["history"], default=first_segment.sequence)
                        self._remember_playlist_segments(state["history"], refreshed)
                        state["playlist"] = refreshed
                        state["last_success"] = time.monotonic()
                        after = max(state["history"], default=before)
                    consecutive_errors = 0
                    delay = interval
                    if after - before >= 3:
                        self.log(
                            "HLS_DEMUX_MANIFEST_WATCH_CATCHUP",
                            f"previous_latest={before}; latest_sequence={after}; "
                            f"retained_segments={len(state['history'])}; "
                            "action=preserve_uri_history_during_segment_transfer",
                        )
                except Exception as exc:
                    if state["stop"].is_set() or self.stop_event.is_set():
                        break
                    consecutive_errors += 1
                    self.log(
                        "HLS_DEMUX_MANIFEST_WATCH_RETRY",
                        f"consecutive_errors={consecutive_errors}; "
                        f"retry_delay_s={min(3.0, max(interval, delay * 1.5)):.2f}; "
                        f"error={safe_hls_error_summary(exc, 180)}; "
                        "recording_worker_kept=True",
                    )
                    delay = min(3.0, max(interval, delay * 1.5))
            self.log(
                "HLS_DEMUX_MANIFEST_WATCH_STOPPED",
                f"last_success_age_s={max(0.0, time.monotonic() - state['last_success']):.1f}; "
                f"retained_segments={len(state['history'])}",
            )

        self._manifest_watch_thread = threading.Thread(
            target=watch,
            name="LSR-HLS-Manifest-Watch",
            daemon=True,
        )
        self._manifest_watch_thread.start()
        self.log(
            "HLS_DEMUX_MANIFEST_WATCH_STARTED",
            f"poll_interval_s={interval:.2f}; history_limit={HLS_GAP_HISTORY_SEGMENTS}; "
            "separate_from_segment_download=True; same_hls_session=True",
        )

    def _merge_manifest_watch_history(self, history: dict[int, Segment]) -> MediaPlaylist | None:
        state = getattr(self, "_manifest_watch_state", None)
        if not state:
            return None
        with state["lock"]:
            snapshot = tuple(state["history"].items())
            latest_playlist = state["playlist"]
        for sequence, segment in snapshot:
            history[int(sequence)] = segment
        complete_playlist = bool(
            latest_playlist.endlist or latest_playlist.playlist_type == "VOD"
        )
        if not complete_playlist and len(history) > HLS_GAP_HISTORY_SEGMENTS:
            for sequence in sorted(history)[:len(history) - HLS_GAP_HISTORY_SEGMENTS]:
                history.pop(sequence, None)
        return latest_playlist

    def _publish_manifest_to_watcher(self, playlist: MediaPlaylist) -> None:
        state = getattr(self, "_manifest_watch_state", None)
        if not state:
            return
        with state["lock"]:
            latest_before = max(state["history"], default=-1)
            self._remember_playlist_segments(state["history"], playlist)
            latest_after = max(state["history"], default=latest_before)
            if latest_after >= latest_before:
                state["playlist"] = playlist
                state["last_success"] = time.monotonic()

    def _stop_manifest_watcher(self) -> None:
        state = getattr(self, "_manifest_watch_state", None)
        if not state:
            return
        state["stop"].set()
        thread = getattr(self, "_manifest_watch_thread", None)
        if thread is not None and thread.is_alive():
            thread.join(timeout=4.0)
            if thread.is_alive():
                self.log(
                    "HLS_DEMUX_MANIFEST_WATCH_JOIN_TIMEOUT",
                    "join_timeout_s=4; HTTP pool remains open until caller cleanup",
                )
        self._manifest_watch_thread = None
        self._manifest_watch_state = None

    def _recover_missing_segment(
        self,
        expected_sequence: int,
        playlist: MediaPlaylist,
        history: dict[int, Segment],
        *,
        unavailable_uri: str = "",
        unavailable_status: int | None = None,
        allow_missing_tail: bool = False,
    ) -> tuple[Segment | None, MediaPlaylist]:
        """Recover only from a fresh manifest entry for the exact missing sequence.

        Historical URI entries are useful as a short-lived download cache and for
        diagnostics, but they do not prove that a sequence is still advertised by
        the current live playlist after an HTTP failure.
        """
        if self.stop_event.is_set():
            return None, playlist

        self._merge_manifest_watch_history(history)
        started_at = time.monotonic()
        recovery_window = _hls_sequence_gap_recovery_window_seconds(
            playlist.target_duration,
            endlist=bool(playlist.endlist),
            unavailable_status=unavailable_status,
        )
        # Extend only a missing tail that is still advertised in the current live
        # manifest. Internal gaps retain the established short publication window.
        if allow_missing_tail and int(unavailable_status or 0) == 404 and not playlist.endlist:
            recovery_window = HLS_MANIFEST_404_RECOVERY_WINDOW_SECONDS
        poll_interval = _hls_sequence_gap_manifest_poll_seconds(
            playlist.target_duration,
            endlist=bool(playlist.endlist),
            unavailable_status=unavailable_status,
        )
        recovery_deadline = started_at + recovery_window

        # The outer run loop calls this method again after each same-URI 404.
        # Persist the original Sequence/URI deadline. Live publication gaps remain
        # short; an advertised ENDLIST 404 gets one bounded five-minute window in
        # which the origin may publish a replacement URI for this exact Sequence.
        same_uri_retries = getattr(self, "_same_uri_404_retries", None)
        if not isinstance(same_uri_retries, dict):
            same_uri_retries = {}
            self._same_uri_404_retries = same_uri_retries
        if int(unavailable_status or 0) == 404 and unavailable_uri:
            prior_retry = same_uri_retries.get(int(expected_sequence), {})
            if (
                isinstance(prior_retry, dict)
                and str(prior_retry.get("uri") or "") == str(unavailable_uri)
                and prior_retry.get("recovery_deadline") is not None
            ):
                started_at = float(prior_retry.get("started_at") or started_at)
                recovery_deadline = float(prior_retry["recovery_deadline"])
                recovery_window = max(0.0, recovery_deadline - started_at)
            else:
                same_uri_retries[int(expected_sequence)] = {
                    "uri": str(unavailable_uri),
                    "count": 0,
                    "started_at": started_at,
                    "recovery_deadline": recovery_deadline,
                }
        latest_seen = max(history, default=expected_sequence - 1)
        self.diagnostics.write_event("sequence-gap-detected", {
            "expected_sequence": expected_sequence,
            "latest_sequence_seen": latest_seen,
            "manifest_host": urlsplit(playlist.url).hostname or "",
            "historical_uri_retained": expected_sequence in history,
            "currently_advertised": expected_sequence in {
                int(item.sequence) for item in playlist.segments
            },
            "same_worker_session": bool(self.process and self.process.poll() is None),
        })
        self.log(
            "HLS_DEMUX_SEQUENCE_GAP_RECOVERY_START",
            f"expected_sequence={expected_sequence}; latest_seen={latest_seen}; "
            f"historical_uri_retained={expected_sequence in history}; "
            "action=refresh-current-manifest-no-sequence-skip",
        )

        def continue_after_confirmed_gap(resume_sequence: int,
                                         current_playlist: MediaPlaylist,
                                         reason: str,
                                         refresh_attempts: int) -> tuple[Segment | None, MediaPlaylist]:
            """Validate/cache the first later TS segment and resume this live Recorder."""
            if not isinstance(getattr(self, "_gap_resume_payload", None), dict):
                self._gap_resume_payload = None
            if not isinstance(getattr(self, "sequence_gaps", None), list):
                self.sequence_gaps = []
            current_sequences = [int(item.sequence) for item in current_playlist.segments]
            current_first = min(current_sequences) if current_sequences else None
            current_last = max(current_sequences) if current_sequences else None
            resume_sequence = int(resume_sequence)
            if (
                self.stop_event.is_set()
                or (
                    current_playlist.endlist
                    and int(unavailable_status or 0) != 404
                )
                or resume_sequence <= int(expected_sequence)
                or resume_sequence not in current_sequences
            ):
                fail_closed(reason, current_playlist, None, refresh_attempts)
                return None, current_playlist

            manifest_url = str(current_playlist.url or self.manifest_url)
            manifest_identity = urlsplit(manifest_url)
            # The recorder may have been constructed with a master playlist URL.
            # Compare media-playlist identity with the prior media-playlist snapshot,
            # not the original master URL, otherwise valid variant Gaps fail closed.
            prior_media_manifest_url = str(
                getattr(playlist, "url", "") or getattr(self, "manifest_url", manifest_url) or manifest_url
            )
            active_identity = urlsplit(prior_media_manifest_url)
            if (
                manifest_identity.scheme.lower(), manifest_identity.netloc.lower(), manifest_identity.path
            ) != (
                active_identity.scheme.lower(), active_identity.netloc.lower(), active_identity.path
            ):
                fail_closed(
                    "gap-resume-manifest-source-identity-changed",
                    current_playlist, None, refresh_attempts,
                )
                return None, current_playlist

            accepted = None
            accepted_payload = None
            accepted_probe = None
            failures = []
            for candidate in [
                item for item in current_playlist.segments
                if int(item.sequence) >= resume_sequence
            ][:8]:
                if self.stop_event.is_set():
                    return None, current_playlist
                try:
                    payload, _final_url = self._request(
                        candidate.uri, limit=MAX_SEGMENT_BYTES, resource_kind="segment"
                    )
                    candidate_probe = MpegTsInspector().inspect(
                        payload,
                        allow_discontinuity_indicator=bool(candidate.discontinuity_before),
                        allow_codec_config_change=True,
                    )
                    if candidate_probe.video_pid is None or candidate_probe.audio_pid is None:
                        raise HlsEngineUnsupported("gap-resume-candidate-is-not-muxed-avc-aac")
                    accepted = candidate
                    accepted_payload = bytes(payload)
                    accepted_probe = candidate_probe
                    break
                except Exception as candidate_exc:
                    failures.append(
                        f"{int(candidate.sequence)}:{type(candidate_exc).__name__}:"
                        f"{safe_hls_error_summary(candidate_exc, 100)}"
                    )

            if accepted is None or accepted_payload is None or accepted_probe is None:
                fail_closed(
                    "no-ts-validated-segment-after-expired-gap:" + "|".join(failures)[:220],
                    current_playlist, None, refresh_attempts,
                )
                return None, current_playlist

            resume_sequence = int(accepted.sequence)
            gap_end = resume_sequence - 1
            gap = {
                "missing_from_sequence": int(expected_sequence),
                "missing_through_sequence": int(gap_end),
                "resume_sequence": int(resume_sequence),
                "reason": str(reason)[:180],
            }
            self.sequence_gaps.append(gap)
            if len(self.sequence_gaps) > 128:
                del self.sequence_gaps[:-128]
            getattr(self, "_same_uri_404_retries", {}).pop(int(expected_sequence), None)
            self._gap_resume_payload = {
                "sequence": resume_sequence,
                "uri": str(accepted.uri),
                "duration": float(accepted.duration),
                "discontinuity_before": bool(accepted.discontinuity_before),
                "discontinuity_sequence": int(accepted.discontinuity_sequence),
                "manifest_url": manifest_url,
                "manifest_url_sha256": hashlib.sha256(
                    manifest_url.encode("utf-8", "replace")
                ).hexdigest(),
                "payload": accepted_payload,
            }
            # Explicitly account for the missing range while leaving last_sequence
            # as the last TS sequence actually remuxed.
            self.sequence_cursor = resume_sequence - 1
            fields = {
                "expected_sequence": int(expected_sequence),
                "resume_sequence": resume_sequence,
                "missing_from_sequence": int(expected_sequence),
                "missing_through_sequence": gap_end,
                "latest_sequence_seen": max(latest_seen, current_last or expected_sequence),
                "refresh_attempts": refresh_attempts,
                "current_first_sequence": current_first,
                "current_last_sequence": current_last,
                "endlist": bool(current_playlist.endlist),
                "resume_payload_bytes": len(accepted_payload),
                "resume_probe": {
                    "video_pid": accepted_probe.video_pid,
                    "audio_pid": accepted_probe.audio_pid,
                    "sample_rate": accepted_probe.sample_rate,
                    "has_sps": accepted_probe.has_sps,
                    "has_pps": accepted_probe.has_pps,
                    "has_idr": accepted_probe.has_idr,
                },
                "action": "consume-ts-validated-payload-in-current-recorder",
                "same_worker_session": bool(self.process and self.process.poll() is None),
                "same_http_client": True,
                "manifest_watcher_restart": False,
                "source_pts_dts_mutated": False,
                "ffmpeg_fallback": False,
            }
            self.diagnostics.write_event("sequence-gap-continuation-authorized", fields)
            self.log(
                "HLS_DEMUX_GAP_CONTINUED_IN_SESSION",
                f"missing_from={expected_sequence}; missing_through={gap_end}; "
                f"resume_sequence={resume_sequence}; current_first={current_first}; "
                f"current_last={current_last}; refresh_attempts={refresh_attempts}; "
                f"validated_payload_bytes={len(accepted_payload)}; "
                "action=consume-cached-ts-in-current-recorder; "
                "same_http_client=True; manifest_watcher_restart=False; "
                "source_pts_dts_preserved=True; timestamp_mutation=False; "
                "reencode=False; ffmpeg_fallback=False",
            )
            return accepted, current_playlist

        def fail_closed(reason: str, current_playlist: MediaPlaylist,
                        current_candidate: Segment | None, refresh_attempts: int) -> None:
            current_sequences = [int(item.sequence) for item in current_playlist.segments]
            current_first = min(current_sequences) if current_sequences else None
            current_last = max(current_sequences) if current_sequences else None
            latest = max(latest_seen, current_last if current_last is not None else expected_sequence - 1)
            currently_advertised = current_candidate is not None
            self.diagnostics.write_event("sequence-gap-unrecoverable", {
                "expected_sequence": expected_sequence,
                "latest_sequence_seen": latest,
                "refresh_attempts": refresh_attempts,
                "currently_advertised": currently_advertised,
                "historical_uri_retained": expected_sequence in history,
                "current_media_sequence": int(current_playlist.media_sequence),
                "current_first_sequence": current_first,
                "current_last_sequence": current_last,
                "current_uri_changed": bool(
                    current_candidate and unavailable_uri and current_candidate.uri != unavailable_uri
                ),
                "unavailable_http_status": unavailable_status,
                "gap_recovery_elapsed_ms": round((time.monotonic() - started_at) * 1000),
                "action": "preserve-incomplete-output-no-sequence-skip",
            })
            self.log(
                "HLS_DEMUX_SEQUENCE_GAP_UNRECOVERABLE",
                f"expected_sequence={expected_sequence}; latest_seen={latest}; "
                f"currently_advertised={currently_advertised}; "
                f"historical_uri_retained={expected_sequence in history}; "
                f"current_first={current_first}; current_last={current_last}; "
                f"http_status={unavailable_status}; reason={reason}; silent_skip_forbidden=True",
            )
            getattr(self, "_same_uri_404_retries", {}).pop(int(expected_sequence), None)
            raise HlsEngineSequenceGap(expected_sequence, latest, unavailable_uri, reason=reason)

        # A finite VOD HTTP 403 may indicate an expired signed segment URL while
        # the media playlist itself remains available. Refresh exactly once, using
        # this recorder's existing HTTP client/context, and accept only a URI-only
        # rotation for the exact same sequence. LIVE and 404 paths remain unchanged.
        if (
            int(unavailable_status or 0) == 403
            and bool(playlist.endlist)
            and playlist.playlist_type == "VOD"
        ):
            attempts = getattr(self, "_vod_403_refresh_attempts", None)
            if not isinstance(attempts, dict):
                attempts = {}
                self._vod_403_refresh_attempts = attempts
            original_uri_hash = hashlib.sha256(
                str(unavailable_uri).encode("utf-8", "replace")
            ).hexdigest()
            previous_attempt = attempts.get(int(expected_sequence))
            if previous_attempt is not None:
                self.log(
                    "HLS_VOD_403_MANIFEST_REFRESH_BLOCKED",
                    f"sequence={expected_sequence}; http_status=403; "
                    f"original_uri_sha256={str(previous_attempt)[:16]}; "
                    "refresh_attempts_for_sequence=1; action=fail-closed",
                )
                self.diagnostics.write_event("vod-403-manifest-refresh", {
                    "sequence": int(expected_sequence),
                    "http_status": 403,
                    "refresh_attempts_for_sequence": 1,
                    "original_uri_sha256": str(previous_attempt),
                    "second_refresh_blocked": True,
                    "action": "fail-closed-no-second-manifest-request",
                })
                fail_closed(
                    "vod-403-manifest-refresh-already-used-for-sequence",
                    playlist, history.get(int(expected_sequence)), 1,
                )

            original_segment = next(
                (
                    item for item in playlist.segments
                    if int(item.sequence) == int(expected_sequence)
                ),
                None,
            )
            if original_segment is None or str(original_segment.uri) != str(unavailable_uri):
                fail_closed(
                    "vod-403-original-sequence-uri-not-present-in-current-playlist",
                    playlist, original_segment, 0,
                )

            # Mark before I/O: a failed/invalid refresh must not trigger another
            # attempt for this same sequence if the outer recorder loop is re-entered.
            attempts[int(expected_sequence)] = original_uri_hash
            old_manifest_hash = str(getattr(playlist, "source_sha256", "") or "")
            self.log(
                "HLS_VOD_403_MANIFEST_REFRESH_START",
                f"sequence={expected_sequence}; http_status=403; "
                f"manifest_sha256={old_manifest_hash or 'unavailable'}; "
                f"original_uri_sha256={original_uri_hash[:16]}; "
                "refresh_attempt=1/1; same_http_client=True; "
                "same_request_context=True; force_fresh_connection=True",
            )

            try:
                # playlist.url is the parsed media-playlist URL (not the original
                # master URL), so this is one manifest request rather than a
                # master-plus-variant pair.
                refreshed, _refreshed_text = self._manifest(
                    str(playlist.url), force_fresh=True,
                )
            except Exception as refresh_exc:
                if self.stop_event.is_set():
                    return None, playlist
                self.diagnostics.write_event("vod-403-manifest-refresh", {
                    "sequence": int(expected_sequence),
                    "http_status": 403,
                    "refresh_attempt": 1,
                    "old_manifest_sha256": old_manifest_hash,
                    "new_manifest_sha256": "",
                    "original_uri_sha256": original_uri_hash,
                    "uri_changed": False,
                    "validation_passed": False,
                    "refresh_error": safe_hls_error_summary(refresh_exc, 180),
                    "action": "fail-closed",
                })
                fail_closed(
                    "vod-403-manifest-refresh-failed:"
                    + safe_hls_error_summary(refresh_exc, 160),
                    playlist, original_segment, 1,
                )

            def manifest_identity(value: str) -> tuple[str, str, str]:
                parts = urlsplit(str(value or ""))
                return (
                    parts.scheme.lower(),
                    parts.netloc.lower(),
                    parts.path,
                )

            refreshed_by_sequence = {
                int(item.sequence): item for item in refreshed.segments
            }
            replacement = refreshed_by_sequence.get(int(expected_sequence))
            old_sequences = [int(item.sequence) for item in playlist.segments]
            new_sequences = [int(item.sequence) for item in refreshed.segments]
            same_manifest_identity = (
                manifest_identity(refreshed.url) == manifest_identity(playlist.url)
            )
            same_playlist_state = (
                old_sequences == new_sequences
                and int(refreshed.media_sequence) == int(playlist.media_sequence)
                and refreshed.endlist is True
                and refreshed.playlist_type == "VOD"
                and refreshed.version == playlist.version
                and refreshed.discontinuity_sequence == playlist.discontinuity_sequence
                and float(refreshed.target_duration) == float(playlist.target_duration)
                and refreshed.tag_state_sha256 == playlist.tag_state_sha256
            )
            segment_state_preserved = len(playlist.segments) == len(refreshed.segments)
            changed_uri_count = 0
            if segment_state_preserved:
                for old_segment, new_segment in zip(playlist.segments, refreshed.segments):
                    if (
                        int(old_segment.sequence) != int(new_segment.sequence)
                        or float(old_segment.duration) != float(new_segment.duration)
                        or bool(old_segment.discontinuity_before) != bool(new_segment.discontinuity_before)
                        or int(old_segment.discontinuity_sequence) != int(new_segment.discontinuity_sequence)
                        or old_segment.program_date_time != new_segment.program_date_time
                        or old_segment.key_state != new_segment.key_state
                    ):
                        segment_state_preserved = False
                        break
                    if old_segment.uri != new_segment.uri:
                        changed_uri_count += 1
                        if int(old_segment.sequence) != int(expected_sequence):
                            segment_state_preserved = False
                            break

            uri_changed = bool(
                replacement is not None
                and str(replacement.uri) != str(unavailable_uri)
            )
            validated = bool(
                same_manifest_identity
                and same_playlist_state
                and segment_state_preserved
                and changed_uri_count == 1
                and uri_changed
            )
            new_manifest_hash = str(getattr(refreshed, "source_sha256", "") or "")
            replacement_uri_hash = (
                hashlib.sha256(str(replacement.uri).encode("utf-8", "replace")).hexdigest()
                if replacement is not None else ""
            )
            self.diagnostics.write_event("vod-403-manifest-refresh", {
                "sequence": int(expected_sequence),
                "http_status": 403,
                "refresh_attempt": 1,
                "old_manifest_sha256": old_manifest_hash,
                "new_manifest_sha256": new_manifest_hash,
                "original_uri_sha256": original_uri_hash,
                "replacement_uri_sha256": replacement_uri_hash,
                "uri_changed": uri_changed,
                "changed_uri_count": changed_uri_count,
                "same_manifest_identity": same_manifest_identity,
                "same_sequence_list": old_sequences == new_sequences,
                "playlist_state_preserved": same_playlist_state,
                "segment_state_preserved": segment_state_preserved,
                "validation_passed": validated,
                "retry_scheduled": validated,
                "sequence_skip": False,
            })
            if not validated:
                self.log(
                    "HLS_VOD_403_MANIFEST_REFRESH_REJECTED",
                    f"sequence={expected_sequence}; old_manifest_sha256={old_manifest_hash or 'unavailable'}; "
                    f"new_manifest_sha256={new_manifest_hash or 'unavailable'}; "
                    f"uri_changed={uri_changed}; changed_uri_count={changed_uri_count}; "
                    f"same_manifest_identity={same_manifest_identity}; "
                    f"same_playlist_state={same_playlist_state}; "
                    f"segment_state_preserved={segment_state_preserved}; "
                    "retry_scheduled=False; sequence_skip=False",
                )
                fail_closed(
                    "vod-403-refreshed-playlist-did-not-prove-safe-exact-sequence-uri-rotation",
                    refreshed, replacement, 1,
                )

            # Refresh the exact-sequence history and watcher snapshot so stale
            # URI entries cannot overwrite this validated replacement.
            self._remember_playlist_segments(history, refreshed)
            self._publish_manifest_to_watcher(refreshed)
            self._force_fresh_sequence_once = int(expected_sequence)
            self._vod_403_pending_retry = {
                "sequence": int(expected_sequence),
                "uri_sha256": replacement_uri_hash,
            }
            self.log(
                "HLS_VOD_403_MANIFEST_REFRESH_ACCEPTED",
                f"sequence={expected_sequence}; old_manifest_sha256={old_manifest_hash or 'unavailable'}; "
                f"new_manifest_sha256={new_manifest_hash or 'unavailable'}; "
                f"uri_changed=True; retry_scheduled=True; retry_attempt=1; "
                "same_http_client=True; same_request_context=True; "
                "sequence_skip=False; source_timestamps_mutated=False",
            )
            return replacement, refreshed

        attempt = 0
        while not self.stop_event.is_set() and time.monotonic() < recovery_deadline:
            attempt += 1
            if attempt > 1:
                remaining = max(0.0, recovery_deadline - time.monotonic())
                if remaining <= 0 or self.stop_event.wait(min(poll_interval, remaining)):
                    return None, playlist
            try:
                force_fresh_manifest = int(unavailable_status or 0) == 404
                refreshed, _ = self._manifest(
                    playlist.url, force_fresh=force_fresh_manifest
                )
                if force_fresh_manifest:
                    self.log(
                        "HLS_DEMUX_SEQUENCE_GAP_UNCONDITIONAL_MANIFEST_REFRESH",
                        f"sequence={expected_sequence}; attempt={attempt}; "
                        f"source_uri_sha256={hashlib.sha256(str(unavailable_uri).encode('utf-8', 'replace')).hexdigest()[:16]}; "
                        "conditional_validators=False; force_fresh_connection=True; "
                        "cache_control_no_cache=True; same_sequence_required=True; "
                        "sequence_skip=False",
                    )
            except HlsEngineNetworkError as exc:
                if (
                    bool(playlist.endlist)
                    and int(unavailable_status or 0) == 404
                    and "304-after-unconditional-refresh" in str(exc)
                ):
                    # A fixed ENDLIST source cannot publish a later URI merely by
                    # waiting. Try the bounded same-manifest cache-bust and the
                    # owner-validated same-player refresh once, then fail closed.
                    self.log(
                        "HLS_DEMUX_SEQUENCE_GAP_ENDLIST_404_MANIFEST_304_NO_REUSE",
                        f"sequence={expected_sequence}; attempt={attempt}; "
                        "cached_manifest_body_reuse=False; live_uri_rotation_wait=False; "
                        "same_sequence_required=True; sequence_skip=False",
                    )
                    replacement_segment, replacement_playlist = (
                        self._try_same_player_resource_refresh(
                            int(expected_sequence),
                            str(unavailable_uri),
                            manifest_url=str(playlist.url or self.manifest_url),
                        )
                    )
                    if replacement_segment is not None and replacement_playlist is not None:
                        return replacement_segment, replacement_playlist
                    fail_closed(
                        "endlist-same-sequence-404-manifest-304-no-validated-same-player-resource",
                        playlist, history.get(int(expected_sequence)), attempt,
                    )
                    return None, playlist
                if not self._wait_for_network_recovery(exc, phase="sequence-gap-manifest"):
                    return None, playlist
                continue
            except HTTPError as exc:
                status = int(getattr(exc, "code", 0) or 0)
                if status in (404, 410):
                    elapsed = max(0.0, time.monotonic() - started_at)
                    self.log(
                        "HLS_DEMUX_GAP_MANIFEST_TRANSIENT_RETRY",
                        f"expected_sequence={expected_sequence}; http_status={status}; "
                        f"attempt={attempt}; elapsed_s={elapsed:.2f}; "
                        f"recovery_window_s={recovery_window:.2f}; "
                        "same_recorder=True; manifest_watcher_kept=True; finalization_deferred=True",
                    )
                    if time.monotonic() < recovery_deadline:
                        continue
                    fail_closed(
                        f"manifest-expired-after-recovery-window-{status}",
                        playlist, None, attempt,
                    )
                    return None, playlist
                raise
            except HlsEngineFailure:
                if self.stop_event.is_set():
                    return None, playlist
                raise

            playlist = refreshed
            self._reset_network_recovery("sequence-gap-manifest")
            self._remember_playlist_segments(history, refreshed)
            self._publish_manifest_to_watcher(refreshed)

            # Build this map from the fresh response only. Never select a historical URI.
            current_by_sequence = {int(item.sequence): item for item in refreshed.segments}
            candidate = current_by_sequence.get(int(expected_sequence))
            current_sequences = list(current_by_sequence)
            current_first = min(current_sequences) if current_sequences else None
            current_last = max(current_sequences) if current_sequences else None
            latest_seen = max(
                max(history, default=expected_sequence - 1),
                current_last if current_last is not None else expected_sequence - 1,
            )
            historical_uri_retained = expected_sequence in history

            self.diagnostics.write_event("sequence-gap-manifest-refreshed", {
                "expected_sequence": expected_sequence,
                "refresh_attempt": attempt,
                "currently_advertised": candidate is not None,
                "historical_uri_retained": historical_uri_retained,
                "current_media_sequence": int(refreshed.media_sequence),
                "current_first_sequence": current_first,
                "current_last_sequence": current_last,
                "current_uri_changed": bool(
                    candidate and unavailable_uri and candidate.uri != unavailable_uri
                ),
            })

            if candidate is not None:
                if unavailable_uri and candidate.uri != unavailable_uri:
                    retries = getattr(self, "_same_uri_404_retries", None)
                    if isinstance(retries, dict):
                        retries.pop(int(expected_sequence), None)
                    try:
                        refreshed_payload, _final_url = self._request(
                            candidate.uri, limit=MAX_SEGMENT_BYTES, resource_kind="segment"
                        )
                        refreshed_probe = MpegTsInspector().inspect(
                            refreshed_payload,
                            allow_discontinuity_indicator=bool(candidate.discontinuity_before),
                            allow_codec_config_change=True,
                        )
                        if refreshed_probe.video_pid is None or refreshed_probe.audio_pid is None:
                            raise HlsEngineUnsupported("rotated-uri-sequence-is-not-muxed-avc-aac")
                    except Exception as payload_exc:
                        fail_closed(
                            "rotated-uri-same-sequence-payload-invalid:"
                            + safe_hls_error_summary(payload_exc, 180),
                            playlist, candidate, attempt,
                        )
                    source_manifest_url = str(playlist.url or getattr(self, "manifest_url", ""))
                    self._gap_resume_payload = {
                        "sequence": int(candidate.sequence),
                        "uri": str(candidate.uri),
                        "duration": float(candidate.duration),
                        "discontinuity_before": bool(candidate.discontinuity_before),
                        "discontinuity_sequence": int(candidate.discontinuity_sequence),
                        "manifest_url": source_manifest_url,
                        "manifest_url_sha256": hashlib.sha256(
                            source_manifest_url.encode("utf-8", "replace")
                        ).hexdigest() if source_manifest_url else "",
                        "payload": bytes(refreshed_payload),
                    }
                    self.log(
                        "HLS_DEMUX_SEQUENCE_GAP_RECOVERED",
                        f"sequence={expected_sequence}; uri_source=current-manifest; "
                        f"current_uri_changed=True; validated_payload_bytes={len(refreshed_payload)}; "
                        "action=consume-refreshed-uri-payload-in-same-recorder; second_network_fetch=False",
                    )
                    self.diagnostics.write_event("sequence-gap-recovered", {
                        "expected_sequence": expected_sequence,
                        "refresh_attempt": attempt,
                        "uri_source": "current-manifest",
                        "current_uri_changed": True,
                        "resume_payload_bytes": len(refreshed_payload),
                        "same_worker_session": bool(self.process and self.process.poll() is None),
                        "second_network_fetch": False,
                    })
                    return candidate, playlist

                if unavailable_uri and candidate.uri == unavailable_uri:
                    if int(unavailable_status or 0) == 404:
                        retries = getattr(self, "_same_uri_404_retries", None)
                        if not isinstance(retries, dict):
                            retries = {}
                            self._same_uri_404_retries = retries
                        previous = retries.get(int(expected_sequence), {})
                        retry_count = (
                            int(previous.get("count", 0))
                            if isinstance(previous, dict) and previous.get("uri") == candidate.uri
                            else 0
                        )
                        if retry_count < HLS_SAME_URI_404_MAX_RETRIES:
                            retry_count += 1
                            retry_state = dict(previous) if isinstance(previous, dict) else {}
                            retry_state.update(uri=candidate.uri, count=retry_count)
                            retry_state.setdefault("started_at", started_at)
                            retry_state.setdefault("recovery_deadline", recovery_deadline)
                            retries[int(expected_sequence)] = retry_state
                            retry_delay = HLS_SAME_URI_404_RETRY_BASE_SECONDS
                            self.diagnostics.write_event("sequence-gap-same-uri-404-retry", {
                                "expected_sequence": expected_sequence,
                                "retry_count": retry_count,
                                "retry_limit": HLS_SAME_URI_404_MAX_RETRIES,
                                "retry_delay_seconds": round(retry_delay, 3),
                                "currently_advertised": True,
                                "historical_uri_retained": historical_uri_retained,
                                "gap_recovery_elapsed_ms": round((time.monotonic() - started_at) * 1000),
                                "action": "retry-same-uri-only-for-exact-current-sequence",
                                "fresh_tcp_connection_required": True,
                                "finalization_deferred": True,
                            })
                            self.log(
                                "HLS_DEMUX_SEQUENCE_GAP_SAME_URI_404_RETRY",
                                f"sequence={expected_sequence}; retry={retry_count}/"
                                f"{HLS_SAME_URI_404_MAX_RETRIES}; delay_s={retry_delay:.2f}; "
                                "currently_advertised=True; sequence_skip=False",
                            )
                            if self.stop_event.wait(retry_delay):
                                return None, playlist
                            self._force_fresh_sequence_once = int(expected_sequence)
                            return candidate, playlist

                    # A live manifest that still advertises the same Sequence/URI
                    # is not proof of end-of-stream. Keep the exact sequence pending and
                    # retry it on a fresh connection throughout the bounded recovery window.
                    if (
                        allow_missing_tail
                        and int(unavailable_status or 0) == 404
                        and not refreshed.endlist
                        and candidate.uri == unavailable_uri
                    ):
                        remaining = max(0.0, recovery_deadline - time.monotonic())
                        if remaining > 0:
                            retry_delay = min(HLS_SAME_URI_404_WAIT_RETRY_SECONDS, remaining)
                            self.diagnostics.write_event("sequence-gap-advertised-404-wait-retry", {
                                "expected_sequence": int(expected_sequence),
                                "currently_advertised": True,
                                "uri_unchanged": True,
                                "same_uri_retry_count": retry_count,
                                "retry_delay_seconds": round(retry_delay, 3),
                                "remaining_recovery_seconds": round(remaining, 3),
                                "sequence_skip": False,
                                "clean_tail_finalization": False,
                            })
                            self.log(
                                "HLS_DEMUX_SEQUENCE_GAP_ADVERTISED_404_WAIT_RETRY",
                                f"sequence={expected_sequence}; uri_unchanged=True; "
                                f"immediate_retries={retry_count}; wait_s={retry_delay:.2f}; "
                                f"remaining_s={remaining:.2f}; currently_advertised=True; "
                                "broadcast_end_confirmed=False; finalization_deferred=True",
                            )
                            if self.stop_event.wait(retry_delay):
                                return None, refreshed
                            self._force_fresh_sequence_once = int(expected_sequence)
                            return candidate, refreshed
                        fail_closed(
                            "advertised-live-sequence-404-recovery-window-expired",
                            refreshed, candidate, attempt,
                        )
                        return None, refreshed

                    # An ENDLIST playlist is a fixed worklist, not a live publication
                    # stream. After the bounded same-URI retries, perform one fresh
                    # manifest check and one owner-validated same-player resource search
                    # for this exact Sequence. Do not poll for a URI rotation that an
                    # ENDLIST playlist does not promise.
                    if (
                        int(unavailable_status or 0) == 404
                        and refreshed.endlist
                        and int(expected_sequence) in current_sequences
                        and candidate.uri == unavailable_uri
                    ):
                        replacement_segment, replacement_playlist = (
                            self._try_same_player_resource_refresh(
                                int(expected_sequence),
                                str(unavailable_uri),
                                manifest_url=str(refreshed.url or playlist.url or self.manifest_url),
                            )
                        )
                        if replacement_segment is not None and replacement_playlist is not None:
                            self._gap_resume_payload = dict(self._gap_resume_payload or {})
                            self.diagnostics.write_event(
                                "sequence-gap-recovered-from-same-player-resource", {
                                    "expected_sequence": int(expected_sequence),
                                    "resume_sequence": int(replacement_segment.sequence),
                                    "same_player_owner_revalidated": True,
                                    "same_worker_session": bool(self.process and self.process.poll() is None),
                                    "same_sequence_required": True,
                                    "sequence_skip": False,
                                    "second_network_fetch": False,
                                },
                            )
                            return replacement_segment, replacement_playlist

                        # A finite ENDLIST VOD is a fixed worklist. Once the exact
                        # Sequence has exhausted same-URI retries and the owner-validated
                        # same-player lookup also failed, continue only to a later Sequence
                        # that is present in this same ENDLIST and whose TS payload passes
                        # the native muxed AVC/AAC inspector. LIVE playlists never enter
                        # this branch.
                        later_vod_sequences = [
                            int(item.sequence) for item in refreshed.segments
                            if int(item.sequence) > int(expected_sequence)
                        ]
                        if later_vod_sequences:
                            return continue_after_confirmed_gap(
                                min(later_vod_sequences),
                                refreshed,
                                "endlist-vod-404-after-same-uri-and-same-player-retries",
                                attempt,
                            )
                        fail_closed(
                            "endlist-same-sequence-404-no-validated-same-player-resource-and-no-later-sequence",
                            refreshed, candidate, attempt,
                        )
                        return None, refreshed

                    # HTTP 410 means gone. 401/403 and other non-404 statuses
                    # do not justify retrying the same URI.
                    retry_map = getattr(self, "_same_uri_404_retries", {})
                    retry_item = retry_map.get(int(expected_sequence), {}) if isinstance(retry_map, dict) else {}
                    retry_count = int(retry_item.get("count", 0)) if isinstance(retry_item, dict) else 0
                    if (
                        allow_missing_tail and latest_seen <= expected_sequence
                        and not (
                            refreshed.endlist
                            and int(expected_sequence) in current_sequences
                        )
                        and int(unavailable_status or 0) in (404, 410)
                        and (
                            bool(refreshed.endlist)
                            or int(unavailable_status or 0) == 410
                            or retry_count >= HLS_SAME_URI_404_MAX_RETRIES
                            or time.monotonic() >= recovery_deadline
                        )
                    ):
                        retry_map = getattr(self, "_same_uri_404_retries", {})
                        retry_item = retry_map.get(int(expected_sequence), {}) if isinstance(retry_map, dict) else {}
                        retry_count = int(retry_item.get("count", 0)) if isinstance(retry_item, dict) else 0
                        self.diagnostics.write_event("sequence-tail-finalized-after-refresh", {
                            "expected_sequence": expected_sequence,
                            "latest_sequence_seen": latest_seen,
                            "refresh_attempts": attempt,
                            "currently_advertised": True,
                            "historical_uri_retained": historical_uri_retained,
                            "same_uri_retry_count": retry_count,
                            "action": "finalize-only-last-contiguous-output",
                        })
                        self.log(
                            "HLS_DEMUX_SOURCE_EXPIRED",
                            f"scope=segment-fetch; http_status={unavailable_status}; "
                            f"missing_sequence={expected_sequence}; latest_seen={latest_seen}; "
                            "same_uri_retry_exhausted_or_resource_gone=True; action=finalize-last-contiguous-output",
                        )
                        getattr(self, "_same_uri_404_retries", {}).pop(int(expected_sequence), None)
                        return None, playlist

                    missing_reason = f"same-uri-http-{unavailable_status or 'unknown'}-unavailable"
                    later_sequences = [
                        int(item.sequence) for item in refreshed.segments
                        if int(item.sequence) > int(expected_sequence)
                    ]
                    if (
                        int(unavailable_status or 0) in (404, 410)
                        and later_sequences
                        and not refreshed.endlist
                    ):
                        return continue_after_confirmed_gap(
                            min(later_sequences), refreshed, missing_reason, attempt,
                        )
                    fail_closed(missing_reason, playlist, candidate, attempt)

                return candidate, playlist

            # Exact sequence disappeared from the fresh window. An old URI is not a fallback.
            if current_first is not None and expected_sequence < current_first:
                if not refreshed.endlist:
                    return continue_after_confirmed_gap(
                        current_first, refreshed,
                        "exact-sequence-expired-from-current-manifest", attempt,
                    )
                fail_closed("exact-sequence-expired-from-current-manifest", playlist, None, attempt)
            if (
                current_first is not None and current_last is not None
                and current_first <= expected_sequence <= current_last
            ):
                fail_closed(
                    "exact-sequence-missing-inside-current-manifest-window",
                    playlist, None, attempt,
                )
            # Only a not-yet-published future sequence may be polled again.
            if refreshed.endlist:
                break

        if self.stop_event.is_set():
            return None, playlist
        if self.stop_event.is_set():
            return None, playlist
        current_sequences = [int(item.sequence) for item in playlist.segments]
        current_candidate = next(
            (item for item in playlist.segments if int(item.sequence) == int(expected_sequence)),
            None,
        )
        if (
            int(unavailable_status or 0) in (404, 410)
            and current_candidate is not None
            and current_candidate.uri == unavailable_uri
            and not playlist.endlist
        ):
            fail_closed(
                "advertised-live-sequence-unavailable-after-bounded-recovery-window",
                playlist, current_candidate, attempt,
            )
            return None, playlist
        if (
            int(unavailable_status or 0) in (404, 410)
            and not playlist.endlist
            and current_candidate is None
            and not any(value > int(expected_sequence) for value in current_sequences)
        ):
            fail_closed(
                "live-sequence-disappeared-without-validated-contiguous-successor",
                playlist, None, attempt,
            )
            return None, playlist
        current_sequences = [int(item.sequence) for item in playlist.segments]
        later_after_window = sorted(
            int(item.sequence) for item in playlist.segments
            if int(item.sequence) > int(expected_sequence)
        )
        if later_after_window and not playlist.endlist:
            return continue_after_confirmed_gap(
                later_after_window[0], playlist,
                "same-uri-recovery-window-expired-with-later-sequence", attempt,
            )
        if playlist.endlist and int(expected_sequence) in set(current_sequences):
            # An advertised ENDLIST/VOD sequence is not an end-of-stream marker.
            # If it remains unavailable after exact-URI retries, fail closed.
            fail_closed(
                "endlist-sequence-still-advertised-but-unavailable",
                playlist, history.get(int(expected_sequence)), attempt,
            )
            return None, playlist
        current_last = max(current_sequences) if current_sequences else None
        latest_seen = max(
            max(history, default=expected_sequence - 1),
            current_last if current_last is not None else expected_sequence - 1,
        )
        fail_closed(
            "current-manifest-publication-window-exhausted",
            playlist, None, attempt,
        )

    def run(self) -> dict:
        self.log(
            "HLS_DEMUX_PREFLIGHT_START",
            "format_gate=muxed-mpegts; video=h264; audio=aac-adts; aac_samples=1024; transport=persistent-urllib3-pool",
        )
        # Live manifests start at the newest visible segment; complete VOD
        # manifests are finite sources and are consumed from their first sequence.
        while not self.stop_event.is_set():
            try:
                playlist, _ = self._manifest(self.manifest_url)
                self._reset_network_recovery("initial-manifest")
                break
            except HlsEngineNetworkError as exc:
                if not self._wait_for_network_recovery(exc, phase="initial-manifest"):
                    return {"segments": 0, "initialized": False, "stopped": True}
            except Exception:
                if self.stop_event.is_set():
                    self.log("HLS_DEMUX_STOP_BEFORE_PREFLIGHT_COMPLETE", "stop_requested=True")
                    return {"segments": 0, "initialized": False, "stopped": True}
                raise
        if self.stop_event.is_set():
            return {"segments": 0, "initialized": False, "stopped": True}
        requested_start_sequence = getattr(self, "start_sequence", None)
        allow_forward_gap_resume = bool(getattr(self, "allow_forward_gap_resume", False))
        prefetched = getattr(self, "prefetched_segment", None)
        if prefetched is not None:
            # The preflight payload is already downloaded and TS-validated. It is
            # therefore the authoritative first segment even when the live
            # Manifest window rolls forward before this Worker starts.
            prefetched_sequence = int(prefetched.get("sequence", -1))
            prefetched_uri = str(prefetched.get("uri") or "")
            prefetched_payload = bytes(prefetched.get("payload") or b"")
            if not prefetched_uri or not prefetched_payload:
                raise HlsEngineFailure("prefetched-segment-missing-uri-or-payload")
            if (requested_start_sequence is not None
                    and prefetched_sequence != int(requested_start_sequence)):
                raise HlsEngineFailure(
                    "prefetched-segment-does-not-match-requested-start-sequence"
                )
            source_manifest_sha256 = str(prefetched.get("manifest_url_sha256") or "")
            active_manifest_sha256 = hashlib.sha256(
                str(self.manifest_url).encode("utf-8", "replace")
            ).hexdigest()
            if (source_manifest_sha256
                    and source_manifest_sha256 != active_manifest_sha256):
                raise HlsEngineFailure("prefetched-segment-source-manifest-identity-mismatch")
            current_segment = next(
                (item for item in playlist.segments
                 if int(item.sequence) == prefetched_sequence),
                None,
            )
            duration = float(
                prefetched.get("duration")
                or getattr(current_segment, "duration", 0.0)
                or playlist.target_duration
                or 0.0
            )
            if not math.isfinite(duration) or duration <= 0:
                raise HlsEngineFailure("prefetched-segment-duration-invalid")
            first = Segment(
                prefetched_sequence,
                prefetched_uri,
                duration,
                bool(prefetched.get(
                    "discontinuity_before",
                    getattr(current_segment, "discontinuity_before", False),
                )),
                int(prefetched.get(
                    "discontinuity_sequence",
                    getattr(current_segment, "discontinuity_sequence",
                            getattr(playlist, "discontinuity_sequence", 0)),
                ) or 0),
                getattr(current_segment, "program_date_time", None),
            )
            current_sequences = [int(item.sequence) for item in playlist.segments]
            if prefetched_sequence not in current_sequences:
                self.log(
                    "HLS_DEMUX_PREFETCHED_SEGMENT_OUTSIDE_CURRENT_WINDOW",
                    f"sequence={prefetched_sequence}; current_first="
                    f"{min(current_sequences) if current_sequences else 'none'}; "
                    f"current_last={max(current_sequences) if current_sequences else 'none'}; "
                    f"payload_bytes={len(prefetched_payload)}; "
                    "preflight_source_identity_preserved=True; "
                    "action=consume_cached_segment-before-current-window; network_refetch=False",
                )
            elif str(current_segment.uri) != prefetched_uri:
                self.log(
                    "HLS_DEMUX_PREFETCHED_SEGMENT_URI_ROTATED",
                    f"sequence={prefetched_sequence}; preflight_uri_sha256="
                    f"{hashlib.sha256(prefetched_uri.encode('utf-8', 'replace')).hexdigest()[:16]}; "
                    f"manifest_uri_sha256="
                    f"{hashlib.sha256(str(current_segment.uri).encode('utf-8', 'replace')).hexdigest()[:16]}; "
                    "action=consume-exact-preflight-payload; network_refetch=False",
                )
            self.log(
                "HLS_DEMUX_PREFETCHED_SEGMENT_READY",
                f"sequence={prefetched_sequence}; bytes={len(prefetched_payload)}; "
                f"manifest_window_contains_sequence={prefetched_sequence in current_sequences}; "
                "preflight_payload_authoritative=True; source_manifest_identity_checked=True; "
                "second_network_fetch=False",
            )
            # Normalize the payload once so the segment loop cannot silently fall
            # back to the now-expired URI for this exact source sequence.
            prefetched["sequence"] = prefetched_sequence
            prefetched["uri"] = prefetched_uri
            prefetched["payload"] = prefetched_payload
            self.prefetched_segment = prefetched
        else:
            first = select_initial_playlist_segment(
                playlist, requested_start_sequence,
                allow_forward_skip=allow_forward_gap_resume,
            )
        if (prefetched is None and allow_forward_gap_resume
                and requested_start_sequence is not None
                and int(first.sequence) > int(requested_start_sequence)):
            self.diagnostics.write_event("sequence-gap-resume-window-advanced", {
                "requested_sequence": int(requested_start_sequence),
                "resume_sequence": int(first.sequence),
                "missing_from_sequence": int(requested_start_sequence),
                "missing_through_sequence": int(first.sequence) - 1,
                "current_media_sequence": int(playlist.media_sequence),
                "current_last_sequence": int(playlist.segments[-1].sequence)
                    if playlist.segments else None,
                "source_identity_unchanged_required": True,
                "timestamp_mutation": False,
            })
            self.log(
                "HLS_DEMUX_SEQUENCE_GAP_RESUME_WINDOW_ADVANCED",
                f"requested_sequence={int(requested_start_sequence)}; "
                f"resume_sequence={int(first.sequence)}; "
                f"missing_from={int(requested_start_sequence)}; "
                f"missing_through={int(first.sequence) - 1}; "
                "same_source_identity_verified_by_controller=True; "
                "source_pts_dts_preserved=True; timestamp_mutation=False",
            )
        # The one-time forward allowance is consumed by the initial session boundary.
        self.allow_forward_gap_resume = False
        self.last_sequence = first.sequence - 1
        self.sequence_cursor = self.last_sequence
        active_discontinuity_sequence = int(first.discontinuity_sequence)
        # Starting a new recorder at the latest visible segment adopts its
        # current epoch; a marker before this first segment is not a split.
        history: dict[int, Segment] = {
            first.sequence: Segment(
                first.sequence, first.uri, first.duration, False,
                first.discontinuity_sequence,
                first.program_date_time,
            )
        }
        # A complete VOD playlist is immutable and finite. Retain every advertised
        # Sequence before the worker starts; the 256-entry rolling cap is live-only.
        self._remember_playlist_segments(history, playlist)
        self._start_worker()
        self.remux_worker_epoch_count = 1
        if not playlist.endlist:
            self._start_manifest_watcher(playlist, history[first.sequence])
        self.log(
            "HLS_DEMUX_WORKER_STARTED",
            f"playlist_host={urlsplit(playlist.url).hostname or ''}; "
            f"target_duration={playlist.target_duration}; transport=persistent-per-recording-pool",
        )
        next_poll = max(0.5, min(3.0, playlist.target_duration * 0.5))
        source_end_reason = ""
        preflight_started_at = time.monotonic()

        while not self.stop_event.is_set():
            if (not self.initialized and
                    time.monotonic() - preflight_started_at >= HLS_PREFLIGHT_RECOVERY_WINDOW_SECONDS):
                raise HlsEngineStreamIncomplete(
                    f"initial-av-segment-not-recovered-within-{int(HLS_PREFLIGHT_RECOVERY_WINDOW_SECONDS)}s"
                )
            try:
                if playlist.endlist or playlist.playlist_type == "VOD":
                    # ENDLIST is a finite worklist, not a signal to discard it or
                    # repeatedly revalidate it with conditional 304 requests.
                    current_playlist = playlist
                else:
                    current_playlist, _ = self._manifest(playlist.url)
                    self._reset_network_recovery("manifest-refresh")
            except HlsEngineNetworkError as exc:
                if not self._wait_for_network_recovery(exc, phase="manifest-refresh"):
                    break
                # Keep the previous playlist snapshot, worker, output handle and sequence.
                continue
            except HTTPError as exc:
                if self.stop_event.is_set():
                    self.log(
                        "HLS_DEMUX_STOP_DURING_MANIFEST_REQUEST",
                        f"last_sequence={self.last_sequence}",
                    )
                    break
                if (
                    exc.code in (404, 410) and self.initialized
                    and self.last_sequence is not None and self.last_sequence >= first.sequence
                ):
                    recovered_manifest = None
                    missing_status = int(exc.code)
                    manifest_recovery_started = time.monotonic()
                    retry_index = 0
                    while (
                        retry_index < HLS_MANIFEST_404_RECOVERY_MAX_ATTEMPTS
                        and time.monotonic() - manifest_recovery_started
                        < HLS_MANIFEST_404_RECOVERY_WINDOW_SECONDS
                        and not self.stop_event.is_set()
                    ):
                        retry_index += 1
                        retry_delay = min(
                            HLS_MANIFEST_404_RETRY_MAX_SECONDS,
                            HLS_MANIFEST_404_RETRY_BASE_SECONDS * (1.5 ** (retry_index - 1)),
                        )
                        self.log(
                            "HLS_DEMUX_MANIFEST_MISSING_CONFIRMATION",
                            f"http_status={missing_status}; retry={retry_index}/"
                            f"{HLS_MANIFEST_404_RECOVERY_MAX_ATTEMPTS}; "
                            f"delay_s={retry_delay:.1f}; last_sequence={self.last_sequence}; "
                            f"elapsed_s={time.monotonic() - manifest_recovery_started:.1f}; "
                            f"window_s={HLS_MANIFEST_404_RECOVERY_WINDOW_SECONDS:.0f}; "
                            "force_fresh_manifest=True; same_recorder=True; "
                            "same_http_client=True; final_stop_deferred=True",
                        )
                        if self.stop_event.wait(retry_delay):
                            break
                        try:
                            refreshed_manifest, _ = self._manifest(
                                playlist.url, force_fresh=True
                            )
                            self._reset_network_recovery("manifest-404-recovery")
                            if refreshed_manifest.endlist:
                                cursor = self.sequence_cursor if self.sequence_cursor is not None else self.last_sequence
                                if _playlist_endlist_reached(refreshed_manifest, cursor):
                                    source_end_reason = "manifest-endlist-confirmed-after-last-sequence"
                                    self.log(
                                        "HLS_DEMUX_ENDLIST_CONFIRMED_AFTER_MISSING_MANIFEST",
                                        f"http_status={missing_status}; retry={retry_index}; cursor={cursor}; "
                                        "last_advertised_sequence_consumed=True; broadcast_end_confirmed=True; "
                                        "final_stop=True",
                                    )
                                    break
                                if refreshed_manifest.segments:
                                    recovered_manifest = refreshed_manifest
                                    self.log(
                                        "HLS_DEMUX_ENDLIST_RECOVERY_CONTINUED",
                                        f"cursor={cursor}; "
                                        f"last_advertised_sequence={refreshed_manifest.segments[-1].sequence}; "
                                        "same_finite_playlist=True; final_stop=False",
                                    )
                                    break
                            elif refreshed_manifest.segments:
                                recovered_manifest = refreshed_manifest
                                break
                        except HTTPError as retry_exc:
                            missing_status = int(getattr(retry_exc, "code", missing_status) or missing_status)
                            if missing_status not in (404, 410):
                                raise
                        except HlsEngineNetworkError as retry_network_exc:
                            if not self._wait_for_network_recovery(
                                retry_network_exc, phase="manifest-404-confirmation"
                            ):
                                break
                        if self.stop_event.is_set():
                            break

                    if recovered_manifest is not None:
                        playlist = recovered_manifest
                        self._remember_playlist_segments(history, recovered_manifest)
                        self._publish_manifest_to_watcher(recovered_manifest)
                        self.log(
                            "HLS_DEMUX_MANIFEST_RECOVERED_AFTER_MISSING",
                            f"segments={len(recovered_manifest.segments)}; "
                            f"first_sequence={recovered_manifest.segments[0].sequence}; "
                            f"last_sequence={recovered_manifest.segments[-1].sequence}; "
                            "same_recorder=True; same_http_client=True; watcher_preserved=True",
                        )
                        continue
                    if self.stop_event.is_set():
                        break
                    if recovered_manifest is not None:
                        playlist = recovered_manifest
                        self._remember_playlist_segments(history, recovered_manifest)
                        self._publish_manifest_to_watcher(recovered_manifest)
                        self.log(
                            "HLS_DEMUX_MANIFEST_RECOVERED_AFTER_MISSING",
                            f"segments={len(recovered_manifest.segments)}; "
                            f"first_sequence={recovered_manifest.segments[0].sequence}; "
                            f"last_sequence={recovered_manifest.segments[-1].sequence}; "
                            "same_recorder=True; same_http_client=True; watcher_preserved=True",
                        )
                        continue
                    if not source_end_reason:
                        cursor = self.sequence_cursor if self.sequence_cursor is not None else self.last_sequence
                        if playlist.endlist and not _playlist_endlist_reached(playlist, cursor):
                            raise HlsEngineStreamIncomplete(
                                f"endlist-manifest-unavailable-before-last-sequence-{cursor}"
                            )
                        source_end_reason = (
                            f"manifest-http-{missing_status}-unavailable-after-"
                            f"{int(HLS_MANIFEST_404_RECOVERY_WINDOW_SECONDS)}s-not-broadcast-end"
                        )
                    self._manifest_unavailable_confirmed = True
                    self._broadcast_end_confirmed = (
                        source_end_reason == "manifest-endlist-confirmed-after-last-sequence"
                    )
                    if self._broadcast_end_confirmed:
                        self.log(
                            "HLS_DEMUX_BROADCAST_END_CONFIRMED",
                            f"reason={source_end_reason}; last_sequence={self.last_sequence}; "
                            "endlist_last_sequence_consumed=True",
                        )
                    else:
                        self.log(
                            "HLS_DEMUX_MANIFEST_UNAVAILABLE_CONFIRMED",
                            f"scope=manifest-refresh; initial_http_status={exc.code}; "
                            f"final_http_status={missing_status}; retries={retry_index}; "
                            f"elapsed_s={time.monotonic() - manifest_recovery_started:.1f}; "
                            f"window_s={HLS_MANIFEST_404_RECOVERY_WINDOW_SECONDS:.0f}; "
                            f"last_sequence={self.last_sequence}; first_sequence={first.sequence}; "
                            "completed_segments_present=True; broadcast_end_confirmed=False; "
                            "same_player_new_url_detection=True; source_data_preserved=True",
                        )
                    break
                raise
            except Exception:
                if self.stop_event.is_set():
                    self.log(
                        "HLS_DEMUX_STOP_DURING_MANIFEST_REQUEST",
                        f"last_sequence={self.last_sequence}",
                    )
                    break
                raise

            playlist = current_playlist
            self._remember_playlist_segments(history, playlist)
            self._publish_manifest_to_watcher(playlist)
            watched_playlist = self._merge_manifest_watch_history(history)
            if watched_playlist is not None:
                playlist = watched_playlist
            latest_sequence = max(history, default=self.last_sequence or first.sequence - 1)
            progressed = False
            network_interrupted = False

            # Process each sequence strictly in order. A URI from a previous
            # snapshot remains usable after the CDN rolls it out of the live window.
            while not self.stop_event.is_set():
                watched_playlist = self._merge_manifest_watch_history(history)
                if watched_playlist is not None:
                    playlist = watched_playlist
                latest_sequence = max(history, default=self.last_sequence or first.sequence - 1)
                if int(self.sequence_cursor if self.sequence_cursor is not None else (self.last_sequence or 0)) >= latest_sequence:
                    break
                expected_sequence = int(
                    self.sequence_cursor if self.sequence_cursor is not None else (self.last_sequence or 0)
                ) + 1
                segment = history.get(expected_sequence)
                if segment is None:
                    segment, playlist = self._recover_missing_segment(
                        expected_sequence, playlist, history,
                    )
                    if segment is None:
                        if self.stop_event.is_set():
                            break
                        cursor = self.sequence_cursor if self.sequence_cursor is not None else self.last_sequence
                        if playlist.endlist and not _playlist_endlist_reached(playlist, cursor):
                            raise HlsEngineStreamIncomplete(
                                f"endlist-sequence-{expected_sequence}-not-consumed"
                            )
                        break
                    if int(segment.sequence) != int(expected_sequence):
                        previous_expected = int(expected_sequence)
                        expected_sequence = int(segment.sequence)
                        self.inspector.begin_explicit_epoch()
                        self.log(
                            "HLS_DEMUX_GAP_RESUME_SEQUENCE_SELECTED",
                            f"missing_from={previous_expected}; resume_sequence={expected_sequence}; "
                            "same_recorder=True; cached_payload_pending=True; sequence_gap_explicit=True; "
                            "ts_transport_baseline_reset=True; source_clock_baseline_preserved=True; "
                            "same_http_client=True; manifest_watcher_restart=False",
                        )
                    latest_sequence = max(latest_sequence, max(history, default=latest_sequence))

                previous_discontinuity_sequence = int(active_discontinuity_sequence)
                discontinuity_candidate = _validate_segment_epoch(
                    active_discontinuity_sequence, segment, self.log,
                )
                if discontinuity_candidate and bool(segment.discontinuity_before):
                    self._pending_explicit_discontinuity = {
                        "sequence": int(segment.sequence),
                        "previous_discontinuity_sequence": previous_discontinuity_sequence,
                        "discontinuity_sequence": int(segment.discontinuity_sequence),
                    }

                try:
                    gap_prefetched = getattr(self, "_gap_resume_payload", None)
                    if gap_prefetched is not None and int(gap_prefetched.get("sequence", -1)) == int(segment.sequence):
                        active_manifest_url = str(playlist.url or self.manifest_url)
                        expected_manifest_url = str(gap_prefetched.get("manifest_url") or "")
                        if expected_manifest_url:
                            expected_parts = urlsplit(expected_manifest_url)
                            active_parts = urlsplit(active_manifest_url)
                            same_manifest_identity = (
                                expected_parts.scheme.lower(), expected_parts.netloc.lower(),
                                expected_parts.path,
                            ) == (
                                active_parts.scheme.lower(), active_parts.netloc.lower(),
                                active_parts.path,
                            )
                        else:
                            expected_manifest_sha256 = str(
                                gap_prefetched.get("manifest_url_sha256") or ""
                            )
                            active_manifest_sha256 = hashlib.sha256(
                                active_manifest_url.encode("utf-8", "replace")
                            ).hexdigest()
                            same_manifest_identity = bool(
                                not expected_manifest_sha256
                                or expected_manifest_sha256 == active_manifest_sha256
                            )
                        if not same_manifest_identity:
                            raise HlsEngineFailure("gap-resume-payload-manifest-identity-mismatch")
                        payload = bytes(gap_prefetched.get("payload") or b"")
                        if not payload or str(gap_prefetched.get("uri") or "") != str(segment.uri):
                            raise HlsEngineFailure("gap-resume-payload-sequence-uri-mismatch")
                        self._gap_resume_payload = None
                        download_ms = 0.0
                        self.log(
                            "HLS_DEMUX_GAP_RESUME_PAYLOAD_CONSUMED",
                            f"sequence={int(segment.sequence)}; bytes={len(payload)}; "
                            "manifest_identity_checked=True; segment_uri_checked=True; "
                            "second_network_fetch=False; same_recorder=True",
                        )
                    else:
                        prefetched = getattr(self, "prefetched_segment", None)
                        if prefetched is not None and int(prefetched.get("sequence", -1)) == int(segment.sequence):
                            payload = bytes(prefetched["payload"])
                            preflight_uri = str(prefetched.get("uri") or "")
                            manifest_uri_matches = preflight_uri == str(segment.uri)
                            self.prefetched_segment = None
                            download_ms = 0.0
                            self.log(
                                "HLS_DEMUX_PREFETCHED_SEGMENT_CONSUMED",
                                f"sequence={int(segment.sequence)}; bytes={len(payload)}; "
                                f"manifest_uri_matches_preflight={manifest_uri_matches}; "
                                "preflight_source_identity_checked=True; "
                                "network_refetch=False; normal_ts_validation=True",
                            )
                        else:
                            download_started = time.perf_counter()
                            force_fresh_sequence = getattr(self, "_force_fresh_sequence_once", None)
                            force_fresh_connection = (
                                force_fresh_sequence is not None
                                and int(force_fresh_sequence) == int(segment.sequence)
                            )
                            if force_fresh_connection:
                                self._force_fresh_sequence_once = None
                            payload, _final_url = self._request(
                                segment.uri,
                                limit=MAX_SEGMENT_BYTES,
                                resource_kind="segment",
                                force_fresh_connection=force_fresh_connection,
                            )
                            download_ms = (time.perf_counter() - download_started) * 1000
                            pending_vod_retry = getattr(self, "_vod_403_pending_retry", None)
                            if (
                                isinstance(pending_vod_retry, dict)
                                and int(pending_vod_retry.get("sequence", -1)) == int(segment.sequence)
                                and str(pending_vod_retry.get("uri_sha256") or "")
                                == hashlib.sha256(str(segment.uri).encode("utf-8", "replace")).hexdigest()
                            ):
                                self.log(
                                    "HLS_VOD_403_MANIFEST_REFRESH_RETRY_RESULT",
                                    f"sequence={int(segment.sequence)}; download_result=HTTP_200; "
                                    "ts_validation=pending; sequence_skip=False",
                                )
                                self.diagnostics.write_event("vod-403-manifest-retry-result", {
                                    "sequence": int(segment.sequence),
                                    "download_http_status": 200,
                                    "download_succeeded": True,
                                    "ts_validation": "pending",
                                })
                    self._reset_network_recovery("segment-download")
                    getattr(self, "_same_uri_404_retries", {}).pop(int(segment.sequence), None)
                except HlsEngineNetworkError as exc:
                    if not self._wait_for_network_recovery(exc, phase="segment-download"):
                        break
                    network_interrupted = True
                    break
                except HlsEngineFailure:
                    if self.stop_event.is_set():
                        self.log(
                            "HLS_DEMUX_STOP_DURING_SEGMENT_REQUEST",
                            f"sequence={segment.sequence}; reason=stop-during-network-recovery",
                        )
                        break
                    raise
                except HTTPError as exc:
                    pending_vod_retry = getattr(self, "_vod_403_pending_retry", None)
                    if (
                        isinstance(pending_vod_retry, dict)
                        and int(pending_vod_retry.get("sequence", -1)) == int(segment.sequence)
                        and str(pending_vod_retry.get("uri_sha256") or "")
                        == hashlib.sha256(str(segment.uri).encode("utf-8", "replace")).hexdigest()
                    ):
                        self.log(
                            "HLS_VOD_403_MANIFEST_REFRESH_RETRY_RESULT",
                            f"sequence={int(segment.sequence)}; download_result=HTTP_{int(exc.code)}; "
                            "ts_validation=not-reached; sequence_skip=False",
                        )
                        self.diagnostics.write_event("vod-403-manifest-retry-result", {
                            "sequence": int(segment.sequence),
                            "download_http_status": int(exc.code),
                            "download_succeeded": False,
                            "ts_validation": "not-reached",
                        })
                        self._vod_403_pending_retry = None
                    if self.stop_event.is_set():
                        self.log(
                            "HLS_DEMUX_STOP_DURING_SEGMENT_REQUEST",
                            f"sequence={segment.sequence}",
                        )
                        break
                    if exc.code in (401, 403):
                        # Signed segment URLs may expire while the live playlist
                        # remains valid. Refresh and accept only a replacement URI
                        # for this exact sequence; never continue past the segment.
                        segment, playlist = self._recover_missing_segment(
                            expected_sequence, playlist, history, unavailable_uri=segment.uri,
                            unavailable_status=int(exc.code),
                        )
                        if segment is None:
                            cursor = self.sequence_cursor if self.sequence_cursor is not None else self.last_sequence
                            if playlist.endlist and not _playlist_endlist_reached(playlist, cursor):
                                raise HlsEngineStreamIncomplete(
                                    f"endlist-sequence-{expected_sequence}-unavailable-after-refresh"
                                )
                            break
                        latest_sequence = max(latest_sequence, max(history, default=latest_sequence))
                        continue
                    if exc.code in (404, 410):
                        latest_known = max(history, default=segment.sequence)
                        if latest_known > segment.sequence:
                            # A later segment is already advertised: the missing
                            # sequence is an internal hole, not end-of-stream.
                            segment, playlist = self._recover_missing_segment(
                                expected_sequence, playlist, history, unavailable_uri=segment.uri,
                                unavailable_status=int(exc.code),
                            )
                            if segment is None:
                                break
                            latest_sequence = max(latest_sequence, max(history, default=latest_sequence))
                            continue
                        # Refresh even a tail URL once in case the manifest rotated
                        # its signed URI. Only finalize if no later sequence appears.
                        segment, playlist = self._recover_missing_segment(
                            expected_sequence, playlist, history,
                            unavailable_uri=segment.uri, unavailable_status=int(exc.code),
                            allow_missing_tail=True,
                        )
                        if segment is not None:
                            latest_sequence = max(latest_sequence, max(history, default=latest_sequence))
                            continue
                        cursor = self.sequence_cursor if self.sequence_cursor is not None else self.last_sequence
                        if playlist.endlist and not _playlist_endlist_reached(playlist, cursor):
                            raise HlsEngineStreamIncomplete(
                                f"endlist-sequence-{expected_sequence}-unavailable"
                            )
                        source_end_reason = f"segment-http-{exc.code}"
                        self.log(
                            "HLS_DEMUX_SOURCE_EXPIRED",
                            f"scope=segment-fetch; http_status={exc.code}; "
                            f"missing_sequence={expected_sequence}; last_sequence={self.last_sequence}; "
                            "manifest_refreshed=True; no-later-sequence-advertised=True; "
                            "action=finalize-last-contiguous-output",
                        )
                        break
                    raise

                if discontinuity_candidate:
                    # Reset transport continuity/PID state without resetting the
                    # persistent remux worker or source A/V timeline checkpoints.
                    self.inspector.begin_explicit_epoch()
                try:
                    probe, payload, segment, playlist, download_ms = (
                        self._inspect_segment_with_alignment_retry(
                            segment,
                            payload,
                            playlist,
                            history,
                            download_ms=download_ms,
                            allow_discontinuity_indicator=discontinuity_candidate,
                        )
                    )
                    pending_vod_retry = getattr(self, "_vod_403_pending_retry", None)
                    if (
                        isinstance(pending_vod_retry, dict)
                        and int(pending_vod_retry.get("sequence", -1)) == int(segment.sequence)
                        and str(pending_vod_retry.get("uri_sha256") or "")
                        == hashlib.sha256(str(segment.uri).encode("utf-8", "replace")).hexdigest()
                    ):
                        self.log(
                            "HLS_VOD_403_MANIFEST_REFRESH_RETRY_RESULT",
                            f"sequence={int(segment.sequence)}; download_result=HTTP_200; "
                            "ts_validation=passed; retry_result=success; sequence_skip=False",
                        )
                        self.diagnostics.write_event("vod-403-manifest-retry-result", {
                            "sequence": int(segment.sequence),
                            "download_http_status": 200,
                            "download_succeeded": True,
                            "ts_validation": "passed",
                            "retry_result": "success",
                        })
                        self._vod_403_pending_retry = None
                except HlsEngineSequenceGap as exc:
                    # The invalid-TS forward scan is another recoverable Gap path.
                    # It has already fetched and parsed the first later TS segment;
                    # consume that exact payload here instead of unwinding to the
                    # Disk/RAM supervisor and rebuilding the HLS receiver.
                    prefetched_gap = getattr(self, "_gap_resume_payload", None)
                    if (
                        not bool(getattr(exc, "continuation_allowed", False))
                        or not isinstance(prefetched_gap, dict)
                        or int(prefetched_gap.get("sequence", -1)) != int(exc.resume_sequence or -1)
                    ):
                        raise
                    resume_sequence = int(exc.resume_sequence)
                    resume_segment = history.get(resume_sequence)
                    if (
                        resume_segment is None
                        or str(resume_segment.uri) != str(prefetched_gap.get("uri") or "")
                    ):
                        raise HlsEngineFailure(
                            "invalid-ts-forward-gap-cached-payload-does-not-match-current-manifest"
                        ) from exc
                    active_manifest_url = str(playlist.url or self.manifest_url)
                    expected_manifest_url = str(prefetched_gap.get("manifest_url") or "")
                    if expected_manifest_url:
                        expected_parts = urlsplit(expected_manifest_url)
                        active_parts = urlsplit(active_manifest_url)
                        same_manifest_identity = (
                            expected_parts.scheme.lower(), expected_parts.netloc.lower(),
                            expected_parts.path,
                        ) == (
                            active_parts.scheme.lower(), active_parts.netloc.lower(),
                            active_parts.path,
                        )
                    else:
                        active_manifest_sha256 = hashlib.sha256(
                            active_manifest_url.encode("utf-8", "replace")
                        ).hexdigest()
                        expected_manifest_sha256 = str(
                            prefetched_gap.get("manifest_url_sha256") or ""
                        )
                        same_manifest_identity = bool(
                            not expected_manifest_sha256
                            or expected_manifest_sha256 == active_manifest_sha256
                        )
                    if not same_manifest_identity:
                        raise HlsEngineFailure(
                            "invalid-ts-forward-gap-cached-payload-manifest-identity-mismatch"
                        ) from exc
                    resume_payload = bytes(prefetched_gap.get("payload") or b"")
                    if not resume_payload:
                        raise HlsEngineFailure(
                            "invalid-ts-forward-gap-cached-payload-is-empty"
                        ) from exc
                    expected_sequence = resume_sequence
                    segment = resume_segment
                    self.sequence_cursor = resume_sequence - 1
                    self.inspector.begin_explicit_epoch()
                    discontinuity_candidate = _validate_segment_epoch(
                        active_discontinuity_sequence, segment, self.log,
                    )
                    if discontinuity_candidate:
                        self.inspector.begin_explicit_epoch()
                        active_discontinuity_sequence = int(segment.discontinuity_sequence)
                    # The reset above has already prepared the Inspector for this
                    # exact segment; don't repeat it in the common discontinuity gate.
                    discontinuity_candidate = False
                    self._gap_resume_payload = None
                    latest_sequence = max(
                        latest_sequence, max(history, default=latest_sequence)
                    )
                    playlist = self._merge_manifest_watch_history(history) or playlist
                    download_ms = 0.0
                    self.log(
                        "HLS_DEMUX_GAP_RESUME_SEQUENCE_SELECTED",
                        f"missing_from={int(exc.gap_start_sequence)}; "
                        f"missing_through={int(exc.gap_end_sequence)}; "
                        f"resume_sequence={resume_sequence}; "
                        "same_recorder=True; cached_payload_pending=True; "
                        "sequence_gap_explicit=True; ts_transport_baseline_reset=True; "
                        "source_clock_baseline_preserved=True; same_http_client=True; "
                        "manifest_watcher_restart=False",
                    )
                    self.log(
                        "HLS_DEMUX_GAP_RESUME_PAYLOAD_CONSUMED",
                        f"sequence={resume_sequence}; bytes={len(resume_payload)}; "
                        "manifest_identity_checked=True; segment_uri_checked=True; "
                        "second_network_fetch=False; same_recorder=True; "
                        "gap_source=invalid-ts-forward-probe",
                    )
                    probe, payload, segment, playlist, download_ms = (
                        self._inspect_segment_with_alignment_retry(
                            segment,
                            resume_payload,
                            playlist,
                            history,
                            download_ms=download_ms,
                            allow_discontinuity_indicator=bool(segment.discontinuity_before),
                        )
                    )
                except HlsEngineSegmentRejected as exc:
                    reason = str(getattr(exc, "reason", "") or "")
                    incompatible_markers = (
                        "aac-sample-rate-changed",
                        "aac-channel-count-changed",
                        "aac-profile-",
                        "aac-frame-sample-count-",
                        "aac-channel-configuration-unsupported",
                        "invalid-adts-sample-rate-index",
                        "h264-sps-changed",
                        "h264-pps-changed",
                        "pmt-does-not-expose-muxed-avc-adts-aac",
                    )
                    if discontinuity_candidate and any(
                        marker in reason for marker in incompatible_markers
                    ):
                        detail = f"source-ts-profile:{reason}"[:220]
                        self.log(
                            "HLS_DEMUX_DISCONTINUITY_INCOMPATIBLE",
                            f"sequence={segment.sequence}; previous_epoch={active_discontinuity_sequence}; "
                            f"current_epoch={segment.discontinuity_sequence}; reason={detail}; "
                            "same_sequence_replay=True; original_segment_preserved=True; "
                            "same_mp4_append=False; timestamp_mutation=False",
                        )
                        raise HlsEngineDiscontinuity(
                            segment.sequence, active_discontinuity_sequence,
                            int(segment.discontinuity_sequence), True,
                            compatible=False, reason=detail,
                        ) from exc
                    raise
                except HlsEngineUnsupported as exc:
                    rejected = HlsEngineSegmentRejected(
                        segment.sequence,
                        f"source-ts-inspection:{type(exc).__name__}:{str(exc)[:140]}",
                    )
                    self.log(
                        "HLS_DEMUX_SEGMENT_REJECTED_WITH_SEQUENCE",
                        f"sequence={segment.sequence}; phase=source-ts-inspection; "
                        f"reason={safe_hls_error_summary(exc, 180)}; "
                        "current_epoch_preserved=True; ffmpeg_fallback=False",
                    )
                    raise rejected from exc

                if not self.initialized:
                    report = getattr(self.inspector, "last_report", {})
                    report = report if isinstance(report, dict) else {}
                    nal_counts = report.get("nal_counts")
                    if isinstance(nal_counts, dict):
                        segment_has_sps = int(nal_counts.get("7", nal_counts.get(7, 0)) or 0) > 0
                        segment_has_pps = int(nal_counts.get("8", nal_counts.get(8, 0)) or 0) > 0
                        segment_has_idr = int(nal_counts.get("5", nal_counts.get(5, 0)) or 0) > 0
                    else:
                        segment_has_sps = bool(probe.has_sps)
                        segment_has_pps = bool(probe.has_pps)
                        segment_has_idr = bool(probe.has_idr)

                    defer_reason = ""
                    if not (segment_has_sps and segment_has_pps and segment_has_idr):
                        defer_reason = "waiting-for-segment-local-sps-pps-idr"
                    elif probe.audio_samples <= 0 or probe.sample_rate <= 0 or probe.audio_pts is None:
                        defer_reason = "waiting-for-complete-timestamped-aac-frames"
                    elif probe.sample_rate not in AAC_SAMPLE_RATES or probe.sample_count != 1024:
                        self.diagnostics.record_anomaly(
                            segment.sequence, payload,
                            reason="source-initialization-rejected:first-segment-aac-profile-not-supported",
                            metrics=self.inspector.last_report, phase="source-ts-preflight",
                            details={
                                "has_sps": segment_has_sps, "has_pps": segment_has_pps,
                                "has_idr": segment_has_idr, "sample_rate": probe.sample_rate,
                                "sample_count": probe.sample_count,
                            },
                        )
                        raise HlsEngineUnsupported("first-segment-aac-profile-not-supported")
                    elif probe.video_pts is None or probe.video_dts is None:
                        defer_reason = "waiting-for-video-pts-dts"

                    if defer_reason:
                        self.diagnostics.record_anomaly(
                            segment.sequence, payload,
                            reason="source-initialization-deferred:" + defer_reason,
                            metrics=self.inspector.last_report, phase="source-ts-preflight",
                            details={
                                "has_sps": segment_has_sps, "has_pps": segment_has_pps,
                                "has_idr": segment_has_idr, "audio_samples": probe.audio_samples,
                                "sample_rate": probe.sample_rate, "audio_pts": probe.audio_pts,
                                "video_pts": probe.video_pts, "video_dts": probe.video_dts,
                            },
                        )
                        self.preflight_skipped_segments = int(getattr(self, "preflight_skipped_segments", 0)) + 1
                        self.last_sequence = segment.sequence
                        self.sequence_cursor = segment.sequence
                        self.log(
                            "HLS_DEMUX_PREFLIGHT_SEGMENT_DEFERRED",
                            f"sequence={segment.sequence}; reason={defer_reason}; "
                            f"deferred_segments={self.preflight_skipped_segments}; "
                            f"wait_limit_s={int(HLS_PREFLIGHT_RECOVERY_WINDOW_SECONDS)}; "
                            "same_worker=True; output_initialized=False; ffmpeg_fallback=False",
                        )
                        progressed = True
                        continue

                    self.initialized = True
                    self.log(
                        "HLS_DEMUX_STREAM_CONFIRMED",
                        f"video_pid={probe.video_pid}; audio_pid={probe.audio_pid}; "
                        f"sample_rate={probe.sample_rate}; channels={probe.channels}; "
                        "aac_frame_samples=1024; segment_local_sps_pps_idr=True",
                    )

                if discontinuity_candidate and not (probe.has_sps and probe.has_pps):
                    # A discontinuity marker does not require the encoder to repeat
                    # SPS/PPS in every following TS segment. Reuse the previously
                    # verified codec fingerprint while continuing to watch for an
                    # actual new SPS/PPS NAL, which the Inspector still detects.
                    known_sps = str(getattr(self.inspector, "video_sps_sha256", "") or "")
                    known_pps = str(getattr(self.inspector, "video_pps_sha256", "") or "")
                    if known_sps and known_pps:
                        self.log(
                            "HLS_DEMUX_DISCONTINUITY_CODEC_CONFIG_REUSED",
                            f"sequence={segment.sequence}; previous_epoch={active_discontinuity_sequence}; "
                            f"current_epoch={segment.discontinuity_sequence}; "
                            f"sps_fingerprint={known_sps[:16]}; pps_fingerprint={known_pps[:16]}; "
                            "manifest_discontinuity=True; source_codec_profile_known=True; "
                            "same_hls_recorder=True; same_http_client=True; "
                            "manifest_watcher_restart=False; source_pts_dts_mutated=False",
                        )
                    else:
                        detail = "source-codec-init:explicit-epoch-missing-sps-pps-and-no-prior-profile"
                        self.diagnostics.record_anomaly(
                            segment.sequence, payload, reason=detail,
                            metrics=self.inspector.last_report, phase="source-ts",
                        )
                        self.log(
                            "HLS_DEMUX_DISCONTINUITY_INCOMPATIBLE",
                            f"sequence={segment.sequence}; previous_epoch={active_discontinuity_sequence}; "
                            f"current_epoch={segment.discontinuity_sequence}; reason={detail}; "
                            "same_sequence_replay=True; original_segment_preserved=True; "
                            "same_mp4_append=False; codec_init_verified=False",
                        )
                        raise HlsEngineDiscontinuity(
                            segment.sequence, active_discontinuity_sequence,
                            int(segment.discontinuity_sequence), True,
                            compatible=False, reason=detail,
                        )
                if probe.codec_config_changed:
                    self.log(
                        "HLS_DEMUX_CODEC_CONFIG_CHANGE_CLOCK_BASELINE_RETAINED",
                        f"sequence={int(segment.sequence)}; "
                        "source_audio_video_clock_baselines_reset=False; "
                        "codec_epoch_independent=True; timestamp_mutation=False",
                    )
                try:
                    self._validate_segment_timeline(probe, segment)
                except Exception as exc:
                    reset_markers = (
                        "aac-segment-boundary-backward-or-reset",
                        "h264-dts-segment-boundary-backward-or-reset",
                        "aac-segment-boundary-overlap-over-200ms",
                        "h264-dts-segment-boundary-overlap-over-200ms",
                    )
                    if any(marker in str(exc) for marker in reset_markers):
                        reset_reason = str(exc)
                        self.diagnostics.record_anomaly(
                            segment.sequence, payload,
                            reason=f"unproven-source-timeline-reset:{reset_reason[:180]}",
                            metrics=self.inspector.last_report,
                            phase="source-timeline-reset-fail-closed",
                            details={
                                "previous_sequence": self.last_sequence,
                                "previous_audio_pts": self.last_audio_pts,
                                "previous_video_dts": self.last_video_dts,
                                "source_timestamps_mutated": False,
                                "timeline_baseline_reset": False,
                            },
                        )
                        self.log(
                            "HLS_DEMUX_SOURCE_TIMELINE_RESET_REJECTED",
                            f"sequence={int(segment.sequence)}; reason={reset_reason[:180]}; "
                            "source_clock_baseline_reset=False; output_epoch_not_rebased=True; "
                            "segment_preserved_as_evidence=True; terminal_status=incomplete",
                        )
                        raise HlsEngineStreamIncomplete(
                            f"unproven-source-timeline-reset-at-sequence-{int(segment.sequence)}:"
                            f"{reset_reason[:120]}"
                        ) from exc
                    elif discontinuity_candidate:
                        detail = f"source-av-timeline:{type(exc).__name__}:{str(exc)[:180]}"[:220]
                        self.diagnostics.record_anomaly(
                            segment.sequence, payload, reason=detail,
                            metrics=self.inspector.last_report, phase="source-timeline-gate",
                            details={
                                "previous_sequence": self.last_sequence,
                                "previous_video_dts": self.last_video_dts,
                                "previous_audio_pts": self.last_audio_pts,
                                "source_timestamps_mutated": False,
                            },
                        )
                        self.log(
                            "HLS_DEMUX_DISCONTINUITY_INCOMPATIBLE",
                            f"sequence={segment.sequence}; previous_epoch={active_discontinuity_sequence}; "
                            f"current_epoch={segment.discontinuity_sequence}; reason={detail}; "
                            "same_sequence_replay=True; original_segment_preserved=True; "
                            "same_mp4_append=False; source_pts_dts_mutated=False",
                        )
                        raise HlsEngineDiscontinuity(
                            segment.sequence, active_discontinuity_sequence,
                            int(segment.discontinuity_sequence), True,
                            compatible=False, reason=detail,
                        ) from exc
                    else:
                        self.diagnostics.record_anomaly(
                            segment.sequence, payload,
                            reason=f"source-timeline-gate-rejected:{type(exc).__name__}:{str(exc)[:200]}",
                            metrics=self.inspector.last_report, phase="source-timeline-gate",
                            details={
                                "previous_sequence": self.last_sequence,
                                "previous_segment_duration_s": self.last_segment_duration,
                                "previous_video_dts": self.last_video_dts,
                                "previous_audio_pts": self.last_audio_pts,
                                "previous_av_offset_ticks": self.last_av_offset,
                            },
                        )
                        rejected = HlsEngineTimelineRejected(
                            segment.sequence,
                            f"source-timeline-gate:{type(exc).__name__}:{str(exc)[:160]}",
                            timeline_issue=str(exc),
                        )
                        self.log(
                            "HLS_DEMUX_TIMELINE_REJECTED_WITH_SEQUENCE",
                            f"sequence={segment.sequence}; reason={safe_hls_error_summary(exc, 180)}; "
                            "source_pts_dts_preserved=True; timestamp_repair=False; "
                            "segment_isolated=True",
                        )
                        raise rejected from exc

                # A changed SPS/PPS cannot be appended to the preceding mux.js init
                # segment. Hold the exact validated TS payloads until the first VCL
                # picture is an IDR, then rotate only the Worker/output adapter.
                if probe.codec_config_changed and self._pending_codec_segments:
                    # A second codec profile before the first safe IDR would require
                    # representing multiple descriptions inside one not-yet-started
                    # Worker epoch. Do not guess: preserve this exact TS payload and
                    # terminate the current epoch as incomplete.
                    self.diagnostics.record_anomaly(
                        segment.sequence, payload,
                        reason="multiple-media-codec-config-changes-before-first-idr",
                        metrics=self.inspector.last_report,
                        phase="codec-epoch-multiple-config-change",
                        details={
                            "pending_first_sequence": int(self._pending_codec_segments[0][0].sequence),
                            "pending_last_sequence": int(self._pending_codec_segments[-1][0].sequence),
                            "pending_segments": len(self._pending_codec_segments),
                            "new_codec_change_reasons": list(probe.codec_config_change_reasons),
                        },
                    )
                    self.log(
                        "HLS_DEMUX_CODEC_EPOCH_MULTIPLE_CONFIG_CHANGES",
                        f"sequence={segment.sequence}; pending_segments={len(self._pending_codec_segments)}; "
                        f"reasons={','.join(probe.codec_config_change_reasons)}; "
                        "all_source_ts_evidence_preserved=True; unsafe_rotation=False",
                    )
                    raise HlsEngineStreamIncomplete(
                        f"multiple-media-codec-config-changes-before-first-idr-at-sequence-{segment.sequence}"
                    )
                if probe.codec_config_changed and not self._pending_codec_segments:
                    merged_reasons = list(self._pending_codec_reasons or ())
                    merged_reasons.extend(probe.codec_config_change_reasons)
                    self._pending_codec_reasons = tuple(dict.fromkeys(merged_reasons))
                    if discontinuity_candidate:
                        # Commit the playlist epoch marker as soon as its new codec
                        # configuration is TS-validated. This prevents repeatedly
                        # resetting PID continuity while waiting for a safe IDR.
                        active_discontinuity_sequence = int(segment.discontinuity_sequence)
                    self.log(
                        "HLS_DEMUX_CODEC_EPOCH_CHANGE_DETECTED",
                        f"sequence={segment.sequence}; reasons={','.join(self._pending_codec_reasons)}; "
                        f"first_vcl_is_idr={probe.first_video_vcl_is_idr}; "
                        "action=hold-source-ts-until-safe-idr; receiver_restart=False",
                    )
                if self._pending_codec_segments or probe.codec_config_changed or self._pending_codec_reasons:
                    pending_count, pending_bytes = self._queue_pending_epoch_segment(
                        segment, payload, probe, download_ms,
                    )
                    safe_idr_with_codec_init = self._segment_has_safe_output_epoch_start(probe)
                    if not safe_idr_with_codec_init:
                        self.log(
                            "HLS_DEMUX_CODEC_EPOCH_WAITING_FOR_IDR",
                            f"sequence={segment.sequence}; pending_segments={pending_count}; "
                            f"pending_bytes={pending_bytes}; reasons={','.join(self._pending_codec_reasons)}; "
                            f"first_vcl_is_idr={bool(probe.first_video_vcl_is_idr)}; "
                            f"has_sps={bool(probe.has_sps)}; has_pps={bool(probe.has_pps)}; "
                            "source_ts_preserved=True; old_worker_append=False; "
                            "receiver_restart=False; codec_init_required=True",
                        )
                        progressed = True
                        continue

                    pending_items = list(self._pending_codec_segments)
                    # Segments between the SPS/PPS change and the first IDR have
                    # already been saved as source TS evidence, but cannot start a
                    # fresh decoder epoch. The new Worker must begin at the first
                    # VCL IDR, which is the current final pending item.
                    safe_first = pending_items[-1]
                    pre_idr_items = pending_items[:-1]
                    if pre_idr_items:
                        pre_idr_sequences = [int(item[0].sequence) for item in pre_idr_items]
                        self.log(
                            "HLS_DEMUX_CODEC_EPOCH_PRE_IDR_SEGMENTS_WITHHELD",
                            f"first_sequence={pre_idr_sequences[0]}; "
                            f"last_sequence={pre_idr_sequences[-1]}; "
                            f"count={len(pre_idr_sequences)}; "
                            f"bytes={sum(len(item[1]) for item in pre_idr_items)}; "
                            "source_ts_evidence_saved=True; new_worker_input=False; "
                            "start_new_epoch_at_first_vcl_idr=True",
                        )
                    pending_segment, pending_payload, pending_probe, pending_download_ms, pending_metrics = safe_first
                    rotation_sequence = int(pending_segment.sequence)
                    rotation_reasons = tuple(self._pending_codec_reasons)
                    boundary_evidence = None
                    marker = getattr(self, "_pending_explicit_discontinuity", None)
                    if (
                        isinstance(marker, dict)
                        and int(pending_segment.discontinuity_sequence) == int(marker.get("discontinuity_sequence", -1))
                        and bool(pending_probe.first_video_vcl_is_idr)
                        and pending_probe.video_pts is not None
                        and pending_probe.video_dts is not None
                        and pending_probe.audio_pts is not None
                        and int(pending_probe.audio_samples or 0) > 0
                    ):
                        boundary_evidence = {
                            **marker,
                            "sequence": rotation_sequence,
                            "explicit_discontinuity": bool(
                                int(marker.get("discontinuity_sequence", 0))
                                > int(marker.get("previous_discontinuity_sequence", -1))
                            ),
                            "first_video_vcl_is_idr": bool(pending_probe.first_video_vcl_is_idr),
                            "source_ts_sha256": hashlib.sha256(bytes(pending_payload)).hexdigest(),
                            "video_pts": int(pending_probe.video_pts),
                            "video_dts": int(pending_probe.video_dts),
                            "audio_pts": int(pending_probe.audio_pts),
                            "video_pid": int(pending_probe.video_pid),
                            "audio_pid": int(pending_probe.audio_pid),
                            "sample_rate": int(pending_probe.sample_rate),
                            "channels": int(pending_probe.channels),
                            "reasons": list(rotation_reasons),
                        }
                    self._rotate_remux_worker_epoch(
                        rotation_sequence, rotation_reasons,
                        boundary_evidence=boundary_evidence,
                    )
                    self._pending_explicit_discontinuity = None
                    if "source-timeline-reset" in rotation_reasons:
                        self.log(
                            "HLS_DEMUX_SOURCE_TIMELINE_NEW_OUTPUT_EPOCH",
                            f"sequence={rotation_sequence}; reasons={','.join(rotation_reasons)}; "
                            "start_new_epoch_at_first_vcl_idr=True; source_pts_dts_mutated=False; "
                            "same_hls_recorder=True; same_http_client=True; manifest_watcher_restart=False",
                        )
                    if "aac-forward-gap-over-200ms" in rotation_reasons:
                        self.log(
                            "HLS_DEMUX_AAC_EPOCH_ROTATED_IN_SESSION",
                            f"sequence={rotation_sequence}; reasons={','.join(rotation_reasons)}; "
                            "first_vcl_is_idr=True; same_ts_payload_replayed=True; "
                            "second_network_fetch=False; same_hls_recorder=True; "
                            "same_http_client=True; manifest_watcher_restart=False; "
                            "source_pts_dts_mutated=False",
                        )
                    remux_started = time.perf_counter()
                    output_bytes = self._send_segment(
                        pending_segment, pending_payload,
                        audio_missing=(pending_probe.audio_samples <= 0),
                    )
                    remux_ms = (time.perf_counter() - remux_started) * 1000
                    self.diagnostics.record_segment(
                        pending_segment.sequence, pending_payload, pending_metrics,
                        download_ms=pending_download_ms, remux_ms=remux_ms,
                        output_bytes=output_bytes, duration=pending_segment.duration,
                    )
                    self.last_sequence = pending_segment.sequence
                    self.last_segment_duration = pending_segment.duration
                    self.recorded_segment_count = int(getattr(self, "recorded_segment_count", 0)) + 1
                    self._pending_codec_segments.clear()
                    self._pending_codec_bytes = 0
                    self._pending_codec_reasons = ()
                    if discontinuity_candidate:
                        active_discontinuity_sequence = int(segment.discontinuity_sequence)
                    self.log(
                        "HLS_DEMUX_CODEC_EPOCH_SAMPLES_RESUMED",
                        f"first_sequence={int(pending_items[0][0].sequence)}; "
                        f"last_sequence={rotation_sequence}; segments={len(pending_items)}; "
                        "source_order_preserved=True; every_buffered_payload_remuxed=True; "
                        "same_recorder=True; same_http_client=True; manifest_watcher_restart=False",
                    )
                    progressed = True
                    continue

                remux_started = time.perf_counter()
                try:
                    output_bytes = self._send_segment(
                        segment, payload, audio_missing=(probe.audio_samples <= 0)
                    )
                except HlsEngineAudioEpochBoundary as exc:
                    raise HlsEngineStreamIncomplete(
                        f"worker-requested-aac-epoch-transition-requires-independent-output:"
                        f"{int(segment.sequence)}:{str(exc)[:140]}"
                    ) from exc
                except (HlsEngineTimelineRejected, HlsEngineFailure) as exc:
                    # A rejected remux batch is not permission to restart mux.js,
                    # reset the source clock, and append the same MP4 again.
                    self.log(
                        "HLS_DEMUX_REMUX_TIMELINE_REJECTED_FAIL_CLOSED",
                        f"sequence={int(segment.sequence)}; "
                        f"reason={str(getattr(exc, 'timeline_issue', '') or exc)[:180]}; "
                        "worker_epoch_rotation=False; source_clock_reset=False; "
                        "tfdt_rebase=False; source_ts_preserved=True",
                    )
                    if isinstance(exc, HlsEngineTimelineRejected):
                        raise HlsEngineStreamIncomplete(
                            f"remux-source-timeline-rejected-at-sequence-{int(segment.sequence)}:"
                            f"{str(getattr(exc, 'timeline_issue', '') or exc)[:140]}"
                        ) from exc
                    raise
                remux_ms = (time.perf_counter() - remux_started) * 1000
                self.diagnostics.record_segment(
                    segment.sequence, payload, self.inspector.last_report,
                    download_ms=download_ms, remux_ms=remux_ms,
                    output_bytes=output_bytes, duration=segment.duration,
                )
                self.last_sequence = segment.sequence
                self.sequence_cursor = segment.sequence
                self.last_segment_duration = segment.duration
                if discontinuity_candidate:
                    # Commit the new playlist epoch only after source, A/V timeline,
                    # mux worker and output batch all accepted this exact segment.
                    active_discontinuity_sequence = int(segment.discontinuity_sequence)
                    self.log(
                        "HLS_DEMUX_DISCONTINUITY_CONTINUED_IN_SESSION",
                        f"sequence={segment.sequence}; epoch={active_discontinuity_sequence}; "
                        "same_worker=True; same_output=True; session_restart=False; "
                        "epoch_temp_file=False; timestamp_mutation=False; "
                        "aac_gap_recovery_200ms=True",
                    )
                self.recorded_segment_count = int(getattr(self, "recorded_segment_count", 0)) + 1
                progressed = True

            if source_end_reason:
                break
            if self.stop_event.is_set():
                break
            if network_interrupted:
                continue
            cursor = self.sequence_cursor if self.sequence_cursor is not None else self.last_sequence
            if _playlist_endlist_reached(playlist, cursor):
                self.log(
                    "HLS_DEMUX_ENDLIST_COMPLETED",
                    f"first_sequence={int(first.sequence)}; last_sequence={int(max(history, default=self.last_sequence or first.sequence))}; "
                    f"cursor={cursor}; retained_sequences={len(history)}; "
                    f"recorded_segments={int(self.recorded_segment_count)}; "
                    "all_advertised_sequences_consumed=True; vod_not_truncated=True",
                )
                break
            if not progressed or int(self.sequence_cursor if self.sequence_cursor is not None else (self.last_sequence or 0)) >= latest_sequence:
                # Avoid a tight manifest loop when the live window has not advanced.
                if self.stop_event.wait(next_poll):
                    break
            next_poll = max(0.5, min(3.0, playlist.target_duration * 0.5))

        if self._pending_codec_segments:
            pending_count = len(self._pending_codec_segments)
            pending_first = int(self._pending_codec_segments[0][0].sequence)
            pending_last = int(self._pending_codec_segments[-1][0].sequence)
            self.log(
                "HLS_DEMUX_CODEC_EPOCH_INCOMPLETE_NO_IDR",
                f"first_sequence={pending_first}; last_sequence={pending_last}; "
                f"pending_segments={pending_count}; pending_bytes={self._pending_codec_bytes}; "
                "source_ts_evidence_preserved=True; old_worker_output_preserved=True; "
                "no_unsafe_epoch_rotation=True",
            )
            raise HlsEngineStreamIncomplete(
                f"h264-codec-change-awaiting-idr-{pending_first}-through-{pending_last}"
            )
        self._close_worker()
        completed_segments = int(getattr(self, "recorded_segment_count", 0))
        if source_end_reason:
            self.log(
                "HLS_DEMUX_SOURCE_EXPIRED_FINALIZED",
                f"reason={source_end_reason}; segments={completed_segments}; "
                "worker_closed_normally=True; output_requires_fragment_structure_verification=True",
            )
        termination_reason = source_end_reason or (
            "user-stop" if self.stop_event.is_set() else "endlist" if playlist.endlist else "normal"
        )
        broadcast_end_confirmed = bool(
            source_end_reason == "manifest-endlist-confirmed-after-last-sequence"
            or (
                playlist.endlist
                and _playlist_endlist_reached(
                    playlist,
                    self.sequence_cursor if self.sequence_cursor is not None else self.last_sequence,
                )
            )
        )
        # Some legacy tests construct the recorder with __new__ to isolate a
        # narrow recovery path. Missing optional diagnostic sets must not turn
        # an otherwise valid incomplete/stop result into AttributeError.
        audio_missing_sequences = sorted(getattr(self, "source_audio_missing_sequences", set()))
        audio_clock_unknown_sequences = sorted(getattr(self, "source_audio_clock_unknown_sequences", set()))
        audio_forward_gap_sequences = sorted(getattr(self, "source_audio_forward_gap_sequences", set()))
        video_forward_gap_sequences = sorted(getattr(self, "source_video_forward_gap_sequences", set()))
        av_offset_shift_sequences = sorted(getattr(self, "source_av_offset_shift_sequences", set()))
        source_degradation_reasons = []
        if audio_missing_sequences:
            source_degradation_reasons.append("source-audio-pid-absent")
        if audio_clock_unknown_sequences:
            source_degradation_reasons.append("source-audio-clock-unavailable")
        if audio_forward_gap_sequences:
            source_degradation_reasons.append("source-audio-forward-gap")
        if video_forward_gap_sequences:
            source_degradation_reasons.append("source-video-dts-forward-gap")
        if av_offset_shift_sequences:
            source_degradation_reasons.append("source-av-offset-shift")
        result = {
            "segments": completed_segments,
            "source_degraded": bool(source_degradation_reasons),
            "source_degradation_reasons": source_degradation_reasons,
            "source_quality": {
                "audio_missing_sequences": audio_missing_sequences,
                "audio_clock_unknown_sequences": audio_clock_unknown_sequences,
                "audio_forward_gap_sequences": audio_forward_gap_sequences,
                "video_forward_gap_sequences": video_forward_gap_sequences,
                "av_offset_shift_sequences": av_offset_shift_sequences,
                "audio_missing_segment_count": len(audio_missing_sequences),
                "audio_clock_unknown_segment_count": len(audio_clock_unknown_sequences),
                "audio_forward_gap_segment_count": len(audio_forward_gap_sequences),
                "video_forward_gap_segment_count": len(video_forward_gap_sequences),
                "av_offset_shift_segment_count": len(av_offset_shift_sequences),
            },
            "broadcast_end_confirmed": broadcast_end_confirmed,
            "manifest_unavailable_confirmed": bool(
                getattr(self, "_manifest_unavailable_confirmed", False)
            ),
            "preflight_skipped_segments": int(getattr(self, "preflight_skipped_segments", 0)),
            "initialized": self.initialized,
            "source_expired": bool(source_end_reason),
            "termination_reason": termination_reason,
            "transport": "persistent-urllib3-pool",
            "last_sequence": self.last_sequence,
            "sequence_cursor": self.sequence_cursor,
            "last_segment_duration_s": self.last_segment_duration,
            "sequence_gaps": list(getattr(self, "sequence_gaps", []) or []),
            "partial_output": bool(getattr(self, "sequence_gaps", []) or []),
            "partial_output_reason": (
                "one-or-more-hls-sequence-gaps"
                if bool(getattr(self, "sequence_gaps", []) or []) else ""
            ),
            "remux_worker_epochs": self.remux_worker_epoch_count,
            "same_recorder_session": True,
        }
        watcher_thread = getattr(self, "_manifest_watch_thread", None)
        self.diagnostics.write_event("engine-result", {
            "result": result,
            "last_sequence": self.last_sequence,
            "sequence_cursor": self.sequence_cursor,
            "last_segment_duration_s": self.last_segment_duration,
            "inspector_state": self.inspector.last_report,
            "same_recorder_session": True,
            "same_http_client": True,
            "manifest_watcher_alive_at_end": bool(watcher_thread and watcher_thread.is_alive()),
            "remux_worker_epochs": self.remux_worker_epoch_count + 1,
            "same_output_handle": not bool(getattr(self.output_handle, "closed", False)),
        })
        return result

    def _close_worker(self) -> None:
        proc = self.process
        if not proc:
            return
        expected_reject_exit = bool(getattr(self, "_worker_expected_reject_exit", False))
        try:
            if proc.stdin and proc.poll() is None:
                proc.stdin.write(struct.pack("<I", 0))
                proc.stdin.flush()
                proc.stdin.close()
        except Exception:
            pass
        try:
            code = proc.wait(timeout=3.0)
        except subprocess.TimeoutExpired:
            self.log("HLS_DEMUX_WORKER_CLOSE_TIMEOUT", "graceful_wait_s=3; action=terminate-worker")
            proc.terminate()
            try:
                code = proc.wait(timeout=1.5)
            except subprocess.TimeoutExpired:
                proc.kill()
                code = proc.wait(timeout=1.5)
        if self.stderr_thread:
            self.stderr_thread.join(timeout=1.0)
        self.diagnostics.write_event("remux-worker-exit", {
            "exit_code": code, "stop_requested": self.stop_event.is_set(),
            "input_segments": self.last_sequence,
            "expected_reject_exit": expected_reject_exit,
        })
        # Consume the allowance exactly once. An unannounced nonzero worker exit
        # remains fatal; only the explicit reject sentinel authorizes exit code 3.
        self._worker_expected_reject_exit = False
        self.process = None
        if self.process_callback:
            try:
                self.process_callback(None)
            except Exception:
                pass
        if code == 3 and expected_reject_exit:
            self.log(
                "HLS_DEMUX_WORKER_REJECT_EXIT_ACCEPTED",
                "exit_code=3; reject_sentinel_received=True; "
                "worker_epoch_restart_required=True; same_recorder=True; same_output_handle=True",
            )
            return
        if code != 0 and not self.stop_event.is_set():
            raise HlsEngineFailure(f"remux-worker-exit-{code}")

    def abort(self) -> None:
        proc = self.process
        if proc and proc.poll() is None:
            try:
                proc.kill()
                proc.wait(timeout=3.0)
            except Exception:
                pass
        self.process = None
        if self.process_callback:
            try:
                self.process_callback(None)
            except Exception:
                pass


def verify_fragmented_mp4_structure(path: str | Path, *, min_fragments: int = 1) -> tuple[bool, str]:
    """Quickly verify top-level fMP4 box boundaries without decoding media payloads."""
    media_path = Path(path)
    try:
        if not media_path.is_file():
            return False, "output-missing"
        file_size = media_path.stat().st_size
        if file_size <= 0:
            return False, "output-empty"
        boxes: list[str] = []
        offset = 0
        with media_path.open("rb") as handle:
            while offset < file_size:
                remaining = file_size - offset
                if remaining < 8:
                    return False, f"trailing-incomplete-box-header-at-{offset}"
                handle.seek(offset)
                header = handle.read(8)
                if len(header) != 8:
                    return False, f"short-box-header-at-{offset}"
                size32 = int.from_bytes(header[:4], "big")
                box_type = header[4:8].decode("latin1")
                header_size = 8
                if size32 == 1:
                    extended = handle.read(8)
                    if len(extended) != 8:
                        return False, f"short-extended-box-header-{box_type}"
                    box_size = int.from_bytes(extended, "big")
                    header_size = 16
                elif size32 == 0:
                    box_size = remaining
                else:
                    box_size = size32
                if box_size < header_size:
                    return False, f"invalid-box-size-{box_type}-{box_size}"
                if box_size > remaining:
                    return False, f"box-exceeds-file-{box_type}-{box_size}-{remaining}"
                boxes.append(box_type)
                offset += box_size
                if len(boxes) > 200000:
                    return False, "excessive-top-level-box-count"
        if offset != file_size:
            return False, f"box-walk-ended-at-{offset}-of-{file_size}"
        missing_required_box = next(
            (box for box in ("ftyp", "moov", "moof") if box not in boxes),
            None,
        )
        if missing_required_box is not None:
            return False, f"required-box-missing-{missing_required_box}"
        ftyp_index, moov_index, first_moof_index = boxes.index("ftyp"), boxes.index("moov"), boxes.index("moof")
        if not (ftyp_index < moov_index < first_moof_index):
            return False, "invalid-init-segment-box-order"
        moof_indices = [i for i, box in enumerate(boxes) if box == "moof"]
        mdat_indices = [i for i, box in enumerate(boxes) if box == "mdat"]
        if len(moof_indices) < max(1, int(min_fragments)):
            return False, f"insufficient-fragments-{len(moof_indices)}"
        if len(mdat_indices) < len(moof_indices):
            return False, f"fragment-mdat-count-mismatch-{len(moof_indices)}-{len(mdat_indices)}"
        for index, moof_index in enumerate(moof_indices):
            next_moof = moof_indices[index + 1] if index + 1 < len(moof_indices) else len(boxes)
            if not any(moof_index < mdat_index < next_moof for mdat_index in mdat_indices):
                return False, f"fragment-without-following-mdat-{index + 1}"
        return True, f"fragmented-mp4-box-structure-verified; boxes={len(boxes)}; fragments={len(moof_indices)}; bytes={file_size}"
    except OSError as exc:
        return False, f"structure-read-{type(exc).__name__}:{str(exc)[:160]}"


def verify_remuxed_mp4(path: str | Path, *, ffmpeg_path: str | Path = "ffmpeg",
                       timeout: int = 240) -> tuple[bool, str]:
    """Decode every video and optional audio packet before promoting an fMP4 output."""
    media_path = Path(path)
    if not media_path.is_file() or media_path.stat().st_size <= 0:
        return False, "output-missing-or-empty"
    command = [
        str(ffmpeg_path), "-hide_banner", "-nostdin", "-v", "error", "-xerror",
        "-i", str(media_path), "-map", "0:v:0", "-map", "0:a:0?", "-f", "null", "-",
    ]
    options = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "timeout": max(1, int(timeout)),
    }
    if os.name == "nt":
        startup = subprocess.STARTUPINFO()
        startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startup.wShowWindow = getattr(subprocess, "SW_HIDE", 0)
        options["startupinfo"] = startup
        options["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        result = subprocess.run(command, **options)
        if result.returncode == 0:
            return True, "complete-av-decode-verified"
        detail = (result.stderr or b"").decode("utf-8", "replace")[-600:]
        return False, f"ffmpeg-decode-exit-{result.returncode}:{detail}"
    except subprocess.TimeoutExpired:
        return False, "full-decode-timeout"
    except Exception as exc:
        return False, f"full-decode-{type(exc).__name__}:{str(exc)[:180]}"

def record_live_hls_ts(**kwargs) -> dict:
    recorder = DedicatedHlsTsRecorder(**kwargs)
    try:
        result = recorder.run()
        recorder._stop_manifest_watcher()
        recorder.http_client.close()
        recorder.diagnostics.finish("completed", result=result)
        return result
    except HlsEngineStreamIncomplete as exc:
        try:
            exc.last_sequence = recorder.last_sequence
            exc.last_completed_sequence = recorder.last_sequence
        except Exception:
            pass
        recorder._stop_manifest_watcher()
        # Gracefully close mux.js/Deno so already accepted, contiguous fragments
        # remain a structurally finalized partial MP4. The caller must not relabel
        # this as a complete recording or start FFmpeg at a later time offset.
        try:
            recorder._close_worker()
        except Exception as worker_exc:
            recorder.diagnostics.write_event("incomplete-worker-close-error", {
                "error_type": type(worker_exc).__name__,
            })
            recorder.abort()
        try:
            recorder.http_client.close()
        except Exception:
            pass
        recorder.diagnostics.write_event("recording-incomplete", {
            "error": f"{type(exc).__name__}:{safe_hls_error_summary(exc, 400)}",
            "last_sequence": recorder.last_sequence,
            "inspector_state": recorder.inspector.last_report,
            "output_preserved_as_partial": True,
        })
        recorder.diagnostics.finish("incomplete", error=f"{type(exc).__name__}:{safe_hls_error_summary(exc, 400)}")
        raise
    except Exception as exc:
        recorder._stop_manifest_watcher()
        recorder.diagnostics.write_event("recording-failed", {
            "error": f"{type(exc).__name__}:{str(exc)[:400]}",
            "inspector_state": recorder.inspector.last_report,
        })
        recorder.abort()
        try:
            recorder.http_client.close()
        except Exception:
            pass
        recorder.diagnostics.finish("failed", error=f"{type(exc).__name__}:{safe_hls_error_summary(exc, 400)}")
        raise
