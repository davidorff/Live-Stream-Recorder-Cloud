from __future__ import annotations

import ast
import json
import os
import tempfile
import time
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from hls_runtime_policy_v366 import (
    EVIDENCE_CLEANUP_INTERVAL_SECONDS_V366,
    EVIDENCE_TTL_SECONDS_V366,
    cleanup_expired_evidence_v366,
    dash_source_fingerprint_v366,
    youtube_probe_retry_policy_v366,
    load_youtube_probe_backoff_cache_v366,
    save_youtube_probe_backoff_cache_v366,
)



def test_access_denied_retry_schedule():
    expected = (600, 1800, 3600, 3600)
    for previous, delay in enumerate(expected):
        actual = youtube_probe_retry_policy_v366("Private video. Sign in to confirm your age.", previous)
        assert actual["kind"] == "access_denied"
        assert actual["delay_seconds"] == delay
        assert actual["failure_count"] == previous + 1

    po_token = youtube_probe_retry_policy_v366("This request requires a PO Token.", 0)
    assert po_token == {"kind": "po_token_required", "failure_count": 1, "delay_seconds": 600}
    forbidden = youtube_probe_retry_policy_v366("HTTP Error 403: Forbidden", 0)
    assert forbidden == {"kind": "access_denied", "failure_count": 1, "delay_seconds": 600}


def test_transient_retry_schedule_is_bounded():
    expected = (30, 60, 120, 300, 300)
    for previous, delay in enumerate(expected):
        actual = youtube_probe_retry_policy_v366("Connection timed out; HTTP Error 503", previous)
        assert actual["kind"] == "transient"
        assert actual["delay_seconds"] == delay


def test_dash_fingerprint_ignores_signed_query_but_tracks_source_path():
    first = dash_source_fingerprint_v366(
        "https://cdn.example.test/video/manifest.mpd?token=secret-one&expires=1"
    )
    rotated = dash_source_fingerprint_v366(
        "https://CDN.example.test/video/manifest.mpd?token=secret-two&expires=2"
    )
    other_path = dash_source_fingerprint_v366(
        "https://cdn.example.test/video/other.mpd?token=secret-two"
    )
    assert first == rotated
    assert first != other_path
    assert len(first) == 20


def test_evidence_cleanup_deletes_only_expired_regular_files_and_protects_active_session():
    now = time.time()
    old_time = now - EVIDENCE_TTL_SECONDS_V366 - 30
    with tempfile.TemporaryDirectory(prefix="lsr-v366-evidence-") as temp:
        root = Path(temp) / "hls_source_evidence"
        root.mkdir()

        stale_session = root / "session-stale"
        stale_session.mkdir()
        expired_file = stale_session / "old.bin"
        expired_file.write_bytes(b"expired-evidence")
        os.utime(expired_file, (old_time, old_time))
        os.utime(stale_session, (old_time, old_time))

        recent_file = root / "recent.bin"
        recent_file.write_bytes(b"recent")
        os.utime(recent_file, (now - 600, now - 600))

        active_session = root / "session-active"
        active_session.mkdir()
        active_file = active_session / "active-old.bin"
        active_file.write_bytes(b"must-remain")
        os.utime(active_file, (old_time, old_time))
        os.utime(active_session, (old_time, old_time))

        link = root / "recent-link"
        try:
            link.symlink_to(recent_file)
        except (OSError, NotImplementedError) as exc:
            raise AssertionError(f"Cloud runner must support symlink safety test: {exc}")

        counts = cleanup_expired_evidence_v366(
            root, active_session, now=now, ttl_seconds=EVIDENCE_TTL_SECONDS_V366
        )

        assert not expired_file.exists()
        assert not stale_session.exists()
        assert recent_file.exists()
        assert active_file.exists()
        assert active_session.exists()
        assert link.is_symlink()
        assert counts["deleted_files"] == 1
        assert counts["deleted_bytes"] == len(b"expired-evidence")
        assert counts["recent_files_preserved"] == 1
        assert counts["active_items_preserved"] >= 1
        assert counts["skipped_items"] >= 1
        assert counts["empty_child_dirs_removed"] == 1


