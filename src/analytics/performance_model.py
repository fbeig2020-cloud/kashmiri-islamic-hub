"""The VideoPerformanceRecord data model, and plain-code metric math.

No AI is involved here. A metric is either a real number, computed from
the record's own fields, or None when there is nothing sound to compute
(e.g. zero views) - never a guessed or made-up value.
"""

import hashlib
import json
from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class VideoPerformanceRecord:
    video_title: str
    views: int
    likes: int
    comments: int
    previous_views: Optional[int] = None  # None if there is no prior figure to compare to


@dataclass(frozen=True)
class PerformanceMetrics:
    video_title: str
    engagement_rate: Optional[float]  # (likes + comments) / views, or None if views is 0
    view_growth: Optional[int]        # views - previous_views, or None if there is no previous_views


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def compute_metrics(record: VideoPerformanceRecord) -> PerformanceMetrics:
    """Calculate metrics for one record. Never raises, never guesses: a
    metric that cannot be soundly computed - because a value is missing,
    not a number, or because views is 0 - comes back as None rather than
    a made-up number or a crash. (A record with a bad value like this is
    still handed to the checker, which flags it; this function's job is
    only the math.)"""
    if _is_number(record.views) and record.views > 0 and _is_number(record.likes) and _is_number(record.comments):
        engagement_rate = (record.likes + record.comments) / record.views
    else:
        engagement_rate = None

    if record.previous_views is None or not _is_number(record.previous_views) or not _is_number(record.views):
        view_growth = None
    else:
        view_growth = record.views - record.previous_views

    return PerformanceMetrics(
        video_title=record.video_title,
        engagement_rate=engagement_rate,
        view_growth=view_growth,
    )


def fingerprint_performance_record(record: VideoPerformanceRecord) -> str:
    """A deterministic fingerprint of exactly this record, used to
    recognize "this is the same video's numbers as last time" (see
    src.analytics.performance_gemini_explainer) without storing the
    record itself."""
    payload = json.dumps({
        "video_title": record.video_title,
        "views": record.views,
        "likes": record.likes,
        "comments": record.comments,
        "previous_views": record.previous_views,
    }, sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()
