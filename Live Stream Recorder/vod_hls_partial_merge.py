from __future__ import annotations

"""Strict, copy-only partial MP4 assembly for native yt-dlp HLS VOD fragments.

This module accepts only complete yt-dlp FragmentFD backup files. MPEG-TS
fragments are validated in original order and streamed to FFmpeg without a
media-sized joined source file. Individual PNG carriers are decoded one at a
time in memory; aggregate-only restored fragments remain as derived evidence
until final A/V and SHA-256 validation succeeds. Original source fragments and
failed staging data are never removed by a failed assembly.
"""

from pathlib import Path
from typing import Iterable
import hashlib
import io
import json
import os
import re
import shutil
import struct
import subprocess
import tempfile
import threading
import time
import uuid

from vod_hls_png_ts import (
    MAX_PNG_FILE_BYTES as _MAX_PNG_FILE_BYTES,
    PNG_SIGNATURE as _PNG_SIGNATURE,
    PngItxtTsError,
    decode_png_transport_ts_bytes,
    decode_png_transport_ts_bytes_with_kind,
    fragment_payload_sha256,
    is_png_itxt_ts_file,
    restore_png_transport_ts_file,
    png_itxt_structure_diagnostics,
)


class PartialMergeError(ValueError):
    """A fragment set cannot be safely assembled as a partial MP4."""


_TS_PACKET_SIZE = 188
_TS_VIDEO_TYPES = {0x01, 0x02, 0x10, 0x1B, 0x24, 0x42, 0xD1, 0xEA}
_TS_AUDIO_TYPES = {0x03, 0x04, 0x0F, 0x11, 0x81, 0x87, 0xAC}
_FRAGMENT_NAME = re.compile(r"^download\.[^.]+\.part-Frag(\d+)$", re.I)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _ts_packet(packet: bytes):
    if len(packet) != _TS_PACKET_SIZE or packet[0] != 0x47:
        raise PartialMergeError("mpegts-packet-sync-invalid")
    if packet[1] & 0x80:
        raise PartialMergeError("mpegts-transport-error-indicator")
    payload_start = bool(packet[1] & 0x40)
    pid = ((packet[1] & 0x1F) << 8) | packet[2]
    control = (packet[3] >> 4) & 0x03
    counter = packet[3] & 0x0F
    if control == 0:
        raise PartialMergeError("mpegts-adaptation-control-zero")
    offset = 4
    discontinuity = False
    if control in (2, 3):
        if offset >= len(packet):
            raise PartialMergeError("mpegts-adaptation-header-missing")
        length = packet[offset]
        if offset + 1 + length > len(packet):
            raise PartialMergeError("mpegts-adaptation-field-truncated")
        if length:
            discontinuity = bool(packet[offset + 1] & 0x80)
        offset += 1 + length
    payload = packet[offset:] if control in (1, 3) and offset < len(packet) else b""
    return pid, counter, payload_start, payload, discontinuity


def _psi_section(payload: bytes) -> bytes | None:
    if not payload:
        return None
    pointer = payload[0]
    start = 1 + pointer
    if start + 3 > len(payload):
        return None
    body = payload[start:]
    length = ((body[1] & 0x0F) << 8) | body[2]
    end = 3 + length
    if length < 4 or end > len(body):
        return None
    return body[:end]


def _parse_pat(section: bytes):
    if len(section) < 12 or section[0] != 0x00:
        return ()
    entries = []
    for offset in range(8, len(section) - 4, 4):
        program = int.from_bytes(section[offset:offset + 2], "big")
        pid = ((section[offset + 2] & 0x1F) << 8) | section[offset + 3]
        if program:
            entries.append((program, pid))
    return tuple(sorted(entries))


def _parse_pmt(section: bytes):
    if len(section) < 16 or section[0] != 0x02:
        return None
    program = int.from_bytes(section[3:5], "big")
    pcr_pid = ((section[8] & 0x1F) << 8) | section[9]
    info_length = ((section[10] & 0x0F) << 8) | section[11]
    offset = 12 + info_length
    streams = []
    while offset + 5 <= len(section) - 4:
        stream_type = section[offset]
        pid = ((section[offset + 1] & 0x1F) << 8) | section[offset + 2]
        es_length = ((section[offset + 3] & 0x0F) << 8) | section[offset + 4]
        streams.append((stream_type, pid))
        offset += 5 + es_length
    if not streams:
        return None
    return (program, pcr_pid, tuple(sorted(streams)))


def _decode_timestamp(raw: bytes) -> int:
    if len(raw) != 5:
        raise PartialMergeError("mpegts-timestamp-size-invalid")
    if not (raw[0] & 1 and raw[2] & 1 and raw[4] & 1):
        raise PartialMergeError("mpegts-timestamp-marker-invalid")
    return (
        ((raw[0] >> 1) & 0x07) << 30
        | raw[1] << 22
        | ((raw[2] >> 1) & 0x7F) << 15
        | raw[3] << 7
        | ((raw[4] >> 1) & 0x7F)
    )


def _pes_timestamps(payload: bytes):
    if len(payload) < 9 or payload[:3] != b"\x00\x00\x01":
        return None, None
    flags = (payload[7] >> 6) & 0x03
    header_length = payload[8]
    if flags not in (2, 3) or header_length < (10 if flags == 3 else 5):
        return None, None
    if len(payload) < 9 + header_length:
        return None, None
    pts = _decode_timestamp(payload[9:14])
    dts = _decode_timestamp(payload[14:19]) if flags == 3 else None
    return pts, dts


