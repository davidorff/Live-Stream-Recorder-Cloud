from __future__ import annotations

import argparse
import json
import math
import shutil
import struct
import subprocess
import tempfile
import sys
import threading
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from hls_engine.engine import (
    DedicatedHlsTsRecorder,
    Segment,
    _validate_segment_epoch,
    parse_media_playlist,
    verify_remuxed_mp4,
)
from hls_engine.disk_chain import (
    merge_compatible_fragmented_mp4_epochs,
    _bmff_boxes,
    _bmff_child,
    _bmff_children,
    _bmff_payload,
    _bmff_read_tfhd,
    _bmff_read_tfdt,
    _bmff_parse_init,
    _bmff_u32,
)


class WorkerTimelineRejected(RuntimeError):
    def __init__(self, message):
        super().__init__(message)
        self.stderr = ""
        self.output_path = None


class WorkerAudioEpochBoundary(RuntimeError):
    def __init__(self, message):
        super().__init__(message)
        self.stderr = ""
        self.output_path = None


def run(command, *, capture=False):
    result = subprocess.run(
        command,
        check=False,
        stdout=subprocess.PIPE if capture else subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    if result.returncode:
        raise RuntimeError(
            f"command failed ({result.returncode}): {' '.join(map(str, command))}\n"
            + result.stderr.decode("utf-8", "replace")[-3000:]
        )
    return result.stdout if capture else b""


def read_exact(stream, count):
    value = bytearray()
    while len(value) < count:
        part = stream.read(count - len(value))
        if not part:
            raise RuntimeError("remux worker closed stdout unexpectedly")
        value.extend(part)
    return bytes(value)


def write_all(stream, data):
    view = memoryview(data)
    offset = 0
    while offset < len(view):
        count = stream.write(view[offset:])
        if not count:
            raise RuntimeError("Deno worker closed stdin unexpectedly")
        offset += count


def remux_with_worker(deno, bundle, segments, output):
    # Drain stderr concurrently. mux.js emits demux diagnostics there; leaving
    # the pipe unread can fill its Windows pipe buffer and block the worker
    # before it writes the corresponding framed fMP4 bytes to stdout.
    proc = subprocess.Popen(
        [deno, "run", "--quiet", "--no-prompt", str(bundle)],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        bufsize=0,
    )
    stderr_chunks = []
    stderr_lock = threading.Lock()

    def drain_stderr():
        while True:
            chunk = proc.stderr.read(8192)
            if not chunk:
                return
            with stderr_lock:
                stderr_chunks.append(chunk)

    stderr_thread = threading.Thread(
        target=drain_stderr, name="V198-roundtrip-stderr", daemon=True
    )
    stderr_thread.start()

    timed_out = threading.Event()

    def stop_stalled_worker():
        timed_out.set()
        if proc.poll() is None:
            try:
                proc.kill()
            except OSError:
                pass

    # Synthetic fixtures are only eight seconds long. A bounded watchdog makes
    # a broken worker fail with diagnostics instead of hanging CI indefinitely.
    watchdog = threading.Timer(45.0, stop_stalled_worker)
    watchdog.daemon = True
    watchdog.start()

    def stderr_text():
        with stderr_lock:
            data = b"".join(stderr_chunks)
        return data.decode("utf-8", "replace")

    def stderr_tail():
        return stderr_text()[-5000:]

    try:
        if proc.stdin is None or proc.stdout is None:
            raise RuntimeError("Deno worker pipes were not created")
        with output.open("wb") as target:
            for segment_item in segments:
                if isinstance(segment_item, tuple):
                    segment, audio_missing = segment_item
                else:
                    segment, audio_missing = segment_item, False
                payload = Path(segment).read_bytes()
                input_word = len(payload) | (0x80000000 if audio_missing else 0)
                write_all(proc.stdin, struct.pack("<I", input_word))
                write_all(proc.stdin, payload)
                proc.stdin.flush()
                while True:
                    size = struct.unpack("<I", read_exact(proc.stdout, 4))[0]
                    if size == 0xffffffff:
                        break
                    if size == 0xfffffffd:
                        raise WorkerAudioEpochBoundary(
                            "worker requires a new MP4 epoch and exact replay of this source TS sequence"
                        )
                    if size == 0xfffffffe:
                        raise WorkerTimelineRejected(
                            "worker rejected fMP4 timeline before writing this source batch"
                        )
                    if not size or size > 256 * 1024 * 1024:
                        raise RuntimeError(f"invalid output frame length: {size}")
                    target.write(read_exact(proc.stdout, size))
            write_all(proc.stdin, struct.pack("<I", 0))
            proc.stdin.flush()
            proc.stdin.close()
            target.flush()
        code = proc.wait(timeout=10)
        watchdog.cancel()
        stderr_thread.join(timeout=3)
        stderr = stderr_text()
        if timed_out.is_set():
            raise RuntimeError(
                "Deno remux worker made no stdout progress for 45 seconds; "
                f"stderr tail:\\n{stderr}"
            )
        if code:
            raise RuntimeError(f"Deno remux worker exited {code}:\\n{stderr}")
        if not output.is_file() or output.stat().st_size < 4096:
            raise RuntimeError("worker output is missing or unexpectedly small")
        return stderr
    except BaseException as exc:
        watchdog.cancel()
        if proc.poll() is None:
            try:
                proc.kill()
            except OSError:
                pass
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass
        stderr_thread.join(timeout=3)
        stderr = stderr_tail()
        if timed_out.is_set():
            raise RuntimeError(
                "Deno remux worker watchdog expired; "
                f"stderr tail:\\n{stderr}"
            ) from exc
        if isinstance(exc, (WorkerTimelineRejected, WorkerAudioEpochBoundary)):
            exc.stderr = stderr
            exc.output_path = output
            raise
        if stderr and isinstance(exc, Exception):
            raise RuntimeError(f"{exc}\\nDeno worker stderr tail:\\n{stderr}") from exc
        raise
    finally:
        watchdog.cancel()
        try:
            if proc.stdin and not proc.stdin.closed:
                proc.stdin.close()
        except OSError:
            pass
        try:
            if proc.stdout:
                proc.stdout.close()
        except OSError:
            pass
        try:
            if proc.stderr:
                proc.stderr.close()
        except OSError:
            pass


def probe(ffprobe, path):
    raw = run([
        ffprobe, "-v", "error", "-count_frames",
        "-show_entries", "stream=index,id,codec_type,codec_name,profile,sample_rate,channels,nb_read_frames,start_time",
        "-show_entries", "format=start_time,duration,size",
        "-of", "json", str(path),
    ], capture=True)
    return json.loads(raw.decode("utf-8"))


def verify_rate(rate, ffmpeg, ffprobe, deno, bundle):
    with tempfile.TemporaryDirectory(prefix=f"lsr-hls-{rate}-") as tmp:
        root = Path(tmp)
        source = root / "source.ts"
        pattern = root / "segment-%02d.ts"
        output = root / "remuxed.mp4"
        run([
            ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=25",
            "-f", "lavfi", "-i", f"sine=frequency=997:sample_rate={rate}",
            "-t", "8", "-map", "0:v:0", "-map", "1:a:0",
            "-c:v", "libx264", "-preset", "medium", "-pix_fmt", "yuv420p",
            "-g", "50", "-keyint_min", "50", "-sc_threshold", "0", "-bf", "2",
            "-c:a", "aac", "-b:a", "128k", "-ar", str(rate),
            "-mpegts_flags", "+resend_headers", "-output_ts_offset", "7",
            "-f", "mpegts", str(source),
        ])
        run([
            ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", str(source),
            "-map", "0", "-c", "copy", "-f", "segment", "-segment_time", "2",
            "-segment_format", "mpegts", "-reset_timestamps", "0", str(pattern),
        ])
        segments = sorted(root.glob("segment-*.ts"))
        if len(segments) < 3:
            raise RuntimeError(f"expected several TS segments, got {len(segments)}")
        worker_stderr = remux_with_worker(deno, bundle, segments, output)
        worker_events = []
        for line in worker_stderr.splitlines():
            try:
                item = json.loads(line)
                if isinstance(item, dict) and item.get("event"):
                    worker_events.append(item)
            except Exception:
                pass
        segment_events = [x for x in worker_events if x.get("event") == "segment-remuxed"]
        if not segment_events:
            raise RuntimeError("V233 worker emitted no per-segment output metrics")
        fragment_video_samples = sum(int(x.get("outputVideoSamples") or 0) for x in segment_events)
        fragment_audio_samples = sum(int(x.get("outputAudioSamples") or 0) for x in segment_events)
        fragment_video_keyframes = sum(int(x.get("outputVideoKeyframes") or 0) for x in segment_events)
        timeline_issues = [
            issue for event in segment_events for issue in (event.get("timelineIssues") or [])
        ]
        if fragment_video_samples < 80 or fragment_audio_samples <= 0:
            raise RuntimeError(
                f"fMP4 sample counts unexpectedly low: video={fragment_video_samples}; audio={fragment_audio_samples}"
            )
        if fragment_video_keyframes < 1:
            raise RuntimeError("fMP4 output diagnostic found no video keyframes")
        if timeline_issues:
            raise RuntimeError("fMP4 worker reported timeline anomalies: " + json.dumps(timeline_issues[:12]))
        verified, verify_reason = verify_remuxed_mp4(output, ffmpeg_path=ffmpeg)
        if not verified:
            raise RuntimeError(f"final verifier rejected remuxed MP4: {verify_reason}")
        source_info = probe(ffprobe, source)
        source_streams = source_info.get("streams", [])
        source_video = next((x for x in source_streams if x.get("codec_type") == "video"), None)
        source_audio = next((x for x in source_streams if x.get("codec_type") == "audio"), None)
        if source_video is None or source_audio is None:
            raise RuntimeError(f"source TS has no H.264/AAC tracks: {source_streams}")
        media_info = probe(ffprobe, output)

        # The FFmpeg segment muxer may rewrite the source container's global
        # timestamp origin while creating the individual TS files. The remux
        # worker receives these segments, not source.ts, so its origin contract
        # must be checked against the first exact TS input supplied to the worker.
        first_input_info = probe(ffprobe, segments[0])
        first_input_streams = first_input_info.get("streams", [])
        input_video = next((x for x in first_input_streams if x.get("codec_type") == "video"), None)
        input_audio = next((x for x in first_input_streams if x.get("codec_type") == "audio"), None)
        if input_video is None or input_audio is None:
            raise RuntimeError(f"first worker TS segment has no H.264/AAC tracks: {first_input_streams}")
        input_format_start = float(first_input_info.get("format", {}).get("start_time") or 0)
        output_format_start = float(media_info.get("format", {}).get("start_time") or 0)
        if input_format_start <= 0.5:
            raise RuntimeError(f"first worker TS segment did not retain a non-zero origin: {input_format_start:.6f}s")
        if abs(output_format_start - input_format_start) > 0.05:
            raise RuntimeError(
                "worker changed the original first-input TS timeline origin: "
                f"input={input_format_start:.6f}s output={output_format_start:.6f}s"
            )
        for track_name, input_track in (("video", input_video), ("audio", input_audio)):
            expected_start = float(input_track.get("start_time") or 0)
            actual_track = next((x for x in media_info.get("streams", [])
                                 if x.get("codec_type") == track_name), None)
            if actual_track is None:
                raise RuntimeError(f"remuxed MP4 lost the {track_name} track")
            actual_start = float(actual_track.get("start_time") or 0)
            if abs(actual_start - expected_start) > 0.05:
                raise RuntimeError(
                    f"worker changed original {track_name} input clock: "
                    f"input={expected_start:.6f}s output={actual_start:.6f}s"
                )
        streams = media_info.get("streams", [])
        video = next((x for x in streams if x.get("codec_type") == "video"), None)
        audio = next((x for x in streams if x.get("codec_type") == "audio"), None)
        if not video or video.get("codec_name") != "h264":
            raise RuntimeError(f"H.264 video missing from output: {streams}")
        if not audio or audio.get("codec_name") != "aac":
            raise RuntimeError(f"AAC audio missing from output: {streams}")
        if int(audio.get("sample_rate") or 0) != rate:
            raise RuntimeError(f"audio sample rate changed: expected {rate}, got {audio.get('sample_rate')}")
        duration = float(media_info.get("format", {}).get("duration") or 0)
        if duration < 6.0:
            raise RuntimeError(f"unexpectedly short output duration: {duration}")
        run([ffmpeg, "-hide_banner", "-loglevel", "error", "-i", str(output), "-f", "null", "-"])
        video_frames = int(video.get("nb_read_frames") or 0)
        audio_frames = int(audio.get("nb_read_frames") or 0)
        if video_frames < 150 or audio_frames < 250:
            raise RuntimeError(f"too few decoded frames: video={video_frames}, audio={audio_frames}")
        print(
            f"PASS sample_rate={rate} segments={len(segments)} duration={duration:.3f}s "
            f"video_frames={video_frames} audio_frames={audio_frames} "
            f"worker_input_start={input_format_start:.3f}s output_start={output_format_start:.3f}s "
            f"bytes={output.stat().st_size}"
        )


def remove_ts_pid(source, destination, pid):
    data = Path(source).read_bytes()
    if len(data) % 188:
        raise RuntimeError("source TS is not packet aligned")
    kept = bytearray()
    removed = 0
    other_packets = 0
    for offset in range(0, len(data), 188):
        packet = data[offset:offset + 188]
        if packet[0] != 0x47:
            raise RuntimeError(f"invalid TS sync byte at offset {offset}")
        packet_pid = ((packet[1] & 0x1f) << 8) | packet[2]
        if packet_pid == pid:
            removed += 1
            continue
        if packet_pid != 0x1fff:
            other_packets += 1
        kept.extend(packet)
    if not removed or not other_packets:
        raise RuntimeError(f"PID filtering did not isolate AAC packets: removed={removed}, kept={other_packets}")
    Path(destination).write_bytes(kept)
    return removed


def verify_video_only_fragment_for_missing_aac(ffmpeg, ffprobe, deno, bundle):
    """Keep a black Inplay-Break slate and its AAC absence as real one-MP4 gaps."""
    with tempfile.TemporaryDirectory(prefix="lsr-hls-aac-gap-") as tmp:
        root = Path(tmp)
        source = root / "source.ts"
        pattern = root / "segment-%02d.ts"
        gap_path = root / "segment-no-aac.ts"
        output = root / "remuxed-aac-gap-one-file.mp4"
        run([
            ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=25",
            "-f", "lavfi", "-i", "sine=frequency=997:sample_rate=48000",
            "-f", "lavfi", "-i", "color=c=black:s=640x360:r=25:d=2",
            "-filter_complex",
            "[0:v]split=2[vpre][vpost];"
            "[vpre]trim=start=0:duration=2,setpts=PTS-STARTPTS[v0];"
            "[2:v]trim=duration=2,setpts=PTS-STARTPTS[v1];"
            "[vpost]trim=start=4:duration=4,setpts=PTS-STARTPTS[v2];"
            "[v0][v1][v2]concat=n=3:v=1:a=0[outv]",
            "-t", "8", "-map", "[outv]", "-map", "1:a:0",
            "-c:v", "libx264", "-preset", "medium", "-pix_fmt", "yuv420p",
            "-g", "50", "-keyint_min", "50", "-sc_threshold", "0", "-bf", "2",
            "-x264-params", "repeat-headers=1",
            "-c:a", "aac", "-b:a", "128k", "-ar", "48000",
            "-mpegts_flags", "+resend_headers", "-output_ts_offset", "7",
            "-f", "mpegts", str(source),
        ])
        run([
            ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", str(source),
            "-map", "0", "-c", "copy", "-f", "segment", "-segment_time", "2",
            "-segment_format", "mpegts", "-reset_timestamps", "0", str(pattern),
        ])
        segments = sorted(root.glob("segment-*.ts"))
        if len(segments) < 4:
            raise RuntimeError(f"expected at least four TS segments, got {len(segments)}")

        source_info = probe(ffprobe, source)
        source_streams = source_info.get("streams", [])
        source_video = next((x for x in source_streams if x.get("codec_type") == "video"), None)
        source_audio = next((x for x in source_streams if x.get("codec_type") == "audio"), None)
        if source_video is None or source_audio is None:
            raise RuntimeError(f"source fixture does not contain H.264/AAC: {source_streams}")

        segment_info = probe(ffprobe, segments[1])
        audio = next((x for x in segment_info.get("streams", []) if x.get("codec_type") == "audio"), None)
        if not audio or not audio.get("id"):
            raise RuntimeError(f"AAC PID unavailable in fixture: {segment_info.get('streams')}")
        audio_pid = int(str(audio["id"]), 0)
        # The second segment is the black-screen portion of an Inplay-Break-like
        # slate. Removing only its AAC PID leaves real video with an audio gap.
        black_frame = subprocess.run(
            [
                ffmpeg, "-hide_banner", "-loglevel", "error", "-i", str(segments[1]),
                "-frames:v", "1", "-vf", "format=gray", "-f", "rawvideo", "-",
            ],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
        )
        if black_frame.returncode != 0 or len(black_frame.stdout) != 640 * 360:
            raise RuntimeError(
                "Inplay-Break black-frame probe failed: "
                + black_frame.stderr.decode("utf-8", "replace")[-1600:]
            )
        black_mean_luma = sum(black_frame.stdout) / len(black_frame.stdout)
        if black_mean_luma > 20.0:
            raise RuntimeError(
                f"second TS segment is not a black Inplay-Break slate: mean_luma={black_mean_luma:.2f}"
            )
        removed = remove_ts_pid(segments[1], gap_path, audio_pid)

        worker_segments = [segments[0], (gap_path, True), *segments[2:]]
        worker_stderr = remux_with_worker(deno, bundle, worker_segments, output)
        events = []
        for line in worker_stderr.splitlines():
            try:
                item = json.loads(line)
                if isinstance(item, dict) and item.get("event"):
                    events.append(item)
            except Exception:
                pass

        remux_events = [x for x in events if x.get("event") == "segment-remuxed"]
        gap_events = [x for x in remux_events if x.get("audioMissing")]
        if len(gap_events) != 1:
            raise RuntimeError(
                "worker did not emit exactly one AAC-less video fragment: "
                f"events={gap_events}; stderr_tail={worker_stderr[-12000:]}"
            )
        gap_event = gap_events[0]
        if not gap_event.get("videoOnlyFragment") or int(gap_event.get("outputVideoSamples") or 0) < 20:
            raise RuntimeError(f"AAC-less segment did not emit usable video samples: {gap_event}")
        if int(gap_event.get("outputAudioSamples") or 0) != 0:
            raise RuntimeError(f"unexpected audio samples in AAC-less fragment: {gap_event}")

        if any(x.get("event") in {"aac-epoch-boundary", "segment-timeline-rejected"} for x in events):
            raise RuntimeError(
                "a positive source AAC gap incorrectly forced an Epoch split/rejection: "
                f"{[x for x in events if x.get('event') in {'aac-epoch-boundary', 'segment-timeline-rejected'}]}"
            )
        gap_events = [
            x for x in events
            if x.get("event") == "source-timeline-forward-gaps-preserved"
        ]
        audio_gaps = [
            gap for event in gap_events for gap in (event.get("forwardGaps") or [])
            if gap.get("handler") == "soun" and float(gap.get("deltaMs") or 0) > 750
        ]
        if not audio_gaps:
            raise RuntimeError(
                "the missing AAC interval was not represented as a positive source tfdt gap: "
                f"events={gap_events}; stderr_tail={worker_stderr[-12000:]}"
            )

        verified, reason = verify_remuxed_mp4(output, ffmpeg_path=ffmpeg)
        if not verified:
            raise RuntimeError(f"one-file AAC-gap MP4 structure rejected: {reason}")
        info = probe(ffprobe, output)
        streams = info.get("streams", [])
        video = next((x for x in streams if x.get("codec_type") == "video"), None)
        audio = next((x for x in streams if x.get("codec_type") == "audio"), None)
        if not video or not audio:
            raise RuntimeError(f"single MP4 lost a required track: {streams}")
        if sum(1 for x in streams if x.get("codec_type") == "video") != 1:
            raise RuntimeError(f"single MP4 has an unexpected video stream layout: {streams}")
        if sum(1 for x in streams if x.get("codec_type") == "audio") != 1:
            raise RuntimeError(f"single MP4 has an unexpected audio stream layout: {streams}")

        # Compare against the exact first TS segment handed to the worker.
        # source.ts is only the pre-segmentation fixture; FFmpeg's segment muxer
        # can change its reported global start_time while writing separate files.
        first_input_info = probe(ffprobe, segments[0])
        first_input_streams = first_input_info.get("streams", [])
        input_video = next((x for x in first_input_streams if x.get("codec_type") == "video"), None)
        input_audio = next((x for x in first_input_streams if x.get("codec_type") == "audio"), None)
        if input_video is None or input_audio is None:
            raise RuntimeError(f"first worker TS segment has no H.264/AAC tracks: {first_input_streams}")
        input_format_start = float(first_input_info.get("format", {}).get("start_time") or 0)
        output_format_start = float(info.get("format", {}).get("start_time") or 0)
        if input_format_start <= 0.5:
            raise RuntimeError(f"first worker TS segment did not retain a non-zero origin: {input_format_start:.6f}s")
        if abs(output_format_start - input_format_start) > 0.05:
            raise RuntimeError(
                "AAC-gap MP4 changed the first-input TS timeline origin: "
                f"input={input_format_start:.6f}s output={output_format_start:.6f}s"
            )
        for track_name, input_track, output_track in (
            ("video", input_video, video), ("audio", input_audio, audio)
        ):
            expected = float(input_track.get("start_time") or 0)
            actual = float(output_track.get("start_time") or 0)
            if abs(actual - expected) > 0.05:
                raise RuntimeError(
                    f"AAC-gap MP4 changed original {track_name} input clock: "
                    f"input={expected:.6f}s output={actual:.6f}s"
                )

        video_frames = int(video.get("nb_read_frames") or 0)
        audio_frames = int(audio.get("nb_read_frames") or 0)
        original_audio_frames = int(source_audio.get("nb_read_frames") or 0)
        if video_frames < 170:
            raise RuntimeError(f"AAC-less video segment was not preserved: video_frames={video_frames}")
        if audio_frames <= 0 or audio_frames >= original_audio_frames - 20:
            raise RuntimeError(
                "output audio sample count suggests missing audio was fabricated or the AAC track vanished: "
                f"output={audio_frames}; original={original_audio_frames}"
            )

        packet_data = run([
            ffprobe, "-v", "error", "-select_streams", "a:0", "-show_packets",
            "-show_entries", "packet=pts_time,dts_time,duration_time",
            "-of", "json", str(output),
        ], capture=True)
        packet_rows = json.loads(packet_data.decode("utf-8")).get("packets", [])
        packet_points = []
        for packet in packet_rows:
            try:
                point = float(packet.get("dts_time", packet.get("pts_time")))
                duration = float(packet.get("duration_time") or 0)
                packet_points.append((point, duration))
            except (TypeError, ValueError):
                continue
        packet_points.sort(key=lambda item: item[0])
        largest_audio_gap = max(
            (
                packet_points[i + 1][0] - (packet_points[i][0] + packet_points[i][1])
                for i in range(len(packet_points) - 1)
            ),
            default=0.0,
        )
        if largest_audio_gap < 0.75:
            raise RuntimeError(
                f"the source AAC absence was not preserved as a packet-time gap: {largest_audio_gap:.3f}s"
            )

        run([
            ffmpeg, "-hide_banner", "-loglevel", "error", "-xerror",
            "-i", str(output), "-map", "0:v:0", "-map", "0:a:0", "-f", "null", "-",
        ])
        duration = float(info.get("format", {}).get("duration") or 0)
        if duration < 7.0:
            raise RuntimeError(f"unexpectedly short one-file AAC-gap output: {duration:.3f}s")

        print(
            f"PASS Inplay-Break black-video/AAC-gap one-MP4 preservation: "
            f"black_mean_luma={black_mean_luma:.2f}; removed_audio_ts_packets={removed}; "
            f"forward_audio_tfdt_gap_ms={max(float(x.get('deltaMs') or 0) for x in audio_gaps):.1f}; "
            f"largest_audio_packet_gap={largest_audio_gap:.3f}s; "
            f"video_frames={video_frames}; audio_frames={audio_frames}/{original_audio_frames}; "
            f"worker_input_start={input_format_start:.3f}s output_start={output_format_start:.3f}s; "
            f"duration={duration:.3f}s; bytes={output.stat().st_size}"
        )


def _fragment_track_rows(path):
    data = Path(path).read_bytes()
    rows = []
    for moof in (box for box in _bmff_boxes(data) if box[0] == "moof"):
        moof_children = _bmff_children(data, moof)
        traf_boxes = [box for box in moof_children if box[0] == "traf"]
        if len(traf_boxes) != 1:
            raise RuntimeError(
                f"mux.js Worker Epoch must use one traf per moof for safe implicit-base handling: "
                f"path={path}; traf_count={len(traf_boxes)}"
            )
        for traf in traf_boxes:
            children = _bmff_children(data, traf)
            tfhd_box = next((box for box in children if box[0] == "tfhd"), None)
            tfdt_box = next((box for box in children if box[0] == "tfdt"), None)
            if tfhd_box is None or tfdt_box is None:
                raise RuntimeError(f"fMP4 fragment lacks tfhd/tfdt: {path}")
            tfhd = _bmff_read_tfhd(data, tfhd_box)
            if tfhd["base_offset"] is not None:
                raise RuntimeError(f"Worker Epoch uses an absolute tfhd base offset: {path}")
            rows.append({
                "track_id": tfhd["track_id"],
                "description_index": tfhd["description_index"],
                "tfhd_flags": tfhd["flags"],
                "decode_time": _bmff_read_tfdt(data, tfdt_box),
            })
    return rows


def _fragment_mdat_payloads(path):
    data = Path(path).read_bytes()
    return [
        _bmff_payload(data, box)
        for box in _bmff_boxes(data)
        if box[0] == "mdat"
    ]


def verify_sps_change_epochs_merge_to_one_mp4(ffmpeg, ffprobe, deno, bundle):
    """Use real Deno/mux.js fMP4 parts with different AVC SPS/PPS, then merge them losslessly."""
    with tempfile.TemporaryDirectory(prefix="lsr-v236-sps-epoch-merge-") as tmp:
        root = Path(tmp)
        parts = []
        ts_sources = []
        profiles = ("baseline", "high")
        offsets = (7, 12)
        frequencies = (440, 880)

        for index, (profile, offset, frequency) in enumerate(zip(profiles, offsets, frequencies), 1):
            ts_source = root / f"epoch-{index}-{profile}.ts"
            part = root / f"epoch-{index}-{profile}.mp4"
            run([
                ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
                "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=25",
                "-f", "lavfi", "-i", f"sine=frequency={frequency}:sample_rate=48000",
                "-t", "4", "-map", "0:v:0", "-map", "1:a:0",
                "-c:v", "libx264", "-preset", "medium", "-profile:v", profile,
                "-level:v", "3.1", "-pix_fmt", "yuv420p", "-b:v", "1000k",
                "-maxrate", "1000k", "-bufsize", "2000k",
                "-g", "50", "-keyint_min", "50", "-sc_threshold", "0",
                "-bf", "2" if profile == "high" else "0",
                "-c:a", "aac", "-b:a", "128k", "-ar", "48000",
                "-mpegts_flags", "+resend_headers", "-output_ts_offset", str(offset),
                "-f", "mpegts", str(ts_source),
            ])
            if not ts_source.is_file() or ts_source.stat().st_size < 40_000:
                raise RuntimeError(f"synthetic {profile} TS source is unexpectedly small")
            worker_log = remux_with_worker(deno, bundle, [ts_source], part)
            if not part.is_file() or part.stat().st_size < 16_000:
                raise RuntimeError(
                    f"mux.js did not produce the {profile} fMP4 Epoch: {worker_log[-6000:]}"
                )
            valid, reason = verify_remuxed_mp4(part, ffmpeg_path=ffmpeg)
            if not valid:
                raise RuntimeError(f"{profile} fMP4 Epoch invalid: {reason}")
            ts_sources.append(ts_source)
            parts.append(part)

        source_infos = [probe(ffprobe, part) for part in parts]
        source_profiles = []
        for info in source_infos:
            video = next((x for x in info.get("streams", []) if x.get("codec_type") == "video"), None)
            audio = next((x for x in info.get("streams", []) if x.get("codec_type") == "audio"), None)
            if not video or video.get("codec_name") != "h264":
                raise RuntimeError(f"source Epoch has no H.264 video: {info.get('streams')}")
            if not audio or audio.get("codec_name") != "aac" or int(audio.get("sample_rate") or 0) != 48000:
                raise RuntimeError(f"source Epoch AAC track differs: {info.get('streams')}")
            source_profiles.append(str(video.get("profile") or ""))

        if source_profiles[0].lower() == source_profiles[1].lower():
            raise RuntimeError(f"synthetic profiles did not differ: {source_profiles}")

        original_rows = [_fragment_track_rows(part) for part in parts]
        if not all(original_rows):
            raise RuntimeError(f"source Epoch did not contain fMP4 track fragments: {original_rows}")
        diagnostics = []
        output = root / "sps-changed-one-mp4.mp4"
        merged = merge_compatible_fragmented_mp4_epochs(
            parts,
            output,
            diagnostic=lambda event, detail: diagnostics.append((event, detail)),
            preserve_source_parts=True,
        )
        if not merged.get("success"):
            raise RuntimeError(
                "compatible SPS-change Epochs were not merged: "
                f"{merged}; diagnostics={diagnostics[-12:]}"
            )

        data = output.read_bytes()
        top = list(_bmff_boxes(data))
        moov = next(box for box in top if box[0] == "moov")
        video_track = None
        for trak in (box for box in _bmff_children(data, moov) if box[0] == "trak"):
            mdia = _bmff_child(data, trak, "mdia")
            hdlr = _bmff_child(data, mdia, "hdlr")
            hdlr_payload = _bmff_payload(data, hdlr)
            if hdlr_payload[8:12] == b"vide":
                video_track = trak
                break
        if video_track is None:
            raise RuntimeError("merged MP4 has no video track metadata")
        mdia = _bmff_child(data, video_track, "mdia")
        minf = _bmff_child(data, mdia, "minf")
        stbl = _bmff_child(data, minf, "stbl")
        stsd = _bmff_child(data, stbl, "stsd")
        stsd_payload = _bmff_payload(data, stsd)
        description_count = _bmff_u32(stsd_payload, 4)
        if description_count < 2:
            raise RuntimeError(
                "H.264 SPS/PPS transition was not represented by multiple Sample Descriptions"
            )

        merged_rows = _fragment_track_rows(output)
        expected = [row for epoch_rows in original_rows for row in epoch_rows]
        expected_by_track = {}
        actual_by_track = {}
        for row in expected:
            expected_by_track.setdefault(row["track_id"], []).append(row["decode_time"])
        for row in merged_rows:
            actual_by_track.setdefault(row["track_id"], []).append(row["decode_time"])
        if set(actual_by_track) != set(expected_by_track):
            raise RuntimeError(
                f"merged MP4 track IDs changed: source={sorted(expected_by_track)}; "
                f"output={sorted(actual_by_track)}"
            )
        track_metadata = _bmff_parse_init(parts[0].read_bytes())["tracks"]
        track_scales = {
            track_id: int(metadata["timescale"])
            for track_id, metadata in track_metadata.items()
        }
        if set(track_scales) != set(expected_by_track):
            raise RuntimeError(
                f"merged MP4 timebase map changed: tracks={sorted(expected_by_track)}; "
                f"timescales={sorted(track_scales)}"
            )
        first_source_by_track = {
            track_id: values[0] for track_id, values in expected_by_track.items()
        }
        source_first_seconds = {
            track_id: Fraction(first_source_by_track[track_id], track_scales[track_id])
            for track_id in expected_by_track
        }
        common_origin = min(source_first_seconds.values())
        track_offsets = {
            track_id: (common_origin.numerator * track_scales[track_id]) // common_origin.denominator
            for track_id in track_scales
        }
        for track_id, source_values in expected_by_track.items():
            expected_rebased = [
                value - track_offsets[track_id] for value in source_values
            ]
            if actual_by_track[track_id] != expected_rebased:
                raise RuntimeError(
                    f"per-track tfdt delta/common-origin verification failed for track {track_id}: "
                    f"source={source_values}; expected_rebased={expected_rebased}; "
                    f"output={actual_by_track[track_id]}"
                )
        origin_tolerance = Fraction(1, min(track_scales.values()))
        applied_origins = {
            track_id: Fraction(track_offsets[track_id], track_scales[track_id])
            for track_id in track_offsets
        }
        if max(applied_origins.values()) - min(applied_origins.values()) > origin_tolerance:
            raise RuntimeError(
                f"tracks were not shifted by one common wall-clock origin: {applied_origins}"
            )
        track_ids = sorted(expected_by_track)
        if len(track_ids) >= 2:
            first_track, second_track = track_ids[:2]
            source_relative_offset = (
                source_first_seconds[first_track] - source_first_seconds[second_track]
            )
            output_relative_offset = (
                Fraction(actual_by_track[first_track][0], track_scales[first_track])
                - Fraction(actual_by_track[second_track][0], track_scales[second_track])
            )
            if abs(source_relative_offset - output_relative_offset) > origin_tolerance:
                raise RuntimeError(
                    "merged output changed the relative start offset between tracks: "
                    f"source={source_relative_offset}; output={output_relative_offset}"
                )

        expected_mdat_payloads = [
            payload
            for part in parts
            for payload in _fragment_mdat_payloads(part)
        ]
        output_mdat_payloads = _fragment_mdat_payloads(output)
        if output_mdat_payloads != expected_mdat_payloads:
            raise RuntimeError(
                "merged MP4 changed one or more original mdat sample payloads"
            )

        tkhd = _bmff_child(data, video_track, "tkhd")
        tkhd_payload = _bmff_payload(data, tkhd)
        video_track_id = _bmff_u32(tkhd_payload, 20 if tkhd_payload[0] == 1 else 12)
        video_descriptions = [
            row["description_index"] or 1
            for row in merged_rows if row["track_id"] == video_track_id
        ]
        if len(set(video_descriptions)) < 2:
            raise RuntimeError(
                "H.264 fragments did not select both source Sample Descriptions: "
                f"{video_descriptions}"
            )

        output_info = probe(ffprobe, output)
        streams = output_info.get("streams", [])
        if sum(1 for x in streams if x.get("codec_type") == "video") != 1:
            raise RuntimeError(f"merged MP4 must contain exactly one video track: {streams}")
        if sum(1 for x in streams if x.get("codec_type") == "audio") != 1:
            raise RuntimeError(f"merged MP4 must contain exactly one audio track: {streams}")
        source_start = float(source_infos[0].get("format", {}).get("start_time") or 0)
        output_start = float(output_info.get("format", {}).get("start_time") or 0)
        expected_output_start = source_start - float(common_origin)
        if abs(output_start - expected_output_start) > 0.05:
            raise RuntimeError(
                "merged output did not apply the common timeline origin consistently: "
                f"source_start={source_start:.6f}s; common_origin={float(common_origin):.6f}s; "
                f"expected_output_start={expected_output_start:.6f}s; actual={output_start:.6f}s"
            )
        run([
            ffmpeg, "-hide_banner", "-loglevel", "error", "-xerror",
            "-i", str(output), "-map", "0:v:0", "-map", "0:a:0", "-f", "null", "-",
        ])
        duration = float(output_info.get("format", {}).get("duration") or 0)
        if duration < 7.5:
            raise RuntimeError(f"merged SPS-change MP4 is too short: {duration:.3f}s")

        print(
            f"PASS one-MP4 SPS-change Epoch merge: profiles={source_profiles}; "
            f"video_sample_descriptions={description_count}; "
            f"video_description_indices={sorted(set(video_descriptions))}; "
            f"common_origin_tfdt_rebased=True; per_track_tfdt_deltas_preserved=True; "
            f"relative_av_offset_preserved=True; mdat_payload_unchanged=True; "
            f"duration={duration:.3f}s; bytes={output.stat().st_size}"
        )


def verify_resolution_change_epochs_merge_to_one_mp4(ffmpeg, ffprobe, deno, bundle):
    """Exercise real Deno/mux.js Epochs across 640x360 -> 1280x720 -> 640x360."""
    with tempfile.TemporaryDirectory(prefix="lsr-v240-resolution-epoch-merge-") as tmp:
        root = Path(tmp)
        epochs = (
            (640, 360, "baseline", 7, 440, 2, 0x100),
            (1280, 720, "high", 12, 880, 1, 0x140),
            (640, 360, "baseline", 17, 660, 2, 0x180),
        )
        parts = []
        source_sizes = []
        original_rows = []
        source_pid_pairs = []
        source_fmp4_track_ids = []

        for index, (width, height, profile, offset, frequency, audio_channels, start_pid) in enumerate(epochs, 1):
            ts_source = root / f"epoch-{index}-{width}x{height}-{profile}-ch{audio_channels}-pid{start_pid:x}.ts"
            part = root / f"epoch-{index}-{width}x{height}-{profile}-ch{audio_channels}.mp4"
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
                "-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-ac", str(audio_channels),
                "-mpegts_flags", "+resend_headers", "-mpegts_start_pid", str(start_pid),
                "-output_ts_offset", str(offset), "-f", "mpegts", str(ts_source),
            ])
            if not ts_source.is_file() or ts_source.stat().st_size < 40_000:
                raise RuntimeError(f"synthetic {width}x{height} TS source is unexpectedly small")
            worker_log = remux_with_worker(deno, bundle, [ts_source], part)
            if not part.is_file() or part.stat().st_size < 16_000:
                raise RuntimeError(
                    f"mux.js did not produce the {width}x{height} fMP4 Epoch: {worker_log[-6000:]}"
                )
            valid, reason = verify_remuxed_mp4(part, ffmpeg_path=ffmpeg)
            if not valid:
                raise RuntimeError(f"{width}x{height} source Epoch invalid: {reason}")
            source_init = _bmff_parse_init(part.read_bytes())
            source_logical_ids = {
                metadata["handler"]: int(track_id)
                for track_id, metadata in source_init["tracks"].items()
            }
            if set(source_logical_ids) != {"vide", "soun"}:
                raise RuntimeError(
                    f"source Epoch did not keep one muxed video/audio logical Track: "
                    f"{part.name}; tracks={source_logical_ids}"
                )
            source_fmp4_track_ids.append(source_logical_ids)
            info = probe(ffprobe, part)
            video = next((x for x in info.get("streams", []) if x.get("codec_type") == "video"), None)
            audio = next((x for x in info.get("streams", []) if x.get("codec_type") == "audio"), None)
            if video is None:
                raise RuntimeError(f"source Epoch has no video stream: {info.get('streams')}")
            source_frame_json = json.loads(run([
                ffprobe, "-v", "error", "-select_streams", "v:0", "-show_frames",
                "-show_entries", "frame=width,height", "-of", "json", str(part),
            ], capture=True).decode("utf-8", "replace"))
            source_frame_sizes = {
                (int(frame.get("width") or 0), int(frame.get("height") or 0))
                for frame in source_frame_json.get("frames", [])
            }
            if source_frame_sizes != {(width, height)}:
                raise RuntimeError(
                    f"source Epoch decoded frame resolution mismatch: "
                    f"expected={width}x{height}; decoded={sorted(source_frame_sizes)}; "
                    f"streams={info.get('streams')}"
                )
            if (
                not audio or audio.get("codec_name") != "aac"
                or int(audio.get("sample_rate") or 0) != 48000
                or int(audio.get("channels") or 0) != audio_channels
            ):
                raise RuntimeError(
                    f"source Epoch AAC track does not match expected channels={audio_channels}: "
                    f"{info.get('streams')}"
                )
            ts_info = probe(ffprobe, ts_source)
            ts_streams = ts_info.get("streams", [])
            ts_video = next((x for x in ts_streams if x.get("codec_type") == "video"), None)
            ts_audio = next((x for x in ts_streams if x.get("codec_type") == "audio"), None)
            if ts_video is None or ts_audio is None:
                raise RuntimeError(f"source TS PID metadata missing: {ts_streams}")
            try:
                video_pid = int(str(ts_video.get("id") or ""), 0)
                audio_pid = int(str(ts_audio.get("id") or ""), 0)
            except ValueError as exc:
                raise RuntimeError(f"source TS PID metadata missing: {ts_streams}") from exc
            source_pid_pairs.append((video_pid, audio_pid))
            parts.append(part)
            source_sizes.append((width, height, audio_channels))
            original_rows.append(_fragment_track_rows(part))

        if len({value[0] for value in source_pid_pairs}) != len(epochs):
            raise RuntimeError(f"synthetic Epochs did not change video PID: {source_pid_pairs}")
        if len({value[1] for value in source_pid_pairs}) != len(epochs):
            raise RuntimeError(f"synthetic Epochs did not change audio PID: {source_pid_pairs}")
        if len({(row["vide"], row["soun"]) for row in source_fmp4_track_ids}) < 2:
            raise RuntimeError(
                "synthetic Epochs did not exercise PID-derived fMP4 Track ID changes: "
                f"{source_fmp4_track_ids}"
            )

        output = root / "resolution-changed-one-mp4.mp4"
        diagnostics = []
        merged = merge_compatible_fragmented_mp4_epochs(
            parts,
            output,
            diagnostic=lambda event, detail: diagnostics.append((event, detail)),
            preserve_source_parts=True,
        )
        if not merged.get("success"):
            raise RuntimeError(
                "resolution-change Epochs were not merged: "
                f"{merged}; diagnostics={diagnostics[-16:]}"
            )

        data = output.read_bytes()
        moov = next(box for box in _bmff_boxes(data) if box[0] == "moov")
        video_track = None
        for trak in (box for box in _bmff_children(data, moov) if box[0] == "trak"):
            mdia = _bmff_child(data, trak, "mdia")
            hdlr = _bmff_child(data, mdia, "hdlr")
            if _bmff_payload(data, hdlr)[8:12] == b"vide":
                video_track = trak
                break
        if video_track is None:
            raise RuntimeError("merged MP4 has no video track")
        mdia = _bmff_child(data, video_track, "mdia")
        minf = _bmff_child(data, mdia, "minf")
        stbl = _bmff_child(data, minf, "stbl")
        stsd = _bmff_child(data, stbl, "stsd")
        stsd_payload = _bmff_payload(data, stsd)
        entries = list(_bmff_boxes(data, stsd[1] + stsd[3] + 8, stsd[4]))
        description_sizes = {}
        for index, entry in enumerate(entries, 1):
            payload_start = entry[1] + entry[3]
            width = int.from_bytes(data[payload_start + 24:payload_start + 26], "big")
            height = int.from_bytes(data[payload_start + 26:payload_start + 28], "big")
            description_sizes[index] = (width, height)
        if len(entries) < 2 or set(description_sizes.values()) != {(640, 360), (1280, 720)}:
            raise RuntimeError(
                "merged stsd did not preserve both coded resolutions: "
                f"count={len(entries)}; dimensions={description_sizes}"
            )

        tkhd = _bmff_child(data, video_track, "tkhd")
        tkhd_payload = _bmff_payload(data, tkhd)
        tkhd_version = tkhd_payload[0]
        width_offset = 88 if tkhd_version == 1 else 76
        height_offset = width_offset + 4
        display_width = _bmff_u32(tkhd_payload, width_offset) >> 16
        display_height = _bmff_u32(tkhd_payload, height_offset) >> 16
        if (display_width, display_height) != (1280, 720):
            raise RuntimeError(
                "merged tkhd display dimensions do not cover the highest-resolution Epoch: "
                f"{display_width}x{display_height}"
            )

        video_track_id = _bmff_u32(
            tkhd_payload, 20 if tkhd_version == 1 else 12
        )
        first_epoch_video_id = source_fmp4_track_ids[0]["vide"]
        if video_track_id != first_epoch_video_id:
            raise RuntimeError(
                f"output video Track ID is not the first logical video Track ID: "
                f"expected={first_epoch_video_id}; actual={video_track_id}"
            )
        merged_rows = _fragment_track_rows(output)
        expected_video_descriptions = []
        expected_audio_descriptions = []
        for part, (width, height, audio_channels), epoch_rows in zip(parts, source_sizes, original_rows):
            source_init = _bmff_parse_init(part.read_bytes())
            source_video_id = next(
                track_id for track_id, value in source_init["tracks"].items()
                if value["handler"] == "vide"
            )
            source_audio_id = next(
                track_id for track_id, value in source_init["tracks"].items()
                if value["handler"] == "soun"
            )
            epoch_video_rows = [row for row in epoch_rows if row["track_id"] == source_video_id]
            epoch_audio_rows = [row for row in epoch_rows if row["track_id"] == source_audio_id]
            if not epoch_video_rows or not epoch_audio_rows:
                raise RuntimeError(f"source Epoch {part.name} has incomplete AV fragments")
            matching_video = [
                index for index, dimensions in description_sizes.items()
                if dimensions == (width, height)
            ]
            if len(matching_video) != 1:
                raise RuntimeError(f"no unique video Sample Description for {width}x{height}: {description_sizes}")
            expected_video_descriptions.extend([matching_video[0]] * len(epoch_video_rows))
            source_audio_entry = source_init["tracks"][source_audio_id]["sample_entry"]
            source_audio_header = 16 if int.from_bytes(source_audio_entry[0:4], "big") == 1 else 8
            source_audio_payload = source_audio_entry[source_audio_header:]
            if len(source_audio_payload) < 28:
                raise RuntimeError(f"truncated source AAC Sample Entry: {part.name}")
            observed_channels = int.from_bytes(source_audio_payload[16:18], "big")
            if observed_channels != audio_channels:
                raise RuntimeError(
                    f"source AAC Sample Entry channel count mismatch: "
                    f"{part.name}; expected={audio_channels}; actual={observed_channels}"
                )
            expected_audio_descriptions.append((audio_channels, len(epoch_audio_rows)))

        actual_video_descriptions = [
            row["description_index"] or 1
            for row in merged_rows if row["track_id"] == video_track_id
        ]
        if actual_video_descriptions != expected_video_descriptions:
            raise RuntimeError(
                "fragment Sample Description indexes do not follow source Epoch resolutions: "
                f"expected={expected_video_descriptions}; actual={actual_video_descriptions}"
            )

        audio_track = None
        for trak in (box for box in _bmff_children(data, moov) if box[0] == "trak"):
            mdia = _bmff_child(data, trak, "mdia")
            hdlr = _bmff_child(data, mdia, "hdlr")
            if _bmff_payload(data, hdlr)[8:12] == b"soun":
                audio_track = trak
                break
        if audio_track is None:
            raise RuntimeError("merged MP4 has no AAC track metadata")
        audio_tkhd = _bmff_child(data, audio_track, "tkhd")
        audio_tkhd_payload = _bmff_payload(data, audio_tkhd)
        audio_track_id = _bmff_u32(
            audio_tkhd_payload, 20 if audio_tkhd_payload[0] == 1 else 12
        )
        first_epoch_audio_id = source_fmp4_track_ids[0]["soun"]
        if audio_track_id != first_epoch_audio_id:
            raise RuntimeError(
                f"output audio Track ID is not the first logical audio Track ID: "
                f"expected={first_epoch_audio_id}; actual={audio_track_id}"
            )
        merged_track_ids = {row["track_id"] for row in merged_rows}
        if merged_track_ids != {video_track_id, audio_track_id}:
            raise RuntimeError(
                f"merged fragments still reference noncanonical Track IDs: "
                f"moov_tracks={video_track_id, audio_track_id}; fragment_tracks={merged_track_ids}"
            )
        audio_mdia = _bmff_child(data, audio_track, "mdia")
        audio_minf = _bmff_child(data, audio_mdia, "minf")
        audio_stbl = _bmff_child(data, audio_minf, "stbl")
        audio_stsd = _bmff_child(data, audio_stbl, "stsd")
        audio_entries = list(
            _bmff_boxes(data, audio_stsd[1] + audio_stsd[3] + 8, audio_stsd[4])
        )
        channel_by_description = {}
        for index, entry in enumerate(audio_entries, 1):
            payload_start = entry[1] + entry[3]
            channel_by_description[index] = int.from_bytes(
                data[payload_start + 16:payload_start + 18], "big"
            )
        if set(channel_by_description.values()) != {1, 2}:
            raise RuntimeError(
                f"AAC channel configuration changes were not retained as Sample Descriptions: "
                f"{channel_by_description}"
            )
        expected_audio_indexes = []
        for channels, fragment_count in expected_audio_descriptions:
            matches = [
                index for index, value in channel_by_description.items()
                if value == channels
            ]
            if len(matches) != 1:
                raise RuntimeError(
                    f"no unique AAC Sample Description for channel count {channels}: "
                    f"{channel_by_description}"
                )
            expected_audio_indexes.extend([matches[0]] * fragment_count)
        actual_audio_indexes = [
            row["description_index"] or 1
            for row in merged_rows if row["track_id"] == audio_track_id
        ]
        if actual_audio_indexes != expected_audio_indexes:
            raise RuntimeError(
                "audio Fragment Sample Description indexes do not follow source Epoch config: "
                f"expected={expected_audio_indexes}; actual={actual_audio_indexes}"
            )

        expected_mdat = [
            payload for part in parts for payload in _fragment_mdat_payloads(part)
        ]
        if _fragment_mdat_payloads(output) != expected_mdat:
            raise RuntimeError("resolution-change merge changed original mdat sample payloads")

        frame_json = json.loads(run([
            ffprobe, "-v", "error", "-select_streams", "v:0", "-show_frames",
            "-show_entries", "frame=width,height", "-of", "json", str(output),
        ], capture=True).decode("utf-8", "replace"))
        decoded_sizes = {
            (int(frame.get("width") or 0), int(frame.get("height") or 0))
            for frame in frame_json.get("frames", [])
        }
        if not {(640, 360), (1280, 720)}.issubset(decoded_sizes):
            raise RuntimeError(
                f"FFprobe did not observe decoded frames at both resolutions: {decoded_sizes}"
            )

        info = probe(ffprobe, output)
        streams = info.get("streams", [])
        if sum(1 for item in streams if item.get("codec_type") == "video") != 1:
            raise RuntimeError(f"resolution-change output must have one video track: {streams}")
        if sum(1 for item in streams if item.get("codec_type") == "audio") != 1:
            raise RuntimeError(f"resolution-change output must have one audio track: {streams}")
        run([
            ffmpeg, "-hide_banner", "-loglevel", "error", "-xerror",
            "-i", str(output), "-map", "0:v:0", "-map", "0:a:0", "-f", "null", "-",
        ])
        duration = float(info.get("format", {}).get("duration") or 0)
        if duration < 12.5:
            raise RuntimeError(f"merged resolution-change output lost a source interval: {duration:.3f}s")
        if not all(part.is_file() and part.stat().st_size > 0 for part in parts):
            raise RuntimeError("source Epochs were not retained by preserve_source_parts=True")
        print(
            f"PASS V240 resolution-change single MP4: epochs={len(parts)}; "
            f"video_sample_descriptions={description_sizes}; audio_channel_descriptions={channel_by_description}; "
            f"source_ts_pids={source_pid_pairs}; source_fmp4_track_ids={source_fmp4_track_ids}; "
            f"output_logical_track_ids={{'vide': {video_track_id}, 'soun': {audio_track_id}}}; "
            f"tkhd={display_width}x{display_height}; "
            f"decoded_frame_sizes={sorted(decoded_sizes)}; mdat_payload_unchanged=True; "
            f"full_av_decode=True; duration={duration:.3f}s; bytes={output.stat().st_size}"
        )


