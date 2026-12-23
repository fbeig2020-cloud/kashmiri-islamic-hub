import unittest

from src.analytics.analyzer import AudienceAnalyzer, PracticeAnalyzer
from src.analytics.insights import AnalysisError, generate_insights
from src.analytics.model import AudienceRecord, Insight, InsightStatus


def make_records():
    return (
        AudienceRecord(
            video_title="The Five Pillars Explained",
            topic="pillars_of_islam",
            views=1200,
            likes=150,
            comments=("very clear", "more please"),
        ),
        AudienceRecord(
            video_title="Kashmiri Du'a for Travel",
            topic="dua",
            views=430,
            likes=60,
            comments=("helped me",),
        ),
    )


class StubAnalyzer(AudienceAnalyzer):
    name = "stub"

    def __init__(self, insights=(), error=None):
        self._insights = insights
        self._error = error

    def analyze(self, records):
        if self._error:
            raise self._error
        return self._insights


class TestGenerateInsights(unittest.TestCase):
    def test_practice_analyzer_finds_top_topic(self):
        records = make_records()

        insights = generate_insights(records, PracticeAnalyzer(), is_sample=True)

        self.assertEqual(len(insights), 1)
        insight = insights[0]
        self.assertEqual(insight.topic, "pillars_of_islam")
        self.assertEqual(insight.status, InsightStatus.NEEDS_REVIEW)
        self.assertEqual(insight.analyzer_name, "practice")
        self.assertTrue(insight.is_sample)
        self.assertTrue(insight.support)
        self.assertEqual(insight.suspect_reasons, ())

    def test_insight_never_approved(self):
        records = make_records()
        insights = generate_insights(records, PracticeAnalyzer())
        for insight in insights:
            self.assertIn(insight.status, (InsightStatus.NEEDS_REVIEW, InsightStatus.SUSPECT))

    def test_no_data_raises_clear_error(self):
        with self.assertRaises(AnalysisError) as ctx:
            generate_insights((), PracticeAnalyzer())
        self.assertIn("no audience data", str(ctx.exception))

    def test_analyzer_failure_raises_clear_error(self):
        records = make_records()
        analyzer = StubAnalyzer(error=RuntimeError("boom"))
        with self.assertRaises(AnalysisError) as ctx:
            generate_insights(records, analyzer)
        self.assertIn("failed", str(ctx.exception))

    def test_analyzer_returns_nothing_raises_clear_error(self):
        records = make_records()
        analyzer = StubAnalyzer(insights=())
        with self.assertRaises(AnalysisError) as ctx:
            generate_insights(records, analyzer)
        self.assertIn("no insights", str(ctx.exception))

    def test_insight_with_unknown_topic_is_marked_suspect(self):
        records = make_records()
        bad_insight = Insight(
            statement="Topic 'zakat' is trending",
            topic="zakat",  # not present in records
            support=("some claim",),
            analyzer_name="stub",
            is_sample=False,
        )
        analyzer = StubAnalyzer(insights=(bad_insight,))

        insights = generate_insights(records, analyzer)

        self.assertEqual(len(insights), 1)
        self.assertEqual(insights[0].status, InsightStatus.SUSPECT)
        self.assertTrue(insights[0].suspect_reasons)
        self.assertIn("not in the audience data", insights[0].suspect_reasons[0])

    def test_insight_with_no_support_is_marked_suspect_not_dropped(self):
        records = make_records()
        bad_insight = Insight(
            statement="Dua videos are popular",
            topic="dua",
            support=(),  # nothing backing this up
            analyzer_name="stub",
            is_sample=False,
        )
        analyzer = StubAnalyzer(insights=(bad_insight,))

        insights = generate_insights(records, analyzer)

        self.assertEqual(len(insights), 1)  # not dropped
        self.assertEqual(insights[0].status, InsightStatus.SUSPECT)
        self.assertTrue(any("no supporting" in reason for reason in insights[0].suspect_reasons))

    def test_insight_with_unsupported_claim_is_marked_suspect(self):
        records = make_records()
        bad_insight = Insight(
            statement="Dua videos are popular",
            topic="dua",
            support=("a video that does not exist",),  # not a title, not a number
            analyzer_name="stub",
            is_sample=False,
        )
        analyzer = StubAnalyzer(insights=(bad_insight,))

        insights = generate_insights(records, analyzer)

        self.assertEqual(insights[0].status, InsightStatus.SUSPECT)


if __name__ == "__main__":
    unittest.main()
