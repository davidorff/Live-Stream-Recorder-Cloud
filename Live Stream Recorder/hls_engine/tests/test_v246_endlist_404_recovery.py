from __future__ import annotations

import inspect
import unittest

from hls_engine.engine import (
    DedicatedHlsTsRecorder,
    HLS_ENDLIST_404_RECOVERY_WINDOW_SECONDS,
    HLS_ENDLIST_404_MANIFEST_POLL_MAX_SECONDS,
    _hls_sequence_gap_manifest_poll_seconds,
    _hls_sequence_gap_recovery_window_seconds,
)


class V246Endlist404RecoveryTests(unittest.TestCase):
    def test_endlist_same_sequence_404_gets_a_bounded_short_window(self):
        self.assertEqual(HLS_ENDLIST_404_RECOVERY_WINDOW_SECONDS, 3.0)
        self.assertEqual(
            _hls_sequence_gap_recovery_window_seconds(
                8.0, endlist=True, unavailable_status=404
            ),
            3.0,
        )
        self.assertEqual(
            _hls_sequence_gap_recovery_window_seconds(
                8.0, endlist=False, unavailable_status=404
            ),
            15.0,
        )
        self.assertEqual(
            _hls_sequence_gap_recovery_window_seconds(
                8.0, endlist=True, unavailable_status=410
            ),
            15.0,
        )

    def test_endlist_404_manifest_poll_is_bounded_and_not_busy_looped(self):
        self.assertEqual(HLS_ENDLIST_404_MANIFEST_POLL_MAX_SECONDS, 0.0)
        self.assertEqual(
            _hls_sequence_gap_manifest_poll_seconds(
                8.0, endlist=True, unavailable_status=404
            ),
            0.0,
        )
        self.assertEqual(
            _hls_sequence_gap_manifest_poll_seconds(
                3.0, endlist=True, unavailable_status=404
            ),
            0.0,
        )
        live_poll = _hls_sequence_gap_manifest_poll_seconds(
            8.0, endlist=False, unavailable_status=404
        )
        self.assertLessEqual(live_poll, 1.0)

    def test_endlist_same_sequence_404_does_not_wait_for_live_uri_rotation(self):
        source = inspect.getsource(DedicatedHlsTsRecorder._recover_missing_segment)
        marker = source.index("An ENDLIST playlist is a fixed worklist")
        block_end = source.index("# HTTP 410 means gone.", marker)
        block = source[marker:block_end]
        self.assertIn("_try_same_player_resource_refresh", block)
        self.assertIn("endlist-same-sequence-404-no-validated-same-player-resource", block)
        self.assertIn("return None, refreshed", block)
        # V256 adds a separate, explicitly ENDLIST/404-gated VOD continuation
        # after this same-sequence-only handling. Keep this V246 assertion
        # scoped to the pre-existing same-sequence retry/refresh path.
        vod_continuation = block.index("# A finite ENDLIST VOD")
        same_sequence_block = block[:vod_continuation]
        self.assertNotIn("continue", same_sequence_block)
        self.assertNotIn("time.monotonic()", same_sequence_block)
        self.assertNotIn("HLS_DEMUX_SEQUENCE_GAP_ENDLIST_404_WAITING_FOR_URI_ROTATION", source)

    def test_forced_refresh_304_tries_same_player_then_fails_without_polling(self):
        source = inspect.getsource(DedicatedHlsTsRecorder._recover_missing_segment)
        marker = source.index("304-after-unconditional-refresh")
        generic_retry = source.index(
            'if not self._wait_for_network_recovery(exc, phase="sequence-gap-manifest")',
            marker,
        )
        special = source[marker - 900:generic_retry]
        self.assertIn("HLS_DEMUX_SEQUENCE_GAP_ENDLIST_404_MANIFEST_304_NO_REUSE", special)
        self.assertIn("_try_same_player_resource_refresh", special)
        self.assertIn("endlist-same-sequence-404-manifest-304-no-validated-same-player-resource", special)
        self.assertIn("live_uri_rotation_wait=False", special)
        self.assertIn("return None, playlist", special)
        self.assertNotIn("continue", special)
        self.assertLess(marker, generic_retry)

    def test_only_a_validated_uri_for_the_exact_missing_sequence_is_consumed(self):
        source = inspect.getsource(DedicatedHlsTsRecorder._recover_missing_segment)
        self.assertIn("current_by_sequence.get(int(expected_sequence))", source)
        helper = inspect.getsource(DedicatedHlsTsRecorder._try_same_player_resource_refresh)
        self.assertIn("str(candidate_segment.uri) == str(unavailable_uri)", helper)
        self.assertIn("MpegTsInspector().inspect", source)
        self.assertIn("rotated-uri-same-sequence-payload-invalid", source)
        self.assertIn("sequence_skip=False", source)
        self.assertIn("silent_skip_forbidden=True", source)


if __name__ == "__main__":
    unittest.main(verbosity=2)