def verify_continuous_hls_discontinuity(ffmpeg, ffprobe, deno, bundle):
    """Create one real MP4 with an explicit HLS marker while keeping one recorder worker."""
    with tempfile.TemporaryDirectory(prefix="lsr-v235-continuous-discontinuity-") as tmp:
        root = Path(tmp)
        playlist_path = root / "source.m3u8"
        pattern = root / "segment-%02d.ts"
        output = root / "continuous-one-worker.mp4"
        run([
            ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=25",
            "-f", "lavfi", "-i", "sine=frequency=733:sample_rate=48000",
            "-t", "12", "-map", "0:v:0", "-map", "1:a:0",
            "-c:v", "libx264", "-preset", "medium", "-pix_fmt", "yuv420p",
            "-g", "50", "-keyint_min", "50", "-sc_threshold", "0", "-bf", "2",
            "-c:a", "aac", "-b:a", "128k", "-ar", "48000",
            "-mpegts_flags", "+resend_headers",
            "-f", "hls", "-hls_time", "2", "-hls_list_size", "0",
            "-hls_segment_type", "mpegts", "-hls_flags", "independent_segments",
            "-hls_segment_filename", str(pattern), str(playlist_path),
        ])
        if not playlist_path.is_file():
            raise RuntimeError("FFmpeg HLS muxer did not create the synthetic playlist")
        segment_paths = sorted(root.glob("segment-*.ts"))
        if len(segment_paths) < 5:
            raise RuntimeError(f"expected at least five native HLS TS segments, got {len(segment_paths)}")
        playlist_lines = playlist_path.read_text(encoding="utf-8").splitlines()
        if not playlist_lines or playlist_lines[0].strip() != "#EXTM3U":
            raise RuntimeError("synthetic HLS playlist is invalid")
        boundary_index = min(3, len(segment_paths) - 2)
        target_name = segment_paths[boundary_index].name
        target_line = next(
            (i for i, line in enumerate(playlist_lines) if line.strip() == target_name),
            None,
        )
        if target_line is None:
            raise RuntimeError(f"native HLS playlist does not reference {target_name}")
        extinf_line = next(
            (i for i in range(target_line - 1, -1, -1)
             if playlist_lines[i].startswith("#EXTINF:")),
            None,
        )
        if extinf_line is None:
            raise RuntimeError(f"HLS segment has no EXTINF duration: {target_name}")
        playlist_lines.insert(extinf_line, "#EXT-X-DISCONTINUITY")
        playlist_path.write_text("\n".join(playlist_lines) + "\n", encoding="utf-8", newline="\n")
        parsed_playlist = parse_media_playlist(
            "http://127.0.0.1:1/source.m3u8",
            playlist_path.read_text(encoding="utf-8"),
        )
        if len(parsed_playlist.segments) != len(segment_paths):
            raise RuntimeError(
                f"HLS manifest parser segment count mismatch: "
                f"{len(parsed_playlist.segments)} != {len(segment_paths)}"
            )
        boundary_segments = [
            i for i, item in enumerate(parsed_playlist.segments)
            if item.discontinuity_before
        ]
        if boundary_segments != [boundary_index]:
            raise RuntimeError(
                f"manifest discontinuity parsed at unexpected segment indexes: {boundary_segments}"
            )

        events = []
        output_handle = output.open("w+b")
        recorder = DedicatedHlsTsRecorder(
            manifest_url="http://127.0.0.1:1/fixture.m3u8",
            context={},
            output_handle=output_handle,
            stop_event=threading.Event(),
            deno_path=deno,
            worker_bundle=bundle,
            opener_factory=lambda _url: None,
            log=lambda event, detail: events.append((event, detail)),
            output_path=output,
            diagnostic_evidence_dir=None,
            diagnostic_capture_id="v235-continuous-worker-test",
        )
        worker_identity = None
        active_epoch = 0
        try:
            recorder._start_worker()
            worker_identity = recorder.process
            recorder.initialized = True
            for index, (segment, segment_path) in enumerate(
                zip(parsed_playlist.segments, segment_paths)
            ):
                candidate = _validate_segment_epoch(active_epoch, segment, recorder.log)
                if candidate:
                    recorder.inspector.begin_explicit_epoch()
                payload = segment_path.read_bytes()
                segment_probe = recorder.inspector.inspect(
                    payload, allow_discontinuity_indicator=candidate,
                )
                recorder._validate_segment_timeline(segment_probe, segment)
                recorder._send_segment(
                    segment, payload, audio_missing=(segment_probe.audio_samples <= 0),
                )
                recorder.last_sequence = segment.sequence
                recorder.last_segment_duration = segment.duration
                if candidate:
                    active_epoch = int(segment.discontinuity_sequence)
                if recorder.process is not worker_identity:
                    raise RuntimeError("the remux worker was replaced across the HLS discontinuity")
            recorder._close_worker()
            output_handle.flush()
            output_handle.close()

        except BaseException:
            try:
                recorder._close_worker()
            except Exception:
                pass
            try:
                output_handle.close()
            except Exception:
                pass
            raise
        if not output.is_file() or output.stat().st_size < 16_000:
            raise RuntimeError("continuous-discontinuity MP4 output is missing or unexpectedly small")
        verified, verify_reason = verify_remuxed_mp4(output, ffmpeg_path=ffmpeg)
        if not verified:
            raise RuntimeError(f"continuous-discontinuity MP4 structure rejected: {verify_reason}")
        info = probe(ffprobe, output)
        streams = info.get("streams", [])
        video = next((x for x in streams if x.get("codec_type") == "video"), None)
        audio = next((x for x in streams if x.get("codec_type") == "audio"), None)
        if not video or video.get("codec_name") != "h264":
            raise RuntimeError(f"continuous output H.264 stream missing: {streams}")
        if not audio or audio.get("codec_name") != "aac" or int(audio.get("sample_rate") or 0) != 48000:
            raise RuntimeError(f"continuous output AAC stream missing or changed: {streams}")
        duration = float(info.get("format", {}).get("duration") or 0)
        if duration < 10.0:
            raise RuntimeError(f"continuous output was shortened across the HLS marker: {duration:.3f}s")
        run([ffmpeg, "-hide_banner", "-loglevel", "error", "-xerror", "-i", str(output), "-map", "0:v:0", "-map", "0:a:0", "-f", "null", "-"])
        print(
            f"PASS V235 same-worker HLS discontinuity: sequences={parsed_playlist.segments[0].sequence}-{parsed_playlist.segments[-1].sequence} "
            f"boundary_sequence={parsed_playlist.segments[boundary_index].sequence} epoch={active_epoch} "
            f"duration={duration:.3f}s bytes={output.stat().st_size}"
        )


