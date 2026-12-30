"""Disk HLS session-part preservation and lossless fMP4 joining."""
from __future__ import annotations

import os
import subprocess
import struct
import mmap
import hashlib
import shutil
import tempfile
import time
import uuid
from fractions import Fraction
from pathlib import Path
from typing import Callable, Iterable


def preserve_disk_hls_part(
    source_path: str | Path,
    output_handle,
    folder: str | Path,
    base_stem: str,
    part_index: int,
    *,
    diagnostic: Callable[[str, str], None] | None = None,
) -> dict:
    """Close a disk HLS writer, then move its bytes to a collision-safe numbered part.

    A failed flush/close/stat/rename never authorizes deletion or a reconnect.
    Only a confirmed closed zero-byte output may be removed.
    """
    source = Path(source_path)
    target_folder = Path(folder or source.parent)
    result = {
        "path": source,
        "handle": output_handle,
        "handle_closed": output_handle is None,
        "size_known": False,
        "bytes": 0,
        "preserved": False,
        "renamed": False,
        "empty_removed": False,
        "error": "",
    }

    def emit(event: str, detail: str) -> None:
        if callable(diagnostic):
            try:
                diagnostic(event, detail)
            except Exception:
                pass

    flush_error = ""
    close_error = ""
    if output_handle is not None:
        try:
            output_handle.flush()
        except Exception as exc:
            flush_error = f"{type(exc).__name__}:{str(exc)[:140]}"
        try:
            output_handle.close()
            result["handle"] = None
            result["handle_closed"] = True
        except Exception as exc:
            close_error = f"{type(exc).__name__}:{str(exc)[:140]}"
            result["error"] = close_error

    if not result["handle_closed"]:
        try:
            result["bytes"] = max(0, int(source.stat().st_size))
            result["size_known"] = True
            result["preserved"] = True
        except OSError:
            pass
        emit("HLS_DISK_PART_CLOSE_FAILED",
             f"path={source}; bytes={result['bytes']}; original_preserved=True; error={close_error}")
        return result

    if flush_error:
        result["error"] = flush_error
        try:
            result["bytes"] = max(0, int(source.stat().st_size))
            result["size_known"] = True
            result["preserved"] = source.exists()
        except OSError:
            pass
        emit("HLS_DISK_PART_FLUSH_FAILED",
             f"path={source}; close_succeeded=True; bytes={result['bytes']}; "
             "original_preserved=True; reconnect_forbidden=True; " + flush_error)
        return result

    try:
        size = max(0, int(source.stat().st_size))
        result["size_known"] = True
        result["bytes"] = size
    except FileNotFoundError:
        result["size_known"] = True
        result["bytes"] = 0
        return result
    except OSError as exc:
        result["error"] = f"{type(exc).__name__}:{str(exc)[:140]}"
        result["preserved"] = True
        emit("HLS_DISK_PART_SIZE_UNVERIFIED",
             f"path={source}; close_succeeded=True; original_preserved=True; "
             f"error={result['error']}")
        return result

    if size == 0:
        try:
            source.unlink(missing_ok=True)
            result["empty_removed"] = True
            result["path"] = None
            emit("HLS_DISK_PART_EMPTY_REMOVED",
                 f"path={source}; bytes=0; handle_closed=True; size_confirmed=True")
        except OSError as exc:
            result["preserved"] = source.exists()
            result["error"] = f"{type(exc).__name__}:{str(exc)[:140]}"
            emit("HLS_DISK_PART_EMPTY_REMOVE_FAILED",
                 f"path={source}; original_preserved={result['preserved']}; error={result['error']}")
        return result

    try:
        target_folder.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        result["error"] = f"{type(exc).__name__}:{str(exc)[:140]}"
        result["preserved"] = source.exists()
        emit("HLS_DISK_PART_FOLDER_UNAVAILABLE",
             f"source_path={source}; original_preserved={result['preserved']}; "
             f"reconnect_forbidden=True; error={result['error']}")
        return result
    base = f"{base_stem}_part{max(1, int(part_index)):02d}"
    candidate = None
    for suffix in range(0, 10000):
        extra = "" if suffix == 0 else f" ({suffix})"
        proposed = target_folder / f"{base}{extra}.mp4"
        try:
            with proposed.open("xb"):
                pass
            candidate = proposed
            break
        except FileExistsError:
            continue
        except OSError as exc:
            result["error"] = f"{type(exc).__name__}:{str(exc)[:140]}"
            result["preserved"] = source.exists()
            emit("HLS_DISK_PART_RESERVATION_FAILED",
                 f"source_path={source}; original_preserved={result['preserved']}; "
                 f"error={result['error']}")
            return result

    if candidate is None:
        result["error"] = "part-filename-reservation-exhausted"
        result["preserved"] = source.exists()
        emit("HLS_DISK_PART_RESERVATION_FAILED",
             f"source_path={source}; original_preserved={result['preserved']}; "
             "reason=part-filename-reservation-exhausted")
        return result

    try:
        os.replace(source, candidate)
    except Exception as exc:
        # Remove only our own empty reservation. The original source remains untouched
        # when the atomic move fails.
        try:
            if candidate.exists() and candidate.stat().st_size == 0:
                candidate.unlink()
        except OSError:
            pass
        result["error"] = f"{type(exc).__name__}:{str(exc)[:160]}"
        result["preserved"] = source.exists()
        emit("HLS_DISK_PART_MOVE_FAILED",
             f"source_path={source}; reserved_target={candidate}; "
             f"original_preserved={result['preserved']}; error={result['error']}")
        return result

    # Once os.replace succeeds, the bytes live at candidate even if a subsequent
    # stat/readback fails. Never report the old source as preserved after that move.
    result.update(path=candidate, preserved=True, renamed=True)
    try:
        target_size = max(0, int(candidate.stat().st_size))
        result["size_known"] = True
        result["bytes"] = target_size
    except OSError as exc:
        result["size_known"] = False
        result["bytes"] = size
        result["error"] = f"{type(exc).__name__}:{str(exc)[:140]}"
        emit("HLS_DISK_PART_TARGET_SIZE_UNVERIFIED",
             f"path={candidate}; estimated_bytes={size}; moved_file_preserved=True; "
             f"error={result['error']}")
        return result

    if target_size != size:
        # Keep the moved bytes and report the discrepancy; never delete either copy.
        result["bytes"] = target_size
        result["error"] = f"part-size-mismatch-source-{size}-target-{target_size}"
        emit("HLS_DISK_PART_SIZE_MISMATCH",
             f"source_size={size}; target_size={target_size}; path={candidate}; "
             "moved_file_preserved=True")
        return result
    emit("HLS_DISK_PART_PRESERVED",
         f"part={candidate.name}; bytes={target_size}; handle_closed=True; "
         "source_deleted_only_by_successful_same-volume-move=True")
    return result


def _concat_quote(path: str | Path) -> str:
    """Quote a path for FFmpeg concat-demuxer syntax (UTF-8 list, forward slashes)."""
    value = Path(path).resolve().as_posix()
    return "file '" + value.replace("'", "'\\''") + "'\n"



class _Fmp4EpochIncompatible(ValueError):
    """The Epochs cannot be joined without changing source media timing or identity."""


def _bmff_boxes(data, start=0, end=None):
    end = len(data) if end is None else int(end)
    position = int(start)
    while position < end:
        if end - position < 8:
            raise _Fmp4EpochIncompatible("truncated-box-header")
        size = int.from_bytes(data[position:position + 4], "big")
        box_type = bytes(data[position + 4:position + 8]).decode("ascii", "replace")
        header_size = 8
        if size == 1:
            if end - position < 16:
                raise _Fmp4EpochIncompatible("truncated-extended-box-header")
            size = int.from_bytes(data[position + 8:position + 16], "big")
            header_size = 16
        elif size == 0:
            size = end - position
        if size < header_size or size > end - position:
            raise _Fmp4EpochIncompatible(f"invalid-{box_type}-box-size-{size}")
        yield (box_type, position, int(size), header_size, position + int(size))
        position += int(size)
    if position != end:
        raise _Fmp4EpochIncompatible("box-table-does-not-end-on-container-boundary")


def _bmff_children(data, parent):
    return list(_bmff_boxes(data, parent[1] + parent[3], parent[4]))


def _bmff_child(data, parent, box_type):
    return next((box for box in _bmff_children(data, parent) if box[0] == box_type), None)


def _bmff_raw(data, box):
    return bytes(data[box[1]:box[4]])


def _bmff_payload(data, box):
    return bytes(data[box[1] + box[3]:box[4]])


def _bmff_make_box(box_type, payload):
    kind = str(box_type).encode("ascii")
    if len(kind) != 4:
        raise _Fmp4EpochIncompatible("invalid-box-type")
    size = 8 + len(payload)
    if size > 0xFFFFFFFF:
        raise _Fmp4EpochIncompatible("rewritten-box-exceeds-32bit-size")
    return struct.pack(">I4s", size, kind) + bytes(payload)


def _bmff_u32(data, offset):
    if offset < 0 or offset + 4 > len(data):
        raise _Fmp4EpochIncompatible("truncated-32bit-field")
    return struct.unpack_from(">I", data, offset)[0]


def _bmff_i32(data, offset):
    if offset < 0 or offset + 4 > len(data):
        raise _Fmp4EpochIncompatible("truncated-signed-32bit-field")
    return struct.unpack_from(">i", data, offset)[0]


