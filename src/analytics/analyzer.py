"""The analyzer interface, and a practice (stub) implementation.

AudienceAnalyzer is the contract a real AI analyzer must also follow, so
it can replace PracticeAnalyzer later without changing any other code in
this module. No analyzer may ever return an "approved" insight - approval
is a human decision, made later, outside this module.
"""

from abc import ABC, abstractmethod

from src.analytics.model import Insight, InsightStatus


class AudienceAnalyzer(ABC):
    name = "analyzer"  # subclasses override with a short, specific name

    @abstractmethod
    def analyze(self, records: tuple) -> tuple:
        """Given AudienceRecord objects, return a tuple of Insight objects,
        each with status NEEDS_REVIEW. May raise on failure; must never
        return an insight marked approved."""


class PracticeAnalyzer(AudienceAnalyzer):
    """A stub analyzer with no API key and no network calls. It looks at
    which topic has the most total views and says so. Good enough to
    build and test the rest of the pipeline against; a real AI analyzer
    can be swapped in later because it follows the same interface."""

    name = "practice"

    def analyze(self, records: tuple) -> tuple:
        totals = {}
        titles_by_topic = {}
        for record in records:
            totals[record.topic] = totals.get(record.topic, 0) + record.views
            titles_by_topic.setdefault(record.topic, []).append(record.video_title)

        if not totals:
            return ()

        top_topic = max(totals, key=totals.get)
        support = tuple(titles_by_topic[top_topic]) + (f"{totals[top_topic]} total views",)

        insight = Insight(
            statement=(
                f"Topic '{top_topic}' draws the most interest, "
                f"with {totals[top_topic]} total views."
            ),
            topic=top_topic,
            support=support,
            analyzer_name=self.name,
            is_sample=False,  # the caller (generate_insights) stamps the real value
            status=InsightStatus.NEEDS_REVIEW,
        )
        return (insight,)
