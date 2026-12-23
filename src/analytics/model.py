"""The AudienceRecord and Insight data models.

No viewer names or other personal details are stored here, only aggregate
counts and the comment texts themselves.
"""

import hashlib
import json
from dataclasses import dataclass, field
from enum import Enum


@dataclass(frozen=True)
class AudienceRecord:
    video_title: str
    topic: str
    views: int
    likes: int
    comments: tuple = field(default_factory=tuple)  # comment texts, no author info


def fingerprint_records(records: tuple) -> str:
    """A deterministic fingerprint of exactly these AudienceRecords, used
    to recognize "this is the same data as last time" (see
    src.analytics.gemini_analyzer) without storing the data itself."""
    payload = json.dumps([
        {
            "video_title": r.video_title,
            "topic": r.topic,
            "views": r.views,
            "likes": r.likes,
            "comments": list(r.comments),
        }
        for r in records
    ], sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class InsightStatus(str, Enum):
    NEEDS_REVIEW = "needs_review"  # every insight starts here; a human must check it
    SUSPECT = "suspect"            # a human has also been told why: see suspect_reasons


@dataclass(frozen=True)
class Insight:
    statement: str
    topic: str
    support: tuple           # numbers or video titles from the data that back the statement
    analyzer_name: str        # e.g. "practice" - which analyzer produced this
    is_sample: bool           # True if it was produced from SAMPLE data
    status: InsightStatus = InsightStatus.NEEDS_REVIEW
    suspect_reasons: tuple = field(default_factory=tuple)

    def flagged_as_suspect(self, reasons: tuple) -> "Insight":
        """Return a copy of this insight marked suspect, with reasons kept.
        Never drops the insight - a suspect insight is still shown, with
        the reason why a human should look twice."""
        return Insight(
            statement=self.statement,
            topic=self.topic,
            support=self.support,
            analyzer_name=self.analyzer_name,
            is_sample=self.is_sample,
            status=InsightStatus.SUSPECT,
            suspect_reasons=tuple(reasons),
        )
