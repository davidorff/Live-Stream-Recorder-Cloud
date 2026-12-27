from __future__ import annotations

"""Strict validation for completed finite-HLS VOD MP4 outputs.

No media is rewritten: FFmpeg decodes the entire stored audio/video stream to
the null muxer, while ffprobe verifies container, streams and source duration.
"""

from pathlib import Path
import hashlib
import json
import re
import subprocess
import os

from vod_hls_gif_ts import (
    GIF_SIGNATURES as _TIKTIKGF_GIF_SIGNATURES,
    restore_tiktikgf_gif_ts_file,
)


def _hidden_console_kwargs() -> dict:
    """Hide FFprobe/FFmpeg windows during merge, probing and final validation."""
    if os.name != "nt":
        return {}
    startupinfo = subprocess.STARTUPINFO()
    startupinfo.dwFlags |= getattr(subprocess, "STARTF_USESHOWWINDOW", 1)
    startupinfo.wShowWindow = getattr(subprocess, "SW_HIDE", 0)
    return {"startupinfo": startupinfo, "creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)}


def expected_hls_playlist_duration(playlist_text: str, playlist_url: str) -> float:
    """Return the sum of every EXTINF duration in the selected finite media playlist."""
    from vod_hls_recovery import parse_media_playlist

    document = parse_media_playlist(playlist_text, playlist_url)
    fragments = tuple(document.media_fragments)
    if not fragments:
        raise ValueError("selected-hls-playlist-has-no-media-fragments")
    total = 0.0
    for fragment in fragments:
        values = [
            tag.split(":", 1)[1].split(",", 1)[0].strip()
            for tag in fragment.tags
            if str(tag).upper().startswith("#EXTINF:")
        ]
        if len(values) != 1:
            raise ValueError("selected-hls-fragment-extinf-count-invalid")
        duration = float(values[0])
        if duration < 0:
            raise ValueError("selected-hls-fragment-duration-negative")
        total += duration
    if total <= 0:
        raise ValueError("selected-hls-playlist-duration-invalid")
    return round(total, 6)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _duration_from_ffmpeg_text(text: str) -> float | None:
    match = re.search(r"Duration:\s*(\d{2,}):(\d{2}):(\d{2}(?:\.\d+)?)", text or "")
    if not match:
        return None
    hours, minutes, seconds = match.groups()
    return int(hours) * 3600.0 + int(minutes) * 60.0 + float(seconds)


def _complete_fragment_coverage_verified(coverage) -> bool:
    """Require exact 1..N coverage proof from the strict source-fragment assembler."""
    if not isinstance(coverage, dict):
        return False
    try:
        expected_count = int(coverage.get("expected_fragment_count") or 0)
        source_count = int(coverage.get("source_fragment_count") or 0)
        indexes = [int(value) for value in (coverage.get("received_fragment_indexes") or [])]
        missing = [int(value) for value in (coverage.get("missing_fragments") or [])]
    except (TypeError, ValueError, OverflowError):
        return False
    playlist_digest = str(coverage.get("source_playlist_sha256") or "").strip().lower()
    if expected_count <= 0 or source_count != expected_count:
        return False
    if missing or len(indexes) != expected_count:
        return False
    if sorted(indexes) != list(range(1, expected_count + 1)):
        return False
    if len(set(indexes)) != expected_count:
        return False
    if not re.fullmatch(r"[0-9a-f]{64}", playlist_digest):
        return False
    return True


def validate_complete_mp4(
    path,
    ffmpeg_path,
    ffprobe_path=None,
    *,
    expected_duration_seconds=None,
    timeout_seconds=1800.0,
    env=None,
    source_fragment_coverage=None,
) -> dict:
    """Validate MP4 structure and full A/V decode without saving/transcoding output.

    A duration mismatch is diagnostic evidence, not proof of corruption. It is
    accepted only when the strict source-fragment assembler provides exact 1..N
    ordinal coverage, no missing fragments, matching source count, and playlist SHA.
    """
    media_path = Path(path)
    ffmpeg = Path(ffmpeg_path)
    ffprobe = Path(ffprobe_path) if ffprobe_path else ffmpeg.with_name(
        "ffprobe.exe" if ffmpeg.suffix.lower() == ".exe" else "ffprobe"
    )
    try:
        before = media_path.stat()
    except OSError as exc:
        return {"valid": False, "reason": f"output-stat-{type(exc).__name__}"}
    if not media_path.is_file() or before.st_size < 4096:
        return {"valid": False, "reason": "output-mp4-missing-or-too-small"}
    if not ffmpeg.is_file():
        return {"valid": False, "reason": "ffmpeg-missing"}

    video_dimensions = None
    audio_stream_count = 0
    actual_duration = None
    format_name = ""
    probe_method = ""

    if ffprobe.is_file():
        probe_args = [
            str(ffprobe), "-v", "error",
            "-show_entries",
            "format=format_name,duration,size:stream=index,codec_type,codec_name,width,height,duration",
            "-of", "json", str(media_path),
        ]
        try:
            probe = subprocess.run(
                probe_args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace",
                timeout=min(max(5.0, float(timeout_seconds)), 120.0), env=env,
                **_hidden_console_kwargs(),
            )
        except subprocess.TimeoutExpired:
            return {"valid": False, "reason": "ffprobe-timeout"}
        except Exception as exc:
            return {"valid": False, "reason": f"ffprobe-{type(exc).__name__}"}
        if probe.returncode != 0:
            return {
                "valid": False,
                "reason": "ffprobe-failed:" + str(probe.stderr or "")[-240:].replace("\n", " "),
            }
        try:
            metadata = json.loads(probe.stdout or "{}")
            streams = metadata.get("streams") or []
            fmt = metadata.get("format") or {}
            format_name = str(fmt.get("format_name") or "").lower()
            if not any(token in format_name.split(",") for token in ("mp4", "mov")):
                return {"valid": False, "reason": "container-is-not-mp4", "format_name": format_name}
            video_streams = [
                item for item in streams
                if item.get("codec_type") == "video"
                and int(item.get("width") or 0) >= 90
                and int(item.get("height") or 0) >= 90
            ]
            if not video_streams:
                return {"valid": False, "reason": "mp4-has-no-valid-video-stream"}
            first_video = video_streams[0]
            video_dimensions = f"{int(first_video['width'])}x{int(first_video['height'])}"
            audio_stream_count = sum(1 for item in streams if item.get("codec_type") == "audio")
            candidate_durations = []
            for value in [fmt.get("duration")] + [item.get("duration") for item in streams]:
                try:
                    number = float(value)
                    if number > 0:
                        candidate_durations.append(number)
                except (TypeError, ValueError, OverflowError):
                    pass
            actual_duration = max(candidate_durations) if candidate_durations else None
            reported_size = fmt.get("size")
            if reported_size not in (None, "") and int(reported_size) != before.st_size:
                return {"valid": False, "reason": "ffprobe-file-size-mismatch"}
            probe_method = "ffprobe"
        except (TypeError, ValueError, KeyError, json.JSONDecodeError, OverflowError) as exc:
            return {"valid": False, "reason": f"ffprobe-metadata-invalid:{type(exc).__name__}"}
    else:
        try:
            probe = subprocess.run(
                [str(ffmpeg), "-hide_banner", "-i", str(media_path)],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                timeout=min(max(5.0, float(timeout_seconds)), 120.0), env=env,
                **_hidden_console_kwargs(),
            )
            details = (probe.stderr or b"").decode("utf-8", "replace")
            if not re.search(r"Input #\d+,\s*[^,]*(?:mov|mp4)", details, re.I):
                return {"valid": False, "reason": "ffmpeg-probe-not-mp4"}
            video_line = next(
                (line for line in details.splitlines() if re.search(r"\bVideo:", line, re.I)),
                "",
            )
            dimensions = re.search(r"\b(\d{2,5})x(\d{2,5})\b", video_line)
            if not dimensions:
                return {"valid": False, "reason": "ffmpeg-probe-no-video-stream"}
            video_dimensions = f"{int(dimensions.group(1))}x{int(dimensions.group(2))}"
            audio_stream_count = sum(
                1 for line in details.splitlines() if re.search(r"\bAudio:", line, re.I)
            )
            actual_duration = _duration_from_ffmpeg_text(details)
            probe_method = "ffmpeg-input-probe"
        except subprocess.TimeoutExpired:
            return {"valid": False, "reason": "ffmpeg-probe-timeout"}
        except Exception as exc:
            return {"valid": False, "reason": f"ffmpeg-probe-{type(exc).__name__}"}

    if actual_duration is None or actual_duration <= 0:
        return {"valid": False, "reason": "mp4-duration-unavailable"}
    expected = None
    try:
        if expected_duration_seconds is not None:
            expected = float(expected_duration_seconds)
            if expected <= 0:
                return {"valid": False, "reason": "expected-vod-duration-invalid"}
    except (TypeError, ValueError, OverflowError):
        return {"valid": False, "reason": "expected-vod-duration-invalid"}

    duration_delta = None
    duration_mismatch_reason = ""
    if expected is not None:
        duration_delta = abs(actual_duration - expected)
        tolerance = max(12.0, min(60.0, expected * 0.015))
        if duration_delta > tolerance:
            duration_mismatch_reason = (
                f"mp4-duration-mismatch:actual={actual_duration:.3f};"
                f"expected={expected:.3f};tolerance={tolerance:.3f}"
            )

    # Always decode the complete stored A/V streams before classifying a duration
    # mismatch. A playable mismatch is only promotable by callers that have already
    # proved exact source-fragment coverage.
    decode_args = [
        str(ffmpeg), "-hide_banner", "-nostdin", "-v", "error", "-xerror",
        "-err_detect", "explode", "-i", str(media_path),
        "-map", "0:v:0", "-map", "0:a?", "-sn", "-dn", "-f", "null", "-",
    ]
    try:
        decode = subprocess.run(
            decode_args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, timeout=max(5.0, float(timeout_seconds)), env=env,
            **_hidden_console_kwargs(),
        )
    except subprocess.TimeoutExpired:
        return {"valid": False, "reason": "full-av-decode-timeout"}
    except Exception as exc:
        return {"valid": False, "reason": f"full-av-decode-{type(exc).__name__}"}
    if decode.returncode != 0:
        detail = (decode.stderr or b"").decode("utf-8", "replace")
        return {
            "valid": False,
            "reason": "full-av-decode-failed:" + detail[-300:].replace("\n", " "),
            "duration_seconds": round(actual_duration, 3),
            "expected_duration_seconds": round(expected, 3) if expected is not None else None,
            "video_dimensions": video_dimensions,
            "audio_stream_count": audio_stream_count,
        }

    try:
        after = media_path.stat()
    except OSError:
        return {"valid": False, "reason": "output-disappeared-after-decode"}
    if before.st_size != after.st_size or before.st_mtime_ns != after.st_mtime_ns:
        return {"valid": False, "reason": "output-changed-during-validation"}
    try:
        digest = _sha256(media_path)
    except OSError as exc:
        return {"valid": False, "reason": f"output-hash-{type(exc).__name__}"}

    coverage_verified = _complete_fragment_coverage_verified(source_fragment_coverage)
    accepted = not duration_mismatch_reason or coverage_verified
    status = (
        "playable-duration-mismatch" if duration_mismatch_reason and coverage_verified
        else "rejected-duration-mismatch" if duration_mismatch_reason
        else "complete"
    )
    return {
        "valid": bool(accepted),
        "status": status,
        "reason": duration_mismatch_reason or "ok",
        "size_bytes": after.st_size,
        "duration_seconds": round(actual_duration, 3),
        "expected_duration_seconds": round(expected, 3) if expected is not None else None,
        "duration_delta_seconds": round(duration_delta, 3) if duration_delta is not None else None,
        "duration_tolerance_seconds": round(tolerance, 3) if expected is not None else None,
        "video_dimensions": video_dimensions,
        "audio_stream_count": audio_stream_count,
        "probe_method": probe_method,
        "full_av_decode": True,
        "sha256": digest,
        "duration_mismatch_accepted": bool(duration_mismatch_reason and coverage_verified),
        "source_fragment_coverage_verified": bool(coverage_verified),
    }


def detect_png_itxt_fragment_groups(stage_dir) -> tuple[dict, ...]:
    """Find only PNG fragments carrying a recognized TS transport (iTXt or TIKTIKPX).

    A PNG signature alone is never treated as media. Every candidate first passes
    the ordinary PNG structural/CRC/IEND scan. It is grouped only when the strict
    iTXt payload marker or the TIKTIKPX pixel/gzip frame is present and valid.
    Unknown/ordinary PNG images remain ordinary image files.
    """
    from vod_hls_png_ts import (
        PNG_SIGNATURE,
        png_itxt_structure_diagnostics,
        png_tiktikpx_structure_diagnostics,
    )

    root = Path(stage_dir)
    if not root.is_dir():
        raise FileNotFoundError("png-transport-stage-directory-missing")
    groups: dict[tuple[str, str], list[tuple[int, Path, str]]] = {}
    pattern = re.compile(r"^(?P<prefix>.*?)-?Frag(?P<index>[0-9]+)(?:[.]png)?$", re.I)
    try:
        for entry in root.rglob("*"):
            if not entry.is_file():
                continue
            match = pattern.fullmatch(entry.name)
            if not match:
                continue
            try:
                if entry.stat().st_size < 8:
                    continue
                with entry.open("rb") as source:
                    signature = source.read(8)
            except OSError as exc:
                raise OSError("png-transport-fragment-signature-read-failed") from exc
            if signature != PNG_SIGNATURE:
                continue

            evidence = png_itxt_structure_diagnostics(entry)
            if not evidence.get("readable"):
                raise OSError("png-transport-fragment-structure-unreadable")
            if (
                evidence.get("reason") != "ok"
                or not evidence.get("crc_valid")
                or not evidence.get("iend_valid")
            ):
                raise OSError("png-transport-fragment-structure-or-crc-invalid")

            carrier_kind = ""
            if int(evidence.get("payload_keyword_count", 0) or 0) > 0:
                carrier_kind = "png-itxt-base64"

            pixel_evidence = png_tiktikpx_structure_diagnostics(entry)
            marker_count = int(pixel_evidence.get("tiktikpx_marker_count", 0) or 0)
            if marker_count > 0:
                if pixel_evidence.get("reason") != "ok" or marker_count != 1:
                    raise OSError("png-tiktikpx-fragment-frame-invalid")
                if carrier_kind:
                    raise OSError("png-transport-multiple-carrier-kinds")
                carrier_kind = "tiktikpx-png-idat-gzip"

            if not carrier_kind:
                continue
            key = (str(entry.parent), str(match.group("prefix")))
            groups.setdefault(key, []).append(
                (int(match.group("index")), entry, carrier_kind)
            )
    except OSError as exc:
        raise OSError("png-itxt-stage-scan-failed") from exc

    result = []
    for (parent, prefix), items in sorted(groups.items()):
        items.sort(key=lambda item: item[0])
        result.append({
            "parent": parent,
            "prefix": prefix,
            "indexes": tuple(index for index, _path, _kind in items),
            "paths": tuple(str(path) for _index, path, _kind in items),
            "carrier_kinds": tuple(kind for _index, _path, kind in items),
        })
    return tuple(result)

def recover_complete_png_transport_hls_vod(
    stage_dir,
    final_path,
    ffmpeg_path,
    ffprobe_path,
    playlist_text,
    playlist_url,
    *,
    expected_duration_seconds=None,
    timeout_seconds=1800.0,
    env=None,
    precomputed_groups=None,
) -> dict:
    """Rebuild a complete finite-HLS VOD from supported PNG-wrapped TS backups.

    Both iTXt Base64 and TIKTIKPX PNG-pixel/gzip carriers are restored to separate
    files. The strict assembler checks full fragment coverage, TS structure and
    timeline, then copy-remuxes without re-encoding. PNG inputs remain unchanged;
    final duration, full A/V decode and SHA-256 must pass before promotion.
    """
    root = Path(stage_dir)
    groups = (
        tuple(dict(item) for item in precomputed_groups)
        if precomputed_groups is not None
        else detect_png_itxt_fragment_groups(root)
    )
    if precomputed_groups is not None and not groups:
        return {"valid": False, "reason": "precomputed-png-transport-inventory-empty"}
    if not groups:
        return {"valid": False, "reason": "png-transport-fragment-backups-not-found"}
    try:
        from vod_hls_recovery import parse_media_playlist
        document = parse_media_playlist(str(playlist_text or ""), str(playlist_url or ""))
        if int(getattr(document, "map_count", 0) or 0) != 0:
            raise ValueError("png-transport-ts-wrapper-with-hls-map-unsupported")
        expected_count = int(document.native_fragment_count)
        if expected_count < 2:
            raise ValueError("png-transport-source-playlist-fragment-count-invalid")
        if len(groups) != 1:
            raise ValueError("png-transport-fragment-groups-ambiguous")
        indexes = list(groups[0]["indexes"])
        if (
            not indexes
            or len(set(indexes)) != len(indexes)
            or any(index < 1 or index > expected_count for index in indexes)
        ):
            raise ValueError("png-itxt-fragment-index-out-of-range-or-duplicate")
        # Some origins wrap every HLS segment in PNG/iTXt while others wrap only
        # selected fragments. The strict complete assembler validates the complete
        # 1..N source coverage across both PNG-wrapped and plain MPEG-TS backups.
        source_duration = expected_hls_playlist_duration(playlist_text, playlist_url)
        if expected_duration_seconds is not None:
            supplied_duration = float(expected_duration_seconds)
            if abs(supplied_duration - source_duration) > 0.01:
                raise ValueError("selected-hls-playlist-duration-changed")
        from vod_hls_partial_merge import assemble_partial_output
        complete_target = root / f".lsr_png_transport_complete_{__import__('uuid').uuid4().hex}.mp4"
        assembled = assemble_partial_output(
            root,
            Path(final_path),
            Path(ffmpeg_path),
            Path(ffprobe_path),
            expected_fragment_count=expected_count,
            missing_fragments=[],
            attempts=[],
            source_playlist_sha256=str(document.sha256),
            source_fragment_count=expected_count,
            allow_complete=True,
            complete_output_path=complete_target,
        )
        output_path = Path(assembled.get("output_path") or "")
        if not output_path.is_file():
            raise ValueError("png-transport-complete-output-missing")
        report = validate_complete_mp4(
            output_path,
            ffmpeg_path,
            ffprobe_path,
            expected_duration_seconds=source_duration,
            timeout_seconds=timeout_seconds,
            env=env,
            source_fragment_coverage=assembled,
        )
        if not report.get("valid"):
            raise ValueError("png-transport-final-mp4-validation-failed:" + str(report.get("reason") or "unknown"))
        if (
            not assembled.get("output_sha256")
            or report.get("sha256") != assembled.get("output_sha256")
        ):
            raise ValueError("png-transport-final-mp4-sha256-mismatch")
        return {
            "valid": True,
            "status": str(report.get("status") or "complete"),
            "reason": str(report.get("reason") or "ok"),
            "output_path": str(output_path),
            "output_sha256": str(report["sha256"]),
            "validation": report,
            "source_playlist_sha256": str(document.sha256),
            "source_fragment_count": expected_count,
            "png_wrapper_fragment_count": len(indexes),
            "png_wrapper_groups": len(groups),
            "png_carrier_kinds": sorted(set(groups[0].get("carrier_kinds") or ())),
            "tiktikpx_fragment_count": sum(1 for kind in groups[0].get("carrier_kinds") or () if kind == "tiktikpx-png-idat-gzip"),
            "media_kind": str(assembled.get("media_kind") or ""),
            "full_av_decode": True,
            "joined_source_file_created": bool(assembled.get("joined_source_file_created", False)),
            "candidate_published_by_hardlink": bool(assembled.get("candidate_published_by_hardlink", False)),
            "png_transport_restored_in_memory_count": int(
                assembled.get("png_transport_restored_in_memory_count", 0) or 0
            ),
            "png_transport_restored_in_memory_bytes": int(
                assembled.get("png_transport_restored_in_memory_bytes", 0) or 0
            ),
            "derived_temp_files_removed_after_validation": int(
                assembled.get("derived_temp_files_removed_after_validation", 0) or 0
            ),
            "derived_temp_bytes_freed_after_validation": int(
                assembled.get("derived_temp_bytes_freed_after_validation", 0) or 0
            ),
        }
    except Exception as exc:
        return {
            "valid": False,
            "reason": f"{type(exc).__name__}:{str(exc)[:320]}",
            "stage_preserved": True,
            "source_fragments_deleted": False,
        }


def recover_complete_png_itxt_hls_vod(*args, **kwargs) -> dict:
    """Backward-compatible alias for generalized PNG transport recovery."""
    return recover_complete_png_transport_hls_vod(*args, **kwargs)


def recover_complete_png_transport_hls_vod_from_inventory(
    stage_dir,
    final_path,
    ffmpeg_path,
    ffprobe_path,
    *,
    expected_fragment_count,
    expected_duration_seconds,
    source_playlist_sha256="",
    timeout_seconds=1800.0,
    env=None,
) -> dict:
    """Recover a preserved finite-HLS stage without fetching the original playlist.

    The caller must supply the exact fragment count and expected duration already
    established by the source-job diagnostics. This does not infer EXTINF durations
    or create synthetic media timing. Every numbered FragmentFD source is required,
    all present fragments are normalized and timeline-checked, and the resulting
    MP4 must pass duration, full A/V decode and SHA-256 validation. All source
    fragments and staging evidence remain in place.
    """
    root = Path(stage_dir)
    try:
        fragment_count = int(expected_fragment_count)
        expected_duration = float(expected_duration_seconds)
        if fragment_count < 2 or expected_duration <= 0:
            raise ValueError("offline-recovery-expected-count-or-duration-invalid")
        if not root.is_dir():
            raise FileNotFoundError("offline-recovery-stage-directory-missing")

        groups = detect_png_itxt_fragment_groups(root)
        if not groups:
            raise ValueError("offline-recovery-supported-png-carriers-not-found")
        if len(groups) != 1:
            raise ValueError("offline-recovery-png-carrier-groups-ambiguous")

        pattern = re.compile(r"^download\.[^.]+\.part-Frag(?P<index>[0-9]+)$", re.I)
        available = set()
        for entry in root.rglob("*"):
            if not entry.is_file():
                continue
            match = pattern.fullmatch(entry.name)
            if not match:
                continue
            if entry.stat().st_size > 0:
                available.add(int(match.group("index")))
        expected_indexes = set(range(1, fragment_count + 1))
        if available != expected_indexes:
            missing = sorted(expected_indexes - available)
            unexpected = sorted(available - expected_indexes)
            raise ValueError(
                "offline-recovery-fragment-coverage-mismatch:"
                f"missing={','.join(map(str, missing[:80]))};"
                f"unexpected={','.join(map(str, unexpected[:80]))}"
            )

        from vod_hls_partial_merge import assemble_partial_output
        complete_target = root / (
            f".lsr_png_transport_offline_complete_{__import__('uuid').uuid4().hex}.mp4"
        )
        assembled = assemble_partial_output(
            root,
            Path(final_path),
            Path(ffmpeg_path),
            Path(ffprobe_path),
            expected_fragment_count=fragment_count,
            missing_fragments=[],
            attempts=[],
            source_playlist_sha256=str(source_playlist_sha256 or ""),
            source_fragment_count=fragment_count,
            allow_complete=True,
            complete_output_path=complete_target,
        )
        output_path = Path(assembled.get("output_path") or "")
        if not output_path.is_file():
            raise ValueError("offline-recovery-complete-output-missing")
        report = validate_complete_mp4(
            output_path,
            ffmpeg_path,
            ffprobe_path,
            expected_duration_seconds=expected_duration,
            timeout_seconds=timeout_seconds,
            env=env,
            source_fragment_coverage=assembled,
        )
        if not report.get("valid"):
            raise ValueError(
                "offline-recovery-final-mp4-validation-failed:"
                + str(report.get("reason") or "unknown")
            )
        if (
            not assembled.get("output_sha256")
            or report.get("sha256") != assembled.get("output_sha256")
        ):
            raise ValueError("offline-recovery-final-mp4-sha256-mismatch")
        carrier_kinds = sorted(set(groups[0].get("carrier_kinds") or ()))
        return {
            "valid": True,
            "status": str(report.get("status") or "complete"),
            "reason": str(report.get("reason") or "ok"),
            "offline_stage_recovery": True,
            "output_path": str(output_path),
            "output_sha256": str(report["sha256"]),
            "validation": report,
            "source_fragment_count": fragment_count,
            "png_wrapper_fragment_count": len(groups[0].get("indexes") or ()),
            "png_carrier_kinds": carrier_kinds,
            "tiktikpx_fragment_count": sum(
                1 for kind in groups[0].get("carrier_kinds") or ()
                if kind == "tiktikpx-png-idat-gzip"
            ),
            "expected_duration_seconds": expected_duration,
            "source_playlist_sha256": str(source_playlist_sha256 or ""),
            "media_kind": str(assembled.get("media_kind") or ""),
            "full_av_decode": True,
            "joined_source_file_created": bool(assembled.get("joined_source_file_created", False)),
            "candidate_published_by_hardlink": bool(assembled.get("candidate_published_by_hardlink", False)),
            "png_transport_restored_in_memory_count": int(
                assembled.get("png_transport_restored_in_memory_count", 0) or 0
            ),
            "png_transport_restored_in_memory_bytes": int(
                assembled.get("png_transport_restored_in_memory_bytes", 0) or 0
            ),
            "derived_temp_files_removed_after_validation": int(
                assembled.get("derived_temp_files_removed_after_validation", 0) or 0
            ),
            "derived_temp_bytes_freed_after_validation": int(
                assembled.get("derived_temp_bytes_freed_after_validation", 0) or 0
            ),
            "stage_preserved": True,
            "source_fragments_deleted": False,
        }
    except Exception as exc:
        return {
            "valid": False,
            "reason": f"{type(exc).__name__}:{str(exc)[:420]}",
            "offline_stage_recovery": True,
            "stage_preserved": True,
            "source_fragments_deleted": False,
        }


def _prepare_tiktikgf_gif_fragment_stage(stage_root, expected_fragment_count):
    """Build an isolated TS/PNG stage when exact numbered inputs include TIKTIKGF GIFs.

    Original yt-dlp backups are read-only evidence and are never renamed,
    overwritten, truncated or removed. GIF fragments are restored to new TS
    files; already-supported TS/PNG fragments are hard-linked (or copied only
    when hard links are unavailable) into the private assembly stage.
    """
    import shutil
    import uuid

    root = Path(stage_root).resolve()
    pattern = re.compile(r"^download\.[^.]+\.part-Frag(?P<index>[0-9]+)$", re.I)
    indexed = {}
    signatures = {}
    for entry in root.iterdir():
        if not entry.is_file() or entry.is_symlink():
            continue
        match = pattern.fullmatch(entry.name)
        if not match:
            continue
        index = int(match.group("index"))
        if index < 1:
            continue
        if index in indexed:
            raise ValueError(f"tiktikgf-stage-duplicate-fragment-index:{index}")
        indexed[index] = entry
        with entry.open("rb") as source:
            signatures[index] = source.read(8)

    gif_indexes = [
        index for index, signature in signatures.items()
        if signature[:6] in _TIKTIKGF_GIF_SIGNATURES
    ]
    if not gif_indexes:
        return root, 0, 0

    expected = set(range(1, int(expected_fragment_count) + 1))
    available = set(indexed)
    if available != expected:
        missing = sorted(expected - available)
        unexpected = sorted(available - expected)
        raise ValueError(
            "tiktikgf-stage-fragment-inventory-mismatch:"
            f"missing={','.join(map(str, missing[:80]))};"
            f"unexpected={','.join(map(str, unexpected[:80]))}"
        )

    normalized_root = root / f".lsr_tiktikgf_normalized_{uuid.uuid4().hex}"
    normalized_root.mkdir(parents=False, exist_ok=False)
    restored_count = 0
    restored_bytes = 0
    png_signature = b"\x89PNG\r\n\x1a\n"

    for index in range(1, int(expected_fragment_count) + 1):
        source_path = indexed[index]
        destination = normalized_root / source_path.name
        signature = signatures[index]
        if signature[:6] in _TIKTIKGF_GIF_SIGNATURES:
            try:
                report = restore_tiktikgf_gif_ts_file(source_path, destination)
            except Exception as exc:
                raise ValueError(
                    f"tiktikgf-fragment-{index}-restore-failed:"
                    f"{type(exc).__name__}:{str(exc)[:160]}"
                ) from exc
            restored_count += 1
            restored_bytes += int(report.get("restored_bytes") or 0)
            continue

        with source_path.open("rb") as source:
            head = source.read(188 * 5)
        is_ts = (
            len(head) >= 188 * 5
            and all(head[offset] == 0x47 for offset in range(0, 188 * 5, 188))
        )
        is_png = signature.startswith(png_signature)
        if not is_ts and not is_png:
            raise ValueError(
                f"tiktikgf-stage-mixed-fragment-{index}-format-unsupported"
            )
        try:
            os.link(source_path, destination)
        except OSError:
            try:
                shutil.copyfile(source_path, destination)
            except OSError as exc:
                raise ValueError(
                    f"tiktikgf-stage-fragment-{index}-copy-failed:{type(exc).__name__}"
                ) from exc

    return normalized_root, restored_count, restored_bytes


def recover_complete_native_hls_vod_from_stage(
    stage_dir,
    final_path,
    ffmpeg_path,
    ffprobe_path,
    playlist_text,
    playlist_url,
    *,
    expected_duration_seconds=None,
    timeout_seconds=1800.0,
    env=None,
) -> dict:
    """Reassemble a complete finite-HLS VOD from exact yt-dlp fragment backups.

    This is a guarded second finalization path for an exit-zero yt-dlp run whose
    nominal MP4 output is rejected by the container/stream validator. It never
    remuxes an arbitrary aggregate file: the selected finite playlist is parsed,
    every ordinal 1..N must be present exactly once, TS/fMP4/recognized PNG
    carriers pass the existing strict assembler, and the resulting MP4 must pass
    duration, full A/V decode, and SHA-256 checks before it is returned.

    The native yt-dlp output, original numbered fragments, and stage directory
    are never deleted or modified by this recovery helper.
    """
    root = Path(stage_dir)
    try:
        if not root.is_dir():
            raise FileNotFoundError("complete-hls-stage-directory-missing")

        from vod_hls_recovery import parse_media_playlist
        from vod_hls_partial_merge import assemble_partial_output

        document = parse_media_playlist(
            str(playlist_text or ""),
            str(playlist_url or ""),
        )
        if not (document.endlist or document.playlist_type_vod):
            raise ValueError("complete-hls-source-playlist-is-not-finite-vod")

        expected_count = int(document.native_fragment_count)
        if expected_count < 1:
            raise ValueError("complete-hls-source-playlist-has-no-native-fragments")

        source_duration = expected_hls_playlist_duration(
            str(playlist_text or ""),
            str(playlist_url or ""),
        )
        if expected_duration_seconds is None:
            raise ValueError("complete-hls-source-duration-is-required")
        supplied_duration = float(expected_duration_seconds)
        if supplied_duration <= 0:
            raise ValueError("complete-hls-supplied-duration-invalid")
        if abs(supplied_duration - source_duration) > 0.01:
            raise ValueError("complete-hls-selected-playlist-duration-changed")

        # If the exact native stage contains TIKTIKGF GIF carriers, normalize
        # those fragments in a separate private stage. The user's original
        # yt-dlp GIFs and the original stage remain untouched.
        assembly_root, tiktikgf_gif_count, tiktikgf_restored_bytes = (
            _prepare_tiktikgf_gif_fragment_stage(root, expected_count)
        )
        # The target is a fresh, private path inside the assembly stage. The
        # strict assembler publishes there with no-overwrite semantics.
        complete_target = assembly_root / (
            f".lsr_native_hls_complete_{__import__('uuid').uuid4().hex}.mp4"
        )
        assembled = assemble_partial_output(
            assembly_root,
            Path(final_path),
            Path(ffmpeg_path),
            Path(ffprobe_path),
            expected_fragment_count=expected_count,
            missing_fragments=[],
            attempts=[],
            source_playlist_sha256=str(document.sha256),
            source_fragment_count=expected_count,
            allow_complete=True,
            complete_output_path=complete_target,
        )
        output_path = Path(assembled.get("output_path") or "")
        if not output_path.is_file() or output_path.is_symlink():
            raise ValueError("complete-hls-reassembled-output-missing-or-unsafe")
        if root.resolve() not in output_path.resolve().parents:
            raise ValueError("complete-hls-reassembled-output-outside-stage")

        report = validate_complete_mp4(
            output_path,
            ffmpeg_path,
            ffprobe_path,
            expected_duration_seconds=source_duration,
            timeout_seconds=timeout_seconds,
            env=env,
            source_fragment_coverage=assembled,
        )
        if not report.get("valid"):
            raise ValueError(
                "complete-hls-final-mp4-validation-failed:"
                + str(report.get("reason") or "unknown")
            )
        output_sha256 = str(assembled.get("output_sha256") or "")
        if not output_sha256 or report.get("sha256") != output_sha256:
            raise ValueError("complete-hls-final-mp4-sha256-mismatch")

        return {
            "valid": True,
            "status": str(report.get("status") or "complete"),
            "reason": str(report.get("reason") or "ok"),
            "output_path": str(output_path),
            "output_sha256": output_sha256,
            "validation": report,
            "source_playlist_sha256": str(document.sha256),
            "source_fragment_count": expected_count,
            "media_kind": str(assembled.get("media_kind") or ""),
            "png_carrier_kinds": sorted({
                str(item.get("transport_kind") or "")
                for item in (assembled.get("png_transport_restore_reports") or {}).values()
                if item.get("transport_kind")
            }),
            "tiktikpx_fragment_count": len(
                assembled.get("png_tiktikpx_restored_fragment_indexes") or []
            ),
            "tiktikgf_gif_fragment_count": tiktikgf_gif_count,
            "tiktikgf_restored_ts_bytes": tiktikgf_restored_bytes,
            "tiktikgf_normalized_stage_path": (
                str(assembly_root) if assembly_root != root else ""
            ),
            "png_transport_restored_in_memory_count": int(
                assembled.get("png_transport_restored_in_memory_count", 0) or 0
            ),
            "png_transport_restored_in_memory_bytes": int(
                assembled.get("png_transport_restored_in_memory_bytes", 0) or 0
            ),
            "joined_source_file_created": bool(
                assembled.get("joined_source_file_created", False)
            ),
            "candidate_published_by_hardlink": bool(
                assembled.get("candidate_published_by_hardlink", False)
            ),
            "derived_temp_files_removed_after_validation": int(
                assembled.get("derived_temp_files_removed_after_validation", 0) or 0
            ),
            "stage_preserved": True,
            "source_fragments_deleted": False,
            "reencode": False,
        }
    except Exception as exc:
        return {
            "valid": False,
            "reason": f"{type(exc).__name__}:{str(exc)[:420]}",
            "tiktikgf_gif_fragment_count": int(locals().get("tiktikgf_gif_count", 0) or 0),
            "tiktikgf_restored_ts_bytes": int(locals().get("tiktikgf_restored_bytes", 0) or 0),
            "tiktikgf_normalized_stage_path": str(locals().get("assembly_root", "")),
            "stage_preserved": True,
            "source_fragments_deleted": False,
            "reencode": False,
        }
