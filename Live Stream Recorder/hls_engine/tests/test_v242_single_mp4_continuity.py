from __future__ import annotations

import argparse
import json
import struct
import subprocess
import tempfile
import threading
from fractions import Fraction
from pathlib import Path

import sys

TEST_DIR = Path(__file__).resolve().parent
LSR_ROOT = TEST_DIR.parents[1]
sys.path.insert(0, str(LSR_ROOT))
sys.path.insert(0, str(TEST_DIR))

from hls_engine import (
    SingleFmp4OutputWriter,
    SingleMp4TimelineBoundary,
    verify_fragmented_mp4_structure,
    verify_remuxed_mp4,
)
from hls_engine.disk_chain import (
    _bmff_boxes,
    _bmff_children,
    _bmff_parse_init,
    _bmff_payload,
    _bmff_read_tfhd,
)
from test_worker_roundtrip import probe, read_exact, run, write_all

OUTPUT_BATCH_END = 0xFFFFFFFF
OUTPUT_BATCH_REJECTED = 0xFFFFFFFE
OUTPUT_BATCH_AUDIO_EPOCH = 0xFFFFFFFD
MAX_WORKER_FRAME_BYTES = 256 * 1024 * 1024


def remux_with_worker_batches(deno: str, bundle: str, segments: list[Path]) -> tuple[list[bytes], str]:
    """Feed sequential HLS TS segments through one persistent real mux.js worker."""
    proc = subprocess.Popen(
        [deno, "run", "--quiet", "--no-prompt", str(bundle)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        bufsize=0,
    )
    stderr_chunks: list[bytes] = []
    stderr_lock = threading.Lock()

    def drain_stderr() -> None:
        while True:
            block = proc.stderr.read(8192)
            if not block:
                return
            with stderr_lock:
                stderr_chunks.append(block)

    stderr_thread = threading.Thread(
        target=drain_stderr, name="V242-worker-stderr", daemon=True
    )
    stderr_thread.start()
    timed_out = threading.Event()

    def stop_stalled_worker() -> None:
        timed_out.set()
        if proc.poll() is None:
            try:
                proc.kill()
            except OSError:
                pass

    watchdog = threading.Timer(45.0, stop_stalled_worker)
    watchdog.daemon = True
    watchdog.start()

    def stderr_text() -> str:
        with stderr_lock:
            return b"".join(stderr_chunks).decode("utf-8", "replace")

    batches: list[bytes] = []
    try:
        if proc.stdin is None or proc.stdout is None:
            raise RuntimeError("V242 Deno worker pipes were not created")
        for index, segment_path in enumerate(segments, 1):
            payload = segment_path.read_bytes()
            if not payload or len(payload) > 64 * 1024 * 1024:
                raise RuntimeError(f"invalid HLS TS segment {segment_path.name}: {len(payload)} bytes")
            write_all(proc.stdin, struct.pack("<I", len(payload)))
            write_all(proc.stdin, payload)
            proc.stdin.flush()

            batch = bytearray()
            while True:
                length = struct.unpack("<I", read_exact(proc.stdout, 4))[0]
                if length == OUTPUT_BATCH_END:
                    break
                if length == OUTPUT_BATCH_REJECTED:
                    raise RuntimeError(
                        f"mux.js rejected generated segment {index}/{len(segments)} "
                        "before writing its output batch"
                    )
                if length == OUTPUT_BATCH_AUDIO_EPOCH:
                    raise RuntimeError(
                        f"mux.js requested an AAC epoch reset for generated segment {index}"
                    )
                if not 0 < length <= MAX_WORKER_FRAME_BYTES:
                    raise RuntimeError(f"invalid mux.js output frame size: {length}")
                batch.extend(read_exact(proc.stdout, length))
            if not batch:
                raise RuntimeError(
                    f"mux.js produced no fMP4 bytes for generated HLS segment {index}"
                )
            batches.append(bytes(batch))

        write_all(proc.stdin, struct.pack("<I", 0))
        proc.stdin.flush()
        proc.stdin.close()
        code = proc.wait(timeout=50)
        watchdog.cancel()
        stderr_thread.join(timeout=5)
        details = stderr_text()
        if timed_out.is_set():
            raise RuntimeError(
                "V242 Deno/mux.js worker made no stdout progress for 45 seconds: "
                + details[-6000:]
            )
        if code:
            raise RuntimeError(f"mux.js worker exited {code}: {details[-6000:]}")
        if len(batches) != len(segments):
            raise RuntimeError(
                f"worker batch count mismatch: segments={len(segments)}; batches={len(batches)}"
            )
        return batches, details
    except BaseException:
        watchdog.cancel()
        if proc.poll() is None:
            try:
                proc.kill()
            except OSError:
                pass
            try:
                proc.wait(timeout=5)
            except Exception:
                pass
        stderr_thread.join(timeout=3)
        raise


def track_id_for_handler(init_data: bytes, handler: str) -> int:
    initializer = _bmff_parse_init(init_data)
    matches = [
        int(track_id)
        for track_id, track in initializer["tracks"].items()
        if str(track["handler"]) == handler
    ]
    if len(matches) != 1:
        raise RuntimeError(f"expected one {handler} track in worker init; got {matches}")
    return matches[0]


def set_track_tfdt(batch: bytes, track_id: int, target_ticks: int) -> bytes:
    """Change only one tfdt value, keeping its original 32/64-bit box size."""
    output = bytearray(batch)
    for moof in (box for box in _bmff_boxes(batch) if box[0] == "moof"):
        for traf in (box for box in _bmff_children(batch, moof) if box[0] == "traf"):
            children = _bmff_children(batch, traf)
            tfhd = next((box for box in children if box[0] == "tfhd"), None)
            tfdt = next((box for box in children if box[0] == "tfdt"), None)
            if tfhd is None or tfdt is None:
                continue
            if int(_bmff_read_tfhd(batch, tfhd)["track_id"]) != int(track_id):
                continue
            payload = _bmff_payload(batch, tfdt)
            if not payload:
                raise RuntimeError("cannot alter an empty tfdt")
            version = int(payload[0])
            if target_ticks < 0:
                raise RuntimeError(f"negative test tfdt is invalid: {target_ticks}")
            if version == 0:
                if target_ticks > 0xFFFFFFFF:
                    raise RuntimeError("test tfdt v0 target exceeds uint32")
                payload_start = int(tfdt[1]) + int(tfdt[3])
                output[payload_start + 4:payload_start + 8] = struct.pack(">I", target_ticks)
            elif version == 1:
                if target_ticks > 0xFFFFFFFFFFFFFFFF:
                    raise RuntimeError("test tfdt v1 target exceeds uint64")
                payload_start = int(tfdt[1]) + int(tfdt[3])
                output[payload_start + 4:payload_start + 12] = struct.pack(">Q", target_ticks)
            else:
                raise RuntimeError(f"unsupported tfdt version in test fixture: {version}")
            return bytes(output)
    raise RuntimeError(f"batch has no media fragment for Track ID {track_id}")


def audio_writer_clock(writer: SingleFmp4OutputWriter) -> tuple[int, int, int]:
    if writer.current_initializer is None:
        raise RuntimeError("writer did not accept its initial fMP4 header")
    source_id = next(
        int(track_id)
        for track_id, track in writer.current_initializer["tracks"].items()
        if str(track["handler"]) == "soun"
    )
    logical_id = int(writer.current_track_map[source_id])
    timescale = int(writer.current_initializer["tracks"][source_id]["timescale"])
    previous_end = writer.last_end_seconds.get(logical_id)
    if previous_end is None:
        raise RuntimeError("first segment did not commit an audio decode end")
    end_ticks = previous_end * timescale
    if end_ticks.denominator != 1:
        raise RuntimeError(f"audio decode end is not integral in its timescale: {end_ticks}")
    return logical_id, timescale, int(end_ticks)


def verify_overlap_policy(batches: list[bytes], root: Path, sample_rate: int) -> None:
    if len(batches) < 2:
        raise RuntimeError("overlap policy test requires at least two HLS segments")
    init = _bmff_parse_init(batches[0])
    audio_track_id = track_id_for_handler(batches[0], "soun")
    sample_ticks = 1024

    # A one-AAC-frame overlap is below the same 200ms limit used by the worker.
    accepted_path = root / f"v242-policy-small-overlap-{sample_rate}.mp4"
    diagnostics: list[tuple[str, str]] = []
    with accepted_path.open("w+b") as sink:
        writer = SingleFmp4OutputWriter(
            sink,
            diagnostic=lambda event, detail: diagnostics.append((event, detail)),
            name=str(accepted_path),
        )
        writer.write(batches[0])
        _logical_id, timescale, previous_end_ticks = audio_writer_clock(writer)
        if sample_ticks >= timescale // 5:
            raise RuntimeError("AAC sample duration unexpectedly exceeds the 200ms policy")
        target = previous_end_ticks - sample_ticks
        writer.write(set_track_tfdt(batches[1], audio_track_id, target))
        for batch in batches[2:]:
            writer.write(batch)
        result = writer.finalize()
        writer.close()
    if not result.get("success") or result.get("incomplete"):
        raise RuntimeError(f"sub-200ms overlap should be accepted: {result}")
    if not any(event == "HLS_FMP4_SINGLE_FILE_MINOR_DECODE_OVERLAP_ACCEPTED" for event, _ in diagnostics):
        raise RuntimeError("writer accepted the test overlap without emitting its diagnostic")

    # A just-over-200ms overlap must reject the entire current TS batch, not only
    # its later audio fragment after an earlier video fragment has already landed.
    rejected_path = root / f"v242-policy-large-overlap-{sample_rate}.mp4"
    with rejected_path.open("w+b") as sink:
        writer = SingleFmp4OutputWriter(sink, name=str(rejected_path))
        writer.write(batches[0])
        _logical_id, timescale, previous_end_ticks = audio_writer_clock(writer)
        before_position = sink.tell()
        before_fragments = writer.fragment_count
        overlap_ticks = timescale // 5 + 2
        target = previous_end_ticks - overlap_ticks
        rejected = False
        try:
            writer.write(set_track_tfdt(batches[1], audio_track_id, target))
        except SingleMp4TimelineBoundary:
            rejected = True
        else:
            raise RuntimeError("over-200ms audio overlap was not rejected")
        if writer.incomplete:
            raise RuntimeError("a withheld timeline batch must remain recoverable")
        if sink.tell() != before_position:
            raise RuntimeError("a rejected source batch left a partial moof/mdat in the MP4")
        if writer.fragment_count != before_fragments:
            raise RuntimeError("a rejected source batch changed the committed fragment count")
        result = writer.finalize()
        writer.close()
    if not rejected or not result.get("success") or result.get("incomplete"):
        raise RuntimeError(f"rejected batch damaged writer recoverability: {result}")


def verify_continuous_hls_single_mp4(
    ffmpeg: str, ffprobe: str, deno: str, bundle: str, sample_rate: int
) -> dict:
    with tempfile.TemporaryDirectory(prefix=f"lsr-v242-continuous-{sample_rate}-") as tmp:
        root = Path(tmp)
        playlist = root / "live.m3u8"
        segment_pattern = root / "segment_%03d.ts"
        run([
            ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=25",
            "-f", "lavfi", "-i", f"sine=frequency=440:sample_rate={sample_rate}",
            "-t", "12",
            "-map", "0:v:0", "-map", "1:a:0",
            "-c:v", "libx264", "-preset", "ultrafast", "-profile:v", "baseline",
            "-pix_fmt", "yuv420p", "-b:v", "900k", "-g", "50", "-keyint_min", "50",
            "-sc_threshold", "0", "-bf", "0",
            "-c:a", "aac", "-b:a", "128k", "-ar", str(sample_rate), "-ac", "2",
            "-mpegts_flags", "+resend_headers",
            "-f", "hls", "-hls_time", "2", "-hls_list_size", "0",
            "-hls_segment_type", "mpegts", "-hls_flags", "independent_segments",
            "-hls_segment_filename", str(segment_pattern), str(playlist),
        ])
        if not playlist.is_file():
            raise RuntimeError("FFmpeg did not create the V242 HLS fixture playlist")
        segments = [
            root / line.strip()
            for line in playlist.read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        ]
        if len(segments) < 4 or any(not path.is_file() for path in segments):
            raise RuntimeError(f"V242 fixture needs at least four HLS TS segments: {segments}")

        batches, worker_log = remux_with_worker_batches(deno, bundle, segments)
        worker_output = root / "worker-output.mp4"
        worker_output.write_bytes(b"".join(batches))
        output = root / f"v242-one-continuous-{sample_rate}.mp4"
        diagnostics: list[tuple[str, str]] = []
        with output.open("w+b") as sink:
            writer = SingleFmp4OutputWriter(
                sink,
                diagnostic=lambda event, detail: diagnostics.append((event, detail)),
                name=str(output),
            )
            for index, batch in enumerate(batches, 1):
                accepted = writer.write(batch)
                if accepted != len(batch):
                    raise RuntimeError(
                        f"writer input acceptance mismatch at segment {index}: "
                        f"expected={len(batch)}; accepted={accepted}"
                    )
            result = writer.finalize()
            writer.close()
        if not result.get("success") or result.get("incomplete"):
            raise RuntimeError(
                f"continuous {sample_rate}Hz HLS recording did not finalize: "
                f"{result}; diagnostics={diagnostics[-12:]}; worker={worker_log[-3000:]}"
            )

        valid, reason = verify_fragmented_mp4_structure(output, min_fragments=4)
        if not valid:
            raise RuntimeError(f"V242 {sample_rate}Hz MP4 structure failed: {reason}")
        final_boxes = list(_bmff_boxes(output.read_bytes()))
        if sum(1 for box in final_boxes if box[0] == "ftyp") != 1:
            raise RuntimeError("continuous V242 output must contain exactly one ftyp")
        if sum(1 for box in final_boxes if box[0] == "moov") != 1:
            raise RuntimeError("continuous V242 output must contain exactly one moov")

        worker_mdat = [
            _bmff_payload(worker_output.read_bytes(), box)
            for box in _bmff_boxes(worker_output.read_bytes())
            if box[0] == "mdat"
        ]
        final_bytes = output.read_bytes()
        final_mdat = [
            _bmff_payload(final_bytes, box)
            for box in _bmff_boxes(final_bytes)
            if box[0] == "mdat"
        ]
        if worker_mdat != final_mdat:
            raise RuntimeError("V242 writer changed or dropped an original mux.js mdat payload")

        info = probe(ffprobe, output)
        streams = info.get("streams", [])
        audio = next((item for item in streams if item.get("codec_type") == "audio"), None)
        video = next((item for item in streams if item.get("codec_type") == "video"), None)
        if not audio or not video or int(audio.get("sample_rate") or 0) != sample_rate:
            raise RuntimeError(f"V242 single MP4 stream layout/sample rate mismatch: {streams}")
        duration = float(info.get("format", {}).get("duration") or 0)
        if duration < 9.0:
            raise RuntimeError(f"V242 single MP4 lost source duration: {duration:.3f}s")
        decoded, decode_reason = verify_remuxed_mp4(output, ffmpeg_path=ffmpeg)
        if not decoded:
            raise RuntimeError(f"V242 full A/V decode failed: {decode_reason}")

        verify_overlap_policy(batches, root, sample_rate)
        return {
            "sample_rate": sample_rate,
            "segments": len(segments),
            "writer_batches": len(batches),
            "fragments": result.get("fragments"),
            "duration_s": round(duration, 3),
            "bytes": output.stat().st_size,
            "mdat_payloads_unchanged": True,
            "full_av_decode": True,
            "minor_overlap_policy_test": True,
            "large_overlap_batch_atomic": True,
        }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--deno", required=True)
    parser.add_argument("--ffmpeg", required=True)
    parser.add_argument("--ffprobe", required=True)
    parser.add_argument("--bundle", required=True)
    args = parser.parse_args()
    results = [
        verify_continuous_hls_single_mp4(
            args.ffmpeg, args.ffprobe, args.deno, args.bundle, sample_rate
        )
        for sample_rate in (44100, 48000)
    ]
    print(
        "PASS V242 continuous single-MP4 HLS: "
        + json.dumps(results, ensure_ascii=False, sort_keys=True)
    )


if __name__ == "__main__":
    main()
