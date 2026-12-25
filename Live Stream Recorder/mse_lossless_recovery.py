# -*- coding: utf-8 -*-
"""Lossless, track-separated recovery of already captured MSE fragmented MP4 appends.

This module never remuxes, re-encodes, decrypts, skips a missing append, or deletes
source evidence. It concatenates only a verified contiguous append prefix for one
SourceBuffer into a single-track fragmented MP4 candidate. Audio and video remain
separate files; a successful result is explicitly NOT a complete A/V recording.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import struct
from pathlib import Path


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _unique_reserved_path(directory: Path, stem: str, suffix: str) -> Path:
    for index in range(10000):
        extra = "" if index == 0 else f"_{index:04d}"
        candidate = directory / f"{stem}{extra}{suffix}"
        try:
            with candidate.open("xb"):
                pass
            return candidate
        except FileExistsError:
            continue
    raise FileExistsError("MSE recovery output name space exhausted")


def _validate_fragmented_mp4(path: Path) -> dict:
    """Validate top-level ISO BMFF box framing without loading the media into RAM."""
    size = path.stat().st_size
    if size < 24:
        raise ValueError("track file is too small to contain an fMP4 init and media fragment")
    offset = 0
    boxes = []
    moof_pending_mdat = False
    first_moof_offset = None
    while offset < size:
        remaining = size - offset
        if remaining < 8:
            raise ValueError("trailing bytes do not contain a complete ISO BMFF box header")
        with path.open("rb") as handle:
            handle.seek(offset)
            header = handle.read(8)
            box_size, box_type_raw = struct.unpack(">I4s", header)
            header_size = 8
            if box_size == 1:
                extended = handle.read(8)
                if len(extended) != 8:
                    raise ValueError("truncated extended ISO BMFF box header")
                box_size = struct.unpack(">Q", extended)[0]
                header_size = 16
            elif box_size == 0:
                box_size = remaining
            box_type = box_type_raw.decode("ascii", errors="strict")
        if box_size < header_size or box_size > remaining:
            raise ValueError(f"invalid {box_type} box size at byte {offset}")
        if box_type == "moof":
            if moof_pending_mdat:
                raise ValueError("a moof has no following mdat before the next moof")
            moof_pending_mdat = True
            if first_moof_offset is None:
                first_moof_offset = offset
        elif box_type == "mdat":
            if not moof_pending_mdat:
                raise ValueError("mdat is not paired with a preceding moof")
            moof_pending_mdat = False
        boxes.append(box_type)
        offset += box_size
    if moof_pending_mdat:
        raise ValueError("final moof has no following mdat")
    ftyp_positions = [i for i, value in enumerate(boxes) if value == "ftyp"]
    moov_positions = [i for i, value in enumerate(boxes) if value == "moov"]
    moof_positions = [i for i, value in enumerate(boxes) if value == "moof"]
    mdat_count = boxes.count("mdat")
    if not ftyp_positions or not moov_positions or not moof_positions:
        raise ValueError("track does not contain ftyp, moov, and media fragments")
    if ftyp_positions[0] > moov_positions[0] or moov_positions[0] > moof_positions[0]:
        raise ValueError("fMP4 init boxes are not before the first media fragment")
    if len(moof_positions) != mdat_count:
        raise ValueError("fragment moof/mdat counts do not match")
    return {
        "box_count": len(boxes),
        "ftyp_count": len(ftyp_positions),
        "moov_count": len(moov_positions),
        "moof_count": len(moof_positions),
        "mdat_count": mdat_count,
        "bytes": size,
    }


def recover_mse_track_payloads_v359(output_root, capture_id, base_stem, evidence_root=None):
    """Create exact-byte track candidates from the canonical V342 session evidence tree.

    output_root is where recovered candidates are published. evidence_root is the
    per-process HLS evidence session directory where V342 append payloads are stored.
    The two roots are intentionally separate (normally a drive root and AppData evidence session).
    """
    result = {
        "status": "unavailable",
        "capture_id_prefix": "",
        "manifest_path": "",
        "tracks": [],
        "source_append_files": 0,
        "recovered_bytes": 0,
        "muxed_audio_video": False,
        "complete_recording": False,
        "ffmpeg_used": False,
        "reencoded": False,
        "source_payloads_modified": False,
        "reason": "",
    }
    capture_id = str(capture_id or "").strip().lower()
    if not re.fullmatch(r"[a-f0-9]{32}", capture_id):
        result["reason"] = "invalid-capture-id"
        return result

    output_root = Path(output_root).expanduser()
    evidence_root = Path(evidence_root if evidence_root is not None else output_root).expanduser()
    capture_root = evidence_root / "mse_append_payload_v342" / capture_id
    if not capture_root.is_dir():
        result["reason"] = "capture-directory-not-found"
        return result

    safe_stem = re.sub(r"[^0-9A-Za-z가-힣._-]+", "_", str(base_stem or "recording")).strip("._-")
    safe_stem = safe_stem[:100] or "recording"
    recovery_root = output_root / "MSE 복구"
    recovery_root.mkdir(parents=True, exist_ok=True)
    recovery_dir = recovery_root / f"{safe_stem}.mse-{capture_id[:8]}"
    for index in range(1000):
        candidate_dir = recovery_dir if index == 0 else recovery_root / f"{safe_stem}.mse-{capture_id[:8]}_{index:03d}"
        try:
            candidate_dir.mkdir(parents=False, exist_ok=False)
            recovery_dir = candidate_dir
            break
        except FileExistsError:
            continue
    else:
        result["reason"] = "recovery-directory-name-exhausted"
        return result

    result["capture_id_prefix"] = capture_id[:8]
    result["recovery_directory"] = str(recovery_dir)
    source_append_files = 0
    outputs = []

    source_dirs = sorted(capture_root.glob("source-*"))
    for source_dir in source_dirs:
        source_match = re.fullmatch(r"source-(\d{6})", source_dir.name)
        if not source_dir.is_dir() or not source_match:
            continue
        source_id = int(source_match.group(1))

        for buffer_dir in sorted(source_dir.glob("buffer-*")):
            buffer_match = re.fullmatch(r"buffer-(\d{6})", buffer_dir.name)
            if not buffer_dir.is_dir() or not buffer_match:
                continue
            buffer_id = int(buffer_match.group(1))

            sidecars = []
            for sidecar_path in buffer_dir.glob("append-*.bin.json"):
                match = re.fullmatch(r"append-(\d{6})\.bin\.json", sidecar_path.name)
                if match:
                    sidecars.append((int(match.group(1)), sidecar_path))
            sidecars.sort(key=lambda item: item[0])
            if not sidecars:
                continue

            # A SourceBuffer has one MIME lane. Determine it from the first
            # readable sidecar, then validate every append in that buffer.
            lane = ""
            expected_mime = ""
            first_reason = ""
            for sequence, sidecar_path in sidecars:
                try:
                    first_metadata = json.loads(sidecar_path.read_text(encoding="utf-8"))
                except Exception:
                    first_reason = f"sidecar-unreadable-at-{sequence}"
                    continue
                if not isinstance(first_metadata, dict):
                    first_reason = f"sidecar-invalid-at-{sequence}"
                    continue
                mime_base = str(
                    first_metadata.get("mime_base")
                    or str(first_metadata.get("mime_type") or "").split(";", 1)[0]
                ).strip().lower()
                if mime_base in ("video/mp4", "audio/mp4"):
                    expected_mime = mime_base
                    lane = "video" if mime_base == "video/mp4" else "audio"
                    break
            if not lane:
                outputs.append({
                    "lane": "unknown",
                    "source_id": source_id,
                    "buffer_id": buffer_id,
                    "status": "unavailable",
                    "reason": first_reason or "unsupported-or-missing-mime",
                })
                continue

            selected = []
            next_sequence = 1
            stop_reason = ""
            for sequence, sidecar_path in sidecars:
                if sequence != next_sequence:
                    stop_reason = f"append-sequence-gap-before-{sequence}"
                    break
                try:
                    metadata = json.loads(sidecar_path.read_text(encoding="utf-8"))
                except Exception:
                    stop_reason = f"sidecar-unreadable-at-{sequence}"
                    break
                if not isinstance(metadata, dict):
                    stop_reason = f"sidecar-invalid-at-{sequence}"
                    break

                mime_base = str(
                    metadata.get("mime_base")
                    or str(metadata.get("mime_type") or "").split(";", 1)[0]
                ).strip().lower()
                try:
                    metadata_source = int(metadata.get("source_id", -1))
                    metadata_buffer = int(metadata.get("buffer_id", -1))
                    metadata_sequence = int(metadata.get("append_sequence", -1))
                except (TypeError, ValueError, OverflowError):
                    stop_reason = f"sidecar-identifiers-invalid-at-{sequence}"
                    break

                if (
                    metadata.get("payload_complete") is not True
                    or metadata.get("append_success") is not True
                    or metadata.get("append_result") != "success"
                    or metadata.get("media_type") != lane
                    or mime_base != expected_mime
                    or metadata_source != source_id
                    or metadata_buffer != buffer_id
                    or metadata_sequence != sequence
                    or not str(metadata.get("capture_id") or "").startswith(capture_id[:8])
                ):
                    stop_reason = f"append-not-verified-at-{sequence}"
                    break

                payload_path = buffer_dir / f"append-{sequence:06d}.bin"
                try:
                    payload_size = payload_path.stat().st_size
                    expected_size = int(metadata.get("input_bytes", -1))
                except (OSError, TypeError, ValueError, OverflowError):
                    stop_reason = f"payload-size-unavailable-at-{sequence}"
                    break
                expected_hash = str(
                    metadata.get("payload_sha256") or metadata.get("sha256") or ""
                ).lower()
                if (
                    payload_size <= 0
                    or expected_size != payload_size
                    or not re.fullmatch(r"[a-f0-9]{64}", expected_hash)
                ):
                    stop_reason = f"payload-size-or-hash-metadata-invalid-at-{sequence}"
                    break
                try:
                    if _sha256_file(payload_path) != expected_hash:
                        stop_reason = f"payload-sha256-mismatch-at-{sequence}"
                        break
                except OSError:
                    stop_reason = f"payload-read-failed-at-{sequence}"
                    break

                selected.append((sequence, payload_path, metadata))
                source_append_files += 1
                next_sequence += 1

            if not selected:
                outputs.append({
                    "lane": lane,
                    "mime_type": expected_mime,
                    "source_id": source_id,
                    "buffer_id": buffer_id,
                    "status": "unavailable",
                    "reason": stop_reason or "no-verified-append-prefix",
                })
                continue

            track_stem = (
                f"{safe_stem}.mse-{capture_id[:8]}.{lane}."
                f"s{source_id:06d}.b{buffer_id:06d}"
            )
            final_path = _unique_reserved_path(recovery_dir, track_stem, ".video.mp4" if lane == "video" else ".audio.m4a")
            part_path = final_path.with_name(final_path.name + ".part")
            try:
                with part_path.open("xb") as output:
                    for _sequence, payload_path, _metadata in selected:
                        with payload_path.open("rb") as source:
                            shutil.copyfileobj(source, output, length=1024 * 1024)
                    output.flush()
                    os.fsync(output.fileno())
                box_report = _validate_fragmented_mp4(part_path)
                os.replace(part_path, final_path)
                digest = _sha256_file(final_path)
            except Exception as exc:
                # Keep any assembled bytes for inspection, but never label them recovered.
                unverified = final_path.with_name(final_path.name + ".unverified")
                try:
                    if part_path.exists():
                        os.replace(part_path, unverified)
                    if final_path.exists() and final_path.stat().st_size == 0:
                        final_path.unlink()
                except Exception:
                    pass
                outputs.append({
                    "lane": lane,
                    "source_id": source_id,
                    "buffer_id": buffer_id,
                    "status": "unverified",
                    "path": str(unverified if unverified.exists() else ""),
                    "append_count": len(selected),
                    "first_sequence": selected[0][0],
                    "last_sequence": selected[-1][0],
                    "reason": f"{type(exc).__name__}:{str(exc)[:180]}",
                    "sequence_stop_reason": stop_reason,
                })
                continue

            outputs.append({
                "lane": lane,
                "mime_type": expected_mime,
                "source_id": source_id,
                "buffer_id": buffer_id,
                "status": "box-framing-valid-track-candidate",
                "path": str(final_path),
                "bytes": final_path.stat().st_size,
                "sha256": digest,
                "append_count": len(selected),
                "first_sequence": selected[0][0],
                "last_sequence": selected[-1][0],
                "sequence_stop_reason": stop_reason,
                "box_validation": box_report,
                "timestamp_offset_s": [
                    metadata.get("timestamp_offset_s") for _seq, _path, metadata in selected
                ],
                "append_modes": sorted({
                    str(metadata.get("mode") or "unknown")
                    for _seq, _path, metadata in selected
                }),
            })

    result["source_append_files"] = source_append_files
    result["tracks"] = outputs
    result["recovered_bytes"] = sum(
        int(item.get("bytes", 0) or 0)
        for item in outputs
        if item.get("status") == "box-framing-valid-track-candidate"
    )
    verified_tracks = [
        item for item in outputs
        if item.get("status") == "box-framing-valid-track-candidate"
    ]
    if verified_tracks:
        result["status"] = "trackwise-partial-recovery"
        result["reason"] = (
            "separate-audio-video-tracks-only; no-audio-video-mux; "
            "duration-completeness-not-established"
        )
    else:
        detail_reasons = []
        for item in outputs:
            for key in ("sequence_stop_reason", "reason"):
                detail = str(item.get(key) or "").strip()
                if detail and detail not in detail_reasons:
                    detail_reasons.append(detail)
        result["reason"] = "no-verified-contiguous-fmp4-track-prefix"
        if detail_reasons:
            result["reason"] += "; " + "; ".join(detail_reasons[:8])

    manifest = {
        "version": "V359",
        "capture_id_prefix": capture_id[:8],
        "status": result["status"],
        "complete_recording": False,
        "muxed_audio_video": False,
        "duration_completeness_established": False,
        "ffmpeg_used": False,
        "reencoded": False,
        "source_payloads_modified": False,
        "source_append_files_seen": source_append_files,
        "recovered_bytes": result["recovered_bytes"],
        "tracks": outputs,
        "reason": result["reason"],
    }
    manifest_path = _unique_reserved_path(
        recovery_dir, f"{safe_stem}.mse-{capture_id[:8]}", ".manifest.json"
    )
    try:
        with manifest_path.open("w", encoding="utf-8", newline="\n") as handle:
            json.dump(manifest, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        result["manifest_path"] = str(manifest_path)
    except Exception as exc:
        result["manifest_error"] = f"{type(exc).__name__}:{str(exc)[:160]}"
    return result
