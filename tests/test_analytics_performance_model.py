import unittest

from src.analytics.performance_model import VideoPerformanceRecord, compute_metrics


class TestComputeMetrics(unittest.TestCase):
    def test_normal_row_gets_engagement_rate_and_growth(self):
        record = VideoPerformanceRecord(
            video_title="Title A", views=1000, likes=100, comments=20, previous_views=800,
        )

        metrics = compute_metrics(record)

        self.assertEqual(metrics.video_title, "Title A")
        self.assertAlmostEqual(metrics.engagement_rate, 0.12)
        self.assertEqual(metrics.view_growth, 200)

    def test_zero_views_gives_no_engagement_rate_not_a_made_up_number(self):
        record = VideoPerformanceRecord(
            video_title="Title B", views=0, likes=0, comments=0, previous_views=0,
        )

        metrics = compute_metrics(record)

        self.assertIsNone(metrics.engagement_rate)
        self.assertEqual(metrics.view_growth, 0)  # 0 - 0 is still a sound number

    def test_missing_previous_views_gives_no_growth(self):
        record = VideoPerformanceRecord(
            video_title="Title C", views=500, likes=50, comments=5, previous_views=None,
        )

        metrics = compute_metrics(record)

        self.assertIsNotNone(metrics.engagement_rate)
        self.assertIsNone(metrics.view_growth)

    def test_bad_row_with_negative_likes_still_computes_without_crashing(self):
        """A bad number does not crash the math - it is still flagged
        later, by the checker, not rejected here."""
        record = VideoPerformanceRecord(
            video_title="SAMPLE (bad row): Zakat Basics", views=500, likes=800, comments=5, previous_views=500,
        )

        metrics = compute_metrics(record)

        # likes (800) > views (500): the rate is a real number, just an
        # impossible one - that is the checker's job to catch, not ours.
        self.assertAlmostEqual(metrics.engagement_rate, 1.61)
        self.assertEqual(metrics.view_growth, 0)

    def test_bad_row_with_negative_likes_value(self):
        record = VideoPerformanceRecord(
            video_title="SAMPLE (bad row): Ramadan Reminders", views=300, likes=-10, comments=7, previous_views=300,
        )

        metrics = compute_metrics(record)

        self.assertIsNotNone(metrics.engagement_rate)  # computed, not crashed
        self.assertEqual(metrics.view_growth, 0)


if __name__ == "__main__":
    unittest.main()
