from __future__ import annotations

import io
import sys
import unittest
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from hls_engine.single_mp4 import SingleFmp4OutputWriter


EVENT = "HLS_FMP4_SINGLE_FILE_MINOR_DECODE_OVERLAP_SUMMARY"


def _parse_detail(detail: str) -> dict[str, str]:
    return dict(
        field.split("=", 1)
        for field in detail.split("; ")
        if "=" in field
    )


def _make_writer():
    events: list[tuple[str, str]] = []
    writer = SingleFmp4OutputWriter(
        io.BytesIO(),
        diagnostic=lambda event, detail: events.append((event, detail)),
        name="overlap-log-test.mp4",
    )
    # Isolate close-time log aggregation from media finalization; the dedicated
    # media writer's integration path is independently covered by existing tests.
    writer.finalize = lambda: {"success": True, "incomplete": False}
    return writer, events


class V365Fmp4MinorOverlapLogDietTests(unittest.TestCase):
    def test_no_per_overlap_event_and_window_summary_at_250(self):
        writer, events = _make_writer()

        for index in range(250):
            track_id = 1 if index % 2 else 2
            overlap = Fraction((index // 2 % 10) + 1, 1000)
            writer._record_minor_overlap(track_id, overlap, index + 1)

        summaries = [
            _parse_detail(detail)
            for event, detail in events
            if event == EVENT
        ]
        self.assertEqual(len(summaries), 2, "one summary line per track for the 250-overlap window")
        self.assertEqual({item["scope"] for item in summaries}, {"window"})
        self.assertEqual({item["summary_sequence"] for item in summaries}, {"1"})
        self.assertEqual({item["overlap_count"] for item in summaries}, {"250"})
        self.assertEqual({item["cumulative_overlap_count"] for item in summaries}, {"250"})
        self.assertEqual({item["track_id"] for item in summaries}, {"1", "2"})
        self.assertTrue(all(item["track_overlap_count"] == "125" for item in summaries))
        self.assertTrue(all(item["average_overlap_seconds"] == "0.005400000" for item in summaries))
        self.assertTrue(all(item["max_overlap_seconds"] == "0.010000000" for item in summaries))
        self.assertTrue(all(item["allowed_overlap_seconds"] == "0.200000000" for item in summaries))
        by_track = {item["track_id"]: item for item in summaries}
        self.assertEqual(by_track["1"]["first_fragment_index"], "2")
        self.assertEqual(by_track["1"]["last_fragment_index"], "250")
        self.assertEqual(by_track["2"]["first_fragment_index"], "1")
        self.assertEqual(by_track["2"]["last_fragment_index"], "249")
        for item in summaries:
            self.assertEqual(item["source_timestamps_mutated"], "False")
            self.assertEqual(item["source_samples_dropped"], "False")
            self.assertEqual(item["source_batch_committed"], "True")

    def test_final_summary_includes_windowed_and_remaining_overlaps_per_track(self):
        writer, events = _make_writer()

        for index in range(251):
            track_id = 1 if index % 2 == 0 else 2
            overlap = Fraction((index % 7) + 1, 10000)
            writer._record_minor_overlap(track_id, overlap, 1000 + index)

        writer.close()

        summaries = [
            _parse_detail(detail)
            for event, detail in events
            if event == EVENT
        ]
        windows = [item for item in summaries if item["scope"] == "window"]
        finals = [item for item in summaries if item["scope"] == "final"]
        self.assertEqual(len(windows), 2)
        self.assertEqual(len(finals), 2)
        self.assertEqual({item["overlap_count"] for item in windows}, {"250"})
        self.assertEqual({item["overlap_count"] for item in finals}, {"251"})
        self.assertEqual({item["cumulative_overlap_count"] for item in finals}, {"251"})
        final_by_track = {item["track_id"]: item for item in finals}
        self.assertEqual(final_by_track["1"]["track_overlap_count"], "126")
        self.assertEqual(final_by_track["2"]["track_overlap_count"], "125")
        self.assertEqual(final_by_track["1"]["first_fragment_index"], "1000")
        self.assertEqual(final_by_track["1"]["last_fragment_index"], "1250")
        self.assertEqual(final_by_track["2"]["first_fragment_index"], "1001")
        self.assertEqual(final_by_track["2"]["last_fragment_index"], "1249")
        self.assertTrue(all(item["source_batch_committed"] == "True" for item in finals))

        # close() is idempotent and must not duplicate the final summary.
        writer.close()
        self.assertEqual(
            sum(1 for event, detail in events
                if event == EVENT and _parse_detail(detail)["scope"] == "final"),
            2,
        )

    def test_partial_window_is_reported_once_at_close(self):
        writer, events = _make_writer()
        for index in range(249):
            writer._record_minor_overlap(
                7,
                Fraction(1, 1000),
                50 + index,
            )
        self.assertFalse(any(event == EVENT for event, _ in events))

        writer.close()
        summaries = [
            _parse_detail(detail)
            for event, detail in events
            if event == EVENT
        ]
        self.assertEqual(len(summaries), 1)
        self.assertEqual(summaries[0]["scope"], "final")
        self.assertEqual(summaries[0]["track_overlap_count"], "249")
        self.assertEqual(summaries[0]["average_overlap_seconds"], "0.001000000")
        self.assertEqual(summaries[0]["max_overlap_seconds"], "0.001000000")
        self.assertEqual(summaries[0]["first_fragment_index"], "50")
        self.assertEqual(summaries[0]["last_fragment_index"], "298")

    def test_no_overlap_produces_no_overlap_summary(self):
        writer, events = _make_writer()
        writer.close()
        self.assertFalse(any(event == EVENT for event, _ in events))

    def test_media_commit_precedes_summary_and_overlap_policy_is_unchanged(self):
        source_path = Path(__file__).resolve().parents[1] / "hls_engine" / "single_mp4.py"
        source = source_path.read_text(encoding="utf-8")
        commit = source.index('self._write_complete(b"".join(output_units), "fragment-batch")')
        aggregate = source.index("self._record_minor_overlap(", commit)
        self.assertLess(commit, aggregate)
        self.assertIn("MAX_DECODE_OVERLAP_SECONDS = Fraction(1, 5)", source)
        self.assertIn("raise SingleMp4TimelineBoundary(logical_id, overlap)", source)
        self.assertNotIn("HLS_FMP4_SINGLE_FILE_MINOR_DECODE_OVERLAP_ACCEPTED", source)
        self.assertIn("def _emit_minor_overlap_final_summary", source)


if __name__ == "__main__":
    unittest.main(verbosity=2)
