from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app.py"
RUN = ROOT / "run.bat"

app_text = APP.read_text(encoding="utf-8-sig")
required_replacements = {
    '"""LiveStream Recorder V199 - AAC input diagnostics and extension pending-state fix.':
        '"""LiveStream Recorder V200 - HLS H.264 frame and fMP4 forensic diagnostics.',
    'LiveStream Recorder V199 session start:': 'LiveStream Recorder V200 session start:',
    '"version": "V199"': '"version": "V200"',
    'self.title("LiveStream Recorder V199")': 'self.title("LiveStream Recorder V200")',
    'LiveStream Recorder V199 시작;': 'LiveStream Recorder V200 시작;',
    '# V199 release source integration complete': '# V200 HLS video forensic diagnostics integration complete',
}
counts = {}
for old, new in required_replacements.items():
    count = app_text.count(old)
    counts[old] = count
    if count:
        app_text = app_text.replace(old, new)
if not any(counts.values()) and "LiveStream Recorder V200" not in app_text:
    raise SystemExit("Could not find known V199 labels or an already promoted V200 application.")
if '"version": "V200"' not in app_text or 'self.title("LiveStream Recorder V200")' not in app_text:
    raise SystemExit("App title/version promotion to V200 did not complete.")
if "# V199_DEDICATED_HLS_TS_ENGINE" not in app_text:
    raise SystemExit("The V199 dedicated HLS integration anchor was not preserved.")
APP.write_text(app_text, encoding="utf-8")

if RUN.exists():
    run_text = RUN.read_text(encoding="utf-8-sig")
    run_new = run_text.replace("V199", "V200")
    if run_new != run_text:
        RUN.write_text(run_new, encoding="utf-8-sig")

launcher = ROOT / "run_hidden.vbs"
if launcher.exists():
    raw = launcher.read_bytes()
    raw = raw.replace("V199".encode("utf-16le"), "V200".encode("utf-16le"))
    raw = raw.replace(b"V199", b"V200")
    launcher.write_bytes(raw)

manifest = {
    "product": "LiveStream Recorder",
    "version": "V200",
    "base": "V199",
    "artifact_type": "Windows x64 portable ZIP",
    "build_date_utc": None,
    "runtime_binaries_included": True,
    "hls_engine": "Dedicated MPEG-TS HLS to fragmented MP4 remux (mux.js/Deno)",
    "hls_diagnostics": {
        "source_ts": "per-segment TS packet/PID/PES/NAL/frame-start/GOP evidence; bounded gzip source samples",
        "muxjs_output": "per-fragment fMP4 track/sample/keyframe/tfdt/trun/timeline metrics",
        "mp4_postmortem": "offline FFprobe frame/packet PTS, keyframe gaps, FFmpeg full decode and framemd5",
        "source_vs_recorder": "source TS sample decode compared with completed MP4 diagnostics",
        "sidecar": "recording.mp4.hlsdiag"
    },
    "validation": {
        "h264_source_forensics": "PENDING",
        "muxjs_fragment_timeline_diagnostics": "PENDING",
        "offline_ffprobe_ffmpeg_diagnostic_tool": "PENDING",
        "bounded_source_ts_sample_capture": "PENDING",
        "synthetic_ts_roundtrip": "PENDING",
        "legacy_regression_suite": "PENDING",
        "windows_ci": "PENDING",
        "windows_gui": "NOT_TESTED",
        "real_broadcast": "NOT_TESTED",
        "potplayer": "NOT_TESTED"
    }
}
(ROOT / "V200_BUILD_INFO.json").write_text(
    json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
    encoding="utf-8"
)
print("V200 release source preparation complete.")
print("Application version label replacements:", sum(counts.values()))
