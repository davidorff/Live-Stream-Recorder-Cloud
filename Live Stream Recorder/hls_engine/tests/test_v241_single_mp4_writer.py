from __future__ import annotations

import argparse
import json
import struct
import tempfile
from fractions import Fraction
from pathlib import Path

import sys

TEST_DIR = Path(__file__).resolve().parent
LSR_ROOT = TEST_DIR.parents[1]
sys.path.insert(0, str(LSR_ROOT))
sys.path.insert(0, str(TEST_DIR))

from hls_engine import SingleFmp4OutputWriter, verify_fragmented_mp4_structure
from hls_engine.disk_chain import (
    _bmff_boxes,
    _bmff_child,
    _bmff_children,
    _bmff_parse_init,
    _bmff_payload,
    _bmff_read_tfhd,
    _bmff_u32,
)
from test_worker_roundtrip import (
    _fragment_mdat_payloads,
    _fragment_track_rows,
    probe,
    remux_with_worker,
    run,
)


class ShortWriteFileSink:
    """Inject one partial disk write while retaining a seekable file contract."""

    def __init__(self, path: Path) -> None:
        self.file = path.open("w+b")
        self.fail_next = True

    def write(self, payload: bytes) -> int:
        data = bytes(payload)
        if self.fail_next:
            self.fail_next = False
            return self.file.write(data[:max(1, len(data) // 2)])
        return self.file.write(data)

    def tell(self) -> int:
        return self.file.tell()

    def seek(self, position: int) -> int:
        return self.file.seek(position)

    def truncate(self, size: int | None = None) -> int:
        return self.file.truncate(size)

    def flush(self) -> None:
        self.file.flush()

    def close(self) -> None:
        self.file.close()


def verify_short_disk_write_rolls_back(tmp: Path) -> None:
    path = tmp / "short-write-rollback.bin"
    sink = ShortWriteFileSink(path)
    try:
        prefix = b"previously-committed-fragment-pair"
        sink.file.write(prefix)
        sink.flush()
        writer = SingleFmp4OutputWriter(sink, name=str(path))
        try:
            writer._write_complete(b"new-moof-and-mdat-pair", "fragment-pair")
        except Exception:
            pass
        else:
            raise RuntimeError("a short disk write was not rejected")
        sink.flush()
        if path.read_bytes() != prefix:
            raise RuntimeError("a failed short write left a partial fragment in the output")
    finally:
        sink.close()


def verify_short_disk_header_write_rolls_back(tmp: Path) -> None:
    path = tmp / "short-header-write-rollback.mp4"
    sink = ShortWriteFileSink(path)
    old_header = b"previously-valid-mp4-header"
    committed_media = b"already-committed-moof-and-mdat"
    try:
        sink.file.write(old_header + committed_media)
        sink.flush()
        writer = SingleFmp4OutputWriter(sink, name=str(path))
        writer.header_length = len(old_header)
        writer.last_header_bytes = old_header
        sink.seek(len(old_header) + len(committed_media))
        try:
            writer._write_header_region(b"replacement-mp4-header-data")
        except Exception:
            pass
        else:
            raise RuntimeError("a short MP4 header rewrite was not rejected")
        sink.flush()
        if path.read_bytes() != old_header + committed_media:
            raise RuntimeError("a failed header rewrite damaged the previous header or committed media")
        if sink.tell() != len(old_header) + len(committed_media):
            raise RuntimeError("a header rollback did not restore the output append position")
    finally:
        sink.close()


class MemoryHeaderSink:
    """RAM sink contract used by _RamHlsEngineOutputHandle: replace header, append media."""

    def __init__(self) -> None:
        self.chunks: list[bytes] = []
        self.closed = False

    def write_header(self, header: bytes) -> int:
        if self.closed:
            raise OSError("memory sink is closed")
        payload = bytes(header)
        if not self.chunks:
            self.chunks.append(payload)
        else:
            if len(payload) != len(self.chunks[0]):
                raise OSError("reserved RAM header length changed")
            self.chunks[0] = payload
        return len(payload)

    def write(self, chunk: bytes) -> int:
        if self.closed:
            raise OSError("memory sink is closed")
        payload = bytes(chunk)
        if payload:
            self.chunks.append(payload)
        return len(payload)

    def flush(self) -> None:
        return None

    def close(self) -> None:
        self.closed = True

    def getvalue(self) -> bytes:
        return b"".join(self.chunks)


def _track_id_for_handler(data: bytes, handler: str) -> int:
    init = _bmff_parse_init(data)
    matches = [
        int(track_id)
        for track_id, metadata in init["tracks"].items()
        if metadata["handler"] == handler
    ]
    if len(matches) != 1:
        raise RuntimeError(f"expected one {handler} track, got {matches}")
    return matches[0]


def _sample_entries_by_handler(data: bytes) -> dict[str, list[bytes]]:
    top = list(_bmff_boxes(data))
    moov = next((box for box in top if box[0] == "moov"), None)
    if moov is None:
        raise RuntimeError("single MP4 output has no moov")
    result: dict[str, list[bytes]] = {}
    for trak in (box for box in _bmff_children(data, moov) if box[0] == "trak"):
        mdia = _bmff_child(data, trak, "mdia")
        hdlr = _bmff_child(data, mdia, "hdlr")
        handler = _bmff_payload(data, hdlr)[8:12].decode("ascii", "replace")
        minf = _bmff_child(data, mdia, "minf")
        stbl = _bmff_child(data, minf, "stbl")
        stsd = _bmff_child(data, stbl, "stsd")
        entries = list(_bmff_boxes(data, stsd[1] + stsd[3] + 8, stsd[4]))
        result[handler] = [data[entry[1]:entry[4]] for entry in entries]
    return result


def _box_bytes(box_type: str, payload: bytes) -> bytes:
    return struct.pack(">I4s", len(payload) + 8, box_type.encode("ascii")) + bytes(payload)


def _downconvert_tfdt_v1_to_v0(path: Path) -> None:
    """Create a valid legacy 32-bit tfdt fixture while preserving all sample bytes."""
    source = path.read_bytes()
    output = bytearray()
    for top_box in _bmff_boxes(source):
        if top_box[0] != "moof":
            output.extend(source[top_box[1]:top_box[4]])
            continue

        rewritten_children = []
        total_moof_shrink = 0
        for child in _bmff_children(source, top_box):
            if child[0] != "traf":
                rewritten_children.append(source[child[1]:child[4]])
                continue
            traf_children = []
            for item in _bmff_children(source, child):
                if item[0] != "tfdt":
                    traf_children.append(source[item[1]:item[4]])
                    continue
                payload = bytearray(_bmff_payload(source, item))
                if not payload:
                    raise RuntimeError("cannot down-convert an empty tfdt payload")
                if payload[0] == 1:
                    if len(payload) < 12:
                        raise RuntimeError("cannot down-convert a truncated version-1 tfdt")
                    decode_time = int.from_bytes(payload[4:12], "big")
                    if decode_time > 0xFFFFFFFF:
                        raise RuntimeError(
                            "test fixture decode time exceeds uint32 and cannot become version 0"
                        )
                    payload = payload[:4] + struct.pack(">I", decode_time)
                    payload[0] = 0
                    total_moof_shrink += 4
                    traf_children.append(_box_bytes("tfdt", payload))
                elif payload[0] == 0:
                    traf_children.append(source[item[1]:item[4]])
                else:
                    raise RuntimeError(f"unsupported source tfdt version {payload[0]}")
            rewritten_children.append(_box_bytes("traf", b"".join(traf_children)))

        rewritten_moof = _box_bytes("moof", b"".join(rewritten_children))
        if total_moof_shrink:
            moof_box = next(_bmff_boxes(rewritten_moof))
            adjusted_children = []
            for child in _bmff_children(rewritten_moof, moof_box):
                if child[0] != "traf":
                    adjusted_children.append(rewritten_moof[child[1]:child[4]])
                    continue
                traf_children = []
                for item in _bmff_children(rewritten_moof, child):
                    if item[0] != "trun":
                        traf_children.append(rewritten_moof[item[1]:item[4]])
                        continue
                    payload = bytearray(_bmff_payload(rewritten_moof, item))
                    flags = int.from_bytes(payload[1:4], "big")
                    if not (flags & 0x000001):
                        raise RuntimeError(
                            "test fixture cannot shrink moof without explicit trun.data_offset"
                        )
                    offset = struct.unpack_from(">i", payload, 8)[0] - total_moof_shrink
                    if offset < -0x80000000 or offset > 0x7FFFFFFF:
                        raise RuntimeError("test fixture trun.data_offset underflow")
                    struct.pack_into(">i", payload, 8, offset)
                    traf_children.append(_box_bytes("trun", payload))
                adjusted_children.append(_box_bytes("traf", b"".join(traf_children)))
            rewritten_moof = _box_bytes("moof", b"".join(adjusted_children))
        output.extend(rewritten_moof)

    path.write_bytes(bytes(output))


def _tfdt_versions_by_handler(
    data: bytes, track_handlers: dict[int, str] | None = None
) -> dict[str, list[int]]:
    # A final single MP4 deliberately contains multiple stsd Sample Descriptions
    # for codec/resolution Epoch changes. The source-Epoch parser enforces one
    # Sample Description and must not be applied to that combined output. Use
    # the canonical track-ID/handler map from the first source Epoch instead.
    if track_handlers is None:
        initializer = _bmff_parse_init(data)
        track_handlers = {
            int(track_id): str(metadata["handler"])
            for track_id, metadata in initializer["tracks"].items()
        }
    versions: dict[str, list[int]] = {}
    for moof in (box for box in _bmff_boxes(data) if box[0] == "moof"):
        for traf in (box for box in _bmff_children(data, moof) if box[0] == "traf"):
            tfhd = _bmff_child(data, traf, "tfhd")
            tfdt = _bmff_child(data, traf, "tfdt")
            if tfhd is None or tfdt is None:
                raise RuntimeError("fMP4 media fragment lacks tfhd/tfdt")
            track_id = int(_bmff_read_tfhd(data, tfhd)["track_id"])
            handler = track_handlers.get(track_id)
            if handler is None:
                raise RuntimeError(f"fMP4 fragment references unknown Track ID {track_id}")
            payload = _bmff_payload(data, tfdt)
            if not payload:
                raise RuntimeError("fMP4 tfdt payload is empty")
            versions.setdefault(handler, []).append(int(payload[0]))
    return versions


def _display_dimensions_from_video_entry(entry: bytes) -> tuple[int, int]:
    header_size = 16 if int.from_bytes(entry[0:4], "big") == 1 else 8
    payload = entry[header_size:]
    return (
        int.from_bytes(payload[24:26], "big"),
        int.from_bytes(payload[26:28], "big"),
    )


def _channels_from_audio_entry(entry: bytes) -> int:
    header_size = 16 if int.from_bytes(entry[0:4], "big") == 1 else 8
    payload = entry[header_size:]
    return int.from_bytes(payload[16:18], "big")


def _tkhd_display_dimensions(data: bytes, handler: str) -> tuple[int, int]:
    top = list(_bmff_boxes(data))
    moov = next(box for box in top if box[0] == "moov")
    for trak in (box for box in _bmff_children(data, moov) if box[0] == "trak"):
        mdia = _bmff_child(data, trak, "mdia")
        hdlr = _bmff_child(data, mdia, "hdlr")
        if _bmff_payload(data, hdlr)[8:12].decode("ascii", "replace") != handler:
            continue
        tkhd = _bmff_child(data, trak, "tkhd")
        payload = _bmff_payload(data, tkhd)
        version = payload[0]
        width_offset = 88 if version == 1 else 76
        width_fixed = _bmff_u32(payload, width_offset)
        height_fixed = _bmff_u32(payload, width_offset + 4)
        return width_fixed >> 16, height_fixed >> 16
    raise RuntimeError(f"output moov has no {handler} track")


def _write_disk_output(parts: list[Path], destination: Path) -> dict:
    with destination.open("w+b") as sink:
        writer = SingleFmp4OutputWriter(sink, name=str(destination))
        for part in parts:
            payload = part.read_bytes()
            if writer.write(payload) != len(payload):
                raise RuntimeError(f"single writer short input acceptance: {part.name}")
        result = writer.finalize()
        writer.close()
    if not result.get("success") or result.get("incomplete"):
        raise RuntimeError(f"disk single-MP4 writer did not finalize cleanly: {result}")
    return result


def _write_ram_output(parts: list[Path]) -> tuple[bytes, dict]:
    sink = MemoryHeaderSink()
    writer = SingleFmp4OutputWriter(sink, name="ram://v241-single-writer-test.mp4")
    for part in parts:
        payload = part.read_bytes()
        if writer.write(payload) != len(payload):
            raise RuntimeError(f"RAM single writer short input acceptance: {part.name}")
    result = writer.finalize()
    writer.close()
    if not result.get("success") or result.get("incomplete"):
        raise RuntimeError(f"RAM single-MP4 writer did not finalize cleanly: {result}")
    return sink.getvalue(), result


def verify_v241_streaming_single_mp4(ffmpeg: str, ffprobe: str, deno: str, bundle: str) -> None:
    """Feed real mux.js Epoch initializers/fragments through one RAM and one disk writer."""
    with tempfile.TemporaryDirectory(prefix="lsr-v241-single-mp4-writer-") as tmp:
        root = Path(tmp)
        # Each Epoch is transmuxed by its own fresh mux.js worker, matching the
        # production codec/track reconfiguration boundary. The destination writer
        # remains the same object and the second/third source clocks deliberately reset.
        epochs = (
            # Every fresh codec epoch keeps its own source clock. The 1-second
            # forward gaps are intentional source timeline facts; the writer
            # must preserve the exact tfdt values rather than shifting epochs.
            (640, 360, "baseline", 50, 440, 2, 0x100),
            (1280, 720, "high", 55, 880, 1, 0x140),
            (640, 360, "baseline", 60, 660, 2, 0x180),
        )
        parts: list[Path] = []
        source_initializers: list[dict] = []
        source_rows: list[list[dict]] = []
        source_track_maps: list[dict[str, int]] = []

        for index, (width, height, profile, offset, frequency, channels, start_pid) in enumerate(epochs, 1):
            ts_source = root / f"epoch-{index}-{width}x{height}-{profile}-ch{channels}.ts"
            part = root / f"epoch-{index}-{width}x{height}-{profile}-ch{channels}.mp4"
            run([
                ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
                "-f", "lavfi", "-i", f"testsrc2=size={width}x{height}:rate=25",
                "-f", "lavfi", "-i", f"sine=frequency={frequency}:sample_rate=48000",
                "-t", "4", "-map", "0:v:0", "-map", "1:a:0",
                "-c:v", "libx264", "-preset", "medium", "-profile:v", profile,
                "-level:v", "3.1", "-pix_fmt", "yuv420p", "-b:v", "1800k",
                "-maxrate", "1800k", "-bufsize", "3600k",
                "-g", "50", "-keyint_min", "50", "-sc_threshold", "0",
                "-bf", "2" if profile == "high" else "0",
                "-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-ac", str(channels),
                "-mpegts_flags", "+resend_headers", "-mpegts_start_pid", str(start_pid),
                "-output_ts_offset", str(offset), "-f", "mpegts", str(ts_source),
            ])
            if not ts_source.is_file() or ts_source.stat().st_size < 40_000:
                raise RuntimeError(f"synthetic {width}x{height} TS source is unexpectedly small")
            worker_log = remux_with_worker(deno, bundle, [ts_source], part)
            # mux.js emits version-1 tfdt. Keep later source Epoch fixtures as
            # valid version-0 values so the writer proves exact tfdt preservation
            # without any common rebasing or synthetic uint32 overflow.
            if index > 1:
                _downconvert_tfdt_v1_to_v0(part)
            if not part.is_file() or part.stat().st_size < 16_000:
                raise RuntimeError(
                    f"mux.js did not produce the {width}x{height} fMP4 Epoch: {worker_log[-5000:]}"
                )
            initializer = _bmff_parse_init(part.read_bytes())
            logical = {
                metadata["handler"]: int(track_id)
                for track_id, metadata in initializer["tracks"].items()
            }
            if set(logical) != {"vide", "soun"}:
                raise RuntimeError(f"source Epoch track layout is unexpected: {logical}")
            rows = _fragment_track_rows(part)
            if not rows:
                raise RuntimeError(f"source Epoch has no fMP4 fragments: {part.name}")
            parts.append(part)
            source_initializers.append(initializer)
            source_rows.append(rows)
            source_track_maps.append(logical)

            info = probe(ffprobe, part)
            streams = info.get("streams", [])
            video = next((item for item in streams if item.get("codec_type") == "video"), None)
            audio = next((item for item in streams if item.get("codec_type") == "audio"), None)
            if not video or not audio:
                raise RuntimeError(f"source Epoch lacks A/V streams: {streams}")
            if int(audio.get("channels") or 0) != channels:
                raise RuntimeError(
                    f"source AAC configuration mismatch: expected={channels}; streams={streams}"
                )
            if int(audio.get("sample_rate") or 0) != 48000:
                raise RuntimeError(f"source AAC sample rate changed unexpectedly: {streams}")

        second_epoch_tfdt_versions = _tfdt_versions_by_handler(parts[1].read_bytes())
        if set(second_epoch_tfdt_versions.get("vide", [])) != {0}:
            raise RuntimeError(
                "the second Epoch must provide 32-bit video tfdt boxes before common rebasing: "
                f"{second_epoch_tfdt_versions}"
            )
        if set(second_epoch_tfdt_versions.get("soun", [])) != {0}:
            raise RuntimeError(
                "the second Epoch must provide 32-bit audio tfdt boxes before common rebasing: "
                f"{second_epoch_tfdt_versions}"
            )

        if len({(item["vide"], item["soun"]) for item in source_track_maps}) < 2:
            raise RuntimeError(
                "the synthetic Epochs did not exercise PID-derived fMP4 Track ID changes: "
                f"{source_track_maps}"
            )

        verify_short_disk_write_rolls_back(root)
        verify_short_disk_header_write_rolls_back(root)

        disk_output = root / "v241-one-continuous-output.mp4"
        disk_result = _write_disk_output(parts, disk_output)
        ram_bytes, ram_result = _write_ram_output(parts)
        disk_bytes = disk_output.read_bytes()
        if ram_bytes != disk_bytes:
            raise RuntimeError("RAM and disk SingleFmp4OutputWriter results differ byte-for-byte")

        valid, reason = verify_fragmented_mp4_structure(disk_output, min_fragments=3)
        if not valid:
            raise RuntimeError(f"single MP4 structure verification failed: {reason}")
        data = disk_bytes
        canonical_track_handlers = {
            int(track_id): str(metadata["handler"])
            for track_id, metadata in _bmff_parse_init(parts[0].read_bytes())["tracks"].items()
        }
        output_tfdt_versions = _tfdt_versions_by_handler(
            data, track_handlers=canonical_track_handlers
        )
        if set(output_tfdt_versions.get("vide", [])) != {0, 1}:
            raise RuntimeError(
                "video tfdt versions were not preserved from their source epochs: "
                f"{output_tfdt_versions}"
            )
        if set(output_tfdt_versions.get("soun", [])) != {0, 1}:
            raise RuntimeError(
                "AAC tfdt versions were not preserved from their source epochs: "
                f"{output_tfdt_versions}"
            )
        top = list(_bmff_boxes(data))
        if sum(1 for box in top if box[0] == "ftyp") != 1:
            raise RuntimeError("the final recording must contain exactly one ftyp")
        if sum(1 for box in top if box[0] == "moov") != 1:
            raise RuntimeError("the final recording must contain exactly one moov")
        if sum(1 for box in top if box[0] == "free") != 1:
            raise RuntimeError("the final recording must contain one reserved free header box")
        if sum(1 for box in top if box[0] == "moof") < 3:
            raise RuntimeError("the final recording does not contain all three Epoch fragment groups")

        descriptions = _sample_entries_by_handler(data)
        video_entries = descriptions.get("vide", [])
        audio_entries = descriptions.get("soun", [])
        video_sizes = {_display_dimensions_from_video_entry(item) for item in video_entries}
        audio_channels = {_channels_from_audio_entry(item) for item in audio_entries}
        if video_sizes != {(640, 360), (1280, 720)}:
            raise RuntimeError(f"video Sample Descriptions were not retained: {video_sizes}")
        if audio_channels != {1, 2}:
            raise RuntimeError(f"AAC Sample Descriptions were not retained: {audio_channels}")
        if _tkhd_display_dimensions(data, "vide") != (1280, 720):
            raise RuntimeError("the single video track display dimensions do not cover the largest Epoch")

        # Verify canonical logical Track IDs, per-Epoch Sample Description indexes,
        # and one exact wall-clock shift (not independent A/V re-basing) per Epoch.
        canonical_ids = source_track_maps[0]
        output_rows = _fragment_track_rows(disk_output)
        expected_rows = []
        epoch_shifts: list[set[Fraction]] = []
        for epoch_index, (initializer, rows, _logical_map) in enumerate(
            zip(source_initializers, source_rows, source_track_maps)
        ):
            shifts: set[Fraction] = set()
            for source_row in rows:
                metadata = initializer["tracks"][source_row["track_id"]]
                handler = str(metadata["handler"])
                canonical_id = int(canonical_ids[handler])
                source_entry = metadata["sample_entry"]
                matching_entries = [
                    index for index, entry in enumerate(descriptions[handler], 1)
                    if entry == source_entry
                ]
                if len(matching_entries) != 1:
                    raise RuntimeError(
                        f"no unique output Sample Description for {handler} source Epoch {epoch_index + 1}"
                    )
                expected_rows.append({
                    "track_id": canonical_id,
                    "source_decode_time": int(source_row["decode_time"]),
                    "source_timescale": int(metadata["timescale"]),
                    "description_index": matching_entries[0],
                    "epoch": epoch_index,
                    "handler": handler,
                })
        if len(output_rows) != len(expected_rows):
            raise RuntimeError(
                f"single writer lost or added fragments: expected={len(expected_rows)}; actual={len(output_rows)}"
            )
        for source_row, output_row in zip(expected_rows, output_rows):
            if int(output_row["track_id"]) != int(source_row["track_id"]):
                raise RuntimeError(
                    "source PID-derived Track IDs were not normalized to the one logical MP4 track: "
                    f"expected={source_row['track_id']}; actual={output_row['track_id']}"
                )
            output_description = int(output_row["description_index"] or 1)
            if output_description != int(source_row["description_index"]):
                raise RuntimeError(
                    "a fragment references the wrong Sample Description: "
                    f"epoch={source_row['epoch'] + 1}; handler={source_row['handler']}; "
                    f"expected={source_row['description_index']}; actual={output_description}"
                )
            source_seconds = Fraction(
                int(source_row["source_decode_time"]), int(source_row["source_timescale"])
            )
            output_seconds = Fraction(
                int(output_row["decode_time"]), int(source_row["source_timescale"])
            )
            while len(epoch_shifts) <= source_row["epoch"]:
                epoch_shifts.append(set())
            epoch_shifts[source_row["epoch"]].add(output_seconds - source_seconds)

        if len(epoch_shifts) != 3:
            raise RuntimeError(f"did not observe all three Epoch timeline shifts: {epoch_shifts}")
        for epoch_index, shifts in enumerate(epoch_shifts, 1):
            if shifts != {Fraction(0, 1)}:
                raise RuntimeError(
                    f"Epoch {epoch_index} source tfdt values were changed: {shifts}"
                )
        for label, result in (("disk", disk_result), ("ram", ram_result)):
            gaps = result.get("source_timeline_gaps") or []
            if len(gaps) < 4 or not all(float(item.get("gap_seconds") or 0) > 0 for item in gaps):
                raise RuntimeError(
                    f"{label} writer did not expose both preserved A/V epoch gaps: {gaps}"
                )

        # No sample bytes may be changed while the MP4 header/track metadata is extended.
        expected_mdat = [
            payload for part in parts for payload in _fragment_mdat_payloads(part)
        ]
        output_mdat = _fragment_mdat_payloads(disk_output)
        if output_mdat != expected_mdat:
            raise RuntimeError("single writer changed or dropped original mdat sample bytes")

        frame_json = json.loads(run([
            ffprobe, "-v", "error", "-select_streams", "v:0", "-show_frames",
            "-show_entries", "frame=width,height", "-of", "json", str(disk_output),
        ], capture=True).decode("utf-8", "replace"))
        decoded_sizes = {
            (int(frame.get("width") or 0), int(frame.get("height") or 0))
            for frame in frame_json.get("frames", [])
        }
        if not {(640, 360), (1280, 720)}.issubset(decoded_sizes):
            raise RuntimeError(f"FFprobe did not decode both Epoch resolutions: {decoded_sizes}")

        info = probe(ffprobe, disk_output)
        streams = info.get("streams", [])
        if sum(1 for item in streams if item.get("codec_type") == "video") != 1:
            raise RuntimeError(f"single MP4 must contain one video track: {streams}")
        if sum(1 for item in streams if item.get("codec_type") == "audio") != 1:
            raise RuntimeError(f"single MP4 must contain one audio track: {streams}")
        run([
            ffmpeg, "-hide_banner", "-loglevel", "error", "-xerror",
            "-i", str(disk_output), "-map", "0:v:0", "-map", "0:a:0", "-f", "null", "-",
        ])
        duration = float(info.get("format", {}).get("duration") or 0)
        if duration < 10.0:
            raise RuntimeError(f"single MP4 lost an Epoch duration: {duration:.3f}s")
        if int(disk_result.get("epochs") or 0) != 3 or int(ram_result.get("epochs") or 0) != 3:
            raise RuntimeError(
                f"the writer did not retain all three Epoch initializers: "
                f"disk={disk_result}; ram={ram_result}"
            )

        print(
            "PASS V241 streaming single MP4: "
            f"epochs=3; disk_fragments={disk_result.get('fragments')}; "
            f"ram_fragments={ram_result.get('fragments')}; "
            f"video_descriptions={video_sizes}; audio_descriptions={audio_channels}; "
            f"source_timestamp_deltas={[[str(value) for value in sorted(item)] for item in epoch_shifts]}; "
            f"source_payloads_unchanged=True; RAM_disk_identical=True; "
            f"decoded_frame_sizes={sorted(decoded_sizes)}; full_av_decode=True; "
            f"duration={duration:.3f}s; bytes={disk_output.stat().st_size}"
        )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--deno", required=True)
    parser.add_argument("--ffmpeg", required=True)
    parser.add_argument("--ffprobe", required=True)
    parser.add_argument("--bundle", required=True)
    args = parser.parse_args()
    verify_v241_streaming_single_mp4(
        args.ffmpeg, args.ffprobe, args.deno, args.bundle
    )


if __name__ == "__main__":
    main()