def _bmff_track_metadata(data, trak):
    tkhd = _bmff_child(data, trak, "tkhd")
    mdia = _bmff_child(data, trak, "mdia")
    if tkhd is None or mdia is None:
        raise _Fmp4EpochIncompatible("track-missing-tkhd-or-mdia")
    tkhd_payload = _bmff_payload(data, tkhd)
    tkhd_version = tkhd_payload[0] if tkhd_payload else 0
    track_id_offset = 20 if tkhd_version == 1 else 12
    width_offset = 88 if tkhd_version == 1 else 76
    height_offset = width_offset + 4
    if len(tkhd_payload) < height_offset + 4:
        raise _Fmp4EpochIncompatible("truncated-tkhd")
    track_id = _bmff_u32(tkhd_payload, track_id_offset)
    width = _bmff_u32(tkhd_payload, width_offset)
    height = _bmff_u32(tkhd_payload, height_offset)

    mdhd = _bmff_child(data, mdia, "mdhd")
    hdlr = _bmff_child(data, mdia, "hdlr")
    minf = _bmff_child(data, mdia, "minf")
    if mdhd is None or hdlr is None or minf is None:
        raise _Fmp4EpochIncompatible(f"track-{track_id}-missing-mdhd-hdlr-or-minf")
    mdhd_payload = _bmff_payload(data, mdhd)
    mdhd_version = mdhd_payload[0] if mdhd_payload else 0
    timescale_offset = 20 if mdhd_version == 1 else 12
    timescale = _bmff_u32(mdhd_payload, timescale_offset)
    hdlr_payload = _bmff_payload(data, hdlr)
    if len(hdlr_payload) < 12:
        raise _Fmp4EpochIncompatible(f"track-{track_id}-truncated-hdlr")
    handler = hdlr_payload[8:12].decode("ascii", "replace")

    stbl = _bmff_child(data, minf, "stbl")
    stsd = _bmff_child(data, stbl, "stsd") if stbl is not None else None
    if stsd is None:
        raise _Fmp4EpochIncompatible(f"track-{track_id}-missing-stsd")
    stsd_payload = _bmff_payload(data, stsd)
    if len(stsd_payload) < 8:
        raise _Fmp4EpochIncompatible(f"track-{track_id}-truncated-stsd")
    entry_count = _bmff_u32(stsd_payload, 4)
    entry_start = stsd[1] + stsd[3] + 8
    entries = list(_bmff_boxes(data, entry_start, stsd[4]))
    if entry_count != len(entries) or entry_count != 1:
        raise _Fmp4EpochIncompatible(
            f"track-{track_id}-requires-one-sample-description-per-source-epoch"
        )
    sample_entry = _bmff_raw(data, entries[0])
    entry_type = entries[0][0]
    compatibility_key, avcc = _bmff_sample_entry_key(sample_entry, handler, entry_type)
    sample_header_size = 16 if int.from_bytes(sample_entry[0:4], "big") == 1 else 8
    sample_payload = sample_entry[sample_header_size:]
    coded_width = coded_height = 0
    if handler == "vide" and entry_type in ("avc1", "avc3"):
        if len(sample_payload) < 78:
            raise _Fmp4EpochIncompatible(f"track-{track_id}-truncated-avc-visual-sample-entry")
        coded_width = int.from_bytes(sample_payload[24:26], "big")
        coded_height = int.from_bytes(sample_payload[26:28], "big")
        if not coded_width or not coded_height:
            raise _Fmp4EpochIncompatible(f"track-{track_id}-invalid-avc-coded-dimensions")
    return {
        "track_id": track_id,
        "handler": handler,
        "timescale": timescale,
        "width_fixed": width,
        "height_fixed": height,
        "coded_width": coded_width,
        "coded_height": coded_height,
        "entry_type": entry_type,
        "sample_entry": sample_entry,
        "compatibility_key": compatibility_key,
        "avcc": avcc,
        "stsd_box": stsd,
    }


def _bmff_sample_entry_key(raw_entry, handler, entry_type):
    if len(raw_entry) < 8:
        raise _Fmp4EpochIncompatible("truncated-sample-entry")
    header_size = 16 if int.from_bytes(raw_entry[0:4], "big") == 1 else 8
    payload = raw_entry[header_size:]
    if handler == "vide" and entry_type in ("avc1", "avc3"):
        fixed_size = 78
        if len(payload) < fixed_size:
            raise _Fmp4EpochIncompatible("truncated-avc-sample-entry")
        child_start = header_size + fixed_size
        child_boxes = list(_bmff_boxes(raw_entry, child_start, len(raw_entry)))
        avcc_boxes = [box for box in child_boxes if box[0] == "avcC"]
        if len(avcc_boxes) != 1:
            raise _Fmp4EpochIncompatible("avc-sample-entry-must-have-one-avcC")
        # Pixel dimensions are variable per visual sample description. Keep every
        # other VisualSampleEntry field in the compatibility key, and retain the
        # original width/height in each raw entry copied into the merged stsd.
        stable_fixed = bytearray(payload[:fixed_size])
        stable_fixed[24:28] = b"\x00\x00\x00\x00"
        non_config = tuple(
            (box[0], _bmff_raw(raw_entry, box))
            for box in child_boxes if box[0] != "avcC"
        )
        return ("video", entry_type, bytes(stable_fixed), non_config), _bmff_raw(raw_entry, avcc_boxes[0])
    if handler == "soun" and entry_type == "mp4a":
        fixed_size = 28
        if len(payload) < fixed_size:
            raise _Fmp4EpochIncompatible("truncated-mp4a-sample-entry")
        child_start = header_size + fixed_size
        child_boxes = list(_bmff_boxes(raw_entry, child_start, len(raw_entry)))
        esds_boxes = [box for box in child_boxes if box[0] == "esds"]
        if len(esds_boxes) != 1:
            raise _Fmp4EpochIncompatible("mp4a-sample-entry-must-have-one-esds")
        # Channel count and AudioSpecificConfig may change between Epochs; the
        # track timescale/sample rate must remain constant for exact tfdt mapping.
        stable_fixed = bytearray(payload[:fixed_size])
        stable_fixed[16:18] = b"\x00\x00"
        non_config = tuple(
            (box[0], _bmff_raw(raw_entry, box))
            for box in child_boxes if box[0] != "esds"
        )
        return ("audio", entry_type, bytes(stable_fixed), non_config), _bmff_raw(raw_entry, esds_boxes[0])
    if handler == "soun":
        return ("audio", entry_type, raw_entry), b""
    return (handler, entry_type, raw_entry), b""


def _bmff_parse_trex(data, moov):
    mvex = _bmff_child(data, moov, "mvex")
    result = {}
    if mvex is None:
        raise _Fmp4EpochIncompatible("moov-missing-mvex")
    for box in _bmff_children(data, mvex):
        if box[0] != "trex":
            continue
        payload = _bmff_payload(data, box)
        if len(payload) < 24:
            raise _Fmp4EpochIncompatible("truncated-trex")
        track_id = _bmff_u32(payload, 4)
        result[track_id] = {
            "description_index": _bmff_u32(payload, 8),
            "duration": _bmff_u32(payload, 12),
            "size": _bmff_u32(payload, 16),
            "flags": _bmff_u32(payload, 20),
        }
    return result


def _bmff_parse_init(data):
    top = list(_bmff_boxes(data, 0, len(data)))
    ftyp = next((box for box in top if box[0] == "ftyp"), None)
    moov = next((box for box in top if box[0] == "moov"), None)
    if ftyp is None or moov is None:
        raise _Fmp4EpochIncompatible("source-mp4-missing-ftyp-or-moov")
    tracks = {}
    for box in _bmff_children(data, moov):
        if box[0] != "trak":
            continue
        track = _bmff_track_metadata(data, box)
        if track["track_id"] in tracks:
            raise _Fmp4EpochIncompatible("duplicate-track-id-in-moov")
        if not track["timescale"]:
            raise _Fmp4EpochIncompatible(f"track-{track['track_id']}-timescale-is-zero")
        tracks[track["track_id"]] = track
    if not tracks:
        raise _Fmp4EpochIncompatible("moov-has-no-tracks")
    trex = _bmff_parse_trex(data, moov)
    if set(trex) != set(tracks):
        raise _Fmp4EpochIncompatible("trex-track-layout-does-not-match-moov")
    return {
        "top": top,
        "ftyp": _bmff_raw(data, ftyp),
        "moov": moov,
        "tracks": tracks,
        "trex": trex,
    }


def _bmff_read_tfhd(data, box):
    payload = _bmff_payload(data, box)
    if len(payload) < 8:
        raise _Fmp4EpochIncompatible("truncated-tfhd")
    flags = int.from_bytes(payload[1:4], "big")
    track_id = _bmff_u32(payload, 4)
    cursor = 8
    base_offset = None
    if flags & 0x000001:
        if cursor + 8 > len(payload):
            raise _Fmp4EpochIncompatible("truncated-tfhd-base-data-offset")
        base_offset = int.from_bytes(payload[cursor:cursor + 8], "big")
        cursor += 8
    description_index = None
    description_offset = None
    if flags & 0x000002:
        description_offset = cursor
        description_index = _bmff_u32(payload, cursor)
        cursor += 4
    default_duration = None
    if flags & 0x000008:
        default_duration = _bmff_u32(payload, cursor)
        cursor += 4
    if flags & 0x000010:
        cursor += 4
    if flags & 0x000020:
        cursor += 4
    if cursor > len(payload):
        raise _Fmp4EpochIncompatible("truncated-tfhd-optional-fields")
    return {
        "payload": payload,
        "flags": flags,
        "track_id": track_id,
        "base_offset": base_offset,
        "description_index": description_index,
        "description_offset": description_offset,
        "default_duration": default_duration,
    }


def _bmff_read_tfdt(data, box):
    payload = _bmff_payload(data, box)
    if len(payload) < 8:
        raise _Fmp4EpochIncompatible("truncated-tfdt")
    version = payload[0]
    if version == 1:
        if len(payload) < 12:
            raise _Fmp4EpochIncompatible("truncated-version1-tfdt")
        return int.from_bytes(payload[4:12], "big")
    if version != 0:
        raise _Fmp4EpochIncompatible(f"unsupported-tfdt-version-{version}")
    return _bmff_u32(payload, 4)


def _bmff_trun_duration(data, box, default_duration):
    payload = _bmff_payload(data, box)
    if len(payload) < 8:
        raise _Fmp4EpochIncompatible("truncated-trun")
    flags = int.from_bytes(payload[1:4], "big")
    sample_count = _bmff_u32(payload, 4)
    cursor = 8
    if flags & 0x000001:
        cursor += 4
    if flags & 0x000004:
        cursor += 4
    total_duration = 0
    for _ in range(sample_count):
        if flags & 0x000100:
            duration = _bmff_u32(payload, cursor)
            cursor += 4
        else:
            duration = default_duration
        if duration is None or duration <= 0:
            raise _Fmp4EpochIncompatible("fragment-sample-duration-unavailable")
        total_duration += duration
        if flags & 0x000200:
            cursor += 4
        if flags & 0x000400:
            cursor += 4
        if flags & 0x000800:
            cursor += 4
        if cursor > len(payload):
            raise _Fmp4EpochIncompatible("truncated-trun-sample-table")
    return total_duration


