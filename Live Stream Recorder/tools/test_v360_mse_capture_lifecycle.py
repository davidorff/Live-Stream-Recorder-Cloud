# -*- coding: utf-8 -*-
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mse_capture_lifecycle_v360 import MseCaptureLifecycleV360


CAPTURE_A = "0123456789abcdef0123456789abcdef"
CAPTURE_B = "fedcba9876543210fedcba9876543210"


class FakeClock:
    def __init__(self):
        self.value = 100.0

    def __call__(self):
        return self.value

    def advance(self, seconds):
        self.value += float(seconds)


class MseCaptureLifecycleV360Tests(unittest.TestCase):
    def setUp(self):
        self.clock = FakeClock()
        self.state = MseCaptureLifecycleV360(clock=self.clock)

    def test_quiet_or_paused_capture_is_not_terminal_without_media_source_end(self):
        self.state.note(CAPTURE_A, 1, "media-source-open")
        self.state.note(CAPTURE_A, 1, "sourcebuffer-append-start")
        self.state.note(CAPTURE_A, 1, "sourcebuffer-append-updateend")
        self.clock.advance(600.0)
        snapshot = self.state.snapshot(CAPTURE_A)
        self.assertFalse(snapshot["terminal"])
        self.assertEqual(snapshot["append_source_count"], 1)

    def test_all_append_sources_must_end_before_terminal(self):
        for source_id in (1, 2):
            self.state.note(CAPTURE_A, source_id, "media-source-open")
            self.state.note(CAPTURE_A, source_id, "sourcebuffer-append-start")
            self.state.note(CAPTURE_A, source_id, "sourcebuffer-append-updateend")
        self.state.note(CAPTURE_A, 1, "media-source-ended")
        self.assertFalse(self.state.snapshot(CAPTURE_A)["terminal"])
        self.state.note(CAPTURE_A, 2, "media-source-ended")
        snapshot = self.state.snapshot(CAPTURE_A)
        self.assertTrue(snapshot["terminal"])
        self.assertEqual(snapshot["terminal_reason"], "media-source-ended")

    def test_source_close_is_a_terminal_partial_stop_signal(self):
        self.state.note(CAPTURE_A, 1, "sourcebuffer-append-start")
        self.state.note(CAPTURE_A, 1, "media-source-closed")
        snapshot = self.state.snapshot(CAPTURE_A)
        self.assertTrue(snapshot["terminal"])
        self.assertEqual(snapshot["terminal_reason"], "media-source-closed")

    def test_reopened_media_source_cancels_terminal_state(self):
        self.state.note(CAPTURE_A, 1, "sourcebuffer-append-start")
        self.state.note(CAPTURE_A, 1, "media-source-ended")
        self.assertTrue(self.state.snapshot(CAPTURE_A)["terminal"])
        self.state.note(CAPTURE_A, 1, "media-source-open")
        self.assertFalse(self.state.snapshot(CAPTURE_A)["terminal"])

    def test_non_append_media_source_does_not_block_or_fake_terminal(self):
        self.state.note(CAPTURE_A, 1, "media-source-open")
        self.state.note(CAPTURE_A, 2, "media-source-ended")
        self.assertFalse(self.state.snapshot(CAPTURE_A)["terminal"])
        self.assertEqual(self.state.snapshot(CAPTURE_A)["append_source_count"], 0)

    def test_terminal_state_is_scoped_to_exact_capture(self):
        self.state.note(CAPTURE_A, 1, "sourcebuffer-append-start")
        self.state.note(CAPTURE_A, 1, "media-source-ended")
        self.state.note(CAPTURE_B, 1, "sourcebuffer-append-start")
        self.assertTrue(self.state.snapshot(CAPTURE_A)["terminal"])
        self.assertFalse(self.state.snapshot(CAPTURE_B)["terminal"])

    def test_invalid_capture_source_and_stage_are_rejected(self):
        self.assertFalse(self.state.note("../bad", 1, "media-source-ended"))
        self.assertFalse(self.state.note(CAPTURE_A, True, "media-source-ended"))
        self.assertFalse(self.state.note(CAPTURE_A, 1, "payload-bytes"))
        self.assertFalse(self.state.snapshot(CAPTURE_A)["terminal"])

    def test_forget_removes_only_the_requested_capture(self):
        self.state.note(CAPTURE_A, 1, "sourcebuffer-append-start")
        self.state.note(CAPTURE_B, 1, "sourcebuffer-append-start")
        self.assertTrue(self.state.forget(CAPTURE_A))
        self.assertFalse(self.state.forget(CAPTURE_A))
        self.assertEqual(self.state.snapshot(CAPTURE_A)["source_count"], 0)
        self.assertEqual(self.state.snapshot(CAPTURE_B)["source_count"], 1)


if __name__ == "__main__":
    unittest.main()
