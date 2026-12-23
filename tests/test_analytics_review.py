import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from src.analytics.log import AudienceInsightLog, InsightLogEntry
from src.analytics.model import Insight
from src.analytics.review import (
    InvalidReviewerError,
    NoteRequiredError,
    UnknownInsightError,
    list_awaiting_review,
    list_needs_correction,
    review_insight,
)
from src.analytics.review_log import ReviewConflictError, ReviewDecision, ReviewLog
from src.scripts.publisher import ManagerListError, NotAManagerError


def make_insight(topic="dua", support=("some video",)):
    return Insight(
        statement="Dua videos are popular",
        topic=topic,
        support=support,
        analyzer_name="practice",
        is_sample=True,
    )


class TestInsightReview(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)
        self.insight_log = AudienceInsightLog(self.dir / "insights.jsonl")
        self.review_log = ReviewLog(self.dir / "reviews.jsonl")
        self.managers = ["Farha"]

    def _log_insight(self, insight):
        entry = InsightLogEntry.for_insight(insight, "practice", True)
        self.insight_log.append(entry)
        return entry.key

    def test_content_manager_can_mark_correct(self):
        key = self._log_insight(make_insight())

        added = review_insight(
            key, ReviewDecision.CORRECT, "Farha",
            insight_log=self.insight_log, review_log=self.review_log, managers=self.managers)

        self.assertTrue(added)
        self.assertEqual(len(self.review_log.read()), 1)

    def test_non_manager_is_refused(self):
        key = self._log_insight(make_insight())

        with self.assertRaises(NotAManagerError):
            review_insight(
                key, ReviewDecision.CORRECT, "Someone Else",
                insight_log=self.insight_log, review_log=self.review_log, managers=self.managers)

    def test_blank_reviewer_is_refused(self):
        key = self._log_insight(make_insight())

        with self.assertRaises(InvalidReviewerError):
            review_insight(
                key, ReviewDecision.CORRECT, "  ",
                insight_log=self.insight_log, review_log=self.review_log, managers=self.managers)

    def test_missing_manager_list_file_is_refused(self):
        key = self._log_insight(make_insight())
        missing = self.dir / "no_such_managers.json"

        with self.assertRaises(ManagerListError):
            with_patched_loader(missing, lambda: review_insight(
                key, ReviewDecision.CORRECT, "Farha",
                insight_log=self.insight_log, review_log=self.review_log, managers=None))

    def test_broken_manager_list_file_is_refused(self):
        key = self._log_insight(make_insight())
        broken = self.dir / "broken_managers.json"
        broken.write_text("not json", encoding="utf-8")

        with self.assertRaises(ManagerListError):
            with_patched_loader(broken, lambda: review_insight(
                key, ReviewDecision.CORRECT, "Farha",
                insight_log=self.insight_log, review_log=self.review_log, managers=None))

    def test_needs_correction_requires_a_note(self):
        key = self._log_insight(make_insight())

        with self.assertRaises(NoteRequiredError):
            review_insight(
                key, ReviewDecision.NEEDS_CORRECTION, "Farha", note="",
                insight_log=self.insight_log, review_log=self.review_log, managers=self.managers)

    def test_needs_correction_with_note_is_saved(self):
        key = self._log_insight(make_insight())

        added = review_insight(
            key, ReviewDecision.NEEDS_CORRECTION, "Farha", note="topic is wrong",
            insight_log=self.insight_log, review_log=self.review_log, managers=self.managers)

        self.assertTrue(added)
        entries = self.review_log.read()
        self.assertEqual(entries[0].note, "topic is wrong")

    def test_marking_suspect_insight_correct_requires_a_note(self):
        suspect = make_insight().flagged_as_suspect(("topic not in data",))
        key = self._log_insight(suspect)

        with self.assertRaises(NoteRequiredError):
            review_insight(
                key, ReviewDecision.CORRECT, "Farha", note="",
                insight_log=self.insight_log, review_log=self.review_log, managers=self.managers)

        # with a note, it is accepted
        added = review_insight(
            key, ReviewDecision.CORRECT, "Farha", note="checked manually, it's fine",
            insight_log=self.insight_log, review_log=self.review_log, managers=self.managers)
        self.assertTrue(added)

    def test_unknown_insight_cannot_be_reviewed(self):
        with self.assertRaises(UnknownInsightError):
            review_insight(
                "not-a-real-key", ReviewDecision.CORRECT, "Farha",
                insight_log=self.insight_log, review_log=self.review_log, managers=self.managers)

    def test_same_decision_twice_is_a_no_op(self):
        key = self._log_insight(make_insight())

        first = review_insight(
            key, ReviewDecision.CORRECT, "Farha",
            insight_log=self.insight_log, review_log=self.review_log, managers=self.managers)
        second = review_insight(
            key, ReviewDecision.CORRECT, "Farha",
            insight_log=self.insight_log, review_log=self.review_log, managers=self.managers)

        self.assertTrue(first)
        self.assertFalse(second)
        self.assertEqual(len(self.review_log.read()), 1)

    def test_different_decision_for_same_insight_is_refused(self):
        key = self._log_insight(make_insight())

        review_insight(
            key, ReviewDecision.CORRECT, "Farha",
            insight_log=self.insight_log, review_log=self.review_log, managers=self.managers)

        with self.assertRaises(ReviewConflictError):
            review_insight(
                key, ReviewDecision.NEEDS_CORRECTION, "Farha", note="actually wrong",
                insight_log=self.insight_log, review_log=self.review_log, managers=self.managers)

    def test_insight_log_is_never_modified_by_review(self):
        key = self._log_insight(make_insight())
        before = self.insight_log.path.read_bytes()

        review_insight(
            key, ReviewDecision.CORRECT, "Farha",
            insight_log=self.insight_log, review_log=self.review_log, managers=self.managers)

        after = self.insight_log.path.read_bytes()
        self.assertEqual(before, after)

    def test_list_awaiting_review(self):
        key1 = self._log_insight(make_insight(topic="dua"))
        key2 = self._log_insight(make_insight(topic="fasting", support=("another video",)))

        review_insight(
            key1, ReviewDecision.CORRECT, "Farha",
            insight_log=self.insight_log, review_log=self.review_log, managers=self.managers)

        waiting = list_awaiting_review(self.insight_log, self.review_log)

        self.assertEqual(len(waiting), 1)
        self.assertEqual(waiting[0].key, key2)

    def test_list_needs_correction(self):
        key1 = self._log_insight(make_insight(topic="dua"))
        key2 = self._log_insight(make_insight(topic="fasting", support=("another video",)))

        review_insight(
            key1, ReviewDecision.NEEDS_CORRECTION, "Farha", note="wrong topic",
            insight_log=self.insight_log, review_log=self.review_log, managers=self.managers)
        review_insight(
            key2, ReviewDecision.CORRECT, "Farha",
            insight_log=self.insight_log, review_log=self.review_log, managers=self.managers)

        flagged = list_needs_correction(self.insight_log, self.review_log)

        self.assertEqual(len(flagged), 1)
        insight, review = flagged[0]
        self.assertEqual(insight.key, key1)
        self.assertEqual(review.note, "wrong topic")


def with_patched_loader(path, fn):
    from src.analytics import review
    from src.scripts.publisher import load_content_managers as real_loader
    original = review.load_content_managers
    review.load_content_managers = lambda p=path: real_loader(p)
    try:
        return fn()
    finally:
        review.load_content_managers = original


if __name__ == "__main__":
    unittest.main()
