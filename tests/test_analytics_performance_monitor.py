import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from src.analytics.performance_loader import PerformanceDataError
from src.analytics.performance_log import (
    PerformanceLog,
    PerformanceLogSaveError,
)
from src.analytics.performance_monitor import run_and_log_monitoring


class TestRunAndLogMonitoring(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.log_path = Path(self._tmp.name) / "video_performance_log.jsonl"

    def test_sample_file_logs_every_row_including_bad_ones(self):
        log = PerformanceLog(self.log_path)

        checked_rows = run_and_log_monitoring("config/video_performance.example.json", log=log)

        self.assertEqual(len(checked_rows), 6)
        entries = log.read()
        self.assertEqual(len(entries), 6)
        self.assertTrue(all(e.is_sample for e in entries))
        statuses = {e.video_title: e.status for e in entries}
        self.assertEqual(statuses["SAMPLE (bad row): Zakat Basics"], "suspect")
        self.assertEqual(statuses["SAMPLE (bad row): Ramadan Reminders"], "suspect")
        self.assertEqual(statuses["SAMPLE: The Five Pillars Explained"], "needs_review")

    def test_running_the_same_file_twice_does_not_duplicate_the_log(self):
        log = PerformanceLog(self.log_path)

        run_and_log_monitoring("config/video_performance.example.json", log=log)
        run_and_log_monitoring("config/video_performance.example.json", log=log)

        self.assertEqual(len(log.read()), 6)

    def test_missing_file_logs_a_failure_and_raises(self):
        log = PerformanceLog(self.log_path)

        with self.assertRaises(PerformanceDataError):
            run_and_log_monitoring(Path(self._tmp.name) / "does_not_exist.json", log=log)

        entries = log.read()
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0].kind, "failure")
        self.assertIn("not found", entries[0].error)

    def test_log_save_failure_is_raised_not_swallowed(self):
        log = PerformanceLog(self.log_path)

        with patch.object(PerformanceLog, "append", side_effect=PerformanceLogSaveError("disk full")):
            with self.assertRaises(PerformanceLogSaveError):
                run_and_log_monitoring("config/video_performance.example.json", log=log)


if __name__ == "__main__":
    unittest.main()
