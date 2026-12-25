from __future__ import annotations

import inspect
import unittest

from hls_engine.engine import (
    DedicatedHlsTsRecorder,
    HLS_ENDLIST_404_RECOVERY_WINDOW_SECONDS,
    HLS_ENDLIST_404_UNCHANGED_MANIFEST_MAX_POLLS,
    _hls_sequence_gap_manifest_poll_seconds,
    _hls_sequence_gap_recovery_window_seconds,
)


class V250Endlist404RecoveryTests(unittest.TestCase):
    def test_endlist_404_has_short_retry_window_but_no_uri_rotation_polling(self):
        self.assertEqual(HLS_ENDLIST_404_RECOVERY_WINDOW_SECONDS, 3.0)
        self.assertEqual(HLS_ENDLIST_404_UNCHANGED_MANIFEST_MAX_POLLS, 0)
        self.assertEqual(
            _hls_sequence_gap_recovery_window_seconds(
                8.0, endlist=True, unavailable_status=404
            ),
            3.0,
        )
        self.assertEqual(
            _hls_sequence_gap_manifest_poll_seconds(
                8.0, endlist=True, unavailable_status=404
            ),
            0.0,
        )
        self.assertLessEqual(HLS_ENDLIST_404_RECOVERY_WINDOW_SECONDS, 3.0)

    def test_live_publication_recovery_window_is_unchanged(self):
        window = _hls_sequence_gap_recovery_window_seconds(
            8.0, endlist=False, unavailable_status=404
        )
        poll = _hls_sequence_gap_manifest_poll_seconds(
            8.0, endlist=False, unavailable_status=404
        )
        self.assertEqual(window, 15.0)
        self.assertLessEqual(poll, 1.0)
        self.assertGreater(poll, 0.0)

    def test_same_sequence_replacement_is_validated_before_recovery(self):
        source = inspect.getsource(DedicatedHlsTsRecorder._recover_missing_segment)
        fixed = source.index("An ENDLIST playlist is a fixed worklist")
        fixed_end = source.index("# HTTP 410 means gone.", fixed)
        block = source[fixed:fixed_end]
        self.assertIn("candidate.uri == unavailable_uri", block)
        self.assertIn("_try_same_player_resource_refresh", block)
        self.assertIn("endlist-same-sequence-404-no-validated-same-player-resource", block)
        self.assertIn("return None, refreshed", block)
        self.assertIn("continue_after_confirmed_gap", block)
        self.assertNotIn("continue\\n", block)
        self.assertNotIn("time.monotonic()", block)
        self.assertIn("sequence_skip", block)

    def test_manifest_304_still_attempts_owner_validated_same_player_resource(self):
        source = inspect.getsource(DedicatedHlsTsRecorder._recover_missing_segment)
        marker = source.index("304-after-unconditional-refresh")
        helper = source.index("_try_same_player_resource_refresh", marker)
        failed = source.index(
            "endlist-same-sequence-404-manifest-304-no-validated-same-player-resource",
            helper,
        )
        self.assertLess(marker, helper)
        self.assertLess(helper, failed)
        self.assertIn("live_uri_rotation_wait=False", source[marker:failed])
        self.assertIn("sequence_skip=False", source[marker:failed])

    def test_endlist_404_can_resume_only_after_same_player_failure_and_later_ts_validation(self):
        source = inspect.getsource(DedicatedHlsTsRecorder._recover_missing_segment)
        helper_start = source.index("def continue_after_confirmed_gap")
        helper_end = source.index("def fail_closed", helper_start)
        helper = source[helper_start:helper_end]
        self.assertIn("current_playlist.endlist", helper)
        self.assertIn('int(unavailable_status or 0) != 404', helper)
        self.assertIn("MpegTsInspector().inspect", helper)
        self.assertIn("candidate_probe.video_pid is None or candidate_probe.audio_pid is None", helper)
        self.assertIn('self.sequence_gaps.append(gap)', helper)
        self.assertIn('self._gap_resume_payload = {', helper)
        # Result metadata is assembled by run(), not by the recovery helper.
        run_source = inspect.getsource(DedicatedHlsTsRecorder.run)
        self.assertIn('"sequence_gaps": list(getattr(self, "sequence_gaps", []) or [])', run_source)
        self.assertIn('"partial_output": bool(getattr(self, "sequence_gaps", []) or [])', run_source)
        self.assertIn('"partial_output_reason"', run_source)

        endlist_start = source.index('endlist-same-sequence-404-no-validated-same-player-resource')
        # The same-player refresh call precedes this failure diagnostic by more
        # than 1,800 characters because the recovery branch records its result.
        # Anchor the assertion on the actual call and prove it occurs before the
        # later-ENDLIST continuation decision.
        same_player_refresh = source.rfind(
            "_try_same_player_resource_refresh", 0, endlist_start
        )
        later_vod = source.index("later_vod_sequences", same_player_refresh)
        continuation = source.index("continue_after_confirmed_gap", later_vod)
        self.assertGreaterEqual(same_player_refresh, 0)
        self.assertLess(same_player_refresh, later_vod)
        self.assertLess(later_vod, continuation)
        endlist_block = source[same_player_refresh:endlist_start + 900]
        self.assertIn("if replacement_segment is not None and replacement_playlist is not None:", endlist_block)
        self.assertIn("if later_vod_sequences:", endlist_block)

    def test_live_gap_continuation_still_rejects_endlist_unless_404_vod_gate(self):
        source = inspect.getsource(DedicatedHlsTsRecorder._recover_missing_segment)
        helper_start = source.index("def continue_after_confirmed_gap")
        helper_end = source.index("def fail_closed", helper_start)
        helper = source[helper_start:helper_end]
        self.assertIn("current_playlist.endlist", helper)
        self.assertIn("int(unavailable_status or 0) != 404", helper)
        self.assertIn("or resume_sequence <= int(expected_sequence)", helper)


    def test_sequence_skip_and_silent_success_are_forbidden(self):
        source = inspect.getsource(DedicatedHlsTsRecorder._recover_missing_segment)
        self.assertIn("sequence_skip=False", source)
        self.assertIn("silent_skip_forbidden=True", source)
        self.assertIn("preserve-incomplete-output-no-sequence-skip", source)
        self.assertIn("endlist-same-sequence-404-no-validated-same-player-resource", source)


if __name__ == "__main__":
    unittest.main(verbosity=2)
