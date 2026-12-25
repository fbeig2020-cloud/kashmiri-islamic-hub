"""Checks an AI (or practice) explanation against the row it was about.

Same spirit as src.analytics.performance_checker, but for the AI layer:
an explanation is never trusted just because it reads smoothly. It is
flagged "suspect" if:
  - it names a metric that is not on the fixed, allowed list
    (src.analytics.performance_checker.ALLOWED_METRIC_NAMES) - an
    irrelevant metric; or
  - it mentions a number that does not match this video's own data -
    a wrong number; or
  - it reads like engagement-improvement advice ("you should...",
    "try...", "to boost engagement...") - that is STORY-010's job, not
    this story's, so an explainer drifting into it is flagged rather
    than quietly accepted.

Otherwise it is "needs_review" - still not trusted automatically, just
nothing obviously wrong.
"""

import re

from src.analytics.performance_checker import ALLOWED_METRIC_NAMES, check_metric_name
from src.analytics.performance_explainer import Explanation
from src.analytics.performance_model import PerformanceMetrics, VideoPerformanceRecord

_ADVICE_PHRASES = (
    "you should", "should consider", "try to", "recommend", "consider trying",
    "to boost", "to increase engagement", "to grow", "strategy", "could improve",
    "to improve engagement",
)

_NUMBER_PATTERN = re.compile(r"\d+(?:\.\d+)?")


def _known_numbers(record: VideoPerformanceRecord, metrics: PerformanceMetrics) -> set:
    known = {str(record.views), str(record.likes), str(record.comments)}
    if record.previous_views is not None:
        known.add(str(record.previous_views))
    if metrics.view_growth is not None:
        known.add(str(metrics.view_growth))
        known.add(str(abs(metrics.view_growth)))
    if metrics.engagement_rate is not None:
        known.add(str(round(metrics.engagement_rate, 2)))
        known.add(str(round(metrics.engagement_rate * 100)))
        known.add(str(round(metrics.engagement_rate * 100, 1)))
    return known


def _is_grounded(token: str, known_numbers: set) -> bool:
    return any(token == known or token in known or known in token for known in known_numbers)


def check_explanation(explanation: Explanation, record: VideoPerformanceRecord,
                       metrics: PerformanceMetrics) -> Explanation:
    """Returns a copy of explanation with its status set: "suspect" with
    reasons if something is wrong, otherwise "needs_review"."""
    reasons = []

    if not check_metric_name(explanation.metric_focus):
        reasons.append(
            f"metric_focus {explanation.metric_focus!r} is not on the allowed list "
            f"({', '.join(sorted(ALLOWED_METRIC_NAMES))})")

    known_numbers = _known_numbers(record, metrics)
    mentioned = _NUMBER_PATTERN.findall(explanation.statement)
    ungrounded = [token for token in mentioned if not _is_grounded(token, known_numbers)]
    if ungrounded:
        reasons.append(
            f"mentions number(s) {', '.join(sorted(set(ungrounded)))} that do not match this video's data")

    lowered = explanation.statement.lower()
    if any(phrase in lowered for phrase in _ADVICE_PHRASES):
        reasons.append("reads like engagement-improvement advice, which is a different story's job")

    if reasons:
        return explanation.flagged_as_suspect(tuple(reasons))
    return explanation
