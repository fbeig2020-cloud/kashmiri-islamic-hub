"""Sanity checks for video performance records and their metrics.

Pure plain-code checks - no AI, no logging. See performance_model.py for
the metric math itself; this module only judges whether the numbers that
went into it, or came out of it, look sound.

A record is never approved automatically. Every record gets one of two
statuses:
  - "suspect"       something about it looks wrong - reasons say why,
                     one simple sentence per reason
  - "needs_review"  nothing looks wrong, but a human still signs off
                     before it is trusted

A fixed list of metric names is all this project recognizes. Any other
name - e.g. one an AI analyzer invents later - is flagged as irrelevant
rather than trusted. See flag_irrelevant_metric_names().
"""

from dataclasses import dataclass
from enum import Enum

from src.analytics.performance_model import PerformanceMetrics, VideoPerformanceRecord

ALLOWED_METRIC_NAMES = frozenset({"views", "likes", "comments", "engagement_rate", "view_growth"})


class PerformanceStatus(str, Enum):
    NEEDS_REVIEW = "needs_review"  # every record starts here or at SUSPECT; nothing starts approved
    SUSPECT = "suspect"            # something looks wrong; see reasons


@dataclass(frozen=True)
class CheckedMetrics:
    video_title: str
    metrics: PerformanceMetrics
    status: PerformanceStatus
    reasons: tuple = ()  # empty when status is needs_review


def check_metric_name(name: str) -> bool:
    """True if name is one of the metrics this project recognizes."""
    return name in ALLOWED_METRIC_NAMES


def flag_irrelevant_metric_names(names) -> tuple:
    """Of the given metric names, return the ones that are not on the
    fixed, recognized list - these are irrelevant metrics and must not
    be trusted just because something produced them."""
    return tuple(name for name in names if not check_metric_name(name))


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def check_record(record: VideoPerformanceRecord, metrics: PerformanceMetrics) -> CheckedMetrics:
    """Check one record and its computed metrics for anything that looks
    wrong. Returns a CheckedMetrics: "suspect" with reasons if something
    does not add up, otherwise "needs_review" - never anything approved
    automatically."""
    reasons = []

    for field_name, value in (
        ("views", record.views), ("likes", record.likes), ("comments", record.comments),
    ):
        if value is None:
            reasons.append(f"{field_name} is missing")
        elif not _is_number(value):
            reasons.append(f"{field_name} is {value!r}, not a number")
        elif value < 0:
            reasons.append(f"{field_name} is negative ({value})")

    if _is_number(record.likes) and _is_number(record.views) and record.likes > record.views:
        reasons.append(f"likes ({record.likes}) is bigger than views ({record.views})")

    if reasons:
        return CheckedMetrics(
            video_title=record.video_title,
            metrics=metrics,
            status=PerformanceStatus.SUSPECT,
            reasons=tuple(reasons),
        )

    return CheckedMetrics(
        video_title=record.video_title,
        metrics=metrics,
        status=PerformanceStatus.NEEDS_REVIEW,
        reasons=(),
    )