def test_youtube_backoff_cache_survives_restart_without_urls_or_credentials():
    now = 1_800_000_000.0
    video_id = "abc123_-DEF"
    manual_video_id = "def456_-GHI"
    with tempfile.TemporaryDirectory(prefix="lsr-v366-youtube-cache-") as temp:
        path = Path(temp) / "state" / "youtube_probe_backoff.json"
        entries = {
            video_id: {
                "failure_kind": "access_denied",
                "failure_count": 3,
                "retry_after": now + 1800,
                "updated_at": now,
                # These must be discarded by the cache serializer.
                "url": "https://www.youtube.com/watch?v=" + video_id,
                "cookie": "must-not-persist",
                "po_token": "must-not-persist",
                "headers": {"Authorization": "must-not-persist"},
            },
            manual_video_id: {
                "failure_kind": "po_token_required",
                "failure_count": 2,
                "retry_after": 0.0,
                "updated_at": now,
            },
            "invalid-video-id": {
                "failure_kind": "access_denied",
                "failure_count": 10,
                "retry_after": now + 3600,
                "updated_at": now,
            },
        }
        assert save_youtube_probe_backoff_cache_v366(path, entries) is True
        raw = json.loads(path.read_text(encoding="utf-8"))
        assert set(raw) == {"schema", "entries"}
        assert set(raw["entries"]) == {video_id, manual_video_id}
        stored = raw["entries"][video_id]
        assert set(stored) == {"failure_kind", "failure_count", "retry_after", "updated_at"}
        assert "must-not-persist" not in path.read_text(encoding="utf-8")

        # A fresh app process reads the exact remaining cooldown and escalation count.
        loaded = load_youtube_probe_backoff_cache_v366(path, now=now + 60)
        assert loaded[video_id]["failure_count"] == 3
        assert loaded[video_id]["retry_after"] == now + 1800
        # An explicit user retry clears only the deadline; its escalation counter remains.
        assert loaded[manual_video_id]["failure_count"] == 2
        assert loaded[manual_video_id]["retry_after"] == 0.0

        # Expired records older than the bounded retention window are discarded.
        expired_path = Path(temp) / "state" / "expired.json"
        expired = {
            video_id: {
                "failure_kind": "access_denied",
                "failure_count": 4,
                "retry_after": now - (31 * 24 * 60 * 60),
                "updated_at": now - (31 * 24 * 60 * 60),
            }
        }
        assert save_youtube_probe_backoff_cache_v366(expired_path, expired) is True
        assert load_youtube_probe_backoff_cache_v366(expired_path, now=now) == {}


def test_evidence_root_symlink_is_rejected():
    with tempfile.TemporaryDirectory(prefix="lsr-v366-root-link-") as temp:
        parent = Path(temp)
        real_root = parent / "real"
        real_root.mkdir()
        linked_root = parent / "linked"
        try:
            linked_root.symlink_to(real_root, target_is_directory=True)
        except (OSError, NotImplementedError) as exc:
            raise AssertionError(f"Cloud runner must support symlink root test: {exc}")
        try:
            cleanup_expired_evidence_v366(linked_root)
        except OSError as exc:
            assert "plain-directory" in str(exc)
        else:
            raise AssertionError("evidence cleanup followed a linked root")


