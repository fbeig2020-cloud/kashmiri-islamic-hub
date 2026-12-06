"""The Content data model: one piece of educational content written for one script."""

from dataclasses import dataclass
from enum import Enum


class ContentStatus(str, Enum):
    DRAFT = "draft"                        # generated, waiting for a human to look at it
    FLAGGED = "flagged"                    # a human must check it before it goes further
    NEEDS_CORRECTION = "needs_correction"  # a human found it wrong and sent it back
    APPROVED = "approved"                  # a human accepted it (only a human ever sets this)


@dataclass(frozen=True)
class Content:
    id: str
    script_id: str   # the script (src/scripts) this content was produced for
    title: str
    theme: str
    body: tuple = ()   # the educational content itself, one paragraph per entry
    status: ContentStatus = ContentStatus.DRAFT

    def missing_parts(self) -> tuple:
        """Names of the parts that are empty or blank. An empty tuple means
        the content is complete. This only checks that the parts exist, not
        that they are any good, and not that they are religiously accurate."""
        missing = []
        if not self.body:
            missing.append("body")
        elif any(not paragraph.strip() for paragraph in self.body):
            missing.append("blank paragraph")
        return tuple(missing)

    @property
    def is_complete(self) -> bool:
        return not self.missing_parts()
