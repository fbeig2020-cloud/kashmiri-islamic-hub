"""Append-only JSON-lines log of insight review decisions
(default: data/audience_insight_review_log.jsonl).

Same design as src/youtube/approval_log.py, copied rather than imported
so this story never has to edit an older story's file. This is a
SEPARATE log from src.analytics.log - the insight log itself is never
edited; a review decision only ever adds a line here.

One entry per insight key:
  - Saving the same decision again, by the same reviewer, with the same
    note, adds nothing and returns False.
  - Saving a DIFFERENT decision, or the same decision by a different
    reviewer or with a different note, for the SAME insight key, raises
    ReviewConflictError. A decision on one insight is final.

data/ is in .gitignore: this log is working data and must not be committed.
"""

import json
import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path

DEFAULT_LOG_PATH = Path("data") / "audience_insight_review_log.jsonl"


class ReviewDecision(str, Enum):
    CORRECT = "correct"
    NEEDS_CORRECTION = "needs_correction"


class ReviewSaveError(Exception):
    """A decision could not be saved to the log."""


class ReviewConflictError(Exception):
    """The log already has a decision for this insight, with a different
    decision, reviewer or note."""


class ReviewLogError(Exception):
    """The log could not be read."""


@dataclass(frozen=True)
class ReviewEntry:
    insight_key: str
    decision: str   # "correct" or "needs_correction"
    reviewer: str
    note: str = ""
    at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def __post_init__(self):
        object.__setattr__(self, "reviewer", self.reviewer.strip())
        for name in ("insight_key", "decision", "reviewer"):
            if not getattr(self, name).strip():
                raise ValueError(f"A review entry needs a {name}")

    @property
    def key(self) -> str:
        return self.insight_key


def _to_line(entry: ReviewEntry) -> bytes:
    data = {
        "insight_key": entry.insight_key,
        "decision": entry.decision,
        "reviewer": entry.reviewer,
        "note": entry.note,
        "at": entry.at.isoformat(),
    }
    return (json.dumps(data, ensure_ascii=False) + "\n").encode("utf-8")


def _to_entry(data: dict) -> ReviewEntry:
    return ReviewEntry(
        insight_key=data["insight_key"],
        decision=data["decision"],
        reviewer=data["reviewer"],
        note=data.get("note", ""),
        at=datetime.fromisoformat(data["at"]),
    )


class ReviewLog:
    def __init__(self, path=DEFAULT_LOG_PATH):
        self.path = Path(path)

    def append(self, entry: ReviewEntry) -> bool:
        """Record the decision.

        Returns True if a line was added, False if this exact decision was
        already recorded. Raises ReviewConflictError if a different
        decision is already on record for this insight, and
        ReviewSaveError if the write itself fails."""
        try:
            for existing in self.read():
                if existing.key != entry.key:
                    continue
                if (existing.decision, existing.reviewer, existing.note) == (
                        entry.decision, entry.reviewer, entry.note):
                    return False
                raise ReviewConflictError(
                    f"A decision is already recorded for insight {entry.insight_key!r} "
                    f"by {existing.reviewer!r} ({existing.decision}); decisions are final")
            self._write(_to_line(entry))
        except ReviewConflictError:
            raise
        except (OSError, ValueError, ReviewLogError) as err:
            raise ReviewSaveError(
                f"Could not save the decision for insight {entry.insight_key!r} "
                f"to {self.path}: {err}") from err
        return True

    def read(self) -> list:
        """All complete entries, oldest first. A half-written last line is
        skipped. A broken line anywhere else raises ReviewLogError."""
        if not self.path.exists():
            return []
        try:
            data = self.path.read_bytes()
        except OSError as err:
            raise ReviewLogError(f"Could not read {self.path}: {err}") from err
        complete = data[: data.rfind(b"\n") + 1]  # everything up to the last newline
        entries = []
        for number, raw in enumerate(complete.splitlines(), start=1):
            try:
                entries.append(_to_entry(json.loads(raw.decode("utf-8"))))
            except (ValueError, KeyError, TypeError, AttributeError) as err:
                raise ReviewLogError(f"{self.path}: line {number} is corrupt: {err!r}") from err
        return entries

    def _write(self, line: bytes) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.touch(exist_ok=True)
        with open(self.path, "r+b") as f:
            data = f.read()
            if data and not data.endswith(b"\n"):  # cut off an unfinished last line
                f.truncate(data.rfind(b"\n") + 1)
            f.seek(0, os.SEEK_END)
            f.write(line)
            f.flush()
            os.fsync(f.fileno())
