import unittest

from src.analytics.performance_explainer import Explanation, ExplanationStatus
from src.analytics.performance_explanation_checker import check_explanation
from src.analytics.performance_model import VideoPerformanceRecord, compute_metrics


def make_record(views=1000, likes=100, comments=20, previous_views=800):
    return VideoPerformanceRecord(
        video_title="Title A", views=views, likes=likes, comments=comments, previous_views=previous_views)


def make_explanation(statement, metric_focus="views"):
    return Explanation(
        video_title="Title A", statement=statement, metric_focus=metric_focus,
        explainer_name="test", is_sample=True,
    )


class TestCheckExplanation(unittest.TestCase):
    def test_grounded_statement_is_needs_review(self):
        record = make_record()
        explanation = make_explanation(
            "Views grew by 200 since the last count.", metric_focus="view_growth")

        checked = check_explanation(explanation, record, compute_metrics(record))

        self.assertEqual(checked.status, ExplanationStatus.NEEDS_REVIEW)
        self.assertEqual(checked.reasons, ())

    def test_unknown_metric_focus_is_suspect(self):
        record = make_record()
        explanation = make_explanation("This video is trending well.", metric_focus="virality_score")

        checked = check_explanation(explanation, record, compute_metrics(record))

        self.assertEqual(checked.status, ExplanationStatus.SUSPECT)
        self.assertTrue(any("not on the allowed list" in r for r in checked.reasons))

    def test_wrong_number_is_suspect(self):
        record = make_record()
        explanation = make_explanation(
            "Views jumped to 999999 this week.", metric_focus="views")

        checked = check_explanation(explanation, record, compute_metrics(record))

        self.assertEqual(checked.status, ExplanationStatus.SUSPECT)
        self.assertTrue(any("do not match" in r for r in checked.reasons))

    def test_advice_language_is_suspect(self):
        record = make_record()
        explanation = make_explanation(
            "You should try posting more often to boost engagement.", metric_focus="views")

        checked = check_explanation(explanation, record, compute_metrics(record))

        self.assertEqual(checked.status, ExplanationStatus.SUSPECT)
        self.assertTrue(any("different story" in r for r in checked.reasons))

    def test_qualitative_statement_with_no_numbers_is_fine(self):
        record = make_record()
        explanation = make_explanation("This video's engagement looks steady.", metric_focus="engagement_rate")

        checked = check_explanation(explanation, record, compute_metrics(record))

        self.assertEqual(checked.status, ExplanationStatus.NEEDS_REVIEW)

    def test_never_returns_approved(self):
        record = make_record()
        explanation = make_explanation("Views grew by 200.", metric_focus="view_growth")
        checked = check_explanation(explanation, record, compute_metrics(record))
        self.assertIn(checked.status, (ExplanationStatus.NEEDS_REVIEW, ExplanationStatus.SUSPECT))


if __name__ == "__main__":
    unittest.main()
