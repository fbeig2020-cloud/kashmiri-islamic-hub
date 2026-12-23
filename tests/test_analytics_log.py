import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from src.analytics.analyzer import AudienceAnalyzer, PracticeAnalyzer
from src.analytics.insights import AnalysisError, run_and_log_analysis
from src.analytics.log import (
    AudienceInsightLog,
    AudienceInsightSaveError,
    InsightLogEntry,
)
from src.analytics.model import AudienceRecord, Insight, InsightStatus


def make_records():
    return (
        AudienceRecord(
            video_title="The Five Pillars Explained",
            topic="pillars_of_islam",
            views=1200,
            likes=150,
            comments=("very clear",),
        ),
        AudienceRecord(
            video_title="Kashmiri Du'a for Travel",
            topic="dua",
            views=430,
            likes=60,
            comments=("helped me",),
        ),
    )


class FailingAnalyzer(AudienceAnalyzer):
    name = "stub"

    def analyze(self, records):
        raise RuntimeError("boom")


class TestAudienceInsightLog(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = Path(self._tmp.name) / "audience_insight_log.jsonl"

    def _insight(self, topic="dua"):
        return Insight(
            statement="Dua videos are popular",
            topic=topic,
            support=("Kashmiri Du'a for Travel",),
            analyzer_name="practice",
            is_sample=True,
        )

    def test_append_insight_then_read_back(self):
        log = AudienceInsightLog(self.path)
        entry = InsightLogEntry.for_insight(self._insight(), "practice", True)

        added = log.append(entry)

        self.assertTrue(added)
        entries = log.read()
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0].kind, "insight")
        self.assertEqual(entries[0].topic, "dua")

    def test_duplicate_insight_is_not_added_twice(self):
        log = AudienceInsightLog(self.path)
        entry = InsightLogEntry.for_insight(self._insight(), "practice", True)

        first = log.append(entry)
        second = log.append(entry)

        self.assertTrue(first)
        self.assertFalse(second)
        self.assertEqual(len(log.read()), 1)

    def test_suspect_insight_is_logged_with_its_reason(self):
        log = AudienceInsightLog(self.path)
        suspect = self._insight().flagged_as_suspect(("topic not in data",))
        entry = InsightLogEntry.for_insight(suspect, "practice", True)

        log.append(entry)

        entries = log.read()
        self.assertEqual(entries[0].status, "suspect")
        self.assertEqual(entries[0].suspect_reasons, ("topic not in data",))

    def test_failure_is_logged(self):
        log = AudienceInsightLog(self.path)
        entry = InsightLogEntry.for_failure("no audience data to analyze", "practice", False)

        added = log.append(entry)

        self.assertTrue(added)
        entries = log.read()
        self.assertEqual(entries[0].kind, "failure")
        self.assertEqual(entries[0].error, "no audience data to analyze")

    def test_save_error_on_unwritable_path(self):
        log = AudienceInsightLog(self.path / "nested" / "too" / "deep.jsonl")
        with patch.object(Path, "mkdir", side_effect=OSError("disk full")):
            with self.assertRaises(AudienceInsightSaveError):
                log.append(InsightLogEntry.for_insight(self._insight(), "practice", True))


class TestRunAndLogAnalysis(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = Path(self._tmp.name) / "audience_insight_log.jsonl"

    def test_successful_run_logs_every_insight(self):
        log = AudienceInsightLog(self.path)
        records = make_records()

        insights = run_and_log_analysis(records, PracticeAnalyzer(), is_sample=True, log=log)

        self.assertEqual(len(insights), 1)
        logged = log.read()
        self.assertEqual(len(logged), len(insights))
        self.assertEqual(logged[0].kind, "insight")

    def test_running_same_analysis_twice_does_not_duplicate_log_lines(self):
        log = AudienceInsightLog(self.path)
        records = make_records()

        run_and_log_analysis(records, PracticeAnalyzer(), is_sample=True, log=log)
        run_and_log_analysis(records, PracticeAnalyzer(), is_sample=True, log=log)

        self.assertEqual(len(log.read()), 1)

    def test_failed_analysis_is_logged_and_still_raises(self):
        log = AudienceInsightLog(self.path)
        records = make_records()

        with self.assertRaises(AnalysisError):
            run_and_log_analysis(records, FailingAnalyzer(), log=log)

        logged = log.read()
        self.assertEqual(len(logged), 1)
        self.assertEqual(logged[0].kind, "failure")

    def test_no_data_failure_is_logged_once_even_if_run_twice(self):
        log = AudienceInsightLog(self.path)

        with self.assertRaises(AnalysisError):
            run_and_log_analysis((), PracticeAnalyzer(), log=log)
        with self.assertRaises(AnalysisError):
            run_and_log_analysis((), PracticeAnalyzer(), log=log)

        self.assertEqual(len(log.read()), 1)

    def test_log_save_failure_is_raised_and_insights_not_returned(self):
        records = make_records()
        log = AudienceInsightLog(self.path)

        with patch.object(AudienceInsightLog, "append", side_effect=AudienceInsightSaveError("disk full")):
            with self.assertRaises(AudienceInsightSaveError):
                run_and_log_analysis(records, PracticeAnalyzer(), log=log)


if __name__ == "__main__":
    unittest.main()