def test_app_source_wires_policies_without_removing_recording_paths():
    app_path = ROOT / "app.py"
    app = app_path.read_text(encoding="utf-8")
    ast.parse(app, filename=str(app_path))

    assert 'LiveStream Recorder V366 - evidence TTL restoration' in app
    assert 'APP_VERSION = "V371"' in app
    assert "from hls_runtime_policy_v366 import" in app
    assert "load_youtube_probe_backoff_cache_v366" in app
    assert "save_youtube_probe_backoff_cache_v366" in app
    assert "YOUTUBE_PROBE_BACKOFF_PATH = APP_DATA_DIR / \"youtube_probe_backoff.json\"" in app
    assert "self._youtube_probe_backoff_by_video_id = load_youtube_probe_backoff_cache_v366(" in app
    assert "def _persist_youtube_probe_backoff_cache_v366(self):" in app
    assert "self._youtube_probe_backoff_by_video_id.get(failure_video_id)" in app
    assert "self._youtube_probe_backoff_by_video_id.pop(success_backoff_video_id, None)" in app
    probe_finished_start = app.index("def _youtube_probe_finished(self, url, result, error):")
    probe_finished_end = app.index("\n    def ", probe_finished_start + 10)
    probe_finished = app[probe_finished_start:probe_finished_end]
    failure_start = probe_finished.index('self._youtube_probe_errors[url] = error')
    failure_branch = probe_finished[failure_start:]
    assert "persisted_backoff = dict(" in failure_branch
    assert "cached_backoff.get(" not in failure_branch
    assert "video_id = (" in probe_finished
    assert "EVIDENCE_TTL_SECONDS_V366" in app
    assert '_run_hls_source_evidence_cleanup_v366("app-start")' in app
    assert 'periodic-24h' in app
    assert "_HLS_SOURCE_EVIDENCE_CLEANUP_STOP.wait(EVIDENCE_CLEANUP_INTERVAL_SECONDS_V366)" in app
    assert "_HLS_SOURCE_EVIDENCE_CLEANUP_STOP.set()" in app
    assert "active_session_protected=True" in app
    assert "youtube_probe_retry_policy_v366(" in app
    assert "youtube_probe_retry_after" in app
    assert "youtube_probe_failure_video_id" in app
    assert "youtube_probe_backoff_logged" in app
    assert "explicit_user_request = bool(" in app
    assert "url in self._youtube_start_requested or url in self._youtube_ram_start_requested" in app
    # V368 removes the optional manual menu route only; automatic probes and backoff remain.
    assert "def recheck_youtube_metadata(self):" not in app
    assert 'label="YouTube 정보 다시 확인"' not in app
    assert 'menu_index["youtube_recheck"]' not in app
    assert "YOUTUBE_INFO_MANUAL_RECHECK_REQUESTED_V366" not in app
    assert "def _queue_youtube_probe(" in app
    assert "url in self._youtube_start_requested or url in self._youtube_ram_start_requested" in app
    assert "if retry_after > now and not explicit_user_request:" in app
    assert "metadata_checked=False; success_not_assumed=True" in app
    assert "self._schedule_stream_history_save()" in app
    state_start = app.index("def save_state_data(")
    state_end = app.index("\n\n_V338_DECRYPT_TRANSFER_LOCK", state_start)
    saved_state_source = app[state_start:state_end]
    assert '"youtube_probe_retry_after"' in saved_state_source
    assert '"youtube_probe_fail_count"' in saved_state_source
    assert '"youtube_probe_failure_kind"' in saved_state_source
    # Preserve the existing startup metadata revalidation semantics on old rows.
    assert '"youtube_metadata_checked": bool(' not in saved_state_source
    assert "dash_source_fingerprint_v366(" in app
    assert "if emit_dash_skip:" in app
    assert '"_quality_dash_skip_log_fingerprint_v366"' in app

    # Recording and browser-observation paths remain present and the V367 bridge
    # identity is inherited unchanged; this task is maintenance-only.
    assert "def _youtube_probe_worker_inner(" in app
    assert "def start_youtube_urls(" in app
    assert "def _auto_quality_sweep(" in app
    assert "def _maybe_auto_probe_quality(" in app
    assert "HLS_MSE_PAYLOAD_CAPTURE_DISABLED_V362" in app
    assert "HLS_WORKER_PAYLOAD_CAPTURE_DISABLED_V362" in app
    manifest = json.loads((ROOT / "edge_extension" / "manifest.json").read_text(encoding="utf-8"))
    background = (ROOT / "edge_extension" / "background.js").read_text(encoding="utf-8")
    assert manifest["version"] == "0.55.0"
    assert manifest["name"] == "LiveStream Recorder Bridge V368"
    assert "debugger" not in manifest.get("permissions", [])
    assert "chrome.debugger" not in background

    assert EVIDENCE_TTL_SECONDS_V366 == 86400
    assert EVIDENCE_CLEANUP_INTERVAL_SECONDS_V366 == 86400


if __name__ == "__main__":
    tests = [
        test_access_denied_retry_schedule,
        test_transient_retry_schedule_is_bounded,
        test_dash_fingerprint_ignores_signed_query_but_tracks_source_path,
        test_evidence_cleanup_deletes_only_expired_regular_files_and_protects_active_session,
        test_evidence_root_symlink_is_rejected,
        test_youtube_backoff_cache_survives_restart_without_urls_or_credentials,
        test_app_source_wires_policies_without_removing_recording_paths,
    ]
    for test in tests:
        test()
        print(f"PASS {test.__name__}")
    print(f"PASS {len(tests)} V366 policy tests")
