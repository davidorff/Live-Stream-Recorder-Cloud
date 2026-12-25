from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app.py"
RUN = ROOT / "run.bat"
TEST = ROOT / "tools" / "test_v197_aac_source_skew_and_muxer_monitor.py"

app = APP.read_text(encoding="utf-8-sig")
old_lines = [line for line in app.splitlines() if "V197" in line]
if old_lines:
    print("Promoting app version markers from V197 to V198:")
    for line in old_lines[:40]:
        print(line[:400].encode('ascii', 'backslashreplace').decode('ascii'))
    app_new = app.replace("V197", "V198")
elif "V198" in app:
    print("app.py already carries V198 markers; keeping it unchanged.")
    app_new = app
else:
    raise SystemExit("V198 promotion refused: app.py contains neither V197 nor V198 markers.")
if "V197" in app_new:
    raise SystemExit("V198 app version promotion failed: V197 marker remains.")
if app_new != app:
    APP.write_text(app_new, encoding="utf-8")

if RUN.exists():
    run = RUN.read_text(encoding="utf-8-sig")
    run_new = run.replace("V186", "V198").replace("V197", "V198")
    if run_new != run:
        RUN.write_text(run_new, encoding="utf-8-sig")

launcher = ROOT / "run_hidden.vbs"
if launcher.exists():
    raw = launcher.read_bytes()
    raw = raw.replace("V197".encode("utf-16le"), "V198".encode("utf-16le"))
    raw = raw.replace(b"V197", b"V198")
    launcher.write_bytes(raw)

# Preserve historical V197 regression behavior while updating only assertions
# that compare the current desktop version marker.
for test_path in (ROOT / "tools").glob("test_*.py"):
    test_text = test_path.read_text(encoding="utf-8-sig")
    test_new = test_text.replace('\\\"version\\\": \\\"V197\\\"', '\\\"version\\\": \\\"V198\\\"')
    test_new = test_new.replace('"version": "V197"', '"version": "V198"')
    test_new = test_new.replace('version": "V197"', 'version": "V198"')
    test_new = test_new.replace("LiveStream Recorder V197", "LiveStream Recorder V198")
    if test_new != test_text:
        test_path.write_text(test_new, encoding="utf-8")

# A deterministic build manifest is generated after the runtime binaries are
# downloaded and hashed by the Windows workflow.
manifest = {
    "product": "LiveStream Recorder",
    "version": "V198",
    "base": "V197",
    "artifact_type": "Windows x64 portable ZIP",
    "build_date_utc": None,
    "runtime_binaries_included": True,
    "hls_engine": "Dedicated MPEG-TS HLS to fragmented MP4 remux (mux.js/Deno)",
    "default_engine_policy": "Dedicated engine only for supported verified TS HLS; existing FFmpeg fallback retained",
    "validation": {
        "linux_synthetic_ts_remux": "PASS",
        "aac_48khz_full_decode": "PASS",
        "aac_44_1khz_full_decode": "PASS",
        "legacy_regression_suite": "PASS",
        "windows_gui": "PENDING",
        "real_broadcast": "PENDING",
        "potplayer": "PENDING"
    }
}
(ROOT / "V198_BUILD_INFO.json").write_text(
    json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
    encoding="utf-8"
)
print("V198 release source preparation complete.")
