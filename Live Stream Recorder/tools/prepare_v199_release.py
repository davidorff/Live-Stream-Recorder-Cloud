from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app.py"
RUN = ROOT / "run.bat"
app_text = APP.read_text(encoding="utf-8-sig")
if "V199" not in app_text or "V198" in app_text:
    raise SystemExit("V199 source version validation failed; app.py must be promoted before packaging.")

if RUN.exists():
    run_text = RUN.read_text(encoding="utf-8-sig")
    run_new = run_text.replace("V198", "V199")
    if run_new != run_text:
        RUN.write_text(run_new, encoding="utf-8-sig")

launcher = ROOT / "run_hidden.vbs"
if launcher.exists():
    raw = launcher.read_bytes()
    raw = raw.replace("V198".encode("utf-16le"), "V199".encode("utf-16le"))
    raw = raw.replace(b"V198", b"V199")
    launcher.write_bytes(raw)

manifest = {
    "product": "LiveStream Recorder",
    "version": "V199",
    "base": "V198",
    "artifact_type": "Windows x64 portable ZIP",
    "build_date_utc": None,
    "runtime_binaries_included": True,
    "hls_engine": "Dedicated MPEG-TS HLS to fragmented MP4 remux (mux.js/Deno)",
    "hls_http_404_policy": "Finalize completed segments on HTTP 404/410; no stale URL FFmpeg retry",
    "stop_policy": "Fast top-level fMP4 structural verification; full decode only when structure check fails",
    "shift_delete_policy": "Async HLS socket interruption; tracked Deno termination after grace; wait for writer release",
    "validation": {
        "http_404_manifest_salvage": "PENDING",
        "http_410_segment_salvage": "PENDING",
        "normal_hls_stop_fast_finalize": "PENDING",
        "shift_delete_hls_worker_release": "PENDING",
        "synthetic_ts_roundtrip": "PENDING",
        "legacy_regression_suite": "PENDING",
        "windows_ci": "PENDING",
        "windows_gui": "NOT_TESTED",
        "real_broadcast": "NOT_TESTED",
        "potplayer": "NOT_TESTED"
    }
}
(ROOT / "V199_BUILD_INFO.json").write_text(
    json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
    encoding="utf-8"
)
print("V199 release source preparation complete.")
