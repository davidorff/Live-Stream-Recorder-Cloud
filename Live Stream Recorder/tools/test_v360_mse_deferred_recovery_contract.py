# -*- coding: utf-8 -*-
from pathlib import Path
import json
import unittest


ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app.py").read_text(encoding="utf-8")


class V360MseDeferredRecoveryContractTests(unittest.TestCase):
    def test_desktop_version_and_lifecycle_tracker_are_wired(self):
        self.assertIn('APP_VERSION = "V361"', APP)
        self.assertIn("from mse_capture_lifecycle_v360 import MseCaptureLifecycleV360", APP)
        self.assertIn("_V360_MSE_CAPTURE_LIFECYCLE = MseCaptureLifecycleV360()", APP)
        self.assertIn("_V360_MSE_CAPTURE_LIFECYCLE.note(", APP)

    def test_finalizer_starts_deferred_recovery_after_auto_failure(self):
        self.assertIn("_v360_start_deferred_mse_recovery(", APP)
        self.assertIn("detached_capture_preserved", APP)
        self.assertNotIn('and int(mse_recovery.get("source_append_files", 0) or 0) > 0', APP)

    def test_quiet_window_is_only_a_checkpoint_not_a_terminal_signal(self):
        self.assertIn("_V360_MSE_CHECKPOINT_QUIET_SECONDS = 30.0", APP)
        self.assertIn("_V360_MSE_TERMINAL_QUIET_SECONDS = 10.0", APP)
        lifecycle = (ROOT / "mse_capture_lifecycle_v360.py").read_text(encoding="utf-8")
        self.assertIn('"terminal": False', lifecycle)
        self.assertIn('"media-source-ended"', lifecycle)
        self.assertIn('"media-source-closed"', lifecycle)

    def test_deferred_recovery_preserves_sources_and_has_bounded_lease(self):
        start = APP.index("def _v360_mse_deferred_recovery_worker(")
        end = APP.index("def _v342_mse_payload_paths(", start)
        worker = APP[start:end]
        self.assertIn("_V341_DETACHED_CAPTURE_LEASE_TTL_SECONDS", worker)
        self.assertIn("_v360_release_detached_capture_lease", worker)
        self.assertIn("source_payloads_deleted=False", worker)
        self.assertIn("_v360_write_mse_recovery_snapshot(", worker)
        self.assertNotIn(".unlink(", worker)
        self.assertNotIn("subprocess.", worker)
        self.assertNotIn("ffmpeg", worker.lower())
        snapshot_start = APP.index("def _v360_write_mse_recovery_snapshot(")
        snapshot_end = APP.index("def _v360_mse_deferred_recovery_worker(", snapshot_start)
        snapshot = APP[snapshot_start:snapshot_end]
        self.assertIn("recover_mse_track_payloads_v359(", snapshot)
        self.assertIn("source_payloads_deleted=False", snapshot)
        self.assertNotIn("subprocess.", snapshot)

    def test_exact_detached_document_keeps_observer_scope_until_lease_expiry(self):
        start = APP.index("def _v350_is_browser_observer_scope_active(")
        end = APP.index("_V342_MSE_PAYLOAD_MAX_ITEM_BYTES", start)
        scope = APP[start:end]
        self.assertIn("owner_key = (tab_id, frame_id, document_id)", scope)
        self.assertIn("_V341_DETACHED_CAPTURE_LEASES.get(owner_key)", scope)
        self.assertIn("_V341_DETACHED_CAPTURE_LEASE_LOCK", scope)
        self.assertIn("expires_monotonic", scope)
        self.assertIn('re.fullmatch(r"[a-f0-9]{32}", capture_id)', scope)
        self.assertIn("return True", scope)

    def test_existing_no_cdp_and_no_fragment_skip_policies_remain(self):
        self.assertNotIn("chrome.debugger.attach", APP)
        manifest = json.loads((ROOT / "edge_extension" / "manifest.json").read_text(encoding="utf-8"))
        self.assertNotIn("debugger", manifest.get("permissions", []))
        self.assertIn("not-confirmed-404", APP)
        self.assertIn("fragment", APP.lower())


if __name__ == "__main__":
    unittest.main()
