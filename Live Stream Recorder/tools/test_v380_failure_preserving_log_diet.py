import unittest

from hls_diagnostic_policy_v380 import FailurePreservingLogDietV380


class FailurePreservingLogDietV380Tests(unittest.TestCase):
    def setUp(self):
        self.policy = FailurePreservingLogDietV380()

    def test_success_heartbeat_is_aggregated_without_dropping_event_count(self):
        for i in range(5):
            result = self.policy.process(
                "WEBRTC_AUDIO_RTP_HEARTBEAT", 
                "job=job12345; status=audio_rtp_heartbeat; capture_not_blocked=True; packets=100",
                f"2027-01-02 10:00:0{i}", epoch=1800000000
            )
            self.assertEqual(result, [])
        rows = self.policy.flush()
        summaries = [r for r in rows if r[0] == "WEBRTC_AUDIO_RTP_HEARTBEAT_SUMMARY_V380"]
        self.assertEqual(len(summaries), 1)
        self.assertIn("event_count=5", summaries[0][1])

    def test_duplicate_command_heartbeat_is_aggregated(self):
        self.assertEqual(self.policy.process(
            "WEBRTC_COMMAND_STATUS", "job=job12345; status=audio_rtp_heartbeat",
            "t1", epoch=1800000000
        ), [])
        rows = self.policy.flush()
        self.assertIn("duplicate_command_status_count=1", rows[-1][1])

    def test_stalled_and_track_state_events_remain_individual(self):
        for status in ("audio_rtp_stalled", "audio_track_muted", "audio_track_unmuted"):
            event = "WEBRTC_AUDIO_RTP_HEARTBEAT" if status == "audio_rtp_stalled" else "WEBRTC_AUDIO_TRACK_STATE"
            rows = self.policy.process(event, f"job=job12345; status={status}", "t", epoch=1800000000)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0][0], event)

    def test_player_and_frame_success_milestones_remain_individual(self):
        for event, detail in (
            ("BROWSER_PLAYER_STATE", "event=playing; paused=False"),
            ("BROWSER_PLAYER_TRACE_REGISTRATION", "event=frame-register-accepted; document_id_match=True"),
        ):
            rows = self.policy.process(event, detail, "t", epoch=1800000000)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0][0], event)

    def test_unknown_and_failure_events_fail_open(self):
        cases = (
            ("NEW_UNCLASSIFIED_EVENT", "x=y"),
            ("WEBRTC_AUDIO_RTP_HEARTBEAT", "job=job12345; status=audio_rtp_stalled; error=timeout"),
            ("HLS_DISK_INITIAL_PREFLIGHT_FAILED", "http_status=403; retry=1"),
            ("MP4_FINAL_VALIDATION_FAILED", "reason=decode_error"),
        )
        for event, detail in cases:
            rows = self.policy.process(event, detail, "t", epoch=1800000000)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0][0], event)

    def test_summary_failure_fallback_does_not_change_runtime_events(self):
        original = ("WEBRTC_AUDIO_RTP_HEARTBEAT", "job=job12345; status=audio_rtp_heartbeat; capture_not_blocked=True", "t", "host")
        self.policy.process(original[0], original[1], original[2], original[3], epoch=1800000000)
        rows = self.policy.flush()
        self.assertTrue(any(r[0] == "WEBRTC_AUDIO_RTP_HEARTBEAT_SUMMARY_V380" for r in rows))


if __name__ == "__main__":
    unittest.main()
