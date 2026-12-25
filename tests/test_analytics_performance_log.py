import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from src.analytics.performance_checker import check_record
from src.analytics.performance_log import (
    PerformanceLog,
    PerformanceLogEntry,
    PerformanceLogError,
)
from src.analytics.performance_model import VideoPerformanceRecord, compute_metrics


def _checked(record):
    return check_record(record, compute_metrics(record))


class TestPerformanceLog(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = Path(self._tmp.name) / "video_performance_log.jsonl"

    def test_append_metric_then_read_back(self):
        log = PerformanceLog(self.path)
        record = VideoPerformanceRecord(video_title="Title A", views=100, likes=10, comments=2, previous_views=80)
        entry = PerformanceLogEntry.for_checked(record, _checked(record), is_sample=True)

        added = log.append(entry)

        self.assertTrue(added)
        entries = log.read()
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0].video_title, "Title A")
        self.assertEqual(entries[0].status, "needs_review")
        self.assertTrue(entries[0].is_sample)
        self.assertEqual(entries[0].views, 100)
        self.assertEqual(entries[0].likes, 10)

    def test_appending_the_same_row_twice_does_not_duplicate(self):
        log = PerformanceLog(self.path)
        record = VideoPerformanceRecord(video_title="Title A", views=100, likes=10, comments=2, previous_views=80)
        entry = PerformanceLogEntry.for_checked(record, _checked(record), is_sample=True)

        first = log.append(entry)
        second = log.append(entry)

        self.assertTrue(first)
        self.assertFalse(second)
        self.assertEqual(len(log.read()), 1)

    def test_changed_numbers_are_logged_as_a_new_entry(self):
        log = PerformanceLog(self.path)
        record_a = VideoPerformanceRecord(video_title="Title A", views=100, likes=10, comments=2, previous_views=80)
        log.append(PerformanceLogEntry.for_checked(record_a, _checked(record_a), is_sample=True))

        record_b = VideoPerformanceRecord(video_title="Title A", views=150, likes=15, comments=3, previous_views=100)
        added = log.append(PerformanceLogEntry.for_checked(record_b, _checked(record_b), is_sample=True))

        self.assertTrue(added)
        entries = log.read()
        self.assertEqual(len(entries), 2)
        self.assertEqual({e.views for e in entries}, {100, 150})

    def test_suspect_row_logs_its_reasons(self):
        log = PerformanceLog(self.path)
        bad = VideoPerformanceRecord(video_title="Bad", views=500, likes=800, comments=5, previous_views=500)
        log.append(PerformanceLogEntry.for_checked(bad, _checked(bad), is_sample=True))

        entries = log.read()
        self.assertEqual(entries[0].status, "suspect")
        self.assertTrue(any("bigger than views" in r for r in entries[0].reasons))

    def test_failure_entry_is_logged(self):
        log = PerformanceLog(self.path)
        entry = PerformanceLogEntry.for_failure("data file not found", is_sample=False)

        log.append(entry)

        entries = log.read()
        self.assertEqual(entries[0].kind, "failure")
        self.assertEqual(entries[0].error, "data file not found")

    def test_corrupt_log_raises_clear_error_on_read(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text("not json at all\n", encoding="utf-8")

        with self.assertRaises(PerformanceLogError):
            PerformanceLog(self.path).read()


if __name__ == "__main__":
    unittest.main()
