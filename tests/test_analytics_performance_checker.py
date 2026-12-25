import unittest

from src.analytics.performance_checker import (
    ALLOWED_METRIC_NAMES,
    PerformanceStatus,
    check_metric_name,
    check_record,
    flag_irrelevant_metric_names,
)
from src.analytics.performance_loader import load_performance_data
from src.analytics.performance_model import VideoPerformanceRecord, compute_metrics


def _checked(record):
    return check_record(record, compute_metrics(record))


class TestCheckRecord(unittest.TestCase):
    def test_normal_row_needs_review_with_no_reasons(self):
        record = VideoPerformanceRecord(video_title="Title A", views=1000, likes=100, comments=20, previous_views=800)

        checked = _checked(record)

        self.assertEqual(checked.status, PerformanceStatus.NEEDS_REVIEW)
        self.assertEqual(checked.reasons, ())

    def test_zero_views_and_zero_everything_is_not_suspect(self):
        record = VideoPerformanceRecord(video_title="Title B", views=0, likes=0, comments=0, previous_views=0)

        checked = _checked(record)

        self.assertEqual(checked.status, PerformanceStatus.NEEDS_REVIEW)

    def test_negative_likes_is_suspect_with_a_reason(self):
        record = VideoPerformanceRecord(video_title="Title C", views=300, likes=-10, comments=7, previous_views=300)

        checked = _checked(record)

        self.assertEqual(checked.status, PerformanceStatus.SUSPECT)
        self.assertTrue(any("negative" in r for r in checked.reasons))

    def test_likes_bigger_than_views_is_suspect_with_a_reason(self):
        record = VideoPerformanceRecord(video_title="Title D", views=500, likes=800, comments=5, previous_views=500)

        checked = _checked(record)

        self.assertEqual(checked.status, PerformanceStatus.SUSPECT)
        self.assertTrue(any("bigger than views" in r for r in checked.reasons))

    def test_missing_value_is_suspect_with_a_reason(self):
        # Built directly, bypassing the loader, to exercise this guard on
        # its own - the loader already refuses a file with a field like
        # this missing, but the checker must not trust its input blindly.
        record = VideoPerformanceRecord(video_title="Title E", views=None, likes=10, comments=2, previous_views=None)

        checked = _checked(record)

        self.assertEqual(checked.status, PerformanceStatus.SUSPECT)
        self.assertTrue(any("missing" in r for r in checked.reasons))

    def test_text_where_a_number_should_be_is_suspect_with_a_reason(self):
        record = VideoPerformanceRecord(video_title="Title F", views=100, likes="a lot", comments=2, previous_views=80)

        checked = _checked(record)

        self.assertEqual(checked.status, PerformanceStatus.SUSPECT)
        self.assertTrue(any("not a number" in r for r in checked.reasons))

    def test_never_returns_an_approved_status(self):
        record = VideoPerformanceRecord(video_title="Title G", views=10, likes=1, comments=1, previous_views=10)

        checked = _checked(record)

        self.assertIn(checked.status, (PerformanceStatus.NEEDS_REVIEW, PerformanceStatus.SUSPECT))


class TestFlagIrrelevantMetricNames(unittest.TestCase):
    def test_known_names_are_not_flagged(self):
        self.assertEqual(flag_irrelevant_metric_names(ALLOWED_METRIC_NAMES), ())

    def test_unknown_name_is_flagged(self):
        flagged = flag_irrelevant_metric_names(["views", "virality_score"])
        self.assertEqual(flagged, ("virality_score",))

    def test_check_metric_name(self):
        self.assertTrue(check_metric_name("engagement_rate"))
        self.assertFalse(check_metric_name("virality_score"))


class TestSampleFileFlagging(unittest.TestCase):
    """Runs the checker over the real sample file, so the two bad rows
    we put there on purpose are proven to get caught."""

    def test_sample_file_flags_exactly_the_two_bad_rows(self):
        dataset = load_performance_data("config/video_performance.example.json")

        results = {r.video_title: _checked(r) for r in dataset.records}
        suspect_titles = {title for title, checked in results.items()
                           if checked.status == PerformanceStatus.SUSPECT}

        self.assertEqual(suspect_titles, {
            "SAMPLE (bad row): Zakat Basics",
            "SAMPLE (bad row): Ramadan Reminders",
        })

        zakat = results["SAMPLE (bad row): Zakat Basics"]
        self.assertTrue(any("bigger than views" in r for r in zakat.reasons))

        ramadan = results["SAMPLE (bad row): Ramadan Reminders"]
        self.assertTrue(any("negative" in r for r in ramadan.reasons))


if __name__ == "__main__":
    unittest.main()