def _bmff_fragment_track_decode_starts(data, moof, part_init):
    """Return real tfdt decode starts keyed by source track ID."""
    starts = {}
    for traf in (box for box in _bmff_children(data, moof) if box[0] == "traf"):
        children = _bmff_children(data, traf)
        tfhd_box = next((box for box in children if box[0] == "tfhd"), None)
        tfdt_box = next((box for box in children if box[0] == "tfdt"), None)
        if tfhd_box is None or tfdt_box is None:
            raise _Fmp4EpochIncompatible("traf-missing-tfhd-or-tfdt-for-duration-inference")
        track_id = int(_bmff_read_tfhd(data, tfhd_box)["track_id"])
        if track_id not in part_init["tracks"] or track_id in starts:
            raise _Fmp4EpochIncompatible("unknown-or-duplicate-track-for-duration-inference")
        starts[track_id] = int(_bmff_read_tfdt(data, tfdt_box))
    return starts


def _bmff_fragment_missing_single_video_duration(data, moof, part_init):
    """Find the one-video-sample case that can be proven from the next real tfdt."""
    missing = {}
    traf_boxes = [box for box in _bmff_children(data, moof) if box[0] == "traf"]
    if not traf_boxes:
        raise _Fmp4EpochIncompatible("moof-has-no-traf")
    for traf in traf_boxes:
        children = _bmff_children(data, traf)
        tfhd_box = next((box for box in children if box[0] == "tfhd"), None)
        tfdt_box = next((box for box in children if box[0] == "tfdt"), None)
        truns = [box for box in children if box[0] == "trun"]
        if tfhd_box is None or tfdt_box is None or not truns:
            raise _Fmp4EpochIncompatible("traf-missing-tfhd-tfdt-or-trun")
        tfhd = _bmff_read_tfhd(data, tfhd_box)
        track_id = int(tfhd["track_id"])
        track = part_init["tracks"].get(track_id)
        if not isinstance(track, dict):
            raise _Fmp4EpochIncompatible(f"fragment-references-unknown-track-{track_id}")
        trex = part_init["trex"].get(track_id)
        if not isinstance(trex, dict):
            raise _Fmp4EpochIncompatible(f"fragment-track-{track_id}-missing-trex")
        default_duration = tfhd["default_duration"]
        if default_duration is None:
            default_duration = trex.get("duration")
        has_positive_default = default_duration is not None and int(default_duration) > 0

        missing_runs = []
        for trun in truns:
            payload = _bmff_payload(data, trun)
            if len(payload) < 8:
                raise _Fmp4EpochIncompatible("truncated-trun")
            flags = int.from_bytes(payload[1:4], "big")
            sample_count = _bmff_u32(payload, 4)
            cursor = 8
            if flags & 0x000001:
                cursor += 4
            if flags & 0x000004:
                cursor += 4
            if flags & 0x000100:
                if sample_count == 1:
                    if cursor + 4 > len(payload):
                        raise _Fmp4EpochIncompatible("truncated-trun-sample-duration")
                    if _bmff_u32(payload, cursor) == 0:
                        missing_runs.append(sample_count)
            elif not has_positive_default:
                missing_runs.append(sample_count)
        if not missing_runs:
            continue

        handler = str(track.get("handler") or "")
        total_samples = sum(_bmff_u32(_bmff_payload(data, trun), 4) for trun in truns)
        if (
            handler != "vide" or len(truns) != 1 or len(missing_runs) != 1
            or missing_runs[0] != 1 or total_samples != 1
        ):
            raise _Fmp4EpochIncompatible(
                f"fragment-sample-duration-unavailable-track-{track_id}-"
                f"handler-{handler}-samples-{total_samples}"
            )
        if track_id in missing:
            raise _Fmp4EpochIncompatible("moof-has-duplicate-missing-video-duration-track")
        missing[track_id] = int(_bmff_read_tfdt(data, tfdt_box))

    if len(missing) > 1:
        raise _Fmp4EpochIncompatible("moof-has-ambiguous-single-video-duration-inference")
    return missing


def _bmff_patch_single_video_sample_duration(data, moof, track_id, duration):
    """Add one proven duration to trun while retaining tfdt, sample bytes and all other fields."""
    duration = int(duration)
    if duration <= 0 or duration > 0xFFFFFFFF:
        raise _Fmp4EpochIncompatible("inferred-video-sample-duration-out-of-range")
    growth = 0
    rewritten_children = []
    found_track = False
    for child in _bmff_children(data, moof):
        if child[0] != "traf":
            rewritten_children.append(_bmff_raw(data, child))
            continue
        traf_children = []
        tfhd_box = next(
            (item for item in _bmff_children(data, child) if item[0] == "tfhd"),
            None,
        )
        if tfhd_box is None:
            raise _Fmp4EpochIncompatible("traf-missing-tfhd-for-duration-inference")
        current_track_id = int(_bmff_read_tfhd(data, tfhd_box)["track_id"])
        for item in _bmff_children(data, child):
            if item[0] != "trun" or current_track_id != int(track_id):
                traf_children.append(_bmff_raw(data, item))
                continue
            if found_track:
                raise _Fmp4EpochIncompatible("multiple-video-truns-for-inferred-duration")
            payload = bytearray(_bmff_payload(data, item))
            if len(payload) < 8 or _bmff_u32(payload, 4) != 1:
                raise _Fmp4EpochIncompatible("inferred-video-trun-is-not-one-sample")
            flags = int.from_bytes(payload[1:4], "big")
            cursor = 8
            if flags & 0x000001:
                cursor += 4
            if flags & 0x000004:
                cursor += 4
            if flags & 0x000100:
                if cursor + 4 > len(payload) or _bmff_u32(payload, cursor) != 0:
                    raise _Fmp4EpochIncompatible("video-trun-explicit-duration-not-zero")
                # Replace the explicit zero in place; keep data_offset and box size.
                payload[cursor:cursor + 4] = struct.pack(">I", duration)
            else:
                if cursor > len(payload):
                    raise _Fmp4EpochIncompatible("truncated-video-trun-before-duration-insertion")
                payload[cursor:cursor] = struct.pack(">I", duration)
                flags |= 0x000100
                payload[1:4] = flags.to_bytes(3, "big")
                growth += 4
            traf_children.append(_bmff_make_box("trun", payload))
            found_track = True
        rewritten_children.append(_bmff_make_box("traf", b"".join(traf_children)))

    if not found_track or growth not in (0, 4):
        raise _Fmp4EpochIncompatible("single-video-duration-patch-target-not-unique")
    # Every data_offset is relative to the moof and must follow its four-byte growth.
    adjusted_children = []
    for raw_child in rewritten_children:
        if raw_child[4:8] == b"traf":
            adjusted_children.append(
                _bmff_adjust_trun_offsets(raw_child, growth) if growth else raw_child
            )
        else:
            adjusted_children.append(raw_child)
    return _bmff_make_box("moof", b"".join(adjusted_children))


def _bmff_exact_video_sample_duration(current_dts, next_dts):
    """Return only a positive, representable delta between actual source decode times."""
    if next_dts is None:
        raise _Fmp4EpochIncompatible("single-video-sample-duration-unproven-no-next-dts")
    duration = int(next_dts) - int(current_dts)
    if duration <= 0 or duration > 0xFFFFFFFF:
        raise _Fmp4EpochIncompatible(
            f"single-video-sample-duration-unproven-invalid-dts-delta-{duration}"
        )
    return duration


def _bmff_fragment_track_timings(data, moof, part_init):
    timings = []
    traf_boxes = [box for box in _bmff_children(data, moof) if box[0] == "traf"]
    if not traf_boxes:
        raise _Fmp4EpochIncompatible("moof-has-no-traf")
    for traf in traf_boxes:
        children = _bmff_children(data, traf)
        tfhd_box = next((box for box in children if box[0] == "tfhd"), None)
        tfdt_box = next((box for box in children if box[0] == "tfdt"), None)
        truns = [box for box in children if box[0] == "trun"]
        if tfhd_box is None or tfdt_box is None or not truns:
            raise _Fmp4EpochIncompatible("traf-missing-tfhd-tfdt-or-trun")
        tfhd = _bmff_read_tfhd(data, tfhd_box)
        track_id = tfhd["track_id"]
        if track_id not in part_init["tracks"]:
            raise _Fmp4EpochIncompatible(f"fragment-references-unknown-track-{track_id}")
        trex = part_init["trex"][track_id]
        description_index = (
            tfhd["description_index"]
            if tfhd["description_index"] is not None
            else trex["description_index"]
        )
        if description_index != 1:
            raise _Fmp4EpochIncompatible(
                f"source-epoch-track-{track_id}-uses-multiple-internal-sample-descriptions"
            )
        if tfhd["base_offset"] is not None:
            raise _Fmp4EpochIncompatible("absolute-tfhd-base-data-offset-is-not-rewritable")
        if not (tfhd["flags"] & 0x020000) and len(traf_boxes) != 1:
            raise _Fmp4EpochIncompatible(
                "implicit-tfhd-base-requires-single-traf-per-moof"
            )
        # ISO BMFF defaults the base-data-offset of the first/only traf in a
        # moof to that moof's start. mux.js 7.1.1 emits exactly this one-traf
        # layout without setting default-base-is-moof; the merger makes that
        # equivalent base explicit when rewriting the fragment.
        default_duration = tfhd["default_duration"]
        if default_duration is None:
            default_duration = trex["duration"]
        duration = sum(
            _bmff_trun_duration(data, trun, default_duration)
            for trun in truns
        )
        if duration <= 0:
            raise _Fmp4EpochIncompatible("fragment-has-no-decodable-sample-duration")
        timings.append({
            "track_id": track_id,
            "start": _bmff_read_tfdt(data, tfdt_box),
            "duration": duration,
        })
    if not timings:
        raise _Fmp4EpochIncompatible("moof-has-no-traf")
    if len({item["track_id"] for item in timings}) != len(timings):
        raise _Fmp4EpochIncompatible("moof-has-duplicate-track-fragments")
    return timings