def verify_real_worker_timeline_reject(ffmpeg, deno, bundle):
    """Exercise the real Deno/mux.js OUTPUT_BATCH_REJECTED and expected exit-code-3 contract."""
    with tempfile.TemporaryDirectory(prefix="lsr-v244-real-worker-reject-") as tmp:
        root = Path(tmp)
        source = root / "overlap-source.ts"
        run([
            ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=25",
            "-f", "lavfi", "-i", "sine=frequency=997:sample_rate=48000",
            "-t", "4", "-map", "0:v:0", "-map", "1:a:0",
            "-c:v", "libx264", "-preset", "medium", "-pix_fmt", "yuv420p",
            "-g", "50", "-keyint_min", "50", "-sc_threshold", "0", "-bf", "2",
            "-c:a", "aac", "-b:a", "128k", "-ar", "48000",
            "-mpegts_flags", "+resend_headers", "-output_ts_offset", "7",
            "-f", "mpegts", str(source),
        ])
        payload = source.read_bytes()
        if len(payload) < 40_000 or len(payload) % 188:
            raise RuntimeError(f"V244 reject fixture is not a valid MPEG-TS: bytes={len(payload)}")

        proc = subprocess.Popen(
            [deno, "run", "--quiet", "--no-prompt", str(bundle)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            bufsize=0,
        )
        stderr_chunks = []
        stderr_lock = threading.Lock()

        def drain_stderr():
            while True:
                block = proc.stderr.read(8192)
                if not block:
                    return
                with stderr_lock:
                    stderr_chunks.append(block)

        stderr_thread = threading.Thread(
            target=drain_stderr, name="V244-reject-worker-stderr", daemon=True
        )
        stderr_thread.start()

        def stderr_text():
            with stderr_lock:
                return b"".join(stderr_chunks).decode("utf-8", "replace")

        def send_payload():
            write_all(proc.stdin, struct.pack("<I", len(payload)))
            write_all(proc.stdin, payload)
            proc.stdin.flush()

        def read_batch(*, expect_reject=False):
            output_bytes = 0
            while True:
                marker = struct.unpack("<I", read_exact(proc.stdout, 4))[0]
                if marker == 0xffffffff:
                    if expect_reject:
                        raise RuntimeError(
                            "duplicate source TS was accepted instead of producing OUTPUT_BATCH_REJECTED"
                        )
                    return output_bytes, "end"
                if marker == 0xfffffffe:
                    if not expect_reject:
                        raise RuntimeError("first valid TS source segment was unexpectedly rejected")
                    return output_bytes, "reject"
                if marker == 0xfffffffd:
                    raise RuntimeError("reject fixture unexpectedly triggered an AAC epoch boundary")
                if not marker or marker > 256 * 1024 * 1024:
                    raise RuntimeError(f"invalid worker output frame length: {marker}")
                block = read_exact(proc.stdout, marker)
                output_bytes += len(block)

        try:
            if proc.stdin is None or proc.stdout is None:
                raise RuntimeError("V244 reject worker pipes were not created")

            # First source TS produces a normal fMP4 output batch.
            send_payload()
            first_bytes, first_marker = read_batch(expect_reject=False)
            if first_marker != "end" or first_bytes <= 0:
                raise RuntimeError(
                    f"first valid TS did not produce an output batch: bytes={first_bytes}; marker={first_marker}"
                )

            # Replaying identical source timestamps in the same mux.js worker
            # creates an fMP4 decode-time overlap, which must withhold the whole batch.
            send_payload()
            rejected_bytes, reject_marker = read_batch(expect_reject=True)
            if reject_marker != "reject":
                raise RuntimeError("worker did not send the expected timeline reject sentinel")
            if rejected_bytes:
                raise RuntimeError(
                    f"rejected batch leaked {rejected_bytes} fMP4 bytes before its sentinel"
                )

            proc.stdin.close()
            code = proc.wait(timeout=10)
            stderr_thread.join(timeout=3)
            stderr = stderr_text()
            if code != 3:
                raise RuntimeError(f"explicit worker reject must exit with code 3, got {code}:\\n{stderr[-5000:]}")
            if '"event":"segment-timeline-rejected"' not in stderr:
                raise RuntimeError(f"worker did not log its timeline rejection: {stderr[-5000:]}")
            if '"event":"worker-failed"' not in stderr:
                raise RuntimeError(f"worker did not log the expected reject exit path: {stderr[-5000:]}")
            print(
                f"PASS V244 real Deno/mux.js reject protocol: input_bytes={len(payload)}; "
                f"first_batch_bytes={first_bytes}; rejected_batch_bytes={rejected_bytes}; exit_code={code}"
            )
        finally:
            if proc.poll() is None:
                try:
                    proc.kill()
                except OSError:
                    pass
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    pass
            try:
                if proc.stdin and not proc.stdin.closed:
                    proc.stdin.close()
            except OSError:
                pass
            try:
                proc.stdout.close()
            except OSError:
                pass
            try:
                proc.stderr.close()
            except OSError:
                pass
            stderr_thread.join(timeout=3)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--ffmpeg", default=shutil.which("ffmpeg") or "ffmpeg")
    parser.add_argument("--ffprobe", default=shutil.which("ffprobe") or "ffprobe")
    parser.add_argument("--deno", required=True)
    parser.add_argument("--bundle", required=True)
    args = parser.parse_args()
    ffmpeg = shutil.which(args.ffmpeg) or args.ffmpeg
    ffprobe = shutil.which(args.ffprobe) or args.ffprobe
    bundle = Path(args.bundle).resolve()
    if not bundle.is_file():
        raise SystemExit(f"bundle not found: {bundle}")
    verify_real_worker_timeline_reject(ffmpeg, args.deno, bundle)
    verify_rate(48000, ffmpeg, ffprobe, args.deno, bundle)
    verify_rate(44100, ffmpeg, ffprobe, args.deno, bundle)
    verify_video_only_fragment_for_missing_aac(ffmpeg, ffprobe, args.deno, bundle)
    verify_sps_change_epochs_merge_to_one_mp4(ffmpeg, ffprobe, args.deno, bundle)
    verify_resolution_change_epochs_merge_to_one_mp4(ffmpeg, ffprobe, args.deno, bundle)
    verify_continuous_hls_discontinuity(ffmpeg, ffprobe, args.deno, bundle)


if __name__ == "__main__":
    main()
