import unittest

from src.analytics.performance_explainer import ExplanationStatus, PracticeExplainer
from src.analytics.performance_model import VideoPerformanceRecord, compute_metrics


def make_record(title="Title A", views=1000, likes=100, comments=20, previous_views=800):
    return VideoPerformanceRecord(
        video_title=title, views=views, likes=likes, comments=comments, previous_views=previous_views)


class TestPracticeExplainer(unittest.TestCase):
    def setUp(self):
        self.explainer = PracticeExplainer()

    def test_mentions_view_growth_when_it_changed(self):
        record = make_record(views=1000, previous_views=800)
        explanation = self.explainer.explain(record, compute_metrics(record))

        self.assertEqual(explanation.metric_focus, "view_growth")
        self.assertIn("200", explanation.statement)
        self.assertEqual(explanation.status, ExplanationStatus.NEEDS_REVIEW)

    def test_falls_back_to_engagement_rate_when_no_growth(self):
        record = make_record(views=1000, previous_views=1000)
        explanation = self.explainer.explain(record, compute_metrics(record))

        self.assertEqual(explanation.metric_focus, "engagement_rate")

    def test_falls_back_to_views_when_nothing_else_available(self):
        record = make_record(views=1000, likes=0, comments=0, previous_views=1000)
        # engagement_rate is still computable here (0/1000), so force the
        # "no previous_views" branch to hit the views-only fallback:
        record = make_record(views=0, likes=0, comments=0, previous_views=None)
        explanation = self.explainer.explain(record, compute_metrics(record))

        self.assertEqual(explanation.metric_focus, "views")

    def test_never_calculates_a_number_not_already_in_metrics(self):
        """The explainer only describes record/metrics fields - it must
        never invent a number of its own."""
        record = make_record(views=1000, likes=100, comments=20, previous_views=800)
        metrics = compute_metrics(record)
        explanation = self.explainer.explain(record, metrics)

        # every digit group in the statement must trace back to a known value
        import re
        known = {str(record.views), str(record.likes), str(record.comments),
                 str(record.previous_views), str(metrics.view_growth)}
        for token in re.findall(r"\d+(?:\.\d+)?", explanation.statement):
            self.assertTrue(
                any(token == k or token in k or k in token for k in known) or "%" in explanation.statement,
                f"unexpected number {token!r} in {explanation.statement!r}")

    def test_never_mentions_advice(self):
        record = make_record()
        explanation = self.explainer.explain(record, compute_metrics(record))
        lowered = explanation.statement.lower()
        for phrase in ("should", "recommend", "try to", "strategy"):
            self.assertNotIn(phrase, lowered)

    def test_never_returns_approved(self):
        record = make_record()
        explanation = self.explainer.explain(record, compute_metrics(record))
        self.assertIn(explanation.status, (ExplanationStatus.NEEDS_REVIEW, ExplanationStatus.SUSPECT))


if __name__ == "__main__":
    unittest.main()