def _bmff_rewrite_stsd_tree(
    data, box, entries_by_track, track_id=None, display_dimensions=None
):
    box_type = box[0]
    if box_type == "trak":
        tkhd = _bmff_child(data, box, "tkhd")
        if tkhd is None:
            raise _Fmp4EpochIncompatible("trak-missing-tkhd-during-stsd-rewrite")
        payload = _bmff_payload(data, tkhd)
        track_id = _bmff_u32(payload, 20 if payload[0] == 1 else 12)
    if box_type == "tkhd" and track_id in (display_dimensions or {}):
        payload = bytearray(_bmff_payload(data, box))
        version = payload[0] if payload else 0
        if version not in (0, 1):
            raise _Fmp4EpochIncompatible(f"track-{track_id}-unsupported-tkhd-version")
        width_offset = 88 if version == 1 else 76
        height_offset = width_offset + 4
        if len(payload) < height_offset + 4:
            raise _Fmp4EpochIncompatible(f"track-{track_id}-truncated-tkhd-for-dimension-update")
        width_fixed, height_fixed = display_dimensions[track_id]
        payload[width_offset:width_offset + 4] = struct.pack(">I", int(width_fixed))
        payload[height_offset:height_offset + 4] = struct.pack(">I", int(height_fixed))
        return _bmff_make_box("tkhd", payload)
    if box_type == "stsd" and track_id in entries_by_track:
        payload = _bmff_payload(data, box)
        new_payload = payload[:4] + struct.pack(">I", len(entries_by_track[track_id]))
        new_payload += b"".join(entries_by_track[track_id])
        return _bmff_make_box("stsd", new_payload)
    container_types = {
        "moov", "trak", "mdia", "minf", "stbl", "mvex", "edts", "dinf"
    }
    if box_type not in container_types:
        return _bmff_raw(data, box)
    rewritten = []
    for child in _bmff_children(data, box):
        rewritten.append(
            _bmff_rewrite_stsd_tree(
                data, child, entries_by_track, track_id, display_dimensions
            )
        )
    return _bmff_make_box(box_type, b"".join(rewritten))


def _bmff_rewrite_tfhd_for_description(
    data, box, description_index, *, output_track_id=None,
    allow_implicit_moof_base=False
):
    info = _bmff_read_tfhd(data, box)
    payload = bytearray(info["payload"])
    flags = info["flags"]
    if output_track_id is not None:
        target_track_id = int(output_track_id)
        if target_track_id <= 0 or target_track_id > 0xFFFFFFFF:
            raise _Fmp4EpochIncompatible("rewritten-tfhd-track-id-out-of-range")
        payload[4:8] = struct.pack(">I", target_track_id)
    if info["base_offset"] is not None:
        raise _Fmp4EpochIncompatible("absolute-tfhd-base-data-offset-is-not-rewritable")
    if not (flags & 0x020000):
        if not allow_implicit_moof_base:
            raise _Fmp4EpochIncompatible(
                "implicit-tfhd-base-requires-single-traf-per-moof"
            )
        # For a single traf, the ISO BMFF implicit base is the moof start.
        # Materialize the same base explicitly; this changes no media offsets.
        flags |= 0x020000
    growth = 0
    if info["description_offset"] is None:
        if description_index > 1:
            cursor = 8
            payload[cursor:cursor] = struct.pack(">I", description_index)
            flags |= 0x000002
            growth = 4
    else:
        payload[info["description_offset"]:info["description_offset"] + 4] = struct.pack(">I", description_index)
    payload[1:4] = flags.to_bytes(3, "big")
    return _bmff_make_box("tfhd", payload), growth


def _bmff_rewrite_traf(
    data, traf, description_index, *, output_track_id=None,
    allow_implicit_moof_base=False
):
    children = _bmff_children(data, traf)
    output = []
    growth = 0
    found_tfhd = False
    for child in children:
        if child[0] == "tfhd":
            if found_tfhd:
                raise _Fmp4EpochIncompatible("traf-has-multiple-tfhd-boxes")
            rewritten, added = _bmff_rewrite_tfhd_for_description(
                data, child, description_index,
                output_track_id=output_track_id,
                allow_implicit_moof_base=allow_implicit_moof_base,
            )
            output.append(rewritten)
            growth += added
            found_tfhd = True
        else:
            output.append(_bmff_raw(data, child))
    if not found_tfhd:
        raise _Fmp4EpochIncompatible("traf-missing-tfhd")
    return _bmff_make_box("traf", b"".join(output)), growth


def _bmff_adjust_trun_offsets(traf_raw, growth):
    if growth <= 0:
        return traf_raw
    traf_box = next(_bmff_boxes(traf_raw))
    output = []
    for child in _bmff_children(traf_raw, traf_box):
        if child[0] != "trun":
            output.append(_bmff_raw(traf_raw, child))
            continue
        payload = bytearray(_bmff_payload(traf_raw, child))
        flags = int.from_bytes(payload[1:4], "big")
        if not (flags & 0x000001):
            raise _Fmp4EpochIncompatible(
                "trun-data-offset-missing-after-moov-size-change"
            )
        offset = _bmff_i32(payload, 8)
        updated = offset + growth
        if updated < -0x80000000 or updated > 0x7FFFFFFF:
            raise _Fmp4EpochIncompatible("trun-data-offset-overflow-after-stsd-index")
        payload[8:12] = struct.pack(">i", updated)
        output.append(_bmff_make_box("trun", payload))
    return _bmff_make_box("traf", b"".join(output))


def _bmff_rewrite_moof(
    data, moof, description_indices, sequence_number, *, track_id_map=None
):
    rewritten_children = []
    traf_items = []
    total_growth = 0
    mfhd_count = 0
    traf_count = sum(1 for child in _bmff_children(data, moof) if child[0] == "traf")
    if traf_count == 0:
        raise _Fmp4EpochIncompatible("moof-has-no-traf")
    allow_implicit_moof_base = traf_count == 1
    for child in _bmff_children(data, moof):
        if child[0] == "mfhd":
            payload = bytearray(_bmff_payload(data, child))
            if len(payload) < 8:
                raise _Fmp4EpochIncompatible("truncated-mfhd")
            payload[4:8] = struct.pack(">I", sequence_number)
            rewritten_children.append(_bmff_make_box("mfhd", payload))
            mfhd_count += 1
        elif child[0] == "traf":
            tfhd = next((item for item in _bmff_children(data, child) if item[0] == "tfhd"), None)
            if tfhd is None:
                raise _Fmp4EpochIncompatible("traf-missing-tfhd")
            track_id = _bmff_read_tfhd(data, tfhd)["track_id"]
            if track_id not in description_indices:
                raise _Fmp4EpochIncompatible(f"no-merged-sample-description-for-track-{track_id}")
            output_track_id = int((track_id_map or {}).get(track_id, track_id))
            rewritten, growth = _bmff_rewrite_traf(
                data, child, description_indices[track_id],
                output_track_id=output_track_id,
                allow_implicit_moof_base=allow_implicit_moof_base,
            )
            traf_items.append(rewritten)
            total_growth += growth
            rewritten_children.append(None)
        else:
            rewritten_children.append(_bmff_raw(data, child))
    if mfhd_count != 1:
        raise _Fmp4EpochIncompatible("moof-must-have-one-mfhd")
    traf_iter = iter(traf_items)
    output_children = []
    for item in rewritten_children:
        if item is None:
            traf_raw = next(traf_iter)
            output_children.append(_bmff_adjust_trun_offsets(traf_raw, total_growth))
        else:
            output_children.append(item)
    return _bmff_make_box("moof", b"".join(output_children))


