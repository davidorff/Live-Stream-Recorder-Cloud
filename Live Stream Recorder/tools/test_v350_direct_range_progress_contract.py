from pathlib import Path

root = Path(__file__).resolve().parents[1]
app = (root / "app.py").read_text(encoding="utf-8")

marker = "# V350: avoid full multi-GB preallocation on SMB/NAS before Range requests start."
start = app.index(marker)
end = app.index('if status != 206 or got_range.strip().lower() != expected.lower():', start)
range_setup = app[start:end]

assert "out.truncate(total)" not in range_setup
assert 'with open(temp_path, "wb", buffering=0):' in range_setup
assert 'preallocated=False; sparse_target_initialized=True' in range_setup
assert range_setup.index("DIRECT_RANGE_STAGE_READY") < range_setup.index("DIRECT_RANGE_REQUEST_START")
assert "DIRECT_RANGE_REQUEST_START" in app
assert "DIRECT_RANGE_RESPONSE_READY" in app
assert "DIRECT_RANGE_FIRST_BYTES" in app
assert "DIRECT_PROGRESS" in app
assert 'rec["downloaded_bytes"] = 0' in range_setup
assert 'bytes_counter["value"] += len(chunk)' in app
assert 'rec["downloaded_bytes"] = bytes_counter["value"]' in app
assert "out.seek(start + received)" in app
assert "out.write(chunk)" in app
assert "if status != 206" in app
assert "Content-Range 확인 실패" in app

owner_start = app.index("def _v350_is_browser_observer_scope_active")
owner_end = app.index("_V342_MSE_PAYLOAD_MAX_ITEM_BYTES", owner_start)
owner = app[owner_start:owner_end]
assert "owner_tab == tab_id" in owner
assert "owner_frame == frame_id" in owner
assert "owner_document == document_id" in owner
assert "stop_event.is_set()" in owner
print("V350 NAS-safe Range setup, request/response/first-byte progress diagnostics and exact browser-document ownership contracts: PASS")
