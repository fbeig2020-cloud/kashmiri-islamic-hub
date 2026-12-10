"""The Thumbnail data model: one 1280x720 image made FROM a content item.

A thumbnail never carries APPROVED. Only FLAGGED and NEEDS_REDESIGN (a human
found it wrong and sent it back) ever leave this module's control; DRAFT is
a brief, pre-review state logged by the pipeline before it reviews the SVG.
"""

from dataclasses import dataclass
from enum import Enum

import hashlib

WIDTH = 1280
HEIGHT = 720


class ThumbnailStatus(str, Enum):
    DRAFT = "draft"                    # generated, waiting for review
    FLAGGED = "flagged"                # a human must check it before it is used
    NEEDS_REDESIGN = "needs_redesign"  # a human found it wrong and sent it back


def make_thumbnail_id(content_id: str) -> str:
    """Deterministic id: the same content item always gives the same
    thumbnail id, so processing it twice cannot create two different
    thumbnails."""
    return "thumb-" + hashlib.sha256(content_id.encode("utf-8")).hexdigest()[:12]


@dataclass(frozen=True)
class Thumbnail:
    id: str
    content_id: str   # the content (src/content) this thumbnail was made from
    title: str
    theme: str
    svg_path: str = ""   # where the SVG file is saved; empty until saved
    status: ThumbnailStatus = ThumbnailStatus.DRAFT
    width: int = WIDTH
    height: int = HEIGHT

    def missing_parts(self) -> tuple:
        """Names of the parts that are empty or blank. An empty tuple means
        the thumbnail is complete. This only checks that the parts exist,
        not that the image is any good."""
        missing = []
        if not self.title or not self.title.strip():
            missing.append("title")
        if not self.theme or not self.theme.strip():
            missing.append("theme")
        return tuple(missing)

    @property
    def is_complete(self) -> bool:
        return not self.missing_parts()
