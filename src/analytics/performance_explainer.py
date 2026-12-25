"""The explainer interface, the Explanation model, and a practice (stub)
implementation.

An explainer looks at ONE video's already-computed numbers and writes a
short, plain-English comment on what stands out - it never calculates or
changes a number itself (src.analytics.performance_model already did
that math) and it never gives advice on how to improve engagement
(that is STORY-010's job, not this one).

PerformanceExplainer is the contract a real AI explainer must also
follow (see src.analytics.performance_gemini_explainer), so it can
replace PracticeExplainer without changing any other code in this
module. No explainer may ever return an "approved" explanation -
approval is a human decision, made later, outside this module.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import Enum

from src.analytics.performance_model import PerformanceMetrics, VideoPerformanceRecord


class ExplanationStatus(str, Enum):
    NEEDS_REVIEW = "needs_review"  # every explanation starts here or at SUSPECT; never approved
    SUSPECT = "suspect"            # something about it looks wrong; see reasons


@dataclass(frozen=True)
class Explanation:
    video_title: str
    statement: str            # 1-2 plain-English sentences, no advice, no new numbers
    metric_focus: str         # which metric the comment is mainly about
    explainer_name: str       # e.g. "practice" - which explainer produced this
    is_sample: bool
    status: ExplanationStatus = ExplanationStatus.NEEDS_REVIEW
    reasons: tuple = field(default_factory=tuple)

    def flagged_as_suspect(self, reasons: tuple) -> "Explanation":
        """Return a copy marked suspect, with reasons kept. Never drops
        the explanation - a suspect one is still shown, with the reason
        why a human should look twice."""
        return Explanation(
            video_title=self.video_title,
            statement=self.statement,
            metric_focus=self.metric_focus,
            explainer_name=self.explainer_name,
            is_sample=self.is_sample,
            status=ExplanationStatus.SUSPECT,
            reasons=tuple(reasons),
        )


class PerformanceExplainer(ABC):
    name = "explainer"  # subclasses override with a short, specific name

    @abstractmethod
    def explain(self, record: VideoPerformanceRecord, metrics: PerformanceMetrics) -> Explanation:
        """Given one record and its already-computed metrics, return one
        Explanation with status NEEDS_REVIEW. May raise on failure; must
        never calculate a new number or give engagement advice."""


class PracticeExplainer(PerformanceExplainer):
    """A stub explainer with no API key and no network calls. It looks
    at which number changed the most and says so in plain English. Good
    enough to build and test the rest of the pipeline against; a real AI
    explainer can be swapped in later because it follows the same
    interface."""

    name = "practice"

    def explain(self, record: VideoPerformanceRecord, metrics: PerformanceMetrics) -> Explanation:
        if metrics.view_growth not in (None, 0):
            metric_focus = "view_growth"
            direction = "grew" if metrics.view_growth > 0 else "dropped"
            statement = (
                f"Views {direction} by {abs(metrics.view_growth)} since the last count, "
                f"now at {record.views}."
            )
        elif metrics.engagement_rate is not None:
            metric_focus = "engagement_rate"
            statement = (
                f"Engagement rate is {metrics.engagement_rate:.1%}, "
                f"from {record.likes} likes and {record.comments} comments on {record.views} views."
            )
        else:
            metric_focus = "views"
            statement = (
                f"This video has {record.views} views recorded; "
                f"there is no prior count to compare it to."
            )

        return Explanation(
            video_title=record.video_title,
            statement=statement,
            metric_focus=metric_focus,
            explainer_name=self.name,
            is_sample=False,  # the caller stamps the real value
            status=ExplanationStatus.NEEDS_REVIEW,
        )
