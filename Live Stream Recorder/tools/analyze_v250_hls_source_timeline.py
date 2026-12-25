from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

LSR_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LSR_ROOT))

from hls_engine.engine import MpegTsInspector, TS_CLOCK, TS_WRAP
from hls_engine.disk_chain import (
    _bmff_boxes,
    _bmff_child,
    _bmff_children,
    _bmff_read_tfdt,
    _bmff_read_tfhd,
    _bmff_trun_duration,
    _bmff_payload,
    _bmff_u32,
)


def signed_timestamp_delta(previous: int, current: int) -> int:
    """Return the shortest signed 33-bit MPEG-TS timestamp delta."""
    return ((int(current) - int(previous) + TS_WRAP // 2) % TS_WRAP) - TS_WRAP // 2


def timestamp_metric(metrics: dict[str, Any] | None, field: str) -> int | None:
    if not isinstance(metrics, dict):
        return None
    value = metrics.get(field)
    return int(value) if value is not None else None


def _safe_index_path(base: Path, filename: str) -> Path:
    candidate = (base / filename).resolve()
    root = base.resolve()
    try:
        candidate.relative_to(root)
    except ValueError as exc:
        raise ValueError(f"Evidence index path escapes its folder: {filename!r}") from exc
    return candidate


def _load_index(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    records = []
    with path.open("r", encoding="utf-8-sig") as stream:
        for line_number, line in enumerate(stream, 1):
            if not line.strip():
                continue
            try:
                item = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path.name}:{line_number}: invalid JSON: {exc}") from exc
            if not isinstance(item, dict):
                raise ValueError(f"{path.name}:{line_number}: metadata row is not an object")
            records.append(item)
    return records


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _inspect_ts(payload: bytes) -> dict[str, Any]:
    inspector = MpegTsInspector()
    probe = inspector.inspect(
        payload,
        allow_discontinuity_indicator=True,
        allow_codec_config_change=True,
    )
    report = inspector.last_report if isinstance(inspector.last_report, dict) else {}
    return {
        "parse_state": report.get("parse_state", "unknown"),
        "ts_bytes": len(payload),
        "video_pid": probe.video_pid,
        "audio_pid": probe.audio_pid,
        "video_pts": report.get("video_pts", {}),
        "video_dts": report.get("video_dts", {}),
        "audio_pts": report.get("audio_pts", {}),
        "av_first_pts_offset_ms": report.get("av_first_pts_offset_ms"),
        "video_pes_count": report.get("video_pes_count", 0),
        "audio_pes_count": report.get("audio_pes_count", 0),
        "codec_config_changed": report.get("codec_config_changed", False),
        "codec_config_change_reasons": report.get("codec_config_change_reasons", []),
        "transport_discontinuity_indicators": report.get("transport_discontinuity_indicators", []),
        "pcr": report.get("pcr", {}),
    }


def _load_ts_set(root: Path, label: str, index_path: Path, *, compressed: bool) -> dict[int, dict[str, Any]]:
    records = _load_index(index_path)
    result: dict[int, dict[str, Any]] = {}
    base = index_path.parent
    for item in records:
        try:
            sequence = int(item["sequence"])
            filename = str(item["file"])
            path = _safe_index_path(base, filename)
            stored = path.read_bytes()
            payload = gzip.decompress(stored) if compressed else stored
            digest = _sha256(payload)
            expected_digest = str(item.get("sha256") or item.get("source_sha256") or "").lower()
            digest_matches = not expected_digest or digest == expected_digest
            metrics = _inspect_ts(payload)
            result[sequence] = {
                "sequence": sequence,
                "file": str(path.relative_to(root)),
                "source_kind": label,
                "raw_bytes": len(payload),
                "sha256": digest,
                "index_sha256_matches": digest_matches,
                "metrics": metrics,
            }
        except Exception as exc:
            try:
                sequence = int(item.get("sequence", -1))
            except (TypeError, ValueError):
                sequence = -1
            result[sequence] = {
                "sequence": sequence,
                "file": str(item.get("file") or ""),
                "source_kind": label,
                "parse_error": f"{type(exc).__name__}:{str(exc)[:240]}",
            }
    return result


def _boundary_rows(items: dict[int, dict[str, Any]]) -> list[dict[str, Any]]:
    rows = []
    sequences = sorted(sequence for sequence, entry in items.items()
                       if sequence >= 0 and "metrics" in entry)
    for previous_sequence, current_sequence in zip(sequences, sequences[1:]):
        if current_sequence != previous_sequence + 1:
            continue
        previous = items[previous_sequence]["metrics"]
        current = items[current_sequence]["metrics"]
        row: dict[str, Any] = {
            "from_sequence": previous_sequence,
            "to_sequence": current_sequence,
        }
        for name, metric_key in (
            ("video_dts", "video_dts"),
            ("video_pts", "video_pts"),
            ("audio_pts", "audio_pts"),
        ):
            last_value = timestamp_metric(previous.get(metric_key), "last")
            first_value = timestamp_metric(current.get(metric_key), "first")
            if last_value is None or first_value is None:
                row[name] = None
                continue
            delta = signed_timestamp_delta(last_value, first_value)
            delta_ms = round(delta * 1000.0 / TS_CLOCK, 3)
            row[name] = {
                "delta_ticks": delta,
                "delta_ms": delta_ms,
                "backward": delta < 0,
                "large_gap_over_250ms": delta_ms > 250.0,
            }
        rows.append(row)
    return rows


def _track_packet_summary(
    ffprobe: str, recording: Path, selector: str, time_base: str = "",
) -> dict[str, Any]:
    command = [
        ffprobe, "-v", "error", "-select_streams", selector,
        "-show_packets", "-show_entries", "packet=pts,dts,duration",
        "-of", "csv=p=0", str(recording),
    ]
    completed = subprocess.run(command, capture_output=True, text=True, encoding="utf-8",
                               errors="replace", check=False)
    if completed.returncode != 0:
        return {"error": completed.stderr[-1500:], "time_base": time_base}
    rows = []
    for line in completed.stdout.splitlines():
        fields = [part.strip() for part in line.split(",")]
        if len(fields) < 2:
            continue
        try:
            pts = None if fields[0] in ("", "N/A") else int(fields[0])
            dts = None if fields[1] in ("", "N/A") else int(fields[1])
            duration = None if len(fields) < 3 or fields[2] in ("", "N/A") else int(fields[2])
        except ValueError:
            continue
        rows.append({"pts": pts, "dts": dts, "duration": duration})
    dts_values = [row["dts"] for row in rows if row["dts"] is not None]
    pts_values = [row["pts"] for row in rows if row["pts"] is not None]
    dts_steps = [current - previous for previous, current in zip(dts_values, dts_values[1:])]
    composition_offsets = [
        row["pts"] - row["dts"] for row in rows
        if row["pts"] is not None and row["dts"] is not None
    ]
    try:
        numerator, denominator = (int(part) for part in time_base.split("/", 1))
        milliseconds_per_tick = (numerator * 1000.0 / denominator) if denominator else None
    except (ValueError, TypeError):
        milliseconds_per_tick = None

    result = {
        "packet_count": len(rows),
        "time_base": time_base,
        "first_pts": pts_values[0] if pts_values else None,
        "last_pts": pts_values[-1] if pts_values else None,
        "first_dts": dts_values[0] if dts_values else None,
        "last_dts": dts_values[-1] if dts_values else None,
        "dts_backward_steps": sum(1 for delta in dts_steps if delta < 0),
        "dts_zero_steps": sum(1 for delta in dts_steps if delta == 0),
        "pts_minus_dts_min_ticks": min(composition_offsets) if composition_offsets else None,
        "pts_minus_dts_max_ticks": max(composition_offsets) if composition_offsets else None,
        "pts_minus_dts_negative_count": sum(1 for value in composition_offsets if value < 0),
        "pts_minus_dts_positive_over_250ms_count": 0,
        "dts_min_step_ms": None,
        "dts_max_step_ms": None,
        "dts_large_gaps_over_250ms": 0,
    }
    if milliseconds_per_tick is not None:
        if dts_steps:
            step_ms = [delta * milliseconds_per_tick for delta in dts_steps]
            result["dts_min_step_ms"] = round(min(step_ms), 3)
            result["dts_max_step_ms"] = round(max(step_ms), 3)
            result["dts_large_gaps_over_250ms"] = sum(1 for value in step_ms if value > 250.0)
        if composition_offsets:
            result["pts_minus_dts_min_ms"] = round(
                min(composition_offsets) * milliseconds_per_tick, 3
            )
            result["pts_minus_dts_max_ms"] = round(
                max(composition_offsets) * milliseconds_per_tick, 3
            )
            result["pts_minus_dts_positive_over_250ms_count"] = sum(
                1 for value in composition_offsets if value * milliseconds_per_tick > 250.0
            )
    return result



def _fragment_sequence_number(data: bytes, moof: tuple) -> int | None:
    mfhd = _bmff_child(data, moof, "mfhd")
    if mfhd is None:
        return None
    payload = _bmff_payload(data, mfhd)
    if len(payload) < 8:
        raise ValueError("truncated-mfhd")
    return _bmff_u32(payload, 4)


def _fragment_composition_offsets(data: bytes, moof: tuple) -> dict[int, list[int]]:
    values: dict[int, list[int]] = {}
    for traf in (item for item in _bmff_children(data, moof) if item[0] == "traf"):
        tfhd = _bmff_child(data, traf, "tfhd")
        if tfhd is None:
            raise ValueError("traf-missing-tfhd-for-composition-offset")
        track_id = int(_bmff_read_tfhd(data, tfhd)["track_id"])
        track_values = values.setdefault(track_id, [])
        for trun in (item for item in _bmff_children(data, traf) if item[0] == "trun"):
            payload = _bmff_payload(data, trun)
            if len(payload) < 8:
                raise ValueError("truncated-trun-composition-table")
            version = payload[0]
            flags = int.from_bytes(payload[1:4], "big")
            sample_count = _bmff_u32(payload, 4)
            cursor = 8
            if flags & 0x000001:
                cursor += 4
            if flags & 0x000004:
                cursor += 4
            for _ in range(sample_count):
                if flags & 0x000100:
                    cursor += 4
                if flags & 0x000200:
                    cursor += 4
                if flags & 0x000400:
                    cursor += 4
                if flags & 0x000800:
                    if cursor + 4 > len(payload):
                        raise ValueError("truncated-trun-composition-time-offset")
                    raw = _bmff_u32(payload, cursor)
                    value = raw - 0x100000000 if version == 1 and raw >= 0x80000000 else raw
                    track_values.append(value)
                    cursor += 4
                if cursor > len(payload):
                    raise ValueError("truncated-trun-sample-entry")
    return values


def _composition_metric(values: list[int], timescale: int) -> dict[str, Any]:
    scale = int(timescale or 0)
    result = {
        "sample_count": len(values),
        "min_ticks": min(values) if values else None,
        "max_ticks": max(values) if values else None,
        "negative_count": sum(1 for value in values if value < 0),
        "positive_over_250ms_count": None,
        "timescale": scale or None,
    }
    if scale > 0:
        result["min_ms"] = round(min(values) * 1000.0 / scale, 3) if values else None
        result["max_ms"] = round(max(values) * 1000.0 / scale, 3) if values else None
        result["positive_over_250ms_count"] = sum(
            1 for value in values if value * 1000.0 / scale > 250.0
        )
    return result


def _fmp4_fragment_track_boundaries(fragments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    grouped: dict[int, list[dict[str, Any]]] = {}
    for fragment in fragments:
        for track in fragment.get("tracks", []):
            track_id = int(track["track_id"])
            grouped.setdefault(track_id, []).append({
                "fragment_index": fragment["fragment_index"],
                "mfhd_sequence": fragment.get("mfhd_sequence"),
                "start": int(track["start"]),
                "duration": int(track["duration"]),
                "timescale": int(track["timescale"]),
                "handler": str(track["handler"]),
            })
    results = []
    for track_id, rows in grouped.items():
        rows.sort(key=lambda row: row["fragment_index"])
        for previous, current in zip(rows, rows[1:]):
            # A fragmented MP4 may store audio and video in separate moof
            # boxes. Compare each track's consecutive appearances even when
            # another track's moof lies between them in file order.
            expected = previous["start"] + previous["duration"]
            delta = current["start"] - expected
            scale = current["timescale"] or previous["timescale"] or 1
            results.append({
                "track_id": track_id,
                "handler": current["handler"],
                "from_fragment": previous["fragment_index"],
                "to_fragment": current["fragment_index"],
                "from_mfhd_sequence": previous["mfhd_sequence"],
                "to_mfhd_sequence": current["mfhd_sequence"],
                "previous_start": previous["start"],
                "previous_duration": previous["duration"],
                "expected_next_start": expected,
                "actual_next_start": current["start"],
                "delta_ticks": delta,
                "delta_ms": round(delta * 1000.0 / scale, 3),
                "backward": delta < 0,
                "absolute_gap_over_250ms": abs(delta) * 1000.0 / scale > 250.0,
            })
    return results


def _fmp4_track_clock_metadata(data: bytes, moov: tuple) -> dict[int, dict[str, Any]]:
    tracks: dict[int, dict[str, Any]] = {}
    for trak in (item for item in _bmff_children(data, moov) if item[0] == "trak"):
        tkhd = _bmff_child(data, trak, "tkhd")
        mdia = _bmff_child(data, trak, "mdia")
        if tkhd is None or mdia is None:
            raise ValueError("track-missing-tkhd-or-mdia")
        tkhd_payload = _bmff_payload(data, tkhd)
        tkhd_version = tkhd_payload[0] if tkhd_payload else 0
        track_id_offset = 20 if tkhd_version == 1 else 12
        track_id = _bmff_u32(tkhd_payload, track_id_offset)
        mdhd = _bmff_child(data, mdia, "mdhd")
        hdlr = _bmff_child(data, mdia, "hdlr")
        if mdhd is None or hdlr is None:
            raise ValueError(f"track-{track_id}-missing-mdhd-or-hdlr")
        mdhd_payload = _bmff_payload(data, mdhd)
        mdhd_version = mdhd_payload[0] if mdhd_payload else 0
        timescale_offset = 20 if mdhd_version == 1 else 12
        timescale = _bmff_u32(mdhd_payload, timescale_offset)
        hdlr_payload = _bmff_payload(data, hdlr)
        if len(hdlr_payload) < 12 or timescale <= 0:
            raise ValueError(f"track-{track_id}-invalid-hdlr-or-timescale")
        handler = hdlr_payload[8:12].decode("ascii", "replace")
        if track_id in tracks:
            raise ValueError(f"duplicate-track-id-{track_id}")
        tracks[track_id] = {
            "track_id": track_id,
            "handler": handler,
            "timescale": timescale,
        }
    if not tracks:
        raise ValueError("moov-has-no-tracks")
    return tracks


def _fmp4_trex_default_durations(data: bytes, moov: tuple) -> dict[int, int]:
    mvex = _bmff_child(data, moov, "mvex")
    if mvex is None:
        raise ValueError("moov-missing-mvex")
    result = {}
    for trex in (item for item in _bmff_children(data, mvex) if item[0] == "trex"):
        payload = _bmff_payload(data, trex)
        if len(payload) < 24:
            raise ValueError("truncated-trex")
        track_id = _bmff_u32(payload, 4)
        result[track_id] = _bmff_u32(payload, 12)
    return result


def analyze_fmp4_fragments(recording: Path) -> dict[str, Any]:
    """Read-only timing scan of fMP4 tfdt/trun fields, independent of sample descriptions."""
    raw = recording.read_bytes()
    top = list(_bmff_boxes(raw, 0, len(raw)))
    moov = next((item for item in top if item[0] == "moov"), None)
    if moov is None:
        raise ValueError("fmp4-missing-moov")
    track_meta = _fmp4_track_clock_metadata(raw, moov)
    trex_defaults = _fmp4_trex_default_durations(raw, moov)
    fragments = []
    failures = []
    moof_index = 0
    composition_by_track: dict[int, list[int]] = {}
    for box in top:
        if box[0] != "moof":
            continue
        moof_index += 1
        try:
            sequence = _fragment_sequence_number(raw, box)
            tracks = []
            for traf in (item for item in _bmff_children(raw, box) if item[0] == "traf"):
                children = _bmff_children(raw, traf)
                tfhd_box = next((item for item in children if item[0] == "tfhd"), None)
                tfdt_box = next((item for item in children if item[0] == "tfdt"), None)
                truns = [item for item in children if item[0] == "trun"]
                if tfhd_box is None or tfdt_box is None or not truns:
                    raise ValueError("traf-missing-tfhd-tfdt-or-trun")
                tfhd = _bmff_read_tfhd(raw, tfhd_box)
                track_id = int(tfhd["track_id"])
                meta = track_meta.get(track_id)
                if meta is None:
                    raise ValueError(f"fragment-references-unknown-track-{track_id}")
                default_duration = tfhd.get("default_duration")
                if default_duration is None:
                    default_duration = trex_defaults.get(track_id)
                duration = sum(
                    _bmff_trun_duration(raw, trun, default_duration)
                    for trun in truns
                )
                if duration <= 0:
                    raise ValueError(f"track-{track_id}-fragment-duration-not-positive")
                start = int(_bmff_read_tfdt(raw, tfdt_box))
                offsets = _fragment_composition_offsets(raw, box).get(track_id, [])
                composition_by_track.setdefault(track_id, []).extend(offsets)
                tracks.append({
                    "track_id": track_id,
                    "handler": str(meta["handler"]),
                    "timescale": int(meta["timescale"]),
                    "start": start,
                    "duration": duration,
                    "composition_offsets": _composition_metric(offsets, int(meta["timescale"])),
                })
            if not tracks:
                raise ValueError("moof-has-no-track-fragments")
            fragments.append({
                "fragment_index": moof_index,
                "mfhd_sequence": sequence,
                "tracks": tracks,
            })
        except Exception as exc:
            failures.append({
                "fragment_index": moof_index,
                "reason": f"{type(exc).__name__}:{str(exc)[:240]}",
            })
    composition_aggregate = {
        str(track_id): {
            **_composition_metric(
                values, int(track_meta.get(track_id, {}).get("timescale") or 0)
            ),
            "track_id": track_id,
            "handler": str(track_meta.get(track_id, {}).get("handler") or ""),
        }
        for track_id, values in composition_by_track.items()
    }
    boundaries = _fmp4_fragment_track_boundaries(fragments)
    return {
        "path": str(recording),
        "size_bytes": len(raw),
        "top_level_box_count": len(top),
        "track_metadata": list(track_meta.values()),
        "fragment_count": moof_index,
        "parsed_fragment_count": len(fragments),
        "fragment_parse_failure_count": len(failures),
        "fragment_parse_failures": failures,
        "fragment_track_timings": fragments,
        "adjacent_fragment_track_boundaries": boundaries,
        "composition_offsets_by_track": composition_aggregate,
        "interpretation_guard": (
            "This report reads only encoded fMP4 tfdt, trun sample durations and per-track composition offsets. "
            "It does not modify media, inspect or rewrite sample descriptions, infer unavailable HLS sequence mapping, "
            "or repair timestamps."
        ),
    }


def analyze_recording(recording: Path, ffprobe: str) -> dict[str, Any]:
    info_cmd = [
        ffprobe, "-v", "error", "-show_streams",
        "-show_entries", "stream=index,codec_type,codec_name,time_base,start_pts,start_time,duration_ts,duration",
        "-of", "json", str(recording),
    ]
    completed = subprocess.run(info_cmd, capture_output=True, text=True, encoding="utf-8",
                               errors="replace", check=False)
    if completed.returncode != 0:
        return {"path": str(recording), "error": completed.stderr[-1800:]}
    try:
        streams = json.loads(completed.stdout).get("streams", [])
    except json.JSONDecodeError as exc:
        return {"path": str(recording), "error": f"invalid ffprobe stream JSON: {exc}"}
    result = {"path": str(recording), "size_bytes": recording.stat().st_size, "streams": streams}
    try:
        result["fmp4_fragment_timeline"] = analyze_fmp4_fragments(recording)
    except Exception as exc:
        result["fmp4_fragment_timeline"] = {
            "path": str(recording),
            "error": f"{type(exc).__name__}:{str(exc)[:240]}",
        }
    for selector, name, codec_type in (
        ("v:0", "video_packets", "video"),
        ("a:0", "audio_packets", "audio"),
    ):
        stream = next(
            (item for item in streams if str(item.get("codec_type") or "") == codec_type),
            {},
        )
        result[name] = _track_packet_summary(
            ffprobe, recording, selector, str(stream.get("time_base") or "")
        )
    return result


def analyze_evidence(evidence_root: Path, *, recording: Path | None = None,
                     ffprobe: str = "") -> dict[str, Any]:
    root = evidence_root.resolve()
    compressed = _load_ts_set(
        root, "anomaly-ring-gzip", root / "index.jsonl", compressed=True
    )
    pending_dir = root / "codec_epoch_pending"
    pending = _load_ts_set(
        root, "codec-epoch-pending-raw", pending_dir / "index.jsonl", compressed=False
    )
    duplicate_checks = []
    for sequence in sorted(set(compressed) & set(pending)):
        left, right = compressed[sequence], pending[sequence]
        duplicate_checks.append({
            "sequence": sequence,
            "same_raw_sha256": left.get("sha256") == right.get("sha256"),
            "gzip_raw_sha256": left.get("sha256"),
            "pending_raw_sha256": right.get("sha256"),
            "gzip_raw_bytes": left.get("raw_bytes"),
            "pending_raw_bytes": right.get("raw_bytes"),
        })
    output: dict[str, Any] = {
        "evidence_directory": str(root),
        "clock": {"timescale": TS_CLOCK, "wrap_ticks": TS_WRAP},
        "source_gzip_segment_count": len(compressed),
        "codec_epoch_pending_segment_count": len(pending),
        "source_gzip_segments": [compressed[key] for key in sorted(compressed)],
        "codec_epoch_pending_segments": [pending[key] for key in sorted(pending)],
        "source_gzip_adjacent_sequence_boundaries": _boundary_rows(compressed),
        "codec_epoch_pending_adjacent_sequence_boundaries": _boundary_rows(pending),
        "same_sequence_payload_comparisons": duplicate_checks,
        "interpretation_guard": (
            "This report analyzes source MPEG-TS PTS/DTS only. It does not infer fMP4 muxer behavior "
            "without a matching preserved fMP4 output/fragment sample."
        ),
    }
    if recording and recording.is_file() and ffprobe:
        output["recording_ffprobe"] = analyze_recording(recording, ffprobe)
    elif recording:
        output["recording_ffprobe"] = {"path": str(recording), "status": "file-not-present-or-ffprobe-not-set"}
    return output


def main() -> int:
    parser = argparse.ArgumentParser(description="Read-only HLS source TS timeline evidence analysis")
    parser.add_argument("--evidence", required=True, type=Path)
    parser.add_argument("--output-json", required=True, type=Path)
    parser.add_argument("--recording", type=Path)
    parser.add_argument("--ffprobe", default="")
    args = parser.parse_args()
    if not args.evidence.is_dir():
        raise FileNotFoundError(f"Evidence directory is missing: {args.evidence}")
    result = analyze_evidence(args.evidence, recording=args.recording, ffprobe=args.ffprobe)
    args.output_json.parent.mkdir(parents=True, exist_ok=True)
    args.output_json.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n",
                                 encoding="utf-8", newline="\n")
    print("V250_SOURCE_TS_TIMELINE_ANALYSIS=" + json.dumps({
        "evidence_directory": str(args.evidence),
        "gzip_segments": result["source_gzip_segment_count"],
        "codec_epoch_pending_segments": result["codec_epoch_pending_segment_count"],
        "gzip_adjacent_pairs": len(result["source_gzip_adjacent_sequence_boundaries"]),
        "pending_adjacent_pairs": len(result["codec_epoch_pending_adjacent_sequence_boundaries"]),
        "duplicate_payload_pairs": result["same_sequence_payload_comparisons"],
        "output_json": str(args.output_json),
        "interpretation": result["interpretation_guard"],
        "recording_ffprobe": (
            "analyzed" if isinstance(result.get("recording_ffprobe"), dict)
            and ("streams" in result.get("recording_ffprobe") or "error" in result.get("recording_ffprobe"))
            else result.get("recording_ffprobe", {}).get("status", "not-requested")
            if isinstance(result.get("recording_ffprobe"), dict) else "not-requested"
        ),
    }, ensure_ascii=False, separators=(",", ":")))
    recording_report = result.get("recording_ffprobe")
    if isinstance(recording_report, dict):
        fmp4 = recording_report.get("fmp4_fragment_timeline")
        boundaries = (
            fmp4.get("adjacent_fragment_track_boundaries", [])
            if isinstance(fmp4, dict) else []
        )
        boundary_groups = {}
        for row in boundaries:
            key = (int(row.get("track_id", -1)), str(row.get("handler") or ""))
            boundary_groups.setdefault(key, []).append(row)
        boundary_summary = []
        for (track_id, handler), rows in sorted(boundary_groups.items()):
            boundary_summary.append({
                "track_id": track_id,
                "handler": handler,
                "adjacent_boundary_count": len(rows),
                "backward_count": sum(1 for row in rows if row.get("backward")),
                "absolute_gap_over_250ms_count": sum(
                    1 for row in rows if row.get("absolute_gap_over_250ms")
                ),
                "max_abs_delta_ms": max(
                    (abs(float(row.get("delta_ms") or 0.0)) for row in rows),
                    default=0.0,
                ),
            })
        anomalies = [
            row for row in boundaries
            if row.get("backward") or row.get("absolute_gap_over_250ms")
        ]
        print("RECORDING_FFPROBE_TIMELINE=" + json.dumps({
            "path": recording_report.get("path"),
            "size_bytes": recording_report.get("size_bytes"),
            "streams": recording_report.get("streams", []),
            "video_packets": recording_report.get("video_packets", {}),
            "audio_packets": recording_report.get("audio_packets", {}),
            "fmp4_fragment_count": fmp4.get("fragment_count") if isinstance(fmp4, dict) else None,
            "fmp4_parsed_fragment_count": fmp4.get("parsed_fragment_count") if isinstance(fmp4, dict) else None,
            "fmp4_parse_failure_count": fmp4.get("fragment_parse_failure_count") if isinstance(fmp4, dict) else None,
            "fmp4_parse_failures": fmp4.get("fragment_parse_failures", []) if isinstance(fmp4, dict) else [],
            "fmp4_adjacent_boundary_summary": boundary_summary,
            "fmp4_adjacent_boundary_anomalies": anomalies,
            "fmp4_composition_offsets_by_track": fmp4.get("composition_offsets_by_track", {}) if isinstance(fmp4, dict) else {},
            "fmp4_error": fmp4.get("error") if isinstance(fmp4, dict) else None,
            "error": recording_report.get("error"),
            "status": recording_report.get("status"),
        }, ensure_ascii=False, separators=(",", ":")))
    for label in ("source_gzip_segments", "codec_epoch_pending_segments"):
        for entry in result[label]:
            metrics = entry.get("metrics")
            if not isinstance(metrics, dict):
                print(f"TS_PARSE_FAILED source={label} seq={entry.get('sequence')} error={entry.get('parse_error')}")
                continue
            print("TS_TIMING " + json.dumps({
                "source": label, "sequence": entry["sequence"],
                "video_pts": metrics.get("video_pts"),
                "video_dts": metrics.get("video_dts"),
                "audio_pts": metrics.get("audio_pts"),
                "av_first_pts_offset_ms": metrics.get("av_first_pts_offset_ms"),
                "index_sha256_matches": entry.get("index_sha256_matches"),
            }, ensure_ascii=False, separators=(",", ":")))
    for label, rows in (
        ("gzip", result["source_gzip_adjacent_sequence_boundaries"]),
        ("pending", result["codec_epoch_pending_adjacent_sequence_boundaries"]),
    ):
        for row in rows:
            print("TS_BOUNDARY " + json.dumps({"source": label, **row}, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
