"""Single-file, streaming fragmented-MP4 writer for dedicated HLS capture."""
from __future__ import annotations

import hashlib
import math
import struct
import threading
import time
from fractions import Fraction
from functools import reduce
from math import gcd
from typing import Callable

from . import disk_chain as bmff


class SingleMp4WriteError(RuntimeError):
    """The source fragments cannot be represented safely in the active MP4."""


class SingleMp4TimelineBoundary(SingleMp4WriteError):
    """A complete source batch exceeded the shared worker/writer overlap policy."""

    def __init__(self, track_id: int, overlap: Fraction) -> None:
        self.track_id = int(track_id)
        self.overlap = Fraction(overlap)
        super().__init__(
            f"single-mp4-track-{self.track_id}-decode-overlap-exceeds-worker-policy; "
            f"overlap_seconds={float(self.overlap):.9f}; allowed_seconds=0.200000000"
        )


class SingleFmp4OutputWriter:
    """Keep one MP4 header and append all HLS media fragments to the same sink.

    New mux.js workers may supply a new ftyp/moov pair. Their codec initialization
    is represented by another stsd Sample Description in the original moov. A
    bounded top-level free box reserves header space so moov can be rewritten
    without moving any media fragment already written to disk or RAM.
    """

    HEADER_RESERVE_BYTES = 2 * 1024 * 1024
    MAX_PENDING_EPOCH_BYTES = 64 * 1024 * 1024
    MAX_PENDING_DURATION_BYTES = 64 * 1024 * 1024
    # Identical to remux_worker.js inspectFragment() policy.
    MAX_DECODE_OVERLAP_SECONDS = Fraction(1, 5)
    # Diagnostic output only: summarize accepted, already-committed minor overlaps.
    MINOR_OVERLAP_LOG_SUMMARY_INTERVAL = 250

    def __init__(
        self,
        sink,
        *,
        diagnostic: Callable[[str, str], None] | None = None,
        header_reserve_bytes: int | None = None,
        name: str | None = None,
    ) -> None:
        self.sink = sink
        self.name = str(name or getattr(sink, "name", "recording.mp4"))
        self.diagnostic = diagnostic
        self.reserve_bytes = max(
            64 * 1024,
            int(header_reserve_bytes or self.HEADER_RESERVE_BYTES),
        )
        self.closed = False
        self.incomplete = False
        self.failure_reason = ""
        self.base_init_data: bytes | None = None
        self.base_initializer: dict | None = None
        self.current_initializer: dict | None = None
        self.current_track_map: dict[int, int] = {}
        self.current_description_indices: dict[int, int] = {}
        self.canonical_by_handler: dict[str, int] = {}
        self.global_entries: dict[int, list[bytes]] = {}
        self.global_lookup: dict[int, dict[bytes, int]] = {}
        self.video_display_dimensions: dict[int, tuple[int, int]] = {}
        self.header_length = 0
        self.last_header_bytes: bytes | None = None
        self.base_moov_length = 0
        self.epoch_count = 0
        self.fragment_count = 0
        self.fragment_hashes: set[str] = set()
        # Duplicate payload rejection is strict inside one muxer Epoch. A prior
        # Epoch digest requires exact source TS proof plus a validated boundary.
        self.fragment_hashes_by_epoch: dict[int, set[str]] = {}
        self.fragment_digest_records: dict[str, list[dict]] = {}
        self.pending_source_segment_context: dict | None = None
        self.pending_epoch_authorization: dict | None = None
        self.current_epoch_evidence: dict = {}
        self.last_end_seconds: dict[int, Fraction] = {}
        self.epoch_offset_ticks: dict[int, int] = {}
        self.source_timeline_gaps: list[dict[str, object]] = []
        self.pending_epoch_fragments: list[tuple[bytes, dict]] = []
        self.pending_epoch_bytes = 0
        self.pending_duration_pairs: list[dict] = []
        self.pending_duration_bytes = 0
        self.started_at = time.perf_counter()
        # These counters observe only accepted overlaps after the complete source
        # fragment batch has already been committed to the output sink.
        self._minor_overlap_stats_lock = threading.Lock()
        self._minor_overlap_window_stats: dict[int, dict] = {}
        self._minor_overlap_total_stats: dict[int, dict] = {}
        self._minor_overlap_window_count = 0
        self._minor_overlap_summary_sequence = 0
        self._minor_overlap_final_summary_emitted = False

    def _emit(self, event: str, detail: str) -> None:
        if callable(self.diagnostic):
            try:
                self.diagnostic(event, detail)
            except Exception:
                pass

    @staticmethod
    def _new_minor_overlap_stats() -> dict:
        return {
            "count": 0,
            "overlap_sum": Fraction(0, 1),
            "max_overlap": Fraction(0, 1),
            "first_fragment_index": None,
            "last_fragment_index": None,
        }

    @staticmethod
    def _accumulate_minor_overlap_stats(stats: dict, overlap: Fraction, fragment_index: int) -> None:
        stats["count"] += 1
        stats["overlap_sum"] += overlap
        stats["max_overlap"] = max(stats["max_overlap"], overlap)
        if stats["first_fragment_index"] is None:
            stats["first_fragment_index"] = fragment_index
        stats["last_fragment_index"] = fragment_index

    def _minor_overlap_summary_detail(
        self,
        *,
        scope: str,
        summary_sequence: int,
        stats: dict,
        track_id: int,
        overlap_count: int,
        cumulative_overlap_count: int,
    ) -> str:
        count = int(stats["count"])
        average = stats["overlap_sum"] / count
        max_overlap = stats["max_overlap"]
        return (
            f"scope={scope}; summary_sequence={summary_sequence}; "
            f"overlap_count={overlap_count}; cumulative_overlap_count={cumulative_overlap_count}; "
            f"track_id={track_id}; track_overlap_count={count}; "
            f"average_overlap_seconds={float(average):.9f}; "
            f"max_overlap_seconds={float(max_overlap):.9f}; "
            f"first_fragment_index={stats['first_fragment_index']}; "
            f"last_fragment_index={stats['last_fragment_index']}; "
            f"allowed_overlap_seconds={float(self.MAX_DECODE_OVERLAP_SECONDS):.9f}; "
            "source_timestamps_mutated=False; source_samples_dropped=False; "
            "source_batch_committed=True"
        )

    def _record_minor_overlap(self, logical_id: int, overlap: Fraction, fragment_index: int) -> None:
        """Aggregate one accepted overlap without changing fragment processing."""
        try:
            track_id = int(logical_id)
            overlap_value = Fraction(overlap)
            fragment_value = int(fragment_index)
            window_rows = None
            summary_sequence = 0
            window_count = 0
            cumulative_count = 0
            with self._minor_overlap_stats_lock:
                if self._minor_overlap_final_summary_emitted:
                    return
                window_stats = self._minor_overlap_window_stats.setdefault(
                    track_id, self._new_minor_overlap_stats()
                )
                total_stats = self._minor_overlap_total_stats.setdefault(
                    track_id, self._new_minor_overlap_stats()
                )
                self._accumulate_minor_overlap_stats(window_stats, overlap_value, fragment_value)
                self._accumulate_minor_overlap_stats(total_stats, overlap_value, fragment_value)
                self._minor_overlap_window_count += 1
                if self._minor_overlap_window_count >= self.MINOR_OVERLAP_LOG_SUMMARY_INTERVAL:
                    self._minor_overlap_summary_sequence += 1
                    summary_sequence = self._minor_overlap_summary_sequence
                    window_count = self._minor_overlap_window_count
                    cumulative_count = sum(
                        int(item["count"]) for item in self._minor_overlap_total_stats.values()
                    )
                    window_rows = [
                        (key, dict(value), int(self._minor_overlap_total_stats[key]["count"]))
                        for key, value in sorted(self._minor_overlap_window_stats.items())
                    ]
                    self._minor_overlap_window_stats = {}
                    self._minor_overlap_window_count = 0
            if window_rows:
                for key, stats, _track_total in window_rows:
                    self._emit(
                        "HLS_FMP4_SINGLE_FILE_MINOR_DECODE_OVERLAP_SUMMARY",
                        self._minor_overlap_summary_detail(
                            scope="window",
                            summary_sequence=summary_sequence,
                            stats=stats,
                            track_id=key,
                            overlap_count=window_count,
                            cumulative_overlap_count=cumulative_count,
                        ),
                    )
        except Exception:
            # Diagnostic aggregation must never interrupt an already-running recording.
            pass

    def _emit_minor_overlap_final_summary(self) -> None:
        try:
            with self._minor_overlap_stats_lock:
                if self._minor_overlap_final_summary_emitted:
                    return
                self._minor_overlap_final_summary_emitted = True
                if not self._minor_overlap_total_stats:
                    return
                self._minor_overlap_summary_sequence += 1
                summary_sequence = self._minor_overlap_summary_sequence
                total_count = sum(
                    int(item["count"]) for item in self._minor_overlap_total_stats.values()
                )
                rows = [
                    (key, dict(value))
                    for key, value in sorted(self._minor_overlap_total_stats.items())
                ]
            for track_id, stats in rows:
                self._emit(
                    "HLS_FMP4_SINGLE_FILE_MINOR_DECODE_OVERLAP_SUMMARY",
                    self._minor_overlap_summary_detail(
                        scope="final",
                        summary_sequence=summary_sequence,
                        stats=stats,
                        track_id=track_id,
                        overlap_count=total_count,
                        cumulative_overlap_count=total_count,
                    ),
                )
        except Exception:
            # Final logging is best-effort and cannot affect sink finalization.
            pass

    @staticmethod
    def _raw(data: bytes, box: tuple) -> bytes:
        return bytes(data[box[1]:box[4]])

    @staticmethod
    def _box_list(data: bytes) -> list[tuple]:
        return list(bmff._bmff_boxes(data, 0, len(data)))

    def _write_header_region(self, header: bytes) -> None:
        payload = bytes(header)
        if self.header_length and len(payload) != self.header_length:
            raise SingleMp4WriteError("reserved-mp4-header-size-changed")
        previous_header = self.last_header_bytes
        write_header = getattr(self.sink, "write_header", None)
        seek = getattr(self.sink, "seek", None)
        end_position = None
        if not callable(write_header) and callable(seek) and self.header_length:
            try:
                end_position = self.sink.tell()
            except Exception:
                end_position = None

        try:
            if callable(write_header):
                written = write_header(payload)
                if written != len(payload):
                    raise SingleMp4WriteError("output-sink-short-write-for-mp4-header")
            elif callable(seek):
                if self.header_length:
                    seek(0)
                written = self.sink.write(payload)
                if written != len(payload):
                    raise SingleMp4WriteError("output-sink-short-write-for-mp4-header")
            else:
                if self.header_length:
                    raise SingleMp4WriteError("output-sink-cannot-rewrite-reserved-mp4-header")
                written = self.sink.write(payload)
                if written != len(payload):
                    raise SingleMp4WriteError("output-sink-short-write-for-mp4-header")
        except Exception:
            if previous_header is not None:
                try:
                    if callable(write_header):
                        restored = write_header(previous_header)
                    elif callable(seek):
                        seek(0)
                        restored = self.sink.write(previous_header)
                    else:
                        raise OSError("output-sink-cannot-restore-prior-mp4-header")
                    if restored != len(previous_header):
                        raise OSError(
                            f"short-restored-header-write:{restored!r}/{len(previous_header)}"
                        )
                    self.sink.flush()
                except Exception as rollback_exc:
                    self.incomplete = True
                    if not self.failure_reason:
                        self.failure_reason = (
                            "header-rollback-failed:"
                            f"{type(rollback_exc).__name__}:{str(rollback_exc)[:180]}"
                        )
                    self._emit(
                        "HLS_FMP4_SINGLE_FILE_HEADER_ROLLBACK_FAILED",
                        f"error={type(rollback_exc).__name__}:{str(rollback_exc)[:180]}; "
                        "output_marked_incomplete=True",
                    )
            raise
        finally:
            if callable(seek) and self.header_length:
                try:
                    if end_position is not None:
                        seek(end_position)
                except Exception as exc:
                    self.incomplete = True
                    if not self.failure_reason:
                        self.failure_reason = (
                            "mp4-header-write-position-restore-failed:"
                            f"{type(exc).__name__}:{str(exc)[:160]}"
                        )
                    self._emit(
                        "HLS_FMP4_SINGLE_FILE_HEADER_POSITION_RESTORE_FAILED",
                        f"error={type(exc).__name__}:{str(exc)[:160]}; "
                        "output_marked_incomplete=True",
                    )
                    raise SingleMp4WriteError(self.failure_reason) from exc

        self.header_length = len(payload)
        self.last_header_bytes = payload
        self.sink.flush()

    def _write_complete(self, payload: bytes, operation: str) -> None:
        """Write one complete media unit; roll back seekable sinks after a short write."""
        data = bytes(payload)
        start_position = None
        tell = getattr(self.sink, "tell", None)
        if callable(tell):
            try:
                start_position = int(tell())
            except Exception:
                start_position = None
        try:
            written = self.sink.write(data)
            if written != len(data):
                raise SingleMp4WriteError(
                    f"output-sink-short-write-{operation}:"
                    f"expected={len(data)}; actual={written!r}"
                )
        except Exception:
            seek = getattr(self.sink, "seek", None)
            truncate = getattr(self.sink, "truncate", None)
            if start_position is not None and callable(seek) and callable(truncate):
                try:
                    seek(start_position)
                    truncate(start_position)
                    self.sink.flush()
                except Exception as rollback_exc:
                    self._emit(
                        "HLS_FMP4_SINGLE_FILE_WRITE_ROLLBACK_FAILED",
                        f"operation={operation}; "
                        f"error={type(rollback_exc).__name__}:{str(rollback_exc)[:160]}; "
                        "output_marked_incomplete=True",
                    )
            raise

    def _make_header(self) -> bytes:
        if self.base_init_data is None or self.base_initializer is None:
            raise SingleMp4WriteError("mp4-header-initialization-unavailable")
        rewritten_moov = bmff._bmff_rewrite_stsd_tree(
            self.base_init_data,
            self.base_initializer["moov"],
            self.global_entries,
            display_dimensions=self.video_display_dimensions,
        )
        original_moov_length = len(self._raw(
            self.base_init_data, self.base_initializer["moov"]
        ))
        total_reserved = original_moov_length + self.reserve_bytes
        free_size = total_reserved - len(rewritten_moov)
        if free_size < 8:
            raise SingleMp4WriteError(
                "single-mp4-sample-description-reserve-exhausted"
            )
        free_box = bmff._bmff_make_box("free", b"\x00" * (free_size - 8))
        header = (
            self._raw(self.base_init_data, next(
                box for box in self.base_initializer["top"] if box[0] == "ftyp"
            ))
            + rewritten_moov
            + free_box
        )
        if self.header_length and len(header) != self.header_length:
            raise SingleMp4WriteError("single-mp4-header-region-size-mismatch")
        return header

    def _refresh_header(self) -> None:
        header = self._make_header()
        self._write_header_region(header)
        self._emit(
            "HLS_FMP4_SINGLE_FILE_HEADER_UPDATED",
            f"epochs={self.epoch_count}; descriptions="
            f"{sum(len(items) for items in self.global_entries.values())}; "
            f"header_bytes={len(header)}; reserve_bytes={self.reserve_bytes}; "
            "same_output_file=True; prior_fragments_moved=False",
        )

    @staticmethod
    def _valid_sha256(value) -> bool:
        return bool(
            isinstance(value, str)
            and len(value) == 64
            and all(char in "0123456789abcdef" for char in value.lower())
        )

    def authorize_epoch_transition(self, evidence: dict) -> bool:
        """Authorize a possible cross-Epoch duplicate only from validated TS evidence."""
        if not isinstance(evidence, dict):
            self.pending_epoch_authorization = None
            return False
        try:
            normalized = {
                "sequence": int(evidence.get("sequence")),
                "discontinuity_sequence": int(evidence.get("discontinuity_sequence")),
                "previous_discontinuity_sequence": int(evidence.get("previous_discontinuity_sequence")),
                "source_ts_sha256": str(evidence.get("source_ts_sha256") or "").lower(),
                "explicit_discontinuity": evidence.get("explicit_discontinuity") is True,
                "first_video_vcl_is_idr": evidence.get("first_video_vcl_is_idr") is True,
                "video_pts": int(evidence.get("video_pts")),
                "video_dts": int(evidence.get("video_dts")),
                "audio_pts": int(evidence.get("audio_pts")),
                "video_pid": int(evidence.get("video_pid")),
                "audio_pid": int(evidence.get("audio_pid")),
                "sample_rate": int(evidence.get("sample_rate")),
                "channels": int(evidence.get("channels")),
                "reasons": [str(item)[:120] for item in (evidence.get("reasons") or [])][:8],
            }
        except (TypeError, ValueError, OverflowError):
            normalized = {}
        valid = bool(
            normalized
            and normalized["sequence"] >= 0
            and normalized["discontinuity_sequence"] > normalized["previous_discontinuity_sequence"]
            and normalized["explicit_discontinuity"]
            and normalized["first_video_vcl_is_idr"]
            and self._valid_sha256(normalized["source_ts_sha256"])
            and normalized["video_pts"] >= 0
            and normalized["video_dts"] >= 0
            and normalized["audio_pts"] >= 0
            and normalized["video_pid"] >= 0
            and normalized["audio_pid"] >= 0
            and normalized["video_pid"] != normalized["audio_pid"]
            and normalized["sample_rate"] > 0
            and normalized["channels"] > 0
            and bool(normalized["reasons"])
        )
        self.pending_epoch_authorization = normalized if valid else None
        self._emit(
            "HLS_FMP4_EPOCH_TRANSITION_EVIDENCE",
            f"sequence={normalized.get('sequence') if normalized else 'invalid'}; "
            f"explicit_discontinuity={bool(normalized.get('explicit_discontinuity')) if normalized else False}; "
            f"first_vcl_is_idr={bool(normalized.get('first_video_vcl_is_idr')) if normalized else False}; "
            f"source_ts_sha256_available={bool(normalized and normalized.get('source_ts_sha256'))}; "
            f"av_clock_evidence={bool(normalized and normalized.get('video_pts') is not None and normalized.get('video_dts') is not None and normalized.get('audio_pts') is not None)}; "
            f"authorized={valid}",
        )
        return valid

    def set_source_segment_context(self, sequence: int, payload: bytes) -> None:
        """Associate the next worker output batch with its exact source TS digest."""
        data = bytes(payload)
        if not data:
            raise SingleMp4WriteError("source-ts-context-payload-is-empty")
        self.pending_source_segment_context = {
            "sequence": int(sequence),
            "source_ts_sha256": hashlib.sha256(data).hexdigest(),
        }

    def _accept_initialization(self, data: bytes, top: list[tuple]) -> None:
        init_boxes = [box for box in top if box[0] in ("ftyp", "moov")]
        if len([box for box in init_boxes if box[0] == "ftyp"]) != 1:
            raise SingleMp4WriteError("worker-init-must-contain-one-ftyp")
        if len([box for box in init_boxes if box[0] == "moov"]) != 1:
            raise SingleMp4WriteError("worker-init-must-contain-one-moov")
        init_data = b"".join(self._raw(data, box) for box in init_boxes)
        initializer = bmff._bmff_parse_init(init_data)
        tracks = initializer["tracks"]
        if not tracks:
            raise SingleMp4WriteError("worker-init-has-no-media-tracks")
        if self.pending_duration_pairs:
            # A DTS from another initialization/Epoch cannot prove this fragment's
            # sample duration. Keep the source TS evidence and fail this output closed.
            self.incomplete = True
            if not self.failure_reason:
                self.failure_reason = "single-video-sample-duration-unproven-before-next-initialization"
            self._emit(
                "HLS_FMP4_SINGLE_VIDEO_SAMPLE_DURATION_UNPROVEN",
                f"reason={self.failure_reason}; pending_fragments={len(self.pending_duration_pairs)}; "
                f"pending_bytes={self.pending_duration_bytes}; cross_epoch_inference=False; "
                "source_ts_evidence_remains_available=True; terminal_status=incomplete",
            )
            self.pending_duration_pairs.clear()
            self.pending_duration_bytes = 0

        if self.pending_epoch_fragments:
            # Do not discard a buffered fragment because a second initialization
            # arrived before the prior epoch's audio/video clocks could be aligned.
            # The old initializer remains active so finalize() can still append the
            # exact withheld samples and report an incomplete terminal result.
            self.incomplete = True
            self.failure_reason = "prior-epoch-clock-origin-unresolved-before-next-initialization"
            raise SingleMp4WriteError(self.failure_reason)

        if self.base_initializer is None:
            by_handler: dict[str, int] = {}
            for track_id, track in tracks.items():
                handler = str(track["handler"])
                if handler in by_handler:
                    raise SingleMp4WriteError(
                        f"multiple-logical-tracks-share-handler-{handler}"
                    )
                by_handler[handler] = int(track_id)
            self.base_init_data = init_data
            self.base_initializer = bmff._bmff_parse_init(init_data)
            self.canonical_by_handler = by_handler
            self.global_entries = {int(track_id): [] for track_id in tracks}
            self.global_lookup = {int(track_id): {} for track_id in tracks}
            self.epoch_count = 0

        if len(tracks) != len(self.canonical_by_handler):
            raise SingleMp4WriteError("single-mp4-logical-track-count-changed")

        source_to_logical: dict[int, int] = {}
        description_indices: dict[int, int] = {}
        seen_handlers: set[str] = set()
        for source_track_id, current in tracks.items():
            handler = str(current["handler"])
            if handler in seen_handlers:
                raise SingleMp4WriteError(
                    f"multiple-source-tracks-share-handler-{handler}"
                )
            seen_handlers.add(handler)
            logical_id = self.canonical_by_handler.get(handler)
            if logical_id is None:
                raise SingleMp4WriteError(
                    f"single-mp4-track-handler-added-{handler}"
                )
            reference = self.base_initializer["tracks"][logical_id]
            for field in ("timescale", "entry_type", "compatibility_key"):
                if current[field] != reference[field]:
                    raise SingleMp4WriteError(
                        f"single-mp4-track-{handler}-{field.replace('_', '-')}-changed"
                    )
            source_to_logical[int(source_track_id)] = int(logical_id)

            if handler == "vide":
                width = int(current.get("coded_width") or 0)
                height = int(current.get("coded_height") or 0)
                if width <= 0 or height <= 0:
                    raise SingleMp4WriteError("video-sample-description-dimensions-missing")
                ref_width = int(reference.get("coded_width") or 0)
                ref_height = int(reference.get("coded_height") or 0)
                if ref_width <= 0 or ref_height <= 0 or ref_width * height != width * ref_height:
                    raise SingleMp4WriteError("single-mp4-video-display-aspect-ratio-changed")
                display = (int(current["width_fixed"]), int(current["height_fixed"]))
                ref_display = (
                    int(reference["width_fixed"]), int(reference["height_fixed"])
                )
                if display[0] <= 0 or display[1] <= 0 or (
                    ref_display[0] * display[1] != display[0] * ref_display[1]
                ):
                    raise SingleMp4WriteError("single-mp4-video-track-display-aspect-changed")
                prior = self.video_display_dimensions.get(int(logical_id))
                if prior is None or display[0] * display[1] > prior[0] * prior[1]:
                    self.video_display_dimensions[int(logical_id)] = display

            raw_entry = bytes(current["sample_entry"])
            lookup = self.global_lookup[int(logical_id)]
            if raw_entry not in lookup:
                next_index = len(self.global_entries[int(logical_id)]) + 1
                self.global_entries[int(logical_id)].append(raw_entry)
                lookup[raw_entry] = next_index
                self._emit(
                    "HLS_FMP4_SAMPLE_DESCRIPTION_ADDED",
                    f"track={handler}; logical_track_id={logical_id}; "
                    f"sample_description_index={next_index}; "
                    "same_mp4_file=True; source_sample_payload_reencoded=False",
                )
            description_indices[int(source_track_id)] = int(lookup[raw_entry])

        if seen_handlers != set(self.canonical_by_handler):
            raise SingleMp4WriteError("single-mp4-logical-track-removed")

        self.current_initializer = initializer
        self.current_track_map = source_to_logical
        self.current_description_indices = description_indices
        previous_epoch = int(self.epoch_count)
        self.epoch_count += 1
        if self.epoch_count == 1:
            self.fragment_hashes_by_epoch[self.epoch_count] = set()
            self.current_epoch_evidence = {}
            self.epoch_offset_ticks = {int(key): 0 for key in tracks}
        else:
            self.epoch_offset_ticks = {}
            self.pending_epoch_fragments.clear()
            self.pending_epoch_bytes = 0
            self.fragment_hashes_by_epoch.setdefault(self.epoch_count, set())
            authorization = self.pending_epoch_authorization
            self.pending_epoch_authorization = None
            if authorization and authorization.get("explicit_discontinuity") is True:
                self.current_epoch_evidence = {
                    **authorization,
                    "epoch": int(self.epoch_count),
                    "track_configuration_verified": True,
                    "track_count": len(tracks),
                    "track_handlers": sorted(seen_handlers),
                    "track_map": dict(source_to_logical),
                }
            else:
                self.current_epoch_evidence = {}
            self._emit(
                "HLS_FMP4_NEW_EPOCH_INITIALIZATION_VALIDATED",
                f"epoch={self.epoch_count}; previous_epoch={previous_epoch}; "
                f"tracks={len(tracks)}; explicit_discontinuity={bool(self.current_epoch_evidence)}; "
                "track_layout_compatible=True; codec_sample_descriptions_validated=True",
            )
        self._refresh_header()
        self._emit(
            "HLS_FMP4_WORKER_INITIALIZATION_ACCEPTED",
            f"epoch={self.epoch_count}; tracks={len(tracks)}; "
            f"same_output_file=True; sample_description_mapping=True",
        )

    @staticmethod
    def _rewrite_tfdt(data: bytes, moof: tuple, offsets: dict[int, int]) -> bytes:
        """Return the source moof unchanged; any non-zero timestamp offset is forbidden."""
        if any(int(value) != 0 for value in (offsets or {}).values()):
            raise SingleMp4WriteError(
                "tfdt-rebase-forbidden-source-timestamps-must-be-preserved"
            )
        return bytes(data[moof[1]:moof[4]])

    def _describe_pair(self, moof_raw: bytes, mdat_raw: bytes) -> dict:
        pair = moof_raw + mdat_raw
        top = self._box_list(pair)
        if len(top) != 2 or top[0][0] != "moof" or top[1][0] != "mdat":
            raise SingleMp4WriteError("fragment-must-be-moof-followed-by-mdat")
        timings = bmff._bmff_fragment_track_timings(
            pair, top[0], self.current_initializer
        )
        return {
            "pair": pair,
            "timings": timings,
            "source_starts": {
                int(item["track_id"]): int(item["start"]) for item in timings
            },
        }


    def _resolve_single_video_sample_duration_pairs(
        self, incoming_pairs: list[bytes],
    ) -> list[dict]:
        """Hold unresolved one-sample video fragments until a later same-Epoch tfdt proves duration."""
        queued = list(self.pending_duration_pairs)
        source_context = dict(self.pending_source_segment_context or {})
        if incoming_pairs and source_context:
            self.pending_source_segment_context = None
        for raw_pair in incoming_pairs:
            pair = bytes(raw_pair)
            queued.append({
                "pair": pair,
                "source_digest": hashlib.sha256(pair).hexdigest(),
                "source_segment_context": dict(source_context),
            })

        ready: list[dict] = []
        unresolved_from = len(queued)
        for index, item in enumerate(queued):
            pair = bytes(item["pair"])
            top = self._box_list(pair)
            if len(top) != 2 or top[0][0] != "moof" or top[1][0] != "mdat":
                raise SingleMp4WriteError("pending-duration-fragment-must-be-moof-mdat")
            moof, mdat = top
            missing = bmff._bmff_fragment_missing_single_video_duration(
                pair, moof, self.current_initializer
            )
            if missing:
                if len(missing) != 1:
                    raise SingleMp4WriteError(
                        "single-video-sample-duration-inference-is-ambiguous"
                    )
                repairs = {}
                for source_track_id, current_dts in missing.items():
                    next_dts = None
                    for future in queued[index + 1:]:
                        future_pair = bytes(future["pair"])
                        future_top = self._box_list(future_pair)
                        if len(future_top) != 2 or future_top[0][0] != "moof" or future_top[1][0] != "mdat":
                            raise SingleMp4WriteError(
                                "pending-duration-future-fragment-must-be-moof-mdat"
                            )
                        starts = bmff._bmff_fragment_track_decode_starts(
                            future_pair, future_top[0], self.current_initializer
                        )
                        if int(source_track_id) in starts:
                            next_dts = int(starts[int(source_track_id)])
                            break
                    if next_dts is None:
                        unresolved_from = index
                        break
                    exact_duration = bmff._bmff_exact_video_sample_duration(
                        current_dts, next_dts
                    )
                    repairs[int(source_track_id)] = exact_duration
                    self._emit(
                        "HLS_FMP4_SINGLE_VIDEO_SAMPLE_DURATION_PROVEN",
                        f"track_id={source_track_id}; current_tfdt={current_dts}; "
                        f"next_tfdt={next_dts}; exact_duration_ticks={exact_duration}; "
                        f"same_source_epoch=True; source_pts_dts_mutated=False; "
                        "mdat_payload_unchanged=True; fps_guess=False",
                    )

                if unresolved_from == index:
                    break
                if len(repairs) != 1:
                    raise SingleMp4WriteError(
                        "single-video-sample-duration-repair-count-invalid"
                    )
                source_track_id, exact_duration = next(iter(repairs.items()))
                patched_moof = bmff._bmff_patch_single_video_sample_duration(
                    pair, moof, source_track_id, exact_duration
                )
                mdat_raw = self._raw(pair, mdat)
                pair = patched_moof + mdat_raw
                item["pair"] = pair

            ready_top = self._box_list(pair)
            if len(ready_top) != 2 or ready_top[0][0] != "moof" or ready_top[1][0] != "mdat":
                raise SingleMp4WriteError("resolved-fragment-must-be-moof-followed-by-mdat")
            descriptor = self._describe_pair(
                self._raw(pair, ready_top[0]),
                self._raw(pair, ready_top[1]),
            )
            descriptor["source_digest"] = str(
                item.get("source_digest") or hashlib.sha256(pair).hexdigest()
            )
            descriptor["source_segment_context"] = dict(
                item.get("source_segment_context") or {}
            )
            ready.append(descriptor)

        self.pending_duration_pairs = queued[unresolved_from:]
        self.pending_duration_bytes = sum(
            len(bytes(item["pair"])) for item in self.pending_duration_pairs
        )
        if self.pending_duration_bytes > self.MAX_PENDING_DURATION_BYTES:
            self.incomplete = True
            if not self.failure_reason:
                self.failure_reason = "single-video-sample-duration-pending-window-exhausted"
            self._emit(
                "HLS_FMP4_SINGLE_VIDEO_SAMPLE_DURATION_PENDING_WINDOW_EXHAUSTED",
                f"pending_fragments={len(self.pending_duration_pairs)}; "
                f"pending_bytes={self.pending_duration_bytes}; "
                f"limit_bytes={self.MAX_PENDING_DURATION_BYTES}; "
                "guessing_forbidden=True; source_ts_evidence_remains_available=True",
            )
            self.pending_duration_pairs.clear()
            self.pending_duration_bytes = 0
            raise SingleMp4WriteError(self.failure_reason)

        if self.pending_duration_pairs:
            self._emit(
                "HLS_FMP4_SINGLE_VIDEO_SAMPLE_DURATION_WAITING_FOR_NEXT_DTS",
                f"pending_fragments={len(self.pending_duration_pairs)}; "
                f"pending_bytes={self.pending_duration_bytes}; "
                "same_source_epoch_only=True; source_ts_evidence_remains_available=True; "
                "writer_and_worker_session_retained=True",
            )
        return ready

    def _epoch_offset_for_pending(self) -> dict[int, int]:
        """Preserve new-epoch tfdt values; reject overlaps instead of rebasing them."""
        if self.current_initializer is None:
            raise SingleMp4WriteError("worker-initialization-not-available")
        first_starts: dict[int, int] = {}
        for _pair, descriptor in self.pending_epoch_fragments:
            for track_id, start in descriptor["source_starts"].items():
                first_starts.setdefault(int(track_id), int(start))
        tracks = self.current_initializer["tracks"]
        if set(first_starts) != set(int(value) for value in tracks):
            raise SingleMp4WriteError("new-epoch-awaiting-first-fragment-for-every-track")

        offsets = {int(track_id): 0 for track_id in tracks}
        for source_track_id, start in first_starts.items():
            track = tracks[int(source_track_id)]
            timescale = int(track["timescale"])
            if timescale <= 0:
                raise SingleMp4WriteError("new-epoch-track-timescale-is-zero")
            logical_id = int(self.current_track_map[int(source_track_id)])
            previous_end = self.last_end_seconds.get(logical_id)
            if previous_end is None:
                continue
            source_start = Fraction(int(start), timescale)
            delta = source_start - previous_end
            handler = str(track.get("handler") or "unknown")
            if delta < 0:
                overlap_ms = float(-delta * 1000)
                self._emit(
                    "HLS_FMP4_SOURCE_EPOCH_OVERLAP_REJECTED",
                    f"track={handler}; logical_track_id={logical_id}; "
                    f"overlap_ms={overlap_ms:.3f}; source_tfdt_preserved=True; "
                    "tfdt_rebase_forbidden=True; output_batch_written=False",
                )
                raise SingleMp4WriteError(
                    f"new-epoch-source-clock-overlap-{handler}-{overlap_ms:.3f}ms"
                )
            if delta > 0:
                gap_record = {
                    "track": handler,
                    "logical_track_id": logical_id,
                    "gap_seconds": float(delta),
                    "source_tfdt_preserved": True,
                }
                self.source_timeline_gaps.append(gap_record)
                self._emit(
                    "HLS_FMP4_SOURCE_EPOCH_FORWARD_GAP_PRESERVED",
                    f"track={handler}; logical_track_id={logical_id}; "
                    f"gap_ms={float(delta * 1000):.3f}; source_tfdt_preserved=True; "
                    "tfdt_rebase_forbidden=True; source_degraded=True",
                )

        self._emit(
            "HLS_FMP4_EPOCH_SOURCE_TIMESTAMPS_PRESERVED",
            f"epoch={self.epoch_count}; track_offsets={offsets}; "
            "all_tfdt_offsets_zero=True; common_epoch_rebase=False",
        )
        return offsets

    def _prepare_pair(
        self,
        pair_data: dict,
        offsets: dict[int, int],
        *,
        fragment_index: int,
        last_ends: dict[int, Fraction],
        seen_hashes: set[str],
        validate_timeline: bool = True,
        minor_overlaps: list[tuple[int, Fraction, int]] | None = None,
    ) -> tuple[bytes, str]:
        """Prepare one rewritten pair without mutating the sink or writer state."""
        pair = pair_data["pair"]
        top = self._box_list(pair)
        moof = top[0]
        mdat = top[1]
        digest = str(
            pair_data.get("source_digest") or hashlib.sha256(pair).hexdigest()
        )
        if digest in seen_hashes:
            raise SingleMp4WriteError(
                f"exact-duplicate-source-fragment-preserved:{digest[:24]}"
            )
        timings = pair_data["timings"]
        source_track_ids = {int(item["track_id"]) for item in timings}
        if source_track_ids - set(self.current_track_map):
            raise SingleMp4WriteError("fragment-references-unknown-current-epoch-track")

        for timing in timings:
            source_track_id = int(timing["track_id"])
            logical_id = int(self.current_track_map[source_track_id])
            source_timescale = int(self.current_initializer["tracks"][source_track_id]["timescale"])
            delta = int(offsets.get(source_track_id, 0))
            start = int(timing["start"]) + delta
            end = start + int(timing["duration"])
            previous_end = last_ends.get(logical_id)
            start_seconds = Fraction(start, source_timescale)
            end_seconds = Fraction(end, source_timescale)

            if validate_timeline and previous_end is not None:
                overlap = previous_end - start_seconds
                if overlap > self.MAX_DECODE_OVERLAP_SECONDS:
                    self._emit(
                        "HLS_FMP4_SINGLE_FILE_TIMELINE_BOUNDARY_REJECTED",
                        f"track={logical_id}; overlap_seconds={float(overlap):.9f}; "
                        f"allowed_seconds={float(self.MAX_DECODE_OVERLAP_SECONDS):.9f}; "
                        f"fragment_index={fragment_index}; "
                        "source_batch_written=False; source_timestamps_mutated=False",
                    )
                    raise SingleMp4TimelineBoundary(logical_id, overlap)
                if overlap > 0 and minor_overlaps is not None:
                    minor_overlaps.append((logical_id, overlap, fragment_index))

            if validate_timeline:
                # Preserve the high-water decode end. Tolerated overlap must not
                # move the continuity reference backwards for the next fragment.
                last_ends[logical_id] = (
                    end_seconds if previous_end is None else max(previous_end, end_seconds)
                )
            else:
                last_ends.pop(logical_id, None)

        rewritten_tfdt = self._rewrite_tfdt(pair, moof, offsets)
        tfdt_moof = self._box_list(rewritten_tfdt)[0]
        rewritten_moof = bmff._bmff_rewrite_moof(
            rewritten_tfdt,
            tfdt_moof,
            self.current_description_indices,
            fragment_index,
            track_id_map=self.current_track_map,
        )
        # Keep the original mdat box and source sample bytes unchanged.
        return rewritten_moof + self._raw(pair, mdat), digest

    def _write_pairs(
        self,
        pair_data: list[dict],
        offsets: dict[int, int],
        *,
        validate_timeline: bool = True,
    ) -> int:
        """Validate and append all fragments from one TS input batch atomically."""
        if not pair_data:
            return 0

        next_ends = dict(self.last_end_seconds)
        next_hashes = set(self.fragment_hashes_by_epoch.get(self.epoch_count, set()))
        output_units: list[bytes] = []
        minor_overlaps: list[tuple[int, Fraction, int]] = []

        for index, descriptor in enumerate(pair_data, 1):
            fragment_index = self.fragment_count + index
            digest = str(
                descriptor.get("source_digest")
                or hashlib.sha256(bytes(descriptor["pair"])).hexdigest()
            )
            if digest in next_hashes:
                raise SingleMp4WriteError(
                    f"exact-duplicate-source-fragment-preserved:{digest[:24]}"
                )
            prior_records = list(self.fragment_digest_records.get(digest, ()))
            if prior_records:
                source_context = descriptor.get("source_segment_context")
                source_context = source_context if isinstance(source_context, dict) else {}
                source_ts_sha256 = str(source_context.get("source_ts_sha256") or "").lower()
                try:
                    sequence = int(source_context.get("sequence", -1))
                except (TypeError, ValueError):
                    sequence = -1
                evidence = self.current_epoch_evidence
                matching_prior = [
                    item for item in prior_records
                    if int(item.get("epoch", 0) or 0) < int(self.epoch_count)
                    and str(item.get("source_ts_sha256") or "").lower() == source_ts_sha256
                    and int(item.get("sequence", -1) or -1) != sequence
                ]
                cross_epoch_proven = bool(
                    self.epoch_count > 1
                    and evidence.get("epoch") == self.epoch_count
                    and evidence.get("explicit_discontinuity") is True
                    and evidence.get("first_video_vcl_is_idr") is True
                    and evidence.get("track_configuration_verified") is True
                    and evidence.get("source_ts_sha256") == source_ts_sha256
                    and self._valid_sha256(source_ts_sha256)
                    and sequence == int(evidence.get("sequence", -2))
                    and matching_prior
                    and set(int(item) for item in evidence.get("track_map", {}).keys())
                        == set(int(item) for item in self.current_initializer["tracks"])
                    and set(self.current_track_map.values()) == set(self.canonical_by_handler.values())
                    and bool(offsets)
                )
                if not cross_epoch_proven:
                    raise SingleMp4WriteError(
                        f"exact-duplicate-source-fragment-preserved:{digest[:24]}"
                    )
                prior = matching_prior[-1]
                self._emit(
                    "HLS_FMP4_CROSS_EPOCH_IDENTICAL_SOURCE_FRAGMENT_ACCEPTED",
                    f"source_sequence={sequence}; previous_sequence={prior.get('sequence')}; "
                    f"source_ts_sha256={source_ts_sha256}; epoch={self.epoch_count}; "
                    f"previous_epoch={prior.get('epoch')}; explicit_discontinuity=True; "
                    "first_vcl_is_idr=True; track_configuration_verified=True; "
                    "common_av_offset_validated=True; source_samples_dropped=False; "
                    "same_epoch_duplicates_still_rejected=True",
                )
            rewritten, digest = self._prepare_pair(
                descriptor,
                offsets,
                fragment_index=fragment_index,
                last_ends=next_ends,
                seen_hashes=next_hashes,
                validate_timeline=validate_timeline,
                minor_overlaps=minor_overlaps,
            )
            output_units.append(rewritten)
            next_hashes.add(digest)

        # A single sink write prevents a later audio-traf rejection from leaving
        # an earlier video-traf of the same source TS input in the MP4.
        self._write_complete(b"".join(output_units), "fragment-batch")

        for logical_id, overlap, fragment_index in minor_overlaps:
            self._record_minor_overlap(logical_id, overlap, fragment_index)

        self.last_end_seconds = next_ends
        self.fragment_hashes_by_epoch[self.epoch_count] = next_hashes
        self.fragment_hashes.update(next_hashes)
        for descriptor in pair_data:
            digest = str(
                descriptor.get("source_digest")
                or hashlib.sha256(bytes(descriptor["pair"])).hexdigest()
            )
            source_context = descriptor.get("source_segment_context")
            source_context = source_context if isinstance(source_context, dict) else {}
            records = self.fragment_digest_records.setdefault(digest, [])
            records.append({
                "epoch": int(self.epoch_count),
                "sequence": int(source_context.get("sequence", -1)),
                "source_ts_sha256": str(source_context.get("source_ts_sha256") or "").lower(),
            })
        self.fragment_count += len(output_units)
        return sum(len(item["pair"]) for item in pair_data)

    def _write_pair(
        self, pair_data: dict, offsets: dict[int, int], *, validate_timeline: bool = True
    ) -> None:
        """Compatibility wrapper for a one-fragment writer batch."""
        self._write_pairs([pair_data], offsets, validate_timeline=validate_timeline)

    def _process_media_boxes(self, data: bytes, boxes: list[tuple]) -> int:
        if self.current_initializer is None:
            raise SingleMp4WriteError("fragment-arrived-before-worker-init")

        raw_pairs: list[bytes] = []
        position = 0
        while position < len(boxes):
            box = boxes[position]
            if box[0] in ("ftyp", "moov", "free"):
                position += 1
                continue
            if box[0] != "moof":
                raise SingleMp4WriteError(f"unsupported-worker-output-box-{box[0]}")
            if position + 1 >= len(boxes) or boxes[position + 1][0] != "mdat":
                raise SingleMp4WriteError("worker-moof-not-followed-by-mdat")
            moof_raw = self._raw(data, box)
            mdat_raw = self._raw(data, boxes[position + 1])
            raw_pairs.append(moof_raw + mdat_raw)
            position += 2

        # The writer can receive one worker Fragment per TS Sequence. Keep a
        # single-video-sample pair pending across write() calls until the next
        # same-track tfdt in this same worker initialization proves its duration.
        pairs = self._resolve_single_video_sample_duration_pairs(raw_pairs)
        if not pairs:
            self.sink.flush()
            return 0

        if self.epoch_count > 1 and not self.epoch_offset_ticks:
            ready_pairs: list[dict] = []
            resolved_offsets: dict[int, int] | None = None

            for item in pairs:
                if resolved_offsets is None:
                    self.pending_epoch_fragments.append((item["pair"], item))
                    self.pending_epoch_bytes += len(item["pair"])
                    if self.pending_epoch_bytes > self.MAX_PENDING_EPOCH_BYTES:
                        raise SingleMp4WriteError("new-epoch-pending-fragment-window-exhausted")

                    first_sources = {
                        int(track_id)
                        for _pair, descriptor in self.pending_epoch_fragments
                        for track_id in descriptor["source_starts"]
                    }
                    expected = set(
                        int(value) for value in self.current_initializer["tracks"]
                    )
                    if first_sources == expected:
                        resolved_offsets = self._epoch_offset_for_pending()
                        ready_pairs.extend(
                            descriptor
                            for _pair, descriptor in self.pending_epoch_fragments
                        )
                    continue

                ready_pairs.append(item)

            if resolved_offsets is not None:
                # Keep the pending source window intact unless the entire pending
                # plus current input batch is validated and committed successfully.
                self._write_pairs(ready_pairs, resolved_offsets)
                self.pending_epoch_fragments.clear()
                self.pending_epoch_bytes = 0
                self.epoch_offset_ticks = dict(resolved_offsets)

            self.sink.flush()
            return sum(len(item["pair"]) for item in ready_pairs) if resolved_offsets is not None else 0

        written = self._write_pairs(pairs, self.epoch_offset_ticks)
        self.sink.flush()
        return written

    def write(self, chunk: bytes | bytearray | memoryview) -> int:
        if self.closed:
            raise OSError("single fragmented-MP4 writer is closed")
        data = bytes(chunk)
        if not data:
            return 0
        try:
            boxes = self._box_list(data)
            has_init = any(box[0] == "ftyp" for box in boxes) or any(
                box[0] == "moov" for box in boxes
            )
            if has_init:
                self._accept_initialization(data, boxes)
            if any(box[0] == "moof" for box in boxes):
                self._process_media_boxes(data, boxes)
            return len(data)
        except SingleMp4TimelineBoundary as exc:
            # The complete fMP4 batch was withheld before touching the sink.
            # The HLS engine can rotate only mux.js state and replay this exact
            # source Sequence while retaining the same MP4 writer and output file.
            self._emit(
                "HLS_FMP4_SINGLE_FILE_TIMELINE_BOUNDARY",
                f"reason={str(exc)[:220]}; fragments={self.fragment_count}; "
                f"epochs={self.epoch_count}; output_batch_written=False; "
                "writer_state_retained=True; same_output_file=True",
            )
            raise
        except Exception as exc:
            # Any rejected initialization, malformed fragment, unsupported
            # structure or sink failure remains terminally incomplete.
            self.incomplete = True
            if not self.failure_reason:
                self.failure_reason = (
                    f"{type(exc).__name__}:{str(exc)[:240]}"
                )
            self._emit(
                "HLS_FMP4_SINGLE_FILE_WRITE_FAILED",
                f"reason={self.failure_reason}; fragments={self.fragment_count}; "
                f"epochs={self.epoch_count}; prior_output_preserved=True; "
                "ffmpeg_fallback=False; reencode=False",
            )
            raise

    def flush(self) -> None:
        if self.closed:
            return
        self.sink.flush()

    def finalize(self) -> dict:
        """Finish the header while retaining any unresolved source fragments."""
        if self.pending_duration_pairs:
            self.incomplete = True
            if not self.failure_reason:
                self.failure_reason = "single-video-sample-duration-unproven-before-stop"
            self._emit(
                "HLS_FMP4_SINGLE_VIDEO_SAMPLE_DURATION_UNPROVEN",
                f"pending_fragments={len(self.pending_duration_pairs)}; "
                f"pending_bytes={self.pending_duration_bytes}; reason={self.failure_reason}; "
                "no_next_same_track_tfdt=True; guessed_duration=False; "
                "source_ts_evidence_remains_available=True; terminal_status=incomplete",
            )
            # Do not append a fragment with a fabricated or unknown duration.
            self.pending_duration_pairs.clear()
            self.pending_duration_bytes = 0
        if self.pending_epoch_fragments:
            self.incomplete = True
            self.failure_reason = "new-epoch-clock-origin-unresolved-before-stop"
            for _pair, descriptor in self.pending_epoch_fragments:
                # Retain original samples in this same MP4 and identify the result as
                # incomplete when the common cross-track clock could not be proven.
                try:
                    self._write_pair(
                        descriptor,
                        {int(track_id): 0 for track_id in self.current_track_map},
                        validate_timeline=False,
                    )
                except Exception as exc:
                    self._emit(
                        "HLS_FMP4_PENDING_FRAGMENT_APPEND_FAILED",
                        f"reason={type(exc).__name__}:{str(exc)[:160]}; "
                        "source_ts_evidence_remains_available=True",
                    )
            self._emit(
                "HLS_FMP4_PENDING_EPOCH_FRAGMENTS_PRESERVED",
                f"fragments={len(self.pending_epoch_fragments)}; "
                f"bytes={self.pending_epoch_bytes}; "
                "same_mp4_file=True; timestamps_unmodified=True; "
                "terminal_status=incomplete",
            )
            self.pending_epoch_fragments.clear()
            self.pending_epoch_bytes = 0
        self.sink.flush()
        return {
            "success": not self.incomplete,
            "incomplete": self.incomplete,
            "reason": self.failure_reason,
            "fragments": self.fragment_count,
            "epochs": self.epoch_count,
            "bytes": self.header_length,
            "source_timeline_gaps": list(self.source_timeline_gaps),
            "source_degraded": bool(self.source_timeline_gaps),
        }

    def close(self) -> None:
        if self.closed:
            return
        finalize_error = None
        try:
            self.finalize()
        except Exception as exc:
            self.incomplete = True
            if not self.failure_reason:
                self.failure_reason = f"finalize:{type(exc).__name__}:{str(exc)[:200]}"
            finalize_error = exc
        try:
            self.sink.close()
        except Exception as exc:
            self.incomplete = True
            if not self.failure_reason:
                self.failure_reason = f"sink-close:{type(exc).__name__}:{str(exc)[:200]}"
            if finalize_error is None:
                finalize_error = exc
        finally:
            self.closed = True
        self._emit_minor_overlap_final_summary()
        self._emit(
            "HLS_FMP4_SINGLE_FILE_WRITER_CLOSED",
            f"fragments={self.fragment_count}; epochs={self.epoch_count}; "
            f"elapsed_ms={max(0, int((time.perf_counter() - self.started_at) * 1000))}; "
            f"incomplete={self.incomplete}; reason={self.failure_reason or 'none'}",
        )
        if finalize_error is not None:
            raise finalize_error
