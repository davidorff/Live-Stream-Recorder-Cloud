# -*- coding: utf-8 -*-
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mse_capture_ui_progress_v361 import MseCaptureUiProgressV361


CAPTURE_A = "0123456789abcdef0123456789abcdef"
CAPTURE_B = "fedcba9876543210fedcba9876543210"


class FakeClock:
    def __init__(self):
        self.value = 100.0

    def __call__(self):
        return self.value

    def advance(self, seconds):
        self.value += float(seconds)


class MseCaptureUiProgressV361Tests(unittest.TestCase):
    def setUp(self):
        self.clock = FakeClock()
        self.progress = MseCaptureUiProgressV361(clock=self.clock, max_captures=4)

    def test_audio_and_video_totals_are_separate_and_aggregate(self):
        self.progress.note(CAPTURE_A, "audio/mp4", 1024)
        result = self.progress.note(CAPTURE_A, "video/mp4", 4096)
        self.assertEqual(result["total_bytes"], 5120)
        self.assertEqual(result["audio_bytes"], 1024)
        self.assertEqual(result["video_bytes"], 4096)
        self.assertEqual(result["append_files"], 2)

    def test_only_fully_persisted_positive_bounded_mp4_payloads_are_counted(self):
        for mime, size in (
            ("audio/webm", 1024),
            ("video/mp4", 0),
            ("audio/mp4", 8 * 1024 * 1024 + 1),
        ):
            self.assertIsNone(self.progress.note(CAPTURE_A, mime, size))
        self.assertIsNone(self.progress.snapshot(CAPTURE_A))

    def test_capture_ids_are_isolated(self):
        self.progress.note(CAPTURE_A, "video/mp4", 3000)
        self.progress.note(CAPTURE_B, "audio/mp4", 5000)
        self.assertEqual(self.progress.snapshot(CAPTURE_A)["total_bytes"], 3000)
        self.assertEqual(self.progress.snapshot(CAPTURE_B)["total_bytes"], 5000)

    def test_duplicate_successful_notes_are_explicitly_counted_as_separate_appends(self):
        self.progress.note(CAPTURE_A, "video/mp4", 2048)
        result = self.progress.note(CAPTURE_A, "video/mp4", 2048)
        self.assertEqual(result["total_bytes"], 4096)
        self.assertEqual(result["append_files"], 2)

    def test_capture_table_is_bounded(self):
        for index in range(5):
            capture_id = f"{index:032x}"
            self.progress.note(capture_id, "audio/mp4", 100)
        self.assertIsNone(self.progress.snapshot("00000000000000000000000000000000"))
        self.assertIsNotNone(self.progress.snapshot("00000000000000000000000000000004"))

    def test_forget_is_capture_scoped(self):
        self.progress.note(CAPTURE_A, "video/mp4", 100)
        self.progress.note(CAPTURE_B, "video/mp4", 200)
        self.assertTrue(self.progress.forget(CAPTURE_A))
        self.assertFalse(self.progress.forget(CAPTURE_A))
        self.assertIsNone(self.progress.snapshot(CAPTURE_A))
        self.assertEqual(self.progress.snapshot(CAPTURE_B)["total_bytes"], 200)


if __name__ == "__main__":
    unittest.main()
