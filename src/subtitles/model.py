"""The SubtitleLine data model: one timed line of English subtitle text for a video."""

import math
from dataclasses import dataclass
from enum import Enum


class SubtitleLineStatus(str, Enum):
    DRAFT = "draft"                        # generated, waiting for a human to look at it
    FLAGGED = "flagged"                    # a human must check it before it goes further
    NEEDS_CORRECTION = "needs_correction"  # a human found it wrong and sent it back
    APPROVED = "approved"                  # a human accepted it (only a human ever sets this)


def _is_real_number(value) -> bool:
    return not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value)


@dataclass(frozen=True)
class SubtitleLine:
    id: str
    video_id: str   # the recording (src/videos, or similar) this line belongs to
    number: int      # the line's position in the subtitle file, starting at 1
    text: str
    start: float     # seconds from the start of the video
    end: float       # seconds from the start of the video
    status: SubtitleLineStatus = SubtitleLineStatus.DRAFT

    def __post_init__(self):
        if not self.video_id:
            raise ValueError("A subtitle line needs a video_id")
        if self.number < 1:
            raise ValueError("A subtitle line's number must be at least 1")
        if not self.text.strip():
            raise ValueError("A subtitle line needs text")
        if not _is_real_number(self.start) or not _is_real_number(self.end):
            raise ValueError("Subtitle times must be real, finite numbers")
        if self.start < 0 or self.end < 0:
            raise ValueError("Subtitle times cannot be negative")
        if self.end <= self.start:
            raise ValueError("A subtitle line's end time must be after its start time")