def normalize_fragmented_mp4_timeline_origin(
    source_path: str | Path,
    *,
    verify_structure: Callable | None = None,
    diagnostic: Callable[[str, str], None] | None = None,
) -> dict:
    """Rebase every track's fMP4 decode clock by one shared presentation origin.

    This changes only the absolute tfdt decode-time origin in the MP4 container.
    Every fragment delta, sample duration, composition offset, and mdat payload stays
    byte-identical. The same wall-clock origin is converted to each track's timescale,
    preserving the A/V offset rather than independently forcing tracks to zero.
    The source file is replaced atomically only after a copied candidate passes
    timeline and structural verification.
    """
    source = Path(source_path)
    result = {
        "success": False, "changed": False, "path": source, "reason": "",
        "origin_seconds": "0", "track_offsets": {}, "fragments": 0,
        "source_bytes": 0,
    }

    def emit(event: str, detail: str) -> None:
        if callable(diagnostic):
            try:
                diagnostic(event, detail)
            except Exception:
                pass

    if not source.is_file():
        result["reason"] = "source-file-missing"
        return result
    try:
        source_size = int(source.stat().st_size)
        result["source_bytes"] = source_size
        if source_size < 16:
            raise _Fmp4EpochIncompatible("source-file-too-small")
        with source.open("rb") as stream:
            with mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
                top = list(_bmff_boxes(data, 0, len(data)))
                moov = next((box for box in top if box[0] == "moov"), None)
                if moov is None:
                    raise _Fmp4EpochIncompatible("source-mp4-missing-moov")
                if any(box[0] in {"sidx", "mfra"} for box in top):
                    raise _Fmp4EpochIncompatible(
                        "external-fragment-index-present-cannot-safely-rebase-tfdt"
                    )
                # Do not call _bmff_parse_init here: that merger-compatibility parser
                # deliberately rejects multi-stsd Epoch outputs. Timeline rebasing only
                # needs track IDs and mdhd timescales, which remain unambiguous when the
                # merger has added a second SPS/PPS sample description to stsd.
                track_scales = {}
                for trak in (box for box in _bmff_children(data, moov) if box[0] == "trak"):
                    tkhd = _bmff_child(data, trak, "tkhd")
                    mdia = _bmff_child(data, trak, "mdia")
                    mdhd = _bmff_child(data, mdia, "mdhd") if mdia is not None else None
                    if tkhd is None or mdhd is None:
                        raise _Fmp4EpochIncompatible("track-missing-tkhd-or-mdhd")
                    tkhd_payload = _bmff_payload(data, tkhd)
                    mdhd_payload = _bmff_payload(data, mdhd)
                    if not tkhd_payload or not mdhd_payload:
                        raise _Fmp4EpochIncompatible("track-tkhd-or-mdhd-payload-empty")
                    tkhd_version = int(tkhd_payload[0])
                    mdhd_version = int(mdhd_payload[0])
                    if tkhd_version not in (0, 1) or mdhd_version not in (0, 1):
                        raise _Fmp4EpochIncompatible("unsupported-tkhd-or-mdhd-version")
                    track_id = _bmff_u32(tkhd_payload, 20 if tkhd_version == 1 else 12)
                    timescale = _bmff_u32(mdhd_payload, 20 if mdhd_version == 1 else 12)
                    if not track_id or not timescale or track_id in track_scales:
                        raise _Fmp4EpochIncompatible("invalid-or-duplicate-track-id-or-timescale")
                    track_scales[int(track_id)] = int(timescale)
                if not track_scales:
                    raise _Fmp4EpochIncompatible("moov-has-no-tracks")
                first_decode_time = {}
                source_tfdt = {}
                for moof in (box for box in top if box[0] == "moof"):
                    for traf in (child for child in _bmff_children(data, moof) if child[0] == "traf"):
                        children = _bmff_children(data, traf)
                        tfhd_box = next((box for box in children if box[0] == "tfhd"), None)
                        tfdt_box = next((box for box in children if box[0] == "tfdt"), None)
                        if tfhd_box is None or tfdt_box is None:
                            raise _Fmp4EpochIncompatible("traf-missing-tfhd-or-tfdt")
                        tfhd = _bmff_read_tfhd(data, tfhd_box)
                        track_id = int(tfhd["track_id"])
                        if track_id not in track_scales:
                            raise _Fmp4EpochIncompatible(f"fragment-references-unknown-track-{track_id}")
                        value = _bmff_read_tfdt(data, tfdt_box)
                        version = int(_bmff_payload(data, tfdt_box)[0])
                        if version not in (0, 1):
                            raise _Fmp4EpochIncompatible(f"unsupported-tfdt-version-{version}")
                        payload_start = int(tfdt_box[1] + tfdt_box[3])
                        value_offset = payload_start + 4
                        source_tfdt.setdefault(track_id, []).append(
                            (int(value), int(version), int(value_offset))
                        )
                        if track_id not in first_decode_time:
                            first_decode_time[track_id] = int(value)
                if not source_tfdt:
                    raise _Fmp4EpochIncompatible("source-has-no-fragment-decode-times")
                if set(source_tfdt) != set(track_scales):
                    raise _Fmp4EpochIncompatible("fragment-track-layout-does-not-match-init-segment")
                common_origin = min(
                    Fraction(first_decode_time[track_id], track_scales[track_id])
                    for track_id in first_decode_time
                )
                offsets = {
                    track_id: (common_origin.numerator * track_scales[track_id]) // common_origin.denominator
                    for track_id in track_scales
                }
                result["origin_seconds"] = (
                    str(common_origin.numerator) if common_origin.denominator == 1
                    else f"{common_origin.numerator}/{common_origin.denominator}"
                )
                result["track_offsets"] = dict(offsets)
                result["fragments"] = sum(len(values) for values in source_tfdt.values())
                if not any(offsets.values()):
                    result.update(success=True, changed=False, reason="already-zero-based")
                    return result
                for track_id, values in source_tfdt.items():
                    offset = offsets[track_id]
                    for value, version, _position in values:
                        if value < offset:
                            raise _Fmp4EpochIncompatible(
                                f"track-{track_id}-decode-time-before-common-origin"
                            )
                        adjusted = value - offset
                        if version == 0 and adjusted > 0xFFFFFFFF:
                            raise _Fmp4EpochIncompatible(
                                f"track-{track_id}-version0-tfdt-overflow-after-rebase"
                            )

        descriptor, temporary_name = tempfile.mkstemp(
            prefix=f".{source.name}.timeline-origin-",
            suffix=".tmp",
            dir=str(source.parent),
        )
        os.close(descriptor)
        temporary = Path(temporary_name)
        try:
            shutil.copy2(source, temporary)
            with temporary.open("r+b") as stream:
                with mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_WRITE) as data:
                    top = list(_bmff_boxes(data, 0, len(data)))
                    rewritten = 0
                    for moof in (box for box in top if box[0] == "moof"):
                        for traf in (child for child in _bmff_children(data, moof) if child[0] == "traf"):
                            children = _bmff_children(data, traf)
                            tfhd_box = next((box for box in children if box[0] == "tfhd"), None)
                            tfdt_box = next((box for box in children if box[0] == "tfdt"), None)
                            if tfhd_box is None or tfdt_box is None:
                                raise _Fmp4EpochIncompatible("candidate-traf-missing-tfhd-or-tfdt")
                            track_id = int(_bmff_read_tfhd(data, tfhd_box)["track_id"])
                            offset = int(offsets[track_id])
                            payload_start = int(tfdt_box[1] + tfdt_box[3])
                            version = int(data[payload_start])
                            field_offset = payload_start + 4
                            if version == 1:
                                old_value = int.from_bytes(data[field_offset:field_offset + 8], "big")
                                new_value = old_value - offset
                                if new_value < 0 or new_value > 0xFFFFFFFFFFFFFFFF:
                                    raise _Fmp4EpochIncompatible("candidate-tfdt64-out-of-range")
                                data[field_offset:field_offset + 8] = new_value.to_bytes(8, "big")
                            elif version == 0:
                                old_value = int.from_bytes(data[field_offset:field_offset + 4], "big")
                                new_value = old_value - offset
                                if new_value < 0 or new_value > 0xFFFFFFFF:
                                    raise _Fmp4EpochIncompatible("candidate-tfdt32-out-of-range")
                                data[field_offset:field_offset + 4] = new_value.to_bytes(4, "big")
                            else:
                                raise _Fmp4EpochIncompatible(
                                    f"candidate-unsupported-tfdt-version-{version}"
                                )
                            rewritten += 1
                    data.flush()
                stream.flush()
                os.fsync(stream.fileno())

            # Re-open and prove that each track received one constant shift:
            # all intra-track tfdt deltas must remain exactly identical.
            with temporary.open("rb") as stream:
                with mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
                    top = list(_bmff_boxes(data, 0, len(data)))
                    candidate_by_track = {}
                    for moof in (box for box in top if box[0] == "moof"):
                        for traf in (child for child in _bmff_children(data, moof) if child[0] == "traf"):
                            children = _bmff_children(data, traf)
                            tfhd_box = next((box for box in children if box[0] == "tfhd"), None)
                            tfdt_box = next((box for box in children if box[0] == "tfdt"), None)
                            track_id = int(_bmff_read_tfhd(data, tfhd_box)["track_id"])
                            candidate_by_track.setdefault(track_id, []).append(_bmff_read_tfdt(data, tfdt_box))
                    if set(candidate_by_track) != set(source_tfdt):
                        raise _Fmp4EpochIncompatible("candidate-track-layout-changed")
                    for track_id, original_values in source_tfdt.items():
                        expected = [value - offsets[track_id] for value, _version, _position in original_values]
                        if candidate_by_track.get(track_id) != expected:
                            raise _Fmp4EpochIncompatible(
                                f"track-{track_id}-tfdt-rebase-verification-failed"
                            )
                    if candidate_by_track and min(values[0] for values in candidate_by_track.values()) < 0:
                        raise _Fmp4EpochIncompatible("candidate-negative-start-time")

            if verify_structure is None:
                from .engine import verify_fragmented_mp4_structure
                verify_structure = verify_fragmented_mp4_structure
            valid, verify_reason = verify_structure(temporary, min_fragments=1)
            if not valid:
                raise _Fmp4EpochIncompatible(
                    f"candidate-structure-verification-failed:{str(verify_reason)[:220]}"
                )
            if int(temporary.stat().st_size) != source_size:
                raise _Fmp4EpochIncompatible("candidate-size-changed-during-tfdt-only-rebase")

            os.replace(temporary, source)
            temporary = None
            result.update(success=True, changed=True, reason="common-origin-rebased-tfdt-only")
            offsets_text = ",".join(
                f"{track_id}:{offsets[track_id]}/{track_scales[track_id]}"
                for track_id in sorted(offsets)
            )
            emit(
                "HLS_FMP4_TIMELINE_ORIGIN_NORMALIZED",
                f"path={source.name}; origin_seconds={result['origin_seconds']}; "
                f"track_offsets={offsets_text}; fragments={result['fragments']}; "
                "all_tracks_shifted_by_same_wallclock_origin=True; "
                "relative_av_offset_preserved=True; per_track_tfdt_deltas_preserved=True; "
                "mdat_payload_unchanged=True; source_ts_unchanged=True; "
                "timestamp_repair=False; reencode=False",
            )
            return result
        finally:
            if temporary is not None:
                try:
                    temporary.unlink(missing_ok=True)
                except OSError:
                    pass
    except Exception as exc:
        result["reason"] = f"{type(exc).__name__}:{str(exc)[:260]}"
        emit(
            "HLS_FMP4_TIMELINE_ORIGIN_NORMALIZATION_FAILED",
            f"path={source}; reason={result['reason']}; "
            "original_file_preserved=True; source_ts_unchanged=True; "
            "ffmpeg_fallback=False; reencode=False",
        )
        return result


