import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from src.analytics.performance_checker import check_record
from src.analytics.performance_log import PerformanceLog, PerformanceLogEntry
from src.analytics.performance_model import VideoPerformanceRecord, compute_metrics
from src.analytics.performance_review import (
    InvalidReviewerError,
    NoteRequiredError,
    UnknownRowError,
    list_awaiting_review,
    list_needs_correction,
    review_row,
)
from src.analytics.review_log import ReviewConflictError, ReviewDecision, ReviewLog
from src.scripts.publisher import NotAManagerError


def make_record(title="Title A", views=100, likes=10, comments=2, previous_views=80):
    return VideoPerformanceRecord(
        video_title=title, views=views, likes=likes, comments=comments, previous_views=previous_views)


class TestPerformanceReview(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)
        self.perf_log = PerformanceLog(self.dir / "performance.jsonl")
        self.review_log = ReviewLog(self.dir / "reviews.jsonl")
        self.managers = ["Farha"]

    def _log_row(self, record):
        checked = check_record(record, compute_metrics(record))
        entry = PerformanceLogEntry.for_checked(record, checked, is_sample=True)
        self.perf_log.append(entry)
        return entry.key

    def test_content_manager_can_mark_a_needs_review_row_correct(self):
        key = self._log_row(make_record())

        added = review_row(
            key, ReviewDecision.CORRECT, "Farha",
            perf_log=self.perf_log, review_log=self.review_log, managers=self.managers)

        self.assertTrue(added)
        self.assertEqual(len(self.review_log.read()), 1)

    def test_content_manager_can_mark_a_normal_looking_row_needs_correction(self):
        # not flagged suspect by the checker, still reviewable
        key = self._log_row(make_record())

        added = review_row(
            key, ReviewDecision.NEEDS_CORRECTION, "Farha", note="the real views were higher",
            perf_log=self.perf_log, review_log=self.review_log, managers=self.managers)

        self.assertTrue(added)

    def test_content_manager_can_review_a_suspect_row_too(self):
        key = self._log_row(make_record(likes=800, views=500))  # likes > views: suspect

        added = review_row(
            key, ReviewDecision.NEEDS_CORRECTION, "Farha", note="likes were miscounted",
            perf_log=self.perf_log, review_log=self.review_log, managers=self.managers)

        self.assertTrue(added)

    def test_non_manager_is_refused(self):
        key = self._log_row(make_record())

        with self.assertRaises(NotAManagerError):
            review_row(
                key, ReviewDecision.CORRECT, "Someone Else",
                perf_log=self.perf_log, review_log=self.review_log, managers=self.managers)

    def test_blank_reviewer_is_refused(self):
        key = self._log_row(make_record())

        with self.assertRaises(InvalidReviewerError):
            review_row(
                key, ReviewDecision.CORRECT, "  ",
                perf_log=self.perf_log, review_log=self.review_log, managers=self.managers)

    def test_needs_correction_requires_a_note(self):
        key = self._log_row(make_record())

        with self.assertRaises(NoteRequiredError):
            review_row(
                key, ReviewDecision.NEEDS_CORRECTION, "Farha", note="",
                perf_log=self.perf_log, review_log=self.review_log, managers=self.managers)

    def test_unknown_row_cannot_be_reviewed(self):
        with self.assertRaises(UnknownRowError):
            review_row(
                "not-a-real-key", ReviewDecision.CORRECT, "Farha",
                perf_log=self.perf_log, review_log=self.review_log, managers=self.managers)

    def test_same_decision_twice_is_a_no_op(self):
        key = self._log_row(make_record())

        first = review_row(
            key, ReviewDecision.CORRECT, "Farha",
            perf_log=self.perf_log, review_log=self.review_log, managers=self.managers)
        second = review_row(
            key, ReviewDecision.CORRECT, "Farha",
            perf_log=self.perf_log, review_log=self.review_log, managers=self.managers)

        self.assertTrue(first)
        self.assertFalse(second)
        self.assertEqual(len(self.review_log.read()), 1)

    def test_a_different_decision_for_the_same_row_is_refused(self):
        key = self._log_row(make_record())

        review_row(
            key, ReviewDecision.CORRECT, "Farha",
            perf_log=self.perf_log, review_log=self.review_log, managers=self.managers)

        with self.assertRaises(ReviewConflictError):
            review_row(
                key, ReviewDecision.NEEDS_CORRECTION, "Farha", note="actually wrong",
                perf_log=self.perf_log, review_log=self.review_log, managers=self.managers)

    def test_performance_log_is_never_modified_by_review(self):
        key = self._log_row(make_record())
        before = self.perf_log.path.read_bytes()

        review_row(
            key, ReviewDecision.CORRECT, "Farha",
            perf_log=self.perf_log, review_log=self.review_log, managers=self.managers)

        after = self.perf_log.path.read_bytes()
        self.assertEqual(before, after)

    def test_changed_numbers_produce_a_new_row_that_needs_its_own_review(self):
        key_old = self._log_row(make_record(views=100))
        review_row(
            key_old, ReviewDecision.CORRECT, "Farha",
            perf_log=self.perf_log, review_log=self.review_log, managers=self.managers)

        key_new = self._log_row(make_record(views=150))  # same video, different numbers

        self.assertNotEqual(key_old, key_new)
        waiting = list_awaiting_review(self.perf_log, self.review_log)
        self.assertEqual([entry.key for entry in waiting], [key_new])

    def test_list_awaiting_review(self):
        key1 = self._log_row(make_record(title="Video 1"))
        key2 = self._log_row(make_record(title="Video 2", views=200))

        review_row(
            key1, ReviewDecision.CORRECT, "Farha",
            perf_log=self.perf_log, review_log=self.review_log, managers=self.managers)

        waiting = list_awaiting_review(self.perf_log, self.review_log)

        self.assertEqual(len(waiting), 1)
        self.assertEqual(waiting[0].key, key2)

    def test_list_needs_correction(self):
        key1 = self._log_row(make_record(title="Video 1"))
        key2 = self._log_row(make_record(title="Video 2", views=200))

        review_row(
            key1, ReviewDecision.NEEDS_CORRECTION, "Farha", note="wrong views",
            perf_log=self.perf_log, review_log=self.review_log, managers=self.managers)
        review_row(
            key2, ReviewDecision.CORRECT, "Farha",
            perf_log=self.perf_log, review_log=self.review_log, managers=self.managers)

        flagged = list_needs_correction(self.perf_log, self.review_log)

        self.assertEqual(len(flagged), 1)
        row, review = flagged[0]
        self.assertEqual(row.key, key1)
        self.assertEqual(review.note, "wrong views")
        self.assertEqual(review.reviewer, "Farha")


if __name__ == "__main__":
    unittest.main()
