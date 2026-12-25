import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from src.analytics.performance_explainer import Explanation, ExplanationStatus
from src.analytics.performance_explanation_log import (
    ExplanationLog,
    ExplanationLogEntry,
    ExplanationLogError,
)


class TestExplanationLog(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = Path(self._tmp.name) / "explanations.jsonl"

    def _explanation(self, statement="Views grew by 200."):
        return Explanation(
            video_title="Title A", statement=statement, metric_focus="view_growth",
            explainer_name="practice", is_sample=True,
        )

    def test_append_then_read_back(self):
        log = ExplanationLog(self.path)
        entry = ExplanationLogEntry.for_explanation(self._explanation())

        added = log.append(entry)

        self.assertTrue(added)
        entries = log.read()
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0].video_title, "Title A")
        self.assertEqual(entries[0].status, "needs_review")

    def test_appending_the_same_explanation_twice_does_not_duplicate(self):
        log = ExplanationLog(self.path)
        entry = ExplanationLogEntry.for_explanation(self._explanation())

        first = log.append(entry)
        second = log.append(entry)

        self.assertTrue(first)
        self.assertFalse(second)
        self.assertEqual(len(log.read()), 1)

    def test_changed_statement_is_logged_as_a_new_entry(self):
        log = ExplanationLog(self.path)
        log.append(ExplanationLogEntry.for_explanation(self._explanation("Views grew by 200.")))
        added = log.append(ExplanationLogEntry.for_explanation(self._explanation("Views grew by 300.")))

        self.assertTrue(added)
        self.assertEqual(len(log.read()), 2)

    def test_failure_entry_is_logged(self):
        log = ExplanationLog(self.path)
        entry = ExplanationLogEntry.for_failure("Title A", "timed out", "gemini", True)

        log.append(entry)

        entries = log.read()
        self.assertEqual(entries[0].kind, "failure")
        self.assertEqual(entries[0].error, "timed out")

    def test_suspect_explanation_logs_its_reasons(self):
        log = ExplanationLog(self.path)
        suspect = self._explanation().flagged_as_suspect(("mentions a number that does not match",))
        log.append(ExplanationLogEntry.for_explanation(suspect))

        entries = log.read()
        self.assertEqual(entries[0].status, "suspect")
        self.assertIn("mentions a number", entries[0].reasons[0])

    def test_corrupt_log_raises_clear_error_on_read(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text("not json at all\n", encoding="utf-8")

        with self.assertRaises(ExplanationLogError):
            ExplanationLog(self.path).read()


if __name__ == "__main__":
    unittest.main()