def merge_compatible_fragmented_mp4_epochs(
    part_paths: Iterable[str | Path],
    final_path: str | Path,
    *,
    diagnostic: Callable[[str, str], None] | None = None,
    verify_structure: Callable | None = None,
    overwrite_destination: bool = False,
    replace_destination_part: bool = False,
    preserve_source_parts: bool = False,
) -> dict:
    """Join compatible fMP4 Epochs by keeping original tfdt and adding stsd descriptions.

    No media samples are rewritten or re-timestamped. A changed H.264 avcC becomes a
    new stsd sample description selected by that Epoch's tfhd sample_description_index.
    Same-display-aspect-ratio resolution changes use per-Epoch visual sample entries and
    the largest display geometry in tkhd. Track layout/timebase changes, incompatible
    display-aspect changes, decode-time overlap/reset, and unsupported box addressing
    fail closed with every source retained.
    """
    from .engine import verify_fragmented_mp4_structure

    verify_structure = verify_structure or verify_fragmented_mp4_structure
    parts = [Path(item) for item in part_paths]
    destination = Path(final_path)
    result = {
        "success": False, "compatible": None, "path": destination, "bytes": 0,
        "parts": [str(item) for item in parts], "parts_deleted": False, "reason": "",
    }

    def emit(event, detail):
        if callable(diagnostic):
            try:
                diagnostic(event, detail)
            except Exception:
                pass

    if len(parts) < 2:
        result["reason"] = "merge-requires-at-least-two-epochs"
        return result

    opened = []
    mapped = []
    temp_path = None
    started = time.perf_counter()
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        for part in parts:
            if not part.is_file() or part.stat().st_size < 32:
                raise _Fmp4EpochIncompatible(f"missing-or-empty-source-epoch:{part.name}")
            valid, reason = verify_structure(part, min_fragments=1)
            emit("HLS_FMP4_EPOCH_INPUT_CHECK",
                 f"part={part.name}; valid={bool(valid)}; bytes={part.stat().st_size}; reason={str(reason)[:220]}")
            if not valid:
                raise _Fmp4EpochIncompatible(f"source-epoch-structure-invalid:{part.name}:{reason}")
            stream = part.open("rb")
            opened.append(stream)
            mapped.append(mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ))

        initializers = [_bmff_parse_init(data) for data in mapped]
        if any(item["ftyp"] != initializers[0]["ftyp"] for item in initializers[1:]):
            raise _Fmp4EpochIncompatible("epoch-ftyp-brand-layout-changed")
        first_tracks = initializers[0]["tracks"]
        canonical_by_handler = {}
        for canonical_track_id, reference in first_tracks.items():
            handler = str(reference["handler"])
            if handler in canonical_by_handler:
                raise _Fmp4EpochIncompatible(
                    f"multiple-logical-tracks-share-handler-{handler}-mapping-is-ambiguous"
                )
            canonical_by_handler[handler] = int(canonical_track_id)
        track_ids = set(first_tracks)
        global_entries = {track_id: [] for track_id in track_ids}
        global_lookup = {track_id: {} for track_id in track_ids}
        part_description_indices = []
        part_track_id_maps = []
        video_dimension_records = {track_id: [] for track_id in track_ids}
        track_display_dimensions = {}

        for part_index, initializer in enumerate(initializers):
            tracks = initializer["tracks"]
            if len(tracks) != len(first_tracks):
                raise _Fmp4EpochIncompatible("epoch-track-layout-changed")
            source_to_logical = {}
            handlers_seen = set()
            for source_track_id, current in tracks.items():
                handler = str(current["handler"])
                if handler in handlers_seen:
                    raise _Fmp4EpochIncompatible(
                        f"multiple-epoch-tracks-share-handler-{handler}-mapping-is-ambiguous"
                    )
                handlers_seen.add(handler)
                canonical_track_id = canonical_by_handler.get(handler)
                if canonical_track_id is None:
                    raise _Fmp4EpochIncompatible(
                        f"epoch-logical-track-handler-added-or-removed-{handler}"
                    )
                reference = first_tracks[canonical_track_id]
                for field in ("timescale", "entry_type", "compatibility_key"):
                    if current[field] != reference[field]:
                        raise _Fmp4EpochIncompatible(
                            f"logical-track-{canonical_track_id}-{field.replace('_', '-')}-changed"
                        )
                source_to_logical[int(source_track_id)] = canonical_track_id

            if handlers_seen != set(canonical_by_handler):
                missing = sorted(set(canonical_by_handler) - handlers_seen)
                raise _Fmp4EpochIncompatible(
                    "epoch-logical-track-handler-missing-" + "|".join(missing)
                )

            indices = {}
            for source_track_id, current in tracks.items():
                canonical_track_id = source_to_logical[int(source_track_id)]
                reference = first_tracks[canonical_track_id]
                if current["handler"] == "vide":
                    source_width = int(current.get("coded_width") or 0)
                    source_height = int(current.get("coded_height") or 0)
                    if source_width <= 0 or source_height <= 0:
                        raise _Fmp4EpochIncompatible(
                            f"track-{canonical_track_id}-video-sample-description-dimensions-missing"
                        )
                    reference_width = int(reference.get("coded_width") or 0)
                    reference_height = int(reference.get("coded_height") or 0)
                    if reference_width * source_height != source_width * reference_height:
                        raise _Fmp4EpochIncompatible(
                            f"track-{canonical_track_id}-display-aspect-ratio-changed"
                        )
                    display_width = int(current["width_fixed"])
                    display_height = int(current["height_fixed"])
                    if display_width <= 0 or display_height <= 0:
                        raise _Fmp4EpochIncompatible(
                            f"track-{canonical_track_id}-invalid-track-display-dimensions"
                        )
                    if (
                        int(reference["width_fixed"]) * display_height
                        != display_width * int(reference["height_fixed"])
                    ):
                        raise _Fmp4EpochIncompatible(
                            f"track-{canonical_track_id}-track-display-aspect-ratio-changed"
                        )
                    video_dimension_records[canonical_track_id].append(
                        (source_width, source_height, display_width, display_height)
                    )
                raw_entry = current["sample_entry"]
                lookup = global_lookup[canonical_track_id]
                if raw_entry not in lookup:
                    global_entries[canonical_track_id].append(raw_entry)
                    lookup[raw_entry] = len(global_entries[canonical_track_id])
                indices[int(source_track_id)] = lookup[raw_entry]
            part_description_indices.append(indices)
            part_track_id_maps.append(source_to_logical)

        for track_id, records in video_dimension_records.items():
            if not records:
                continue
            maximum = max(records, key=lambda row: row[2] * row[3])
            track_display_dimensions[track_id] = (maximum[2], maximum[3])
            distinct_sizes = sorted({(row[0], row[1]) for row in records})
            emit(
                "HLS_FMP4_VIDEO_DIMENSION_EPOCHS_SUPPORTED",
                f"logical_track_id={track_id}; coded_sizes={'|'.join(f'{w}x{h}' for w, h in distinct_sizes)}; "
                f"output_tkhd_fixed={maximum[2]}x{maximum[3]}; "
                "same_aspect_ratio=True; per_epoch_sample_entry_dimensions_retained=True",
            )

        if any(not global_entries[track_id] for track_id in track_ids):
            raise _Fmp4EpochIncompatible("merged-stsd-has-empty-track")
        first_moov = initializers[0]["moov"]
        merged_moov = _bmff_rewrite_stsd_tree(
            mapped[0], first_moov, global_entries,
            display_dimensions=track_display_dimensions,
        )

        destination_resolved = destination.resolve()
        part_resolved = {part.resolve() for part in parts}
        if destination.exists() and destination_resolved not in part_resolved and not overwrite_destination:
            base = destination
            for suffix in range(10000):
                extra = "" if suffix == 0 else f" ({suffix})"
                candidate = base.with_name(f"{base.stem}{extra}{base.suffix}")
                if not candidate.exists():
                    destination = candidate
                    break
            else:
                raise OSError("final-output-name-reservation-exhausted")

        token = uuid.uuid4().hex
        temp_path = destination.with_name(f".{destination.stem}.lsr-fmp4-{token}.tmp")
        previous_end = {}
        previous_span = {}
        fragment_hashes = {}
        total_fragments = 0
        with temp_path.open("xb") as output:
            output.write(initializers[0]["ftyp"])
            output.write(merged_moov)
            for part_index, data in enumerate(mapped):
                top = initializers[part_index]["top"]
                media_pairs = []
                position = 0
                while position < len(top):
                    box = top[position]
                    if box[0] in ("ftyp", "moov", "free"):
                        position += 1
                        continue
                    if box[0] != "moof":
                        raise _Fmp4EpochIncompatible(
                            f"unsupported-top-level-box-{box[0]}-in-{parts[part_index].name}"
                        )
                    if position + 1 >= len(top) or top[position + 1][0] != "mdat":
                        raise _Fmp4EpochIncompatible("moof-not-followed-by-mdat")
                    moof = box
                    mdat = top[position + 1]
                    media_pairs.append((moof, mdat))
                    position += 2
                if not media_pairs:
                    raise _Fmp4EpochIncompatible(f"epoch-has-no-media-fragments:{parts[part_index].name}")
                # Pre-scan this source Epoch. Resolve only a one-sample video
                # trun when the next same-track tfdt proves an exact positive delta.
                inferred_durations = {}
                for fragment_index, (source_moof, _source_mdat) in enumerate(media_pairs):
                    missing_starts = _bmff_fragment_missing_single_video_duration(
                        data, source_moof, initializers[part_index]
                    )
                    for source_track_id, current_dts in missing_starts.items():
                        next_dts = None
                        for future_moof, _future_mdat in media_pairs[fragment_index + 1:]:
                            future_starts = _bmff_fragment_track_decode_starts(
                                data, future_moof, initializers[part_index]
                            )
                            if int(source_track_id) in future_starts:
                                next_dts = int(future_starts[int(source_track_id)])
                                break
                        exact_duration = _bmff_exact_video_sample_duration(
                            current_dts, next_dts
                        )
                        inferred_durations.setdefault(fragment_index, {})[
                            int(source_track_id)
                        ] = exact_duration
                        emit(
                            "HLS_FMP4_SINGLE_VIDEO_SAMPLE_DURATION_PROVEN",
                            f"part={parts[part_index].name}; fragment={fragment_index + 1}; "
                            f"track_id={source_track_id}; current_tfdt={current_dts}; "
                            f"next_tfdt={next_dts}; exact_duration_ticks={exact_duration}; "
                            "same_source_epoch=True; source_pts_dts_mutated=False; "
                            "mdat_payload_unchanged=True; fps_guess=False",
                        )

                for fragment_index, (moof, mdat) in enumerate(media_pairs):
                    fragment_digest = hashlib.sha256(
                        memoryview(data)[moof[1]:mdat[4]]
                    ).hexdigest()
                    fragment_data = data
                    fragment_moof = moof
                    if fragment_index in inferred_durations:
                        repairs = inferred_durations[fragment_index]
                        if len(repairs) != 1:
                            raise _Fmp4EpochIncompatible("ambiguous-video-duration-repair-count")
                        source_track_id, exact_duration = next(iter(repairs.items()))
                        patched_moof = _bmff_patch_single_video_sample_duration(
                            data, moof, source_track_id, exact_duration
                        )
                        mdat_raw = bytes(memoryview(data)[mdat[1]:mdat[4]])
                        fragment_data = patched_moof + mdat_raw
                        fragment_top = list(_bmff_boxes(fragment_data, 0, len(fragment_data)))
                        if (
                            len(fragment_top) != 2
                            or fragment_top[0][0] != "moof"
                            or fragment_top[1][0] != "mdat"
                        ):
                            raise _Fmp4EpochIncompatible("patched-fragment-box-layout-invalid")
                        fragment_moof = fragment_top[0]
                    timings = _bmff_fragment_track_timings(
                        fragment_data, fragment_moof, initializers[part_index]
                    )
                    duplicate_source = fragment_hashes.get(fragment_digest)
                    if duplicate_source is not None:
                        emit(
                            "HLS_FMP4_EXACT_DUPLICATE_FRAGMENT_PRESERVED",
                            f"part={parts[part_index].name}; fragment_sha256={fragment_digest}; "
                            f"first_source={duplicate_source}; "
                            "action=reject-merge-and-retain-all-source-epochs; silent_sample_drop=False",
                        )
                        raise _Fmp4EpochIncompatible(
                            f"exact-duplicate-fragment-source-preserved:{parts[part_index].name}:"
                            f"sha256-{fragment_digest[:24]}"
                        )
                    fragment_hashes[fragment_digest] = (
                        f"{parts[part_index].name}:fragment-{total_fragments + 1}"
                    )
                    for timing in timings:
                        source_track_id = int(timing["track_id"])
                        track_id = int(part_track_id_maps[part_index][source_track_id])
                        start_tick = timing["start"]
                        duration_tick = timing["duration"]
                        prior_end = previous_end.get(track_id)
                        prior_span = previous_span.get(track_id)
                        if prior_end is not None and start_tick < prior_end:
                            if prior_span and start_tick < prior_span["start"]:
                                overlap_kind = "decode-time-reset-or-reversal"
                            elif prior_span and start_tick == prior_span["start"]:
                                overlap_kind = "same-decode-start-nonidentical-fragment"
                            else:
                                overlap_kind = "partial-decode-time-overlap"
                            emit(
                                "HLS_FMP4_TIMELINE_OVERLAP_REJECTED",
                                f"track_id={track_id}; kind={overlap_kind}; "
                                f"start={start_tick}; previous_start={prior_span['start'] if prior_span else 'unknown'}; "
                                f"previous_end={prior_end}; fragment_sha256={fragment_digest}; "
                                "action=reject-without-rewriting-or-dropping-samples",
                            )
                            raise _Fmp4EpochIncompatible(
                                f"track-{track_id}-decode-time-overlap-or-reset-{overlap_kind}:"
                                f"start-{start_tick}-previous-end-{prior_end}"
                            )
                        if prior_end is not None and start_tick > prior_end:
                            emit("HLS_FMP4_SOURCE_DECODE_GAP_PRESERVED",
                                 f"track_id={track_id}; gap_ticks={start_tick - prior_end}; "
                                 f"tfdt={start_tick}; timestamp_mutation=False")
                        previous_end[track_id] = start_tick + duration_tick
                        previous_span[track_id] = {
                            "start": start_tick,
                            "end": start_tick + duration_tick,
                            "fragment_sha256": fragment_digest,
                        }
                    total_fragments += 1
                    rewritten_moof = _bmff_rewrite_moof(
                        fragment_data, fragment_moof,
                        part_description_indices[part_index], total_fragments,
                        track_id_map=part_track_id_maps[part_index],
                    )
                    output.write(rewritten_moof)
                    output.write(memoryview(data)[mdat[1]:mdat[4]])
            output.flush()
            os.fsync(output.fileno())

        # Preserve every source tfdt value. The merger only maps track IDs and
        # sample-description indices; it must never normalize a timestamp origin.
        output_bytes = temp_path.stat().st_size
        valid, reason = verify_structure(temp_path, min_fragments=1)
        emit("HLS_FMP4_EPOCH_OUTPUT_CHECK",
             f"valid={bool(valid)}; fragments={total_fragments}; bytes={output_bytes}; "
             f"sample_descriptions={sum(len(value) for value in global_entries.values())}; "
             f"source_tfdt_preserved=True; tfdt_rebase=False; reason={str(reason)[:260]}")
        if not valid:
            raise _Fmp4EpochIncompatible(f"merged-output-structure-invalid:{reason}")

        os.replace(temp_path, destination)
        temp_path = None
        deleted = True
        delete_errors = []
        if not preserve_source_parts:
            destination_abs = destination.resolve()
            for part in parts:
                if part.resolve() == destination_abs:
                    continue
                try:
                    part.unlink()
                except FileNotFoundError:
                    pass
                except OSError as exc:
                    deleted = False
                    delete_errors.append(f"{part.name}:{type(exc).__name__}:{str(exc)[:100]}")
        else:
            deleted = False
        size = destination.stat().st_size
        result.update(
            success=True, compatible=True, path=destination, bytes=size,
            parts_deleted=deleted,
            reason="sample-description-mapped-tfdt-preserving-fmp4-epoch-merge",
        )
        emit("HLS_FMP4_COMPATIBLE_EPOCHS_MERGED",
             f"output={destination}; epochs={len(parts)}; fragments={total_fragments}; "
             f"bytes={size}; per_track_tfdt_preserved=True; multiple_sample_descriptions=True; "
             f"source_epochs_deleted={deleted}; cleanup_errors={'|'.join(delete_errors)[:320] or 'none'}; "
             "reencode=False; timestamp_repair=False; synthetic_silence=False")
        return result
    except _Fmp4EpochIncompatible as exc:
        result["compatible"] = False
        result["reason"] = "incompatible-epochs:" + str(exc)[:300]
        emit("HLS_FMP4_EPOCHS_INCOMPATIBLE",
             f"epochs={len(parts)}; reason={str(exc)[:300]}; all_source_epochs_preserved=True; "
             "ffmpeg_concat_not_attempted=True; timestamp_repair=False")
        return result
    except Exception as exc:
        result["reason"] = f"{type(exc).__name__}:{str(exc)[:280]}"
        emit("HLS_FMP4_EPOCH_MERGE_FAILED",
             f"epochs={len(parts)}; reason={result['reason']}; all_source_epochs_preserved=True")
        return result
    finally:
        if temp_path is not None:
            try:
                temp_path.unlink(missing_ok=True)
            except OSError:
                pass
        for data in mapped:
            try:
                data.close()
            except Exception:
                pass
        for stream in opened:
            try:
                stream.close()
            except Exception:
                pass
        emit("HLS_FMP4_EPOCH_MERGE_TOTAL",
             f"success={bool(result.get('success'))}; compatible={result.get('compatible')}; "
             f"epochs={len(parts)}; bytes={int(result.get('bytes') or 0)}; "
             f"elapsed_ms={max(0, int((time.perf_counter() - started) * 1000))}; "
             f"reason={str(result.get('reason') or 'none')[:300]}")


