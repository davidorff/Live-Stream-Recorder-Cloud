from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app.py"
RUN = ROOT / "run.bat"

app_text = APP.read_text(encoding="utf-8-sig")
required_replacements = {
    '"""LiveStream Recorder V200 - HLS H.264 frame and fMP4 forensic diagnostics.':
        '"""LiveStream Recorder V201 - compact HLS diagnostics with anomaly-only TS evidence.',
    'LiveStream Recorder V200 session start:': 'LiveStream Recorder V201 session start:',
    '"version": "V200"': '"version": "V201"',
    'self.title("LiveStream Recorder V200")': 'self.title("LiveStream Recorder V201")',
    'LiveStream Recorder V200 시작;': 'LiveStream Recorder V201 시작;',
    '# V200 HLS video forensic diagnostics integration complete':
        '# V201 compact HLS log diagnostics integration complete',
}
counts = {}
for old, new in required_replacements.items():
    count = app_text.count(old)
    counts[old] = count
    if count:
        app_text = app_text.replace(old, new)
if not any(counts.values()) and "LiveStream Recorder V201" not in app_text:
    raise SystemExit("Could not find known V200 labels or an already promoted V201 application.")
if '"version": "V201"' not in app_text or 'self.title("LiveStream Recorder V201")' not in app_text:
    raise SystemExit("App title/version promotion to V201 did not complete.")
if "# V199_DEDICATED_HLS_TS_ENGINE" not in app_text:
    raise SystemExit("The V199 dedicated HLS integration anchor was not preserved.")
APP.write_text(app_text, encoding="utf-8")

if RUN.exists():
    run_text = RUN.read_text(encoding="utf-8-sig")
    run_new = run_text.replace("V200", "V201")
    if run_new != run_text:
        RUN.write_text(run_new, encoding="utf-8-sig")

launcher = ROOT / "run_hidden.vbs"
if launcher.exists():
    raw = launcher.read_bytes()
    raw = raw.replace("V200".encode("utf-16le"), "V201".encode("utf-16le"))
    raw = raw.replace(b"V200", b"V201")
    launcher.write_bytes(raw)

manifest = {
    "product": "LiveStream Recorder",
    "version": "V201",
    "base": "V200",
    "artifact_type": "Windows x64 portable ZIP",
    "build_date_utc": None,
    "runtime_binaries_included": True,
    "hls_engine": "Dedicated MPEG-TS HLS to fragmented MP4 remux (mux.js/Deno); V199/V200 safety gates preserved",
    "hls_diagnostics": {
        "global_log": "%APPDATA%\\LiveStreamRecorder\\hls_speed_diagnostic.log",
        "source_ts": "compact per-30-segment checkpoints and detailed anomaly-only H.264/AAC/PES/PTS/DTS/PCR records",
        "source_evidence": "%APPDATA%\\LiveStreamRecorder\\hls_source_evidence\\<capture_id> (gzip TS windows, anomaly-triggered only, first segment + every 20 segments + anomaly windows; maximum 64 MiB per capture)",
        "muxjs_output": "per-segment H.264/AAC sample/keyframe counts; fragment tfdt/trun timeline details logged only on anomalies",
        "mp4_postmortem": "manual FFprobe packet/frame inspection and FFmpeg full decode using bundled tools; no separate analyzer",
        "recording_sidecar": "removed"
    },
    "validation": {
        "compact_global_hls_diagnostics": "PENDING",
        "anomaly_only_source_ts_evidence": "PENDING",
        "muxjs_output_sample_and_timeline_metrics": "PENDING",
        "manual_ffprobe_ffmpeg_workflow": "PENDING",
        "synthetic_ts_roundtrip": "PENDING",
        "legacy_regression_suite": "PENDING",
        "windows_ci": "PENDING",
        "windows_gui": "NOT_TESTED",
        "real_broadcast": "NOT_TESTED",
        "potplayer": "NOT_TESTED"
    }
}
(ROOT / "V201_BUILD_INFO.json").write_text(
    json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
)
print("V201 release source preparation complete.")
print("Application version label replacements:", sum(counts.values()))
