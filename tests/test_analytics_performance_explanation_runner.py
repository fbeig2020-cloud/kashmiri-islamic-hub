import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from src.analytics.performance_explainer import Explanation, ExplanationStatus, PerformanceExplainer, PracticeExplainer
from src.analytics.performance_explanation_log import ExplanationLog
from src.analytics.performance_explanation_runner import run_and_log_explanations
from src.analytics.performance_model import VideoPerformanceRecord


def make_record(title="Title A", views=1000, likes=100, comments=20, previous_views=800):
    return VideoPerformanceRecord(
        video_title=title, views=views, likes=likes, comments=comments, previous_views=previous_views)


class FailingExplainer(PerformanceExplainer):
    name = "stub"

    def explain(self, record, metrics):
        raise RuntimeError("timed out")


class HalfFailingExplainer(PerformanceExplainer):
    """Fails only for one particular video, to prove one bad row does
    not stop the others."""
    name = "stub"

    def explain(self, record, metrics):
        if record.video_title == "Bad Video":
            raise RuntimeError("timed out")
        return Explanation(
            video_title=record.video_title, statement="Views look steady.",
            metric_focus="views", explainer_name=self.name, is_sample=True,
        )


class TestRunAndLogExplanations(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.log = ExplanationLog(Path(self._tmp.name) / "explanations.jsonl")

    def test_happy_path_logs_and_returns_explanations(self):
        record = make_record()
        results = run_and_log_explanations((record,), PracticeExplainer(), is_sample=True, log=self.log)

        self.assertEqual(len(results), 1)
        title, explanation, error = results[0]
        self.assertEqual(title, "Title A")
        self.assertIsNone(error)
        self.assertIsNotNone(explanation)
        self.assertEqual(explanation.is_sample, True)

        logged = self.log.read()
        self.assertEqual(len(logged), 1)
        self.assertEqual(logged[0].kind, "explanation")

    def test_explainer_failure_is_logged_and_numbers_are_untouched(self):
        record = make_record()
        results = run_and_log_explanations((record,), FailingExplainer(), is_sample=True, log=self.log)

        self.assertEqual(len(results), 1)
        title, explanation, error = results[0]
        self.assertEqual(title, "Title A")
        self.assertIsNone(explanation)
        self.assertIn("timed out", error)

        logged = self.log.read()
        self.assertEqual(len(logged), 1)
        self.assertEqual(logged[0].kind, "failure")
        self.assertIn("timed out", logged[0].error)

    def test_one_failing_row_does_not_stop_the_others(self):
        good = make_record(title="Good Video")
        bad = make_record(title="Bad Video")

        results = run_and_log_explanations(
            (good, bad), HalfFailingExplainer(), is_sample=True, log=self.log)

        by_title = {title: (explanation, error) for title, explanation, error in results}
        self.assertIsNotNone(by_title["Good Video"][0])
        self.assertIsNone(by_title["Good Video"][1])
        self.assertIsNone(by_title["Bad Video"][0])
        self.assertIsNotNone(by_title["Bad Video"][1])

        logged = self.log.read()
        self.assertEqual(len(logged), 2)

    def test_running_twice_does_not_duplicate_the_log(self):
        record = make_record()
        run_and_log_explanations((record,), PracticeExplainer(), is_sample=True, log=self.log)
        run_and_log_explanations((record,), PracticeExplainer(), is_sample=True, log=self.log)

        self.assertEqual(len(self.log.read()), 1)

    def test_never_returns_approved(self):
        record = make_record()
        results = run_and_log_explanations((record,), PracticeExplainer(), is_sample=True, log=self.log)
        _, explanation, _ = results[0]
        self.assertIn(explanation.status, (ExplanationStatus.NEEDS_REVIEW, ExplanationStatus.SUSPECT))


if __name__ == "__main__":
    unittest.main()