def merge_fragmented_mp4_parts(
    part_paths: Iterable[str | Path],
    final_path: str | Path,
    ffmpeg_path: str | Path,
    *,
    diagnostic: Callable[[str, str], None] | None = None,
    timeout: int = 1800,
    run_process: Callable | None = None,
    verify_structure: Callable | None = None,
    replace_destination_part: bool = False,
    overwrite_destination: bool = False,
    verify_media: Callable[[Path], tuple[bool, str]] | None = None,
    preserve_source_parts: bool = False,
    diagnostic_prefix: str = "MP4",
) -> dict:
    """Join independent fMP4 epochs by FFmpeg stream-copy; retain all parts on failure.

    This helper never re-encodes or repairs timestamps. It checks every input and
    output MP4 structure before publication. An optional media callback is retained
    for explicit non-recording callers, but LSR HLS capture and RAM-save paths do not
    supply one: they complete after structure validation and atomic publication.
    The concat demuxer performs only the normal per-file timeline offset required to
    place independently initialized sessions consecutively.
    """
    from .engine import verify_fragmented_mp4_structure

    run_process = run_process or subprocess.run
    verify_structure = verify_structure or verify_fragmented_mp4_structure
    diagnostic_prefix = "".join(
        character for character in str(diagnostic_prefix or "MP4").upper()
        if character.isalnum() or character == "_"
    )[:20] or "MP4"
    overall_started = time.perf_counter()

    def elapsed_ms(started: float) -> int:
        return max(0, int((time.perf_counter() - started) * 1000))

    def throughput_mib_s(size: int, elapsed: int) -> str:
        if elapsed <= 0 or size <= 0:
            return "n/a"
        return f"{size / (1024 * 1024) / (elapsed / 1000):.2f}"

    def stage_event(stage: str) -> str:
        return f"{diagnostic_prefix}_FINALIZE_{stage}"
    parts = [Path(item) for item in part_paths]
    destination = Path(final_path)
    result = {
        "success": False,
        "path": destination,
        "bytes": 0,
        "parts": [str(item) for item in parts],
        "parts_deleted": False,
        "reason": "",
        "command": [],
    }

    def emit(event: str, detail: str) -> None:
        if callable(diagnostic):
            try:
                diagnostic(event, detail)
            except Exception:
                pass

    input_bytes = 0
    for part in parts:
        try:
            input_bytes += max(0, int(part.stat().st_size))
        except OSError:
            pass
    emit(stage_event("STARTED"),
         f"parts={len(parts)}; input_bytes={input_bytes}; output_name={destination.name}; "
         f"verify_full_av={callable(verify_media)}; codec_copy=True; reencode=False")

    if len(parts) < 2:
        result["reason"] = "merge-requires-at-least-two-parts"
        emit(stage_event("NOT_REQUIRED"),
             f"parts={len(parts)}; input_bytes={input_bytes}; reason=merge-requires-at-least-two-parts; "
             f"elapsed_ms={elapsed_ms(overall_started)}")
        emit(stage_event("TOTAL"),
             f"success=False; parts={len(parts)}; input_bytes={input_bytes}; "
             f"reason={result['reason']}; elapsed_ms={elapsed_ms(overall_started)}")
        return result

    for index, part in enumerate(parts, 1):
        check_started = time.perf_counter()
        try:
            part_bytes = max(0, int(part.stat().st_size))
        except OSError:
            part_bytes = 0
        valid, reason = verify_structure(part, min_fragments=1)
        check_elapsed = elapsed_ms(check_started)
        emit(stage_event("INPUT_STRUCTURE_CHECK"),
             f"index={index}/{len(parts)}; part={part.name}; bytes={part_bytes}; valid={bool(valid)}; "
             f"elapsed_ms={check_elapsed}; result={str(reason)[:260]}")
        if not valid:
            result["reason"] = f"input-structure-failed:{part.name}:{reason}"
            emit("HLS_DISK_MERGE_INPUT_REJECTED",
                 f"part={part}; reason={reason}; all_parts_preserved=True")
            emit(stage_event("TOTAL"),
                 f"success=False; parts={len(parts)}; input_bytes={input_bytes}; "
                 f"reason={result['reason'][:240]}; elapsed_ms={elapsed_ms(overall_started)}")
            return result

    list_path = None
    temp_output = None
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        token = uuid.uuid4().hex
        list_path = destination.parent / f".{destination.stem}.lsr-concat-{token}.txt"
        temp_output = destination.parent / f".{destination.stem}.lsr-merge-{token}.mp4"
        list_started = time.perf_counter()
        list_path.write_text("".join(_concat_quote(part) for part in parts), encoding="utf-8")
        emit(stage_event("CONCAT_LIST_WRITTEN"),
             f"parts={len(parts)}; list_bytes={list_path.stat().st_size}; elapsed_ms={elapsed_ms(list_started)}")
        command = [
            str(ffmpeg_path), "-hide_banner", "-nostdin", "-v", "error",
            "-f", "concat", "-safe", "0", "-i", str(list_path),
            "-map", "0:v:0", "-map", "0:a:0",
            "-c", "copy",
            "-movflags", "+frag_keyframe+empty_moov+default_base_moof",
            "-f", "mp4", str(temp_output),
        ]
        result["command"] = command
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
        process_started = time.perf_counter()
        completed = run_process(command, **options)
        process_elapsed = elapsed_ms(process_started)
        try:
            temporary_bytes = max(0, int(temp_output.stat().st_size))
        except OSError:
            temporary_bytes = 0
        process_code = int(getattr(completed, "returncode", 1))
        emit(stage_event("STREAM_COPY_COMPLETED" if process_code == 0 else "STREAM_COPY_FAILED"),
             f"return_code={process_code}; parts={len(parts)}; input_bytes={input_bytes}; "
             f"temporary_bytes={temporary_bytes}; elapsed_ms={process_elapsed}; "
             f"input_mib_s={throughput_mib_s(input_bytes, process_elapsed)}; "
             "codec_copy=True; reencode=False")
        if process_code != 0:
            stderr = getattr(completed, "stderr", b"") or b""
            if isinstance(stderr, bytes):
                stderr = stderr.decode("utf-8", "replace")
            result["reason"] = f"ffmpeg-concat-exit-{getattr(completed, 'returncode', 'unknown')}:{str(stderr)[-1200:]}"
            emit("HLS_DISK_MERGE_FFMPEG_FAILED",
                 f"parts={len(parts)}; reason={result['reason']}; "
                 "codec_copy=True; reencode=False; all_parts_preserved=True")
            return result

        structure_started = time.perf_counter()
        valid, verify_reason = verify_structure(temp_output, min_fragments=1)
        structure_elapsed = elapsed_ms(structure_started)
        emit(stage_event("OUTPUT_STRUCTURE_CHECK"),
             f"valid={bool(valid)}; bytes={temporary_bytes}; elapsed_ms={structure_elapsed}; "
             f"result={str(verify_reason)[:280]}")
        if not valid:
            result["reason"] = f"merged-output-structure-failed:{verify_reason}"
            emit("HLS_DISK_MERGE_VERIFY_FAILED",
                 f"temp_output={temp_output}; reason={verify_reason}; "
                 "all_parts_preserved=True")
            return result

        emit("HLS_DISK_MERGE_STRUCTURE_VERIFIED",
             f"temp_output={temp_output}; result={verify_reason}; "
             f"media_decode_callback_required={callable(verify_media)}; "
             "structural_gate_passed=True; publication_pending=True")

        if callable(verify_media):
            decode_started = time.perf_counter()
            emit(stage_event("FULL_AV_DECODE_STARTED"),
                 f"bytes={temporary_bytes}; parts={len(parts)}; full_video_and_present_audio=True")
            try:
                media_valid, media_reason = verify_media(temp_output)
            except Exception as exc:
                media_valid = False
                media_reason = f"{type(exc).__name__}:{str(exc)[:180]}"
            decode_elapsed = elapsed_ms(decode_started)
            emit(stage_event("FULL_AV_DECODE_COMPLETED" if media_valid else "FULL_AV_DECODE_FAILED"),
                 f"valid={bool(media_valid)}; bytes={temporary_bytes}; elapsed_ms={decode_elapsed}; "
                 f"input_mib_s={throughput_mib_s(temporary_bytes, decode_elapsed)}; "
                 f"result={str(media_reason)[:320]}; publication_allowed={bool(media_valid)}")
            if not media_valid:
                result["reason"] = f"merged-output-media-decode-failed:{str(media_reason)[:300]}"
                emit(
                    "HLS_DISK_MERGE_MEDIA_DECODE_FAILED",
                    f"temp_output={temp_output}; reason={result['reason']}; "
                    "publish_allowed=False; all_source_parts_preserved=True",
                )
                return result
            emit(
                "HLS_DISK_MERGE_MEDIA_DECODE_VERIFIED",
                f"temp_output={temp_output}; result={str(media_reason)[:240]}; "
                "full_media_decode=True; publish_allowed=True",
            )

        if replace_destination_part and overwrite_destination:
            result["reason"] = "conflicting-destination-replacement-modes"
            return result
        destination_resolved = destination.resolve()
        part_resolved = [part.resolve() for part in parts]
        if replace_destination_part:
            if destination_resolved not in part_resolved or not destination.is_file():
                result["reason"] = "destination-is-not-an-existing-source-part"
                emit("HLS_DISK_MERGE_PUBLISH_REJECTED",
                     f"destination={destination}; reason=destination-is-not-an-existing-source-part; "
                     "all_parts_preserved=True")
                return result
            published = destination
        elif overwrite_destination:
            published = destination
        else:
            published = None
            for index in range(0, 10000):
                extra = "" if index == 0 else f" ({index})"
                candidate = destination.with_name(f"{destination.stem}{extra}{destination.suffix}")
                try:
                    with candidate.open("xb"):
                        pass
                    published = candidate
                    break
                except FileExistsError:
                    continue
            if published is None:
                result["reason"] = "final-output-name-reservation-exhausted"
                return result
        publish_started = time.perf_counter()
        try:
            os.replace(temp_output, published)
        except Exception:
            if not (replace_destination_part or overwrite_destination):
                try:
                    if published.exists() and published.stat().st_size == 0:
                        published.unlink()
                except OSError:
                    pass
            raise

        final_size = max(0, int(published.stat().st_size))
        if final_size <= 0:
            result["reason"] = "published-output-empty"
            result["path"] = published
            return result
        result.update(success=True, path=published, bytes=final_size,
                      reason="stream-copy-merge-and-structure-verified")
        emit(stage_event("OUTPUT_PUBLISHED"),
             f"output={published.name}; bytes={final_size}; elapsed_ms={elapsed_ms(publish_started)}; "
             "atomic_replace=True; validation_before_publish=True")

        if preserve_source_parts:
            result["parts_deleted"] = False
            emit(stage_event("SOURCE_PART_CLEANUP_DEFERRED"),
                 f"parts={len(parts)}; reason=background-full-av-decode-pending; "
                 "source_epochs_retained=True; delete_after_successful_decode_only=True")
            emit("HLS_DISK_MERGE_COMPLETE",
                 f"output={published}; bytes={final_size}; parts={len(parts)}; "
                 "codec_copy=True; reencode=False; timestamp_repair=False; "
                 "parts_retained_until_background_decode=True")
            return result

        cleanup_started = time.perf_counter()
        deleted = True
        delete_errors = []
        published_resolved = published.resolve()
        for part in parts:
            if part.resolve() == published_resolved:
                continue
            try:
                part.unlink()
            except FileNotFoundError:
                pass
            except OSError as exc:
                deleted = False
                delete_errors.append(f"{part.name}:{type(exc).__name__}:{str(exc)[:100]}")
        result["parts_deleted"] = deleted
        emit(stage_event("SOURCE_PART_CLEANUP"),
             f"parts={len(parts)}; deleted={bool(deleted)}; elapsed_ms={elapsed_ms(cleanup_started)}; "
             f"errors={len(delete_errors)}; output_preserved=True")
        if deleted:
            emit("HLS_DISK_MERGE_COMPLETE",
                 f"output={published}; bytes={final_size}; parts={len(parts)}; "
                 "codec_copy=True; reencode=False; timestamp_repair=False; "
                 "parts_removed_after_structure_verified_publish=True")
        else:
            emit("HLS_DISK_MERGE_PART_CLEANUP_INCOMPLETE",
                 f"output={published}; bytes={final_size}; parts={len(parts)}; "
                 f"errors={'|'.join(delete_errors)[:500]}; final_output_structure_verified=True; "
                 "parts_retained=True")
        return result
    except subprocess.TimeoutExpired:
        result["reason"] = "ffmpeg-concat-timeout"
        emit(stage_event("STREAM_COPY_TIMEOUT"),
             f"parts={len(parts)}; timeout_s={timeout}; elapsed_ms={elapsed_ms(overall_started)}; "
             "all_parts_preserved=True")
        emit("HLS_DISK_MERGE_TIMEOUT",
             f"parts={len(parts)}; timeout_s={timeout}; all_parts_preserved=True")
        return result
    except Exception as exc:
        result["reason"] = f"{type(exc).__name__}:{str(exc)[:220]}"
        emit("HLS_DISK_MERGE_FAILED",
             f"parts={len(parts)}; reason={result['reason']}; all_parts_preserved=True")
        return result
    finally:
        cleanup_started = time.perf_counter()
        cleanup_errors = []
        try:
            temp_bytes_before_cleanup = (
                max(0, int(temp_output.stat().st_size))
                if temp_output is not None and temp_output.is_file() else 0
            )
        except OSError:
            temp_bytes_before_cleanup = 0
        for label, temporary_path in (
            ("concat_list", list_path),
            ("temporary_output", temp_output),
        ):
            if temporary_path is None:
                continue
            try:
                temporary_path.unlink(missing_ok=True)
                if temporary_path.exists():
                    cleanup_errors.append(f"{label}:still-exists")
            except OSError as exc:
                cleanup_errors.append(
                    f"{label}:{type(exc).__name__}:{str(exc)[:100]}"
                )
        emit(stage_event("TEMP_CLEANUP"),
             f"temporary_output_bytes={temp_bytes_before_cleanup}; "
             f"elapsed_ms={elapsed_ms(cleanup_started)}; "
             f"temp_files_removed={not bool(cleanup_errors)}; "
             f"cleanup_errors={'|'.join(cleanup_errors)[:360] or 'none'}")
        emit(stage_event("TOTAL"),
             f"success={bool(result.get('success'))}; parts={len(parts)}; input_bytes={input_bytes}; "
             f"output_bytes={int(result.get('bytes') or 0)}; parts_deleted={bool(result.get('parts_deleted'))}; "
             f"reason={str(result.get('reason') or 'none')[:240]}; "
             f"elapsed_ms={elapsed_ms(overall_started)}; output={Path(result.get('path') or destination).name}")