def _inspect_ts_fragment_stream(stream, size: int, expected_signature=None) -> dict:
    """Validate TS framing/PSI/A-V continuity using large buffered reads.

    Reading 188 bytes at a time creates millions of Python read calls for a
    multi-gigabyte VOD. Keep all packet checks but read aligned 1.5 MiB blocks;
    only materialize payload bytes for PSI/PES start packets.
    """
    first_cc: dict[int, int] = {}
    last_cc: dict[int, int] = {}
    first_pts: dict[int, int] = {}
    last_pts: dict[int, int] = {}
    first_dts: dict[int, int] = {}
    last_dts: dict[int, int] = {}
    pids_seen: set[int] = set()
    pat_entries = ()
    pmt_reports = {}
    pmt_pids: set[int] = set()
    packet_count = 0
    continuity_ok = True
    timestamps_ok = True
    pts_order_ok: dict[int, bool] = {}
    discontinuity_flag = False
    carry = b""
    block_size = _TS_PACKET_SIZE * 8192
    try:
        while True:
            chunk = stream.read(block_size)
            if not chunk:
                break
            block = carry + chunk if carry else chunk
            complete_length = (len(block) // _TS_PACKET_SIZE) * _TS_PACKET_SIZE
            carry = block[complete_length:]
            view = memoryview(block)
            for packet_start in range(0, complete_length, _TS_PACKET_SIZE):
                packet_end = packet_start + _TS_PACKET_SIZE
                if view[packet_start] != 0x47:
                    raise PartialMergeError("mpegts-packet-sync-invalid")
                b1 = view[packet_start + 1]
                b2 = view[packet_start + 2]
                b3 = view[packet_start + 3]
                if b1 & 0x80:
                    raise PartialMergeError("mpegts-transport-error-indicator")
                payload_start = bool(b1 & 0x40)
                pid = ((b1 & 0x1F) << 8) | b2
                control = (b3 >> 4) & 0x03
                counter = b3 & 0x0F
                if control == 0:
                    raise PartialMergeError("mpegts-adaptation-control-zero")
                payload_offset = packet_start + 4
                if control in (2, 3):
                    if payload_offset >= packet_end:
                        raise PartialMergeError("mpegts-adaptation-header-missing")
                    adaptation_length = view[payload_offset]
                    adaptation_end = payload_offset + 1 + adaptation_length
                    if adaptation_end > packet_end:
                        raise PartialMergeError("mpegts-adaptation-field-truncated")
                    if adaptation_length and (view[payload_offset + 1] & 0x80):
                        discontinuity_flag = True
                    payload_offset = adaptation_end
                has_payload = control in (1, 3) and payload_offset < packet_end
                packet_count += 1
                if not has_payload:
                    continue

                expected_counter = (last_cc[pid] + 1) & 0x0F if pid in last_cc else None
                if expected_counter is not None and counter != expected_counter:
                    continuity_ok = False
                first_cc.setdefault(pid, counter)
                last_cc[pid] = counter
                pids_seen.add(pid)

                is_pes_start = (
                    payload_start and
                    view[payload_offset:payload_offset + 3] == b"\x00\x00\x01"
                )
                if payload_start and (pid == 0 or pid in pmt_pids or is_pes_start):
                    payload = bytes(view[payload_offset:packet_end])
                    if pid == 0:
                        section = _psi_section(payload)
                        if section:
                            parsed = _parse_pat(section)
                            if parsed:
                                pat_entries = parsed
                                pmt_pids = {entry[1] for entry in parsed}
                    elif pid in pmt_pids:
                        section = _psi_section(payload)
                        if section:
                            parsed = _parse_pmt(section)
                            if parsed:
                                pmt_reports[pid] = parsed

                    if is_pes_start:
                        pts, dts = _pes_timestamps(payload)
                        if pts is not None:
                            previous = last_pts.get(pid)
                            if previous is not None:
                                delta = (pts - previous) & ((1 << 33) - 1)
                                if delta > (1 << 32):
                                    pts_order_ok[pid] = False
                            first_pts.setdefault(pid, pts)
                            last_pts[pid] = pts
                        if dts is not None:
                            previous = last_dts.get(pid)
                            if previous is not None:
                                delta = (dts - previous) & ((1 << 33) - 1)
                                if delta > (1 << 32):
                                    timestamps_ok = False
                            first_dts.setdefault(pid, dts)
                            last_dts[pid] = dts
            del view
    except (OSError, PartialMergeError) as exc:
        return {"valid": False, "reason": str(exc)[:120], "packet_count": packet_count}

    if carry:
        return {"valid": False, "reason": "mpegts-trailing-partial-packet", "packet_count": packet_count}
    if packet_count < 5 or size <= 0 or size % _TS_PACKET_SIZE:
        return {"valid": False, "reason": "mpegts-size-or-packet-count-invalid", "packet_count": packet_count}
    pmt_signatures = tuple(sorted(pmt_reports.values(), key=lambda value: value[0]))
    parsed_signature = (pat_entries, pmt_signatures) if pat_entries and pmt_signatures else None
    if expected_signature is not None:
        expected_pat, expected_pmts = expected_signature
        if pat_entries and pat_entries != expected_pat:
            return {"valid": False, "reason": "mpegts-pat-changed-between-fragments", "packet_count": packet_count}
        if pmt_signatures and pmt_signatures != expected_pmts:
            return {"valid": False, "reason": "mpegts-pmt-changed-between-fragments", "packet_count": packet_count}
    signature = parsed_signature or expected_signature
    if not signature:
        return {"valid": False, "reason": "mpegts-pat-or-pmt-missing", "packet_count": packet_count}
    streams = [entry for _program, _pcr, entries in signature[1] for entry in entries]
    video_pids = {pid for stream_type, pid in streams if stream_type in _TS_VIDEO_TYPES}
    audio_pids = {pid for stream_type, pid in streams if stream_type in _TS_AUDIO_TYPES}
    if not video_pids or not audio_pids:
        return {"valid": False, "reason": "mpegts-audio-or-video-pid-missing", "packet_count": packet_count}
    if expected_signature and signature != expected_signature:
        return {"valid": False, "reason": "mpegts-program-map-changed", "packet_count": packet_count}
    if not continuity_ok:
        return {"valid": False, "reason": "mpegts-continuity-counter-gap-inside-fragment", "packet_count": packet_count}
    if not timestamps_ok:
        return {"valid": False, "reason": "mpegts-dts-backwards-inside-fragment", "packet_count": packet_count}
    if any(not pts_order_ok.get(pid, True) for pid in audio_pids):
        return {"valid": False, "reason": "mpegts-audio-pts-backwards-inside-fragment", "packet_count": packet_count}
    if not (video_pids & pids_seen) or not (audio_pids & pids_seen):
        return {"valid": False, "reason": "mpegts-audio-or-video-pid-not-present", "packet_count": packet_count}
    if not (video_pids & set(first_pts)) or not (audio_pids & set(first_pts)):
        return {"valid": False, "reason": "mpegts-audio-or-video-pes-timestamp-missing", "packet_count": packet_count}
    return {
        "valid": True, "reason": "ok", "packet_count": packet_count,
        "signature": signature, "video_pids": tuple(sorted(video_pids)),
        "audio_pids": tuple(sorted(audio_pids)), "first_pts": first_pts,
        "last_pts": last_pts, "first_dts": first_dts, "last_dts": last_dts,
        "first_cc": first_cc, "last_cc": last_cc,
        "discontinuity_flag": discontinuity_flag,
    }


def inspect_ts_fragment(path: Path, expected_signature=None) -> dict:
    """Validate one on-disk TS fragment without loading its contents into memory."""
    source = Path(path)
    try:
        size = source.stat().st_size
        with source.open("rb") as stream:
            return _inspect_ts_fragment_stream(stream, size, expected_signature)
    except (OSError, PartialMergeError) as exc:
        return {"valid": False, "reason": str(exc)[:120], "packet_count": 0}


def inspect_ts_fragment_bytes(data: bytes, expected_signature=None) -> dict:
    """Run the same full TS checks on one decoded PNG fragment held in bounded memory."""
    try:
        raw = bytes(data)
        with io.BytesIO(raw) as stream:
            return _inspect_ts_fragment_stream(stream, len(raw), expected_signature)
    except (OSError, PartialMergeError, TypeError, ValueError) as exc:
        return {"valid": False, "reason": str(exc)[:120], "packet_count": 0}

_FFMPEG_COPY_REMUX_TIMEOUT_SECONDS = 240


def _boxes(data: bytes, start: int = 0, end: int | None = None):
    end = len(data) if end is None else end
    output = []
    offset = start
    while offset < end:
        if end - offset < 8:
            raise PartialMergeError("bmff-box-header-truncated")
        size32 = int.from_bytes(data[offset:offset + 4], "big")
        kind = data[offset + 4:offset + 8].decode("latin-1")
        header_size = 8
        if size32 == 1:
            if end - offset < 16:
                raise PartialMergeError("bmff-large-box-header-truncated")
            size = int.from_bytes(data[offset + 8:offset + 16], "big")
            header_size = 16
        elif size32 == 0:
            size = end - offset
        else:
            size = size32
        if size < header_size or offset + size > end:
            raise PartialMergeError("bmff-box-size-invalid")
        output.append((kind, offset + header_size, offset + size))
        offset += size
    return output


def _children(data: bytes, box):
    return _boxes(data, box[1], box[2])


def _find(boxes, kind: str):
    return [box for box in boxes if box[0] == kind]


def inspect_fmp4_init(path: Path) -> dict:
    data = Path(path).read_bytes()
    top = _boxes(data)
    kinds = {item[0] for item in top}
    if not {"ftyp", "moov"}.issubset(kinds):
        raise PartialMergeError("fmp4-init-requires-ftyp-moov")
    moov = _find(top, "moov")[0]
    moov_children = _children(data, moov)
    mvex_boxes = _find(moov_children, "mvex")
    if len(mvex_boxes) != 1:
        raise PartialMergeError("fmp4-init-requires-one-mvex-box")
    trex_defaults = {}
    for trex in _find(_children(data, mvex_boxes[0]), "trex"):
        body = data[trex[1]:trex[2]]
        if len(body) < 24:
            raise PartialMergeError("fmp4-trex-truncated")
        track_id = int.from_bytes(body[4:8], "big")
        if track_id in trex_defaults:
            raise PartialMergeError("fmp4-duplicate-trex-track-id")
        trex_defaults[track_id] = {
            "description_index": int.from_bytes(body[8:12], "big"),
            "duration": int.from_bytes(body[12:16], "big"),
            "sample_size": int.from_bytes(body[16:20], "big"),
        }

    tracks = {}
    for trak in _find(moov_children, "trak"):
        trak_children = _children(data, trak)
        tkhd = _find(trak_children, "tkhd")
        mdia = _find(trak_children, "mdia")
        if not tkhd or not mdia:
            raise PartialMergeError("fmp4-init-track-header-or-mdia-missing")
        tkhd_body = data[tkhd[0][1]:tkhd[0][2]]
        tkhd_version = tkhd_body[0] if tkhd_body else 0
        track_id_offset = 20 if tkhd_version == 1 else 12
        if len(tkhd_body) < track_id_offset + 4:
            raise PartialMergeError("fmp4-track-id-truncated")
        track_id = int.from_bytes(tkhd_body[track_id_offset:track_id_offset + 4], "big")
        mdia_children = _children(data, mdia[0])
        hdlr = _find(mdia_children, "hdlr")
        minf = _find(mdia_children, "minf")
        if not hdlr or not minf:
            raise PartialMergeError("fmp4-track-handler-or-minf-missing")
        handler_body = data[hdlr[0][1]:hdlr[0][2]]
        if len(handler_body) < 12:
            raise PartialMergeError("fmp4-handler-truncated")
        handler = handler_body[8:12].decode("latin-1")
        minf_children = _children(data, minf[0])
        stbl = _find(minf_children, "stbl")
        if not stbl:
            raise PartialMergeError("fmp4-stbl-missing")
        stbl_children = _children(data, stbl[0])
        stsd = _find(stbl_children, "stsd")
        if not stsd:
            raise PartialMergeError("fmp4-sample-description-missing")
        stsd_body = data[stsd[0][1]:stsd[0][2]]
        if len(stsd_body) < 8:
            raise PartialMergeError("fmp4-sample-description-truncated")
        count = int.from_bytes(stsd_body[4:8], "big")
        if count < 1:
            raise PartialMergeError("fmp4-sample-description-empty")
        if track_id in tracks:
            raise PartialMergeError("fmp4-duplicate-track-id")
        defaults = trex_defaults.get(track_id)
        if defaults is None:
            raise PartialMergeError("fmp4-trex-defaults-missing-for-track")
        if not 1 <= defaults["description_index"] <= count:
            raise PartialMergeError("fmp4-trex-sample-description-index-invalid")
        tracks[track_id] = {
            "handler": handler, "sample_description_count": count,
            "default_description_index": defaults["description_index"],
            "default_sample_duration": defaults["duration"],
            "default_sample_size": defaults["sample_size"],
        }
    handlers = {item["handler"] for item in tracks.values()}
    if not tracks or not {"vide", "soun"}.issubset(handlers):
        raise PartialMergeError("fmp4-init-requires-video-and-audio-tracks")
    return {"tracks": tracks, "top_level_boxes": tuple(item[0] for item in top)}


def inspect_fmp4_fragment(path: Path, init_report: dict) -> list[dict]:
    data = Path(path).read_bytes()
    top = _boxes(data)
    mdats = _find(top, "mdat")
    moofs = _find(top, "moof")
    if not mdats or not moofs or sum(box[2] - box[1] for box in mdats) <= 0:
        raise PartialMergeError("fmp4-fragment-requires-moof-and-mdat")
    mdat_payload_size = sum(box[2] - box[1] for box in mdats)
    reports = []
    for moof in moofs:
        for traf in _find(_children(data, moof), "traf"):
            children = _children(data, traf)
            tfhd = _find(children, "tfhd")
            tfdt = _find(children, "tfdt")
            truns = _find(children, "trun")
            if not tfhd or not tfdt or not truns:
                raise PartialMergeError("fmp4-traf-requires-tfhd-tfdt-trun")
            tfhd_body = data[tfhd[0][1]:tfhd[0][2]]
            if len(tfhd_body) < 8:
                raise PartialMergeError("fmp4-tfhd-truncated")
            flags = int.from_bytes(tfhd_body[1:4], "big")
            if flags & 0x000001:
                raise PartialMergeError("fmp4-tfhd-base-data-offset-not-safe-to-concatenate")
            if not flags & 0x020000:
                raise PartialMergeError("fmp4-tfhd-default-base-is-not-moof")
            track_id = int.from_bytes(tfhd_body[4:8], "big")
            track = init_report["tracks"].get(track_id)
            if track is None:
                raise PartialMergeError("fmp4-fragment-track-not-in-init")
            cursor = 8
            if flags & 0x000001:
                cursor += 8
            description_index = track["default_description_index"]
            if flags & 0x000002:
                if cursor + 4 > len(tfhd_body):
                    raise PartialMergeError("fmp4-tfhd-description-index-truncated")
                description_index = int.from_bytes(tfhd_body[cursor:cursor + 4], "big")
                cursor += 4
            default_duration = track["default_sample_duration"]
            if flags & 0x000008:
                if cursor + 4 > len(tfhd_body):
                    raise PartialMergeError("fmp4-tfhd-default-duration-truncated")
                default_duration = int.from_bytes(tfhd_body[cursor:cursor + 4], "big")
                cursor += 4
            default_sample_size = track["default_sample_size"]
            if flags & 0x000010:
                if cursor + 4 > len(tfhd_body):
                    raise PartialMergeError("fmp4-tfhd-default-sample-size-truncated")
                default_sample_size = int.from_bytes(tfhd_body[cursor:cursor + 4], "big")
                cursor += 4
            if flags & 0x000020:
                cursor += 4
                if cursor > len(tfhd_body):
                    raise PartialMergeError("fmp4-tfhd-default-sample-flags-truncated")
            if cursor > len(tfhd_body):
                raise PartialMergeError("fmp4-tfhd-optional-fields-truncated")
            if description_index < 1 or description_index > track["sample_description_count"]:
                raise PartialMergeError("fmp4-sample-description-index-out-of-range")

            tfdt_body = data[tfdt[0][1]:tfdt[0][2]]
            if len(tfdt_body) < 8:
                raise PartialMergeError("fmp4-tfdt-truncated")
            tfdt_version = tfdt_body[0]
            if tfdt_version == 1:
                if len(tfdt_body) < 12:
                    raise PartialMergeError("fmp4-tfdt-v1-truncated")
                decode_time = int.from_bytes(tfdt_body[4:12], "big")
            elif tfdt_version == 0:
                decode_time = int.from_bytes(tfdt_body[4:8], "big")
            else:
                raise PartialMergeError("fmp4-tfdt-version-unsupported")

            total_duration = 0
            total_sample_size = 0
            total_samples = 0
            for trun in truns:
                trun_body = data[trun[1]:trun[2]]
                if len(trun_body) < 8:
                    raise PartialMergeError("fmp4-trun-truncated")
                trun_flags = int.from_bytes(trun_body[1:4], "big")
                sample_count = int.from_bytes(trun_body[4:8], "big")
                if sample_count <= 0:
                    raise PartialMergeError("fmp4-trun-empty")
                if not trun_flags & 0x000001:
                    raise PartialMergeError("fmp4-trun-data-offset-required-for-copy-join")
                offset = 8
                if trun_flags & 0x000001:
                    offset += 4
                if trun_flags & 0x000004:
                    offset += 4
                for _ in range(sample_count):
                    sample_duration = default_duration
                    sample_size = None
                    if trun_flags & 0x000100:
                        if offset + 4 > len(trun_body):
                            raise PartialMergeError("fmp4-trun-duration-truncated")
                        sample_duration = int.from_bytes(trun_body[offset:offset + 4], "big")
                        offset += 4
                    if trun_flags & 0x000200:
                        if offset + 4 > len(trun_body):
                            raise PartialMergeError("fmp4-trun-size-truncated")
                        sample_size = int.from_bytes(trun_body[offset:offset + 4], "big")
                        offset += 4
                    elif default_sample_size:
                        sample_size = default_sample_size
                    if sample_size is None or sample_size <= 0:
                        raise PartialMergeError("fmp4-sample-size-unavailable")
                    if trun_flags & 0x000400:
                        offset += 4
                    if trun_flags & 0x000800:
                        offset += 4
                    if offset > len(trun_body):
                        raise PartialMergeError("fmp4-trun-sample-fields-truncated")
                    if sample_duration is None or sample_duration <= 0:
                        raise PartialMergeError("fmp4-sample-duration-unavailable")
                    total_duration += sample_duration
                    total_sample_size += sample_size
                    total_samples += 1
            if total_duration <= 0 or total_samples <= 0:
                raise PartialMergeError("fmp4-fragment-duration-invalid")
            if total_sample_size and total_sample_size > mdat_payload_size:
                raise PartialMergeError("fmp4-sample-data-exceeds-mdat")
            reports.append({
                "track_id": track_id, "decode_time": decode_time,
                "duration": total_duration, "sample_count": total_samples,
                "sample_data_size": total_sample_size,
                "description_index": description_index,
            })
    if not reports:
        raise PartialMergeError("fmp4-fragment-has-no-track-runs")
    if sum(item["sample_data_size"] for item in reports) > mdat_payload_size:
        raise PartialMergeError("fmp4-track-sample-data-exceeds-mdat")
    if len({item["track_id"] for item in reports}) != len(reports):
        raise PartialMergeError("fmp4-fragment-duplicate-track-runs")
    return sorted(reports, key=lambda item: item["track_id"])


def _join_ranges(indices: Iterable[int]) -> list[str]:
    values = sorted(set(int(value) for value in indices))
    if not values:
        return []
    result = []
    start = previous = values[0]
    for value in values[1:]:
        if value == previous + 1:
            previous = value
            continue
        result.append(str(start) if start == previous else f"{start}-{previous}")
        start = previous = value
    result.append(str(start) if start == previous else f"{start}-{previous}")
    return result


def _looks_like_ts_fragment(path: Path) -> bool:
    """Recognize only a real 188-byte MPEG-TS sync cadence, not arbitrary bytes."""
    try:
        with Path(path).open("rb") as stream:
            head = stream.read(_TS_PACKET_SIZE * 2 + 1)
    except OSError:
        return False
    return (
        len(head) >= _TS_PACKET_SIZE * 2 + 1
        and head[0] == 0x47
        and head[_TS_PACKET_SIZE] == 0x47
        and head[_TS_PACKET_SIZE * 2] == 0x47
    )


def _read_png_from_concatenated_stream(stream) -> bytes | None:
    """Read one complete PNG from a concatenated PNG stream without consuming the next."""
    signature = stream.read(len(_PNG_SIGNATURE))
    if not signature:
        return None
    if signature != _PNG_SIGNATURE:
        raise PartialMergeError("png-itxt-aggregate-signature-or-boundary-invalid")
    raw = bytearray(signature)
    while True:
        header = stream.read(8)
        if len(header) != 8:
            raise PartialMergeError("png-itxt-aggregate-chunk-header-truncated")
        length = int.from_bytes(header[:4], "big")
        kind = header[4:8]
        if length > _MAX_PNG_FILE_BYTES or len(raw) + 12 + length > _MAX_PNG_FILE_BYTES:
            raise PartialMergeError("png-itxt-aggregate-image-exceeds-limit")
        payload_and_crc = stream.read(length + 4)
        if len(payload_and_crc) != length + 4:
            raise PartialMergeError("png-itxt-aggregate-chunk-truncated")
        raw.extend(header)
        raw.extend(payload_and_crc)
        if kind == b"IEND":
            break
    return bytes(raw)


def _restore_png_aggregate_attempt(
    stage_dir: Path,
    attempt: dict,
    next_attempt: dict | None,
    expected_fragment_count: int,
    received: dict[int, Path],
    derived_dir: Path,
    include_until_fragment: int | None = None,
) -> list[int]:
    """Restore concatenated PNG/iTXt carriers in one native yt-dlp continuation attempt."""
    subdir = str(attempt.get("subdir") or "")
    if not subdir or Path(subdir).is_absolute() or ".." in Path(subdir).parts:
        raise PartialMergeError("png-itxt-aggregate-attempt-directory-invalid")
    aggregate = stage_dir / subdir / "download.mp4"
    if not aggregate.is_file():
        return []
    try:
        with aggregate.open("rb") as probe:
            if probe.read(len(_PNG_SIGNATURE)) != _PNG_SIGNATURE:
                return []
    except OSError as exc:
        raise PartialMergeError("png-itxt-aggregate-open-failed") from exc

    if expected_fragment_count < 1:
        raise PartialMergeError("png-itxt-aggregate-expected-fragment-count-required")
    map_count = int(attempt.get("map_count", 0))
    if map_count != 0:
        raise PartialMergeError("png-itxt-aggregate-with-hls-map-not-supported")
    after_fragment = int(attempt.get("after_fragment", 0))
    if after_fragment < 1 or after_fragment >= expected_fragment_count:
        raise PartialMergeError("png-itxt-aggregate-after-fragment-out-of-range")
    if next_attempt is not None:
        next_after = int(next_attempt.get("after_fragment", 0))
        if next_after <= after_fragment:
            raise PartialMergeError("png-itxt-aggregate-attempt-order-invalid")
        expected_images = next_after - after_fragment - 1
    else:
        expected_images = expected_fragment_count - after_fragment
    if expected_images <= 0:
        raise PartialMergeError("png-itxt-aggregate-expected-image-count-invalid")

    # If this attempt already has every numbered FragmentFD backup for the exact
    # aggregate range, the per-fragment files are the source of truth. They are
    # independently CRC/carrier/TS/timeline validated below, so decoding the same
    # payloads a second time from download.mp4 is redundant. A truncated prefix
    # still parses the full aggregate to validate carriers beyond its output bound.
    aggregate_range_is_covered = bool(
        include_until_fragment is None
        or after_fragment + expected_images <= int(include_until_fragment)
    )
    if aggregate_range_is_covered:
        map_count = int(attempt.get("map_count", 0))
        attempt_dir = stage_dir / subdir
        complete_numbered_backups = True
        for offset in range(1, expected_images + 1):
            original_index = after_fragment + offset
            local_index = offset + map_count
            numbered_backup = attempt_dir / f"download.mp4.part-Frag{local_index}"
            received_backup = received.get(original_index)
            if (
                not numbered_backup.is_file()
                or received_backup is None
                or not Path(received_backup).is_file()
                or Path(received_backup).stat().st_size <= 0
                or Path(received_backup).resolve() != numbered_backup.resolve()
            ):
                complete_numbered_backups = False
                break
        if complete_numbered_backups:
            return []

    restored_indexes: list[int] = []
    image_count = 0
    try:
        with aggregate.open("rb") as stream:
            while True:
                png_bytes = _read_png_from_concatenated_stream(stream)
                if png_bytes is None:
                    break
                image_count += 1
                if image_count > expected_images:
                    raise PartialMergeError("png-itxt-aggregate-image-count-exceeds-expected")
                original_index = after_fragment + image_count
                if original_index > expected_fragment_count:
                    raise PartialMergeError("png-itxt-aggregate-fragment-index-out-of-range")
                png_source_sha256 = hashlib.sha256(png_bytes).hexdigest()
                if include_until_fragment is not None and original_index > int(include_until_fragment):
                    # Validate carriers beyond a deliberately truncated output prefix,
                    # but do not materialize them into the received-fragment map.
                    try:
                        decode_png_transport_ts_bytes(png_bytes)
                    except PngItxtTsError as exc:
                        raise PartialMergeError(
                            f"png-itxt-aggregate-fragment-{original_index}-restore-failed:{str(exc)[:160]}"
                        ) from exc
                    continue

                previous = received.get(original_index)
                if previous is not None:
                    try:
                        # The common yt-dlp case stores the exact same PNG in both
                        # numbered FragmentFD backup and concatenated aggregate. A raw
                        # hash match proves identity without decoding the same carrier
                        # twice. Differing encodings still receive the full TS-payload
                        # equivalence check below.
                        if _sha256(previous) == png_source_sha256:
                            continue
                    except (PngItxtTsError, OSError) as exc:
                        raise PartialMergeError(
                            f"png-itxt-aggregate-fragment-{original_index}-duplicate-check-failed:{str(exc)[:120]}"
                        ) from exc

                try:
                    ts_bytes = decode_png_transport_ts_bytes(png_bytes)
                except PngItxtTsError as exc:
                    raise PartialMergeError(
                        f"png-itxt-aggregate-fragment-{original_index}-restore-failed:{str(exc)[:160]}"
                    ) from exc
                ts_sha = hashlib.sha256(ts_bytes).hexdigest()
                if previous is not None:
                    try:
                        previous_sha = fragment_payload_sha256(previous)
                    except (PngItxtTsError, OSError) as exc:
                        raise PartialMergeError(
                            f"png-itxt-aggregate-fragment-{original_index}-duplicate-check-failed:{str(exc)[:120]}"
                        ) from exc
                    if previous_sha != ts_sha:
                        raise PartialMergeError(
                            f"png-itxt-aggregate-fragment-{original_index}-conflicting-duplicate"
                        )
                    # A different PNG encoding may carry the same exact TS payload.
                    continue

                derived_dir.mkdir(parents=True, exist_ok=True)
                restored = derived_dir / (
                    f"vod_png_transport_aggregate_{original_index:04d}_{uuid.uuid4().hex[:10]}.ts"
                )
                try:
                    with restored.open("xb") as output:
                        output.write(ts_bytes)
                        output.flush()
                        os.fsync(output.fileno())
                except OSError as exc:
                    raise PartialMergeError(
                        f"png-itxt-aggregate-fragment-{original_index}-write-failed"
                    ) from exc
                if _sha256(restored) != ts_sha:
                    raise PartialMergeError(
                        f"png-itxt-aggregate-fragment-{original_index}-sha256-mismatch"
                    )
                received[original_index] = restored
                restored_indexes.append(original_index)
    except OSError as exc:
        raise PartialMergeError("png-itxt-aggregate-read-failed") from exc

    if image_count != expected_images:
        raise PartialMergeError(
            f"png-itxt-aggregate-image-count-mismatch:{image_count}!={expected_images}"
        )
    return restored_indexes


def _collect_complete_fragment_files(
    stage_dir: Path,
    attempts: list[dict],
    expected_fragment_count: int | None = None,
    derived_dir: Path | None = None,
    source_fragment_count: int | None = None,
) -> tuple[dict[int, Path], Path | None]:
    stage_dir = Path(stage_dir).resolve()
    derived_dir = Path(derived_dir).resolve() if derived_dir is not None else stage_dir
    attempt_by_directory = {str(item["subdir"]): item for item in attempts}
    received: dict[int, Path] = {}
    init_by_directory: dict[str, Path] = {}
    for path in sorted(stage_dir.rglob("*")):
        if not path.is_file():
            continue
        match = _FRAGMENT_NAME.fullmatch(path.name)
        if not match:
            continue
        try:
            relative_parent = path.parent.relative_to(stage_dir).as_posix()
        except (ValueError, OSError):
            continue
        local_index = int(match.group(1))
        if local_index < 1 or path.stat().st_size <= 0:
            continue
        if path.parent == stage_dir:
            original_index = local_index
        else:
            attempt = attempt_by_directory.get(relative_parent)
            if not attempt:
                continue
            map_count = int(attempt.get("map_count", 0))
            after_fragment = int(attempt.get("after_fragment", 0))
            if map_count == 1 and local_index == 1:
                init_by_directory[relative_parent] = path
                continue
            original_index = after_fragment + local_index - map_count
        if expected_fragment_count is not None and original_index > int(expected_fragment_count):
            # A deliberately truncated partial output must never absorb fragments
            # downloaded after its verified stop boundary (for example, after HTTP 403).
            continue
        previous = received.get(original_index)
        if previous is not None:
            try:
                previous_digest = fragment_payload_sha256(previous)
                current_digest = fragment_payload_sha256(path)
            except (PngItxtTsError, OSError) as exc:
                raise PartialMergeError(
                    f"fragment-{original_index}-png-itxt-invalid:{str(exc)[:160]}"
                ) from exc
            if previous_digest != current_digest:
                raise PartialMergeError(f"fragment-{original_index}-conflicting-duplicate")
            continue
        received[original_index] = path

    aggregate_indexes: list[int] = []
    for index, attempt in enumerate(attempts):
        aggregate_indexes.extend(_restore_png_aggregate_attempt(
            stage_dir, attempt, attempts[index + 1] if index + 1 < len(attempts) else None,
            int(source_fragment_count) if source_fragment_count is not None else (
                int(expected_fragment_count) if expected_fragment_count is not None else -1
            ),
            received, derived_dir,
            include_until_fragment=(
                int(expected_fragment_count) if expected_fragment_count is not None else None
            ),
        ))
    if aggregate_indexes and expected_fragment_count is None:
        raise PartialMergeError("png-itxt-aggregate-expected-fragment-count-required")
    return received, init_by_directory.get("")



def _publish_exclusive(
    source: Path, final_path: Path, *, expected_sha256: str | None = None,
    partial: bool = True,
) -> tuple[Path, str]:
    """Publish without overwrite; prefer a same-volume hard link over a media-sized copy."""
    source = Path(source)
    final_path = Path(final_path)
    if not source.is_file() or source.is_symlink():
        raise PartialMergeError("publish-source-is-not-a-regular-file")
    if partial:
        stem = final_path.stem
        base_stem = stem if stem.endswith(" (부분)") else stem + " (부분)"
        suffixes = range(1, 101)
    else:
        suffixes = range(1, 2)
    final_path.parent.mkdir(parents=True, exist_ok=True)
    for suffix in suffixes:
        if partial:
            name = f"{base_stem}.mp4" if suffix == 1 else f"{base_stem} {suffix}.mp4"
            candidate = final_path.with_name(name)
        else:
            candidate = final_path
        try:
            # Atomic no-overwrite publication without duplicating the media bytes.
            os.link(source, candidate)
        except FileExistsError:
            if partial:
                continue
            raise
        except OSError:
            # Cross-volume, network-share, or unsupported hard links use the
            # original exclusive-copy fallback. Source is retained until verified.
            try:
                descriptor = os.open(
                    str(candidate), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600
                )
            except FileExistsError:
                if partial:
                    continue
                raise
            try:
                digest = hashlib.sha256()
                with os.fdopen(descriptor, "wb") as target, source.open("rb") as input_stream:
                    for block in iter(lambda: input_stream.read(1024 * 1024), b""):
                        target.write(block)
                        digest.update(block)
                    target.flush()
                    os.fsync(target.fileno())
                copied_sha256 = digest.hexdigest()
                if expected_sha256 and copied_sha256 != expected_sha256:
                    raise PartialMergeError("published-output-copy-sha256-mismatch")
                return candidate, copied_sha256
            except Exception:
                try:
                    candidate.unlink()
                except OSError:
                    pass
                raise
        try:
            linked_sha256 = _sha256(candidate)
            if expected_sha256 and linked_sha256 != expected_sha256:
                raise PartialMergeError("published-output-hardlink-sha256-mismatch")
            return candidate, linked_sha256
        except Exception:
            try:
                candidate.unlink()
            except OSError:
                pass
            raise
    raise FileExistsError("could-not-reserve-unique-partial-output-path")

def _hidden_console_kwargs() -> dict:
    """Hide console windows for synchronous FFmpeg/FFprobe helpers on Windows."""
    if os.name != "nt":
        return {}
    startupinfo = subprocess.STARTUPINFO()
    startupinfo.dwFlags |= getattr(subprocess, "STARTF_USESHOWWINDOW", 1)
    startupinfo.wShowWindow = getattr(subprocess, "SW_HIDE", 0)
    return {
        "startupinfo": startupinfo,
        "creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0),
    }


def _run_ffmpeg_copy_mux_from_ts_chunks(
    ffmpeg_path: Path,
    candidate: Path,
    source_chunks: Iterable[bytes],
    *,
    timeout: int = 240,
) -> dict:
    """Copy-remux validated TS chunks via stdin with bounded memory and no joined TS file."""
    args = [
        str(ffmpeg_path), "-hide_banner", "-v", "error", "-y", "-copyts",
        "-f", "mpegts", "-i", "pipe:0",
        "-map", "0:v:0", "-map", "0:a:0", "-c", "copy",
        "-avoid_negative_ts", "disabled", "-movflags", "+faststart",
        "-f", "mp4", str(candidate),
    ]
    digest = hashlib.sha256()
    total_bytes = 0
    process = None
    writer_thread = None
    writer_error = []
    mux_started = time.perf_counter()
    with tempfile.TemporaryFile(mode="w+b") as stderr_buffer:
        try:
            process = subprocess.Popen(
                args,
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=stderr_buffer,
                **_hidden_console_kwargs(),
            )
            if process.stdin is None:
                raise PartialMergeError("mpegts-copy-remux-stdin-unavailable")

            def write_source_chunks():
                nonlocal total_bytes
                try:
                    for chunk in source_chunks:
                        if not isinstance(chunk, (bytes, bytearray, memoryview)):
                            raise PartialMergeError("mpegts-copy-remux-input-chunk-invalid")
                        view = memoryview(chunk)
                        for offset in range(0, len(view), 1024 * 1024):
                            block = view[offset:offset + 1024 * 1024]
                            if not block:
                                continue
                            if process.poll() is not None:
                                raise PartialMergeError("mpegts-copy-remux-exited-before-input-complete")
                            process.stdin.write(block)
                            digest.update(block)
                            total_bytes += len(block)
                except BaseException as exc:
                    writer_error.append(exc)
                finally:
                    try:
                        if process.stdin is not None and not process.stdin.closed:
                            process.stdin.close()
                    except Exception:
                        pass

            writer_thread = threading.Thread(
                target=write_source_chunks,
                name="LSR-HLS-TS-Fragment-Pipe",
                daemon=True,
            )
            writer_thread.start()
            try:
                return_code = process.wait(timeout=timeout)
            except subprocess.TimeoutExpired as exc:
                process.kill()
                process.wait()
                writer_thread.join(timeout=10)
                elapsed = time.perf_counter() - mux_started
                raise PartialMergeError(
                    f"mpegts-copy-remux-timeout:{timeout}s;"
                    f"input_bytes={total_bytes};elapsed_seconds={elapsed:.1f}"
                ) from exc
            writer_thread.join(timeout=10)
            if writer_thread.is_alive():
                process.kill()
                process.wait()
                writer_thread.join(timeout=10)
                raise PartialMergeError("mpegts-copy-remux-input-writer-did-not-stop")
            if writer_error:
                error = writer_error[0]
                raise PartialMergeError(
                    f"mpegts-copy-remux-input-writer-failed:{type(error).__name__}:{str(error)[:160]}"
                ) from error
        except Exception:
            if process is not None:
                try:
                    if process.stdin is not None and not process.stdin.closed:
                        process.stdin.close()
                except Exception:
                    pass
                try:
                    if process.poll() is None:
                        process.kill()
                    process.wait(timeout=10)
                except Exception:
                    pass
            if writer_thread is not None and writer_thread.is_alive():
                writer_thread.join(timeout=10)
            raise
        stderr_buffer.flush()
        stderr_buffer.seek(0)
        stderr_text = stderr_buffer.read().decode("utf-8", "replace")
    if return_code != 0:
        raise PartialMergeError("mpegts-copy-remux-failed:" + stderr_text[-400:])
    return {
        "source_sha256": digest.hexdigest(),
        "source_bytes": total_bytes,
        "input_mode": "validated-fragment-chunks",
        "joined_source_file_created": False,
    }


def _run_checked(args: list[str], timeout: int) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(
            args, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace", timeout=timeout,
            check=False, **_hidden_console_kwargs(),
        )
    except subprocess.TimeoutExpired as exc:
        raise PartialMergeError(f"media-validation-timeout:{timeout}s") from exc


def _validate_mp4(path: Path, ffmpeg_path: Path, ffprobe_path: Path) -> dict:
    if not Path(path).is_file() or Path(path).stat().st_size < 4096:
        raise PartialMergeError("partial-mp4-size-invalid")
    probe = _run_checked([
        str(ffprobe_path), "-v", "error", "-show_streams", "-show_format",
        "-of", "json", str(path),
    ], timeout=90)
    if probe.returncode != 0:
        raise PartialMergeError("partial-mp4-ffprobe-failed:" + probe.stderr[-300:])
    try:
        metadata = json.loads(probe.stdout)
    except (TypeError, ValueError) as exc:
        raise PartialMergeError("partial-mp4-ffprobe-json-invalid") from exc
    streams = metadata.get("streams") or []
    video = [item for item in streams if item.get("codec_type") == "video"]
    audio = [item for item in streams if item.get("codec_type") == "audio"]
    if not video or not audio:
        raise PartialMergeError("partial-mp4-requires-video-and-audio")
    fmt = metadata.get("format") or {}
    try:
        duration = float(fmt.get("duration") or 0.0)
    except (TypeError, ValueError):
        duration = 0.0
    if duration <= 0:
        raise PartialMergeError("partial-mp4-duration-invalid")

    decode = _run_checked([
        str(ffmpeg_path), "-hide_banner", "-v", "error", "-xerror", "-err_detect", "explode",
        "-i", str(path), "-map", "0:v:0", "-map", "0:a:0", "-f", "null", os.devnull,
    ], timeout=240)
    if decode.returncode != 0:
        raise PartialMergeError("partial-mp4-full-av-decode-failed:" + decode.stderr[-400:])
    return {
        "duration_seconds": duration,
        "video_codec": str(video[0].get("codec_name") or ""),
        "audio_codec": str(audio[0].get("codec_name") or ""),
        "video_width": int(video[0].get("width") or 0),
        "video_height": int(video[0].get("height") or 0),
        "audio_channels": int(audio[0].get("channels") or 0),
        "size_bytes": Path(path).stat().st_size,
    }


def assemble_partial_output(
    stage_dir: Path,
    final_path: Path,
    ffmpeg_path: Path,
    ffprobe_path: Path,
    *,
    expected_fragment_count: int,
    missing_fragments: list[int],
    attempts: list[dict],
    source_playlist_sha256: str,
    work_dir: Path | None = None,
    source_fragment_count: int | None = None,
    truncated_before_fragment: int | None = None,
    blocked_http_status: int | None = None,
    allow_complete: bool = False,
    complete_output_path: Path | None = None,
) -> dict:
    """Validate original+suffix fragments and publish a no-overwrite, fully decoded partial MP4."""
    assembly_started = time.perf_counter()
    stage_dir = Path(stage_dir).resolve()
    separate_work_dir = work_dir is not None
    work_dir = Path(work_dir).resolve() if separate_work_dir else stage_dir
    if separate_work_dir:
        if work_dir == stage_dir or stage_dir in work_dir.parents or work_dir in stage_dir.parents:
            raise PartialMergeError("partial-merge-work-dir-must-be-separate-from-stage")
    work_dir.mkdir(parents=True, exist_ok=True)
    ffmpeg_path = Path(ffmpeg_path)
    ffprobe_path = Path(ffprobe_path)
    if not stage_dir.is_dir():
        raise PartialMergeError("vod-stage-directory-missing")
    if not ffmpeg_path.is_file() or not ffprobe_path.is_file():
        raise PartialMergeError("ffmpeg-or-ffprobe-not-found")
    missing = sorted(set(int(value) for value in missing_fragments))
    source_count = int(source_fragment_count if source_fragment_count is not None else expected_fragment_count)
    if source_count < expected_fragment_count:
        raise PartialMergeError("source-fragment-count-before-expected-prefix")
    if allow_complete:
        if missing or truncated_before_fragment is not None or blocked_http_status is not None:
            raise PartialMergeError("complete-output-cannot-have-missing-or-blocked-fragments")
        if source_count != expected_fragment_count or complete_output_path is None:
            raise PartialMergeError("complete-output-requires-exact-source-count-and-private-target")
        complete_target = Path(complete_output_path).resolve()
        if complete_target == stage_dir or stage_dir not in complete_target.parents:
            raise PartialMergeError("complete-output-target-must-be-inside-private-stage")
    else:
        if truncated_before_fragment is not None:
            stop_before = int(truncated_before_fragment)
            if stop_before < 2 or stop_before > source_count or stop_before != expected_fragment_count + 1:
                raise PartialMergeError("partial-prefix-stop-boundary-invalid")
            if blocked_http_status == 404:
                raise PartialMergeError("confirmed-404-must-be-recorded-as-missing-fragment")
            if any(value < 1 or value >= stop_before for value in missing):
                raise PartialMergeError("partial-prefix-missing-fragment-outside-prefix")
        elif not missing:
            raise PartialMergeError("missing-fragment-list-invalid")
        if any(value < 1 or value > expected_fragment_count for value in missing):
            raise PartialMergeError("missing-fragment-list-invalid")
    fragment_collection_started = time.perf_counter()
    received, _unused = _collect_complete_fragment_files(
        stage_dir, attempts, expected_fragment_count=expected_fragment_count,
        derived_dir=work_dir, source_fragment_count=source_count,
    )
    fragment_collection_seconds = time.perf_counter() - fragment_collection_started
    map_path = received.get(1)
    first_path = map_path or received.get(1)
    if not first_path:
        raise PartialMergeError("no-complete-ytdlp-fragment-backups-found")

    with first_path.open("rb") as first_stream:
        first_bytes = first_stream.read(32)
    fmp4 = len(first_bytes) >= 8 and first_bytes[4:8] == b"ftyp"
    first_is_png_itxt = first_bytes.startswith(_PNG_SIGNATURE)
    if not fmp4 and not first_is_png_itxt and not _looks_like_ts_fragment(first_path):
        raise PartialMergeError("unsupported-first-fragment-format")
    # These maps are also referenced by the common report/cleanup path for fMP4.
    normalized_received: dict[int, Path] = {}
    png_itxt_restore_reports: dict[int, dict] = {}
    stage_metrics = {
        "fragment_collection_seconds": fragment_collection_seconds,
        "png_transport_decode_seconds": 0.0,
        "ts_fragment_validation_seconds": 0.0,
        "ffmpeg_copy_remux_seconds": 0.0,
        "mp4_full_av_validation_seconds": 0.0,
    }
    source_file_bytes = sum(max(0, int(path.stat().st_size)) for path in received.values())

    if fmp4:
        if map_path is None:
            raise PartialMergeError("fmp4-initialization-fragment-missing")
        init_report = inspect_fmp4_init(map_path)
        media_ordinals = list(range(2, expected_fragment_count + 1))
        expected_media = set(media_ordinals)
        received_media = {index for index in received if index >= 2}
        missing_media = set(missing) & expected_media
        unexplained = expected_media - received_media - missing_media
        if unexplained:
            raise PartialMergeError("fmp4-unrecorded-fragment-gaps:" + ",".join(map(str, sorted(unexplained))))
        if received_media & missing_media:
            raise PartialMergeError("fmp4-missing-fragment-also-present")
        timeline: dict[int, tuple[int, int]] = {}
        seen_tracks: set[int] = set()
        candidate = work_dir / f"vod_404_candidate_{uuid.uuid4().hex[:10]}.mp4"
        # Construct the MP4 candidate directly; do not keep a second joined MP4.
        source_digest = hashlib.sha256()
        with candidate.open("xb") as output:
            with map_path.open("rb") as init_stream:
                while True:
                    block = init_stream.read(1024 * 1024)
                    if not block:
                        break
                    output.write(block)
                    source_digest.update(block)
            for index in sorted(received_media):
                path = received[index]
                reports = inspect_fmp4_fragment(path, init_report)
                for report in reports:
                    track_id = report["track_id"]
                    seen_tracks.add(track_id)
                    previous = timeline.get(track_id)
                    if previous is not None:
                        previous_time, previous_duration = previous
                        if report["decode_time"] < previous_time + previous_duration:
                            raise PartialMergeError(f"fmp4-track-{track_id}-tfdt-overlap-or-backwards")
                    timeline[track_id] = (report["decode_time"], report["duration"])
                with path.open("rb") as fragment_stream:
                    while True:
                        block = fragment_stream.read(1024 * 1024)
                        if not block:
                            break
                        output.write(block)
                        source_digest.update(block)
            output.flush()
            os.fsync(output.fileno())
        if seen_tracks != set(init_report["tracks"]):
            raise PartialMergeError("fmp4-audio-or-video-track-fragments-incomplete")
        joined_source_sha256 = source_digest.hexdigest()
        joined_source_path = ""
        for attempt in attempts:
            subdir = str(attempt.get("subdir") or "")
            if int(attempt.get("map_count", 0)) == 1:
                duplicate_init = stage_dir / subdir / "download.mp4.part-Frag1"
                if duplicate_init.is_file() and _sha256(duplicate_init) != _sha256(map_path):
                    raise PartialMergeError("fmp4-initialization-description-changed-between-attempts")
        media_kind = "fmp4"
    else:
        if 1 in received and _FRAGMENT_NAME.fullmatch(received[1].name) is None:
            raise PartialMergeError("mpegts-first-fragment-name-invalid")
        expected_media = set(range(1, expected_fragment_count + 1))
        missing_media = set(missing)
        received_media = set(received)
        unexplained = expected_media - received_media - missing_media
        if unexplained:
            raise PartialMergeError("mpegts-unrecorded-fragment-gaps:" + ",".join(map(str, sorted(unexplained))))
        if received_media & missing_media:
            raise PartialMergeError("mpegts-missing-fragment-also-present")
        if not received_media:
            raise PartialMergeError("mpegts-no-received-fragments")
        reports = []
        signature = None
        previous_pts: dict[int, int] = {}
        previous_dts: dict[int, int] = {}
        png_itxt_restore_reports: dict[int, dict] = {}

        def record_fragment_report(index: int, report: dict) -> None:
            nonlocal signature
            if not report.get("valid"):
                raise PartialMergeError(f"mpegts-fragment-{index}-invalid:{report.get('reason')}")
            if signature is None:
                signature = report["signature"]
            for pid, pts in report["first_pts"].items():
                if pid not in report["audio_pids"]:
                    # Video PTS may legitimately reorder with B-frames. DTS remains
                    # the decode-order clock checked below.
                    continue
                previous = previous_pts.get(pid)
                if previous is not None:
                    delta = (pts - previous) & ((1 << 33) - 1)
                    if delta > (1 << 32):
                        raise PartialMergeError(f"mpegts-audio-pid-{pid}-pts-backwards-across-fragments")
            for pid, dts in report["first_dts"].items():
                previous = previous_dts.get(pid)
                if previous is not None:
                    delta = (dts - previous) & ((1 << 33) - 1)
                    if delta > (1 << 32):
                        raise PartialMergeError(f"mpegts-pid-{pid}-dts-backwards-across-fragments")
            previous_pts.update(report["last_pts"])
            previous_dts.update(report["last_dts"])
            reports.append(report)

        def iter_validated_ts_chunks():
            for index in sorted(received_media):
                source_fragment = received[index]
                if is_png_itxt_ts_file(source_fragment):
                    try:
                        source_size = source_fragment.stat().st_size
                        if source_size <= 0 or source_size > _MAX_PNG_FILE_BYTES:
                            raise PngItxtTsError("png-transport-file-size-invalid")
                        decode_started = time.perf_counter()
                        png_bytes = source_fragment.read_bytes()
                        ts_bytes, transport_kind = decode_png_transport_ts_bytes_with_kind(png_bytes)
                        stage_metrics["png_transport_decode_seconds"] += time.perf_counter() - decode_started
                    except (PngItxtTsError, OSError) as exc:
                        evidence = png_itxt_structure_diagnostics(source_fragment)
                        evidence_summary = (
                            f"png_chunks={evidence.get('chunk_count', 0)};"
                            f"itxt={evidence.get('itxt_count', 0)};"
                            f"payload_keys={evidence.get('payload_keyword_count', 0)};"
                            f"other_itxt={evidence.get('other_itxt_count', 0)};"
                            f"crc_valid={evidence.get('crc_valid', False)};"
                            f"iend_valid={evidence.get('iend_valid', False)};"
                            f"scan={evidence.get('reason', 'unknown')}"
                        )
                        raise PartialMergeError(
                            f"mpegts-fragment-{index}-png-transport-restore-failed:"
                            f"{str(exc)[:140]};{evidence_summary}"
                        ) from exc
                    restored_sha256 = hashlib.sha256(ts_bytes).hexdigest()
                    png_itxt_restore_reports[index] = {
                        "source_path": str(source_fragment),
                        "source_sha256": hashlib.sha256(png_bytes).hexdigest(),
                        "restored_path": "",
                        "restored_sha256": restored_sha256,
                        "restored_bytes": len(ts_bytes),
                        "transport_kind": transport_kind,
                        "restored_in_memory": True,
                    }
                    inspect_started = time.perf_counter()
                    report = inspect_ts_fragment_bytes(ts_bytes, expected_signature=signature)
                    stage_metrics["ts_fragment_validation_seconds"] += time.perf_counter() - inspect_started
                    record_fragment_report(index, report)
                    # One PNG fragment is restored and validated in memory; only
                    # this fragment's bytes are yielded to FFmpeg before advancing.
                    yield ts_bytes
                else:
                    if not _looks_like_ts_fragment(source_fragment):
                        raise PartialMergeError(f"mpegts-fragment-{index}-format-unknown")
                    inspect_started = time.perf_counter()
                    report = inspect_ts_fragment(source_fragment, expected_signature=signature)
                    stage_metrics["ts_fragment_validation_seconds"] += time.perf_counter() - inspect_started
                    record_fragment_report(index, report)
                    with source_fragment.open("rb") as stream:
                        while True:
                            block = stream.read(1024 * 1024)
                            if not block:
                                break
                            yield block

        media_kind = "mpegts"
        candidate = work_dir / f"vod_404_candidate_{uuid.uuid4().hex[:10]}.mp4"
        # Reserve a private UUID path. FFmpeg overwrites only this file created by
        # this invocation, and consumes validated source fragments in order.
        with candidate.open("xb"):
            pass
        mux_timeout = _FFMPEG_COPY_REMUX_TIMEOUT_SECONDS
        mux_started = time.perf_counter()
        try:
            mux_result = _run_ffmpeg_copy_mux_from_ts_chunks(
                ffmpeg_path,
                candidate,
                iter_validated_ts_chunks(),
                timeout=mux_timeout,
            )
        except PartialMergeError as mux_exc:
            stage_metrics["ffmpeg_copy_remux_seconds"] = time.perf_counter() - mux_started
            stage_seconds = ",".join(
                f"{name}:{float(value):.1f}"
                for name, value in (
                    ("collect", stage_metrics["fragment_collection_seconds"]),
                    ("png", stage_metrics["png_transport_decode_seconds"]),
                    ("ts", stage_metrics["ts_fragment_validation_seconds"]),
                    ("mux", stage_metrics["ffmpeg_copy_remux_seconds"]),
                    ("av", stage_metrics["mp4_full_av_validation_seconds"]),
                )
            )
            raise PartialMergeError(
                f"{str(mux_exc)[:120]};stage_seconds={stage_seconds};"
                f"assembly_seconds={time.perf_counter() - assembly_started:.1f}"
            ) from mux_exc
        stage_metrics["ffmpeg_copy_remux_seconds"] = time.perf_counter() - mux_started
        joined_source_sha256 = str(mux_result["source_sha256"])
        joined_source_path = ""


    validation_started = time.perf_counter()
    try:
        validation = _validate_mp4(candidate, ffmpeg_path, ffprobe_path)
    except PartialMergeError as validation_exc:
        stage_metrics["mp4_full_av_validation_seconds"] = time.perf_counter() - validation_started
        stage_seconds = ",".join(
            f"{name}:{float(value):.1f}"
            for name, value in (
                ("collect", stage_metrics["fragment_collection_seconds"]),
                ("png", stage_metrics["png_transport_decode_seconds"]),
                ("ts", stage_metrics["ts_fragment_validation_seconds"]),
                ("mux", stage_metrics["ffmpeg_copy_remux_seconds"]),
                ("av", stage_metrics["mp4_full_av_validation_seconds"]),
            )
        )
        raise PartialMergeError(
            f"{str(validation_exc)[:120]};stage_seconds={stage_seconds};"
            f"assembly_seconds={time.perf_counter() - assembly_started:.1f}"
        ) from validation_exc
    stage_metrics["mp4_full_av_validation_seconds"] = time.perf_counter() - validation_started
    publish_target = Path(complete_output_path) if allow_complete else Path(final_path)
    published, candidate_sha256 = _publish_exclusive(
        candidate, publish_target, partial=not allow_complete,
    )
    try:
        published_sha256 = _sha256(published)
        if published_sha256 != candidate_sha256:
            raise PartialMergeError("published-partial-output-sha256-mismatch")
    except Exception:
        # Remove only the just-created O_EXCL path if its copy cannot be verified.
        try:
            published.unlink()
        except OSError:
            pass
        raise
    try:
        candidate_published_by_hardlink = os.path.samefile(candidate, published)
    except OSError:
        candidate_published_by_hardlink = False
    result = {
        "partial": not allow_complete,
        "media_kind": media_kind,
        "missing_fragments": missing,
        "received_fragment_ranges": _join_ranges(received_media),
        "received_fragment_indexes": sorted(received_media),
        "expected_fragment_count": int(expected_fragment_count),
        "source_fragment_count": source_count,
        "truncated_before_fragment": (
            int(truncated_before_fragment) if truncated_before_fragment is not None else None
        ),
        "blocked_http_status": (
            int(blocked_http_status) if blocked_http_status is not None else None
        ),
        "source_playlist_sha256": str(source_playlist_sha256 or ""),
        "joined_source_path": joined_source_path,
        "joined_source_sha256": joined_source_sha256,
        "joined_source_storage": (
            "candidate-file" if media_kind == "fmp4" else "streamed-to-ffmpeg-pipe"
        ),
        "joined_source_file_created": False,
        "validated_candidate_path": str(candidate),
        "candidate_published_by_hardlink": candidate_published_by_hardlink,
        "output_path": str(published),
        "output_sha256": published_sha256,
        "validation": validation,
        "source_fragment_file_bytes": int(source_file_bytes),
        "ffmpeg_copy_remux_timeout_seconds": int(mux_timeout) if media_kind == "mpegts" else 0,
        "stage_timing_seconds": {key: round(float(value), 3) for key, value in stage_metrics.items()},
        "total_assembly_seconds": round(time.perf_counter() - assembly_started, 3),
        "png_transport_restored_fragment_indexes": sorted(png_itxt_restore_reports),
        "png_transport_restored_bytes": sum(
            int(item.get("restored_bytes", 0)) for item in png_itxt_restore_reports.values()
        ),
        "png_transport_restore_reports": png_itxt_restore_reports,
        "png_itxt_restored_fragment_indexes": sorted(
            index for index, item in png_itxt_restore_reports.items()
            if item.get("transport_kind") == "png-itxt-base64"
        ),
        "png_itxt_restored_bytes": sum(
            int(item.get("restored_bytes", 0)) for item in png_itxt_restore_reports.values()
            if item.get("transport_kind") == "png-itxt-base64"
        ),
        "png_itxt_restore_reports": {
            index: item for index, item in png_itxt_restore_reports.items()
            if item.get("transport_kind") == "png-itxt-base64"
        },
        "png_tiktikpx_restored_fragment_indexes": sorted(
            index for index, item in png_itxt_restore_reports.items()
            if item.get("transport_kind") == "tiktikpx-png-idat-gzip"
        ),
        "png_tiktikpx_restored_bytes": sum(
            int(item.get("restored_bytes", 0)) for item in png_itxt_restore_reports.values()
            if item.get("transport_kind") == "tiktikpx-png-idat-gzip"
        ),
        "png_tiktikpx_restore_reports": {
            index: item for index, item in png_itxt_restore_reports.items()
            if item.get("transport_kind") == "tiktikpx-png-idat-gzip"
        },
        "png_transport_aggregate_restored_fragment_indexes": sorted(
            index for index, path in received.items()
            if path.name.startswith("vod_png_transport_aggregate_")
        ),
        "png_transport_aggregate_restored_bytes": sum(
            path.stat().st_size for path in received.values()
            if path.name.startswith("vod_png_transport_aggregate_")
        ),
        "png_transport_restored_in_memory_fragment_indexes": sorted(
            index for index, item in png_itxt_restore_reports.items()
            if item.get("restored_in_memory")
        ),
        "png_transport_restored_in_memory_count": sum(
            1 for item in png_itxt_restore_reports.values()
            if item.get("restored_in_memory")
        ),
        "png_transport_restored_in_memory_bytes": sum(
            int(item.get("restored_bytes", 0) or 0)
            for item in png_itxt_restore_reports.values()
            if item.get("restored_in_memory")
        ),
        "png_itxt_aggregate_restored_fragment_indexes": [],
        "png_itxt_aggregate_restored_bytes": 0,
        "stage_preserved": True,
        "work_dir_path": str(work_dir),
    }
    # Remove only files we generated from source fragments, and only after the
    # remux, full A/V decode, and published-output SHA-256 checks have all passed.
    # Original PNG/TS FragmentFD backups and continuation aggregate files remain.
    # Aggregate-restored TS files are regenerable derivatives. Per-fragment PNG
    # inputs are decoded in memory and never get a persistent TS copy.
    derived_paths = {
        path for path in received.values()
        if Path(path).name.startswith("vod_png_transport_aggregate_")
    }
    derived_paths.add(candidate)
    removed_derived_bytes = 0
    removed_derived_count = 0
    for derived_path in sorted(derived_paths, key=lambda item: str(item)):
        try:
            if derived_path.is_file() and not derived_path.is_symlink():
                if not (derived_path == candidate and candidate_published_by_hardlink):
                    removed_derived_bytes += derived_path.stat().st_size
                derived_path.unlink()
                removed_derived_count += 1
        except OSError:
            # A locked derived file remains as a regenerable diagnostic artifact;
            # it is never grounds for deleting any original fragment.
            pass
    result["derived_temp_files_removed_after_validation"] = removed_derived_count
    result["derived_temp_bytes_freed_after_validation"] = removed_derived_bytes
    result["validated_candidate_removed_after_validation"] = not candidate.exists()
    result["source_fragment_backups_preserved"] = True

    report_name = "lsr_vod_403_complete_recovery.json" if allow_complete else "lsr_vod_404_partial_recovery.json"
    report_path = work_dir / report_name
    if report_path.exists():
        report_path = work_dir / f"lsr_vod_404_partial_recovery_{uuid.uuid4().hex[:8]}.json"
    try:
        report_path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        result["report_path"] = str(report_path)
        result["report_written"] = True
    except OSError as report_exc:
        result["report_path"] = ""
        result["report_written"] = False
        result["report_write_error"] = f"{type(report_exc).__name__}:{str(report_exc)[:160]}"
    return result

def assemble_partial_prefix_before_blocked_fragment(
    stage_dir: Path,
    final_path: Path,
    ffmpeg_path: Path,
    ffprobe_path: Path,
    *,
    source_fragment_count: int,
    stop_before_fragment: int,
    missing_fragments: list[int],
    attempts: list[dict],
    source_playlist_sha256: str,
    blocked_http_status: int | None,
    work_dir: Path | None = None,
) -> dict:
    """Publish only the fully-accounted prefix preceding a non-404 blocked fragment.

    The blocked fragment is a terminal boundary, not a synthetic/missing 404 ordinal.
    Only independently confirmed earlier 404 ordinals may appear in missing_fragments.
    Every other ordinal before the boundary must exist and pass the normal strict
    TS/fMP4, timestamp, full A/V decode, and SHA-256 checks.
    """
    try:
        source_count = int(source_fragment_count)
        stop_before = int(stop_before_fragment)
        status = int(blocked_http_status) if blocked_http_status is not None else None
        missing = sorted(set(int(value) for value in missing_fragments))
    except (TypeError, ValueError, OverflowError) as exc:
        raise PartialMergeError("partial-prefix-boundary-values-invalid") from exc
    if source_count < 2 or stop_before < 2 or stop_before > source_count:
        raise PartialMergeError("partial-prefix-stop-boundary-invalid")
    if status == 404:
        raise PartialMergeError("confirmed-404-must-use-normal-gap-recovery")
    if any(value < 1 or value >= stop_before for value in missing):
        raise PartialMergeError("partial-prefix-missing-fragment-outside-prefix")
    prefix_end = stop_before - 1
    return assemble_partial_output(
        stage_dir,
        final_path,
        ffmpeg_path,
        ffprobe_path,
        expected_fragment_count=prefix_end,
        missing_fragments=missing,
        attempts=attempts,
        source_playlist_sha256=source_playlist_sha256,
        work_dir=work_dir,
        source_fragment_count=source_count,
        truncated_before_fragment=stop_before,
        blocked_http_status=status,
    )

