from pathlib import Path
import json
import unittest

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app.py").read_text(encoding="utf-8")
SPEC = (ROOT / "LiveStreamRecorder.spec").read_text(encoding="utf-8")
VBS = (ROOT / "run_hidden.vbs").read_text(encoding="utf-8")
BATCH = (ROOT / "run.bat").read_text(encoding="utf-8")
MANIFEST = json.loads((ROOT / "edge_extension" / "manifest.json").read_text(encoding="utf-8"))
BACKGROUND = (ROOT / "edge_extension" / "background.js").read_text(encoding="utf-8")


class V366WindowsExeContractTests(unittest.TestCase):
    def test_v366_source_and_frozen_resource_roots(self):
        self.assertIn('APP_VERSION = "V366"', APP)
        self.assertIn('if getattr(sys, "frozen", False):', APP)
        self.assertIn('APP_DIR = Path(sys.executable).resolve().parent', APP)
        self.assertIn('Path(getattr(sys, "_MEIPASS", APP_DIR)).resolve()', APP)
        self.assertIn('UPDATE_CA_BUNDLE = RESOURCE_DIR / "certs" / "cacert.pem"', APP)
        self.assertIn('_VENDOR_DIR = RESOURCE_DIR / "vendor"', APP)
        self.assertEqual(
            APP.count('RESOURCE_DIR / "hls_engine" / "dist" / "remux_worker.bundle.js"'),
            6,
        )

    def test_headless_smoke_test_checks_bundled_resources_without_starting_gui(self):
        self.assertIn('def _run_lsr_packaging_smoke_test_v366():', APP)
        self.assertIn('"--lsr-packaging-smoke-test" in sys.argv', APP)
        self.assertIn('"ca_bundle": UPDATE_CA_BUNDLE.is_file()', APP)
        self.assertIn('"embedded_python_312": sys.version_info[:2] == (3, 12)', APP)
        self.assertIn('"embedded_python_x64": ctypes.sizeof(ctypes.c_void_p) == 8', APP)
        self.assertIn('"hls_worker_bundle": worker_bundle.is_file()', APP)
        self.assertIn('"edge_extension_manifest": edge_manifest.is_file()', APP)
        self.assertIn('"v360_mse_capture_lifecycle": MseCaptureLifecycleV360 is not None', APP)
        self.assertIn('"v361_mse_capture_progress": MseCaptureUiProgressV361 is not None', APP)

    def test_pyinstaller_is_single_file_and_windowless(self):
        self.assertIn('name="LiveStreamRecorder"', SPEC)
        self.assertIn('console=False', SPEC)
        self.assertIn('upx=False', SPEC)
        self.assertIn('"hls_engine/dist"', SPEC)
        self.assertIn('"vendor/urllib3"', SPEC)
        self.assertNotIn("COLLECT(", SPEC)

    def test_existing_native_host_launcher_prefers_exe_and_keeps_python_fallback(self):
        self.assertIn('packagedExePath = fso.BuildPath(baseDir, "LiveStreamRecorder.exe")', VBS)
        self.assertIn('If fso.FileExists(packagedExePath) Then', VBS)
        self.assertIn('Launching packaged V366 executable; Python discovery skipped.', VBS)
        self.assertIn("PythonCore", VBS)
        self.assertIn('appPath = fso.BuildPath(baseDir, "app.py")', VBS)
        self.assertIn("LiveStreamRecorder.exe when present", BATCH)

    def test_v362_payload_capture_and_v360_recovery_contracts_remain(self):
        self.assertIn("HLS_MSE_PAYLOAD_CAPTURE_DISABLED_V362", APP)
        self.assertIn("HLS_WORKER_PAYLOAD_CAPTURE_DISABLED_V362", APP)
        self.assertIn("recover_mse_track_payloads_v359", APP)
        self.assertIn("MseCaptureLifecycleV360", APP)
        self.assertIn("MseCaptureUiProgressV361", APP)

    def test_bridge_has_no_cdp_debugger_permission_or_calls(self):
        self.assertEqual(MANIFEST["version"], "0.53.0")
        self.assertNotIn("debugger", MANIFEST.get("permissions", []))
        self.assertNotIn("chrome.debugger", BACKGROUND)
        self.assertNotIn('"debugger"', BACKGROUND)


if __name__ == "__main__":
    unittest.main(verbosity=2)
