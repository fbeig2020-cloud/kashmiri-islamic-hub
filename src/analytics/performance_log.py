"""Append-only JSON-lines log of video performance checks
(default: data/video_performance_log.jsonl).

Same design as src/analytics/log.py, copied rather than imported so this
module never has to edit an older module's file:
  - One JSON object per line. Lines are only ever added, never edited.
  - A line only counts once it ends with a newline. The newline is
    written last, so a crash mid-write leaves a partial tail that the
    next read skips and the next save cuts off.

Every row is logged, whether its status is needs_review or suspect (with
its reasons) - nothing is dropped. A row that could not even be checked
(a broken or missing data file) is logged too, as a "failure" entry, so
a run that produced nothing still leaves a trail.

Idempotency: the key is a hash of everything that makes an entry what it
is (its kind, the video, its numbers, its status and reasons, and
whether it is sample data) - not the time. Logging the exact same row
twice adds nothing. If a video's numbers change, that is a different
key, so the new numbers are logged as a new entry rather than replacing
the old one - the log never edits a line, it only adds.

If a save fails, append() raises PerformanceLogSaveError. It never
returns True unless the line is really on disk.

data/ is in .gitignore: this log is working data and must not be committed.
"""

import hashlib
import json
import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_LOG_PATH = Path("data") / "video_performance_log.jsonl"


class PerformanceLogSaveError(Exception):
    """An entry could not be saved to the log."""


class PerformanceLogError(Exception):
    """The log could not be read."""


@dataclass(frozen=True)
class PerformanceLogEntry:
    """One logged outcome: either a logged metric check (kind="metric")
    or a logged failure (kind="failure", e.g. the data file was missing
    or broken)."""
    kind: str                      # "metric" or "failure"
    is_sample: bool
    video_title: str = ""
    views: object = None
    likes: object = None
    comments: object = None
    previous_views: object = None
    engagement_rate: object = None
    view_growth: object = None
    status: str = ""
    reasons: tuple = field(default_factory=tuple)
    error: str = ""
    at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    @property
    def key(self) -> str:
        payload = json.dumps({
            "kind": self.kind,
            "is_sample": self.is_sample,
            "video_title": self.video_title,
            "views": self.views,
            "likes": self.likes,
            "comments": self.comments,
            "previous_views": self.previous_views,
            "engagement_rate": self.engagement_rate,
            "view_growth": self.view_growth,
            "status": self.status,
            "reasons": list(self.reasons),
            "error": self.error,
        }, sort_keys=True)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    @staticmethod
    def for_checked(record, checked, is_sample: bool) -> "PerformanceLogEntry":
        """record is the VideoPerformanceRecord that was checked; checked
        is the CheckedMetrics that came out of it (both from
        src.analytics.performance_checker / performance_model)."""
        return PerformanceLogEntry(
            kind="metric",
            is_sample=is_sample,
            video_title=checked.video_title,
            views=record.views,
            likes=record.likes,
            comments=record.comments,
            previous_views=record.previous_views,
            engagement_rate=checked.metrics.engagement_rate,
            view_growth=checked.metrics.view_growth,
            status=checked.status.value,
            reasons=tuple(checked.reasons),
        )

    @staticmethod
    def for_failure(error: str, is_sample: bool) -> "PerformanceLogEntry":
        return PerformanceLogEntry(kind="failure", is_sample=is_sample, error=error)


def _to_line(entry: PerformanceLogEntry) -> bytes:
    data = {
        "key": entry.key,
        "kind": entry.kind,
        "is_sample": entry.is_sample,
        "video_title": entry.video_title,
        "views": entry.views,
        "likes": entry.likes,
        "comments": entry.comments,
        "previous_views": entry.previous_views,
        "engagement_rate": entry.engagement_rate,
        "view_growth": entry.view_growth,
        "status": entry.status,
        "reasons": list(entry.reasons),
        "error": entry.error,
        "at": entry.at.isoformat(),
    }
    return (json.dumps(data, ensure_ascii=False) + "\n").encode("utf-8")


def _to_entry(data: dict) -> PerformanceLogEntry:
    return PerformanceLogEntry(
        kind=data["kind"],
        is_sample=data["is_sample"],
        video_title=data.get("video_title", ""),
        views=data.get("views"),
        likes=data.get("likes"),
        comments=data.get("comments"),
        previous_views=data.get("previous_views"),
        engagement_rate=data.get("engagement_rate"),
        view_growth=data.get("view_growth"),
        status=data.get("status", ""),
        reasons=tuple(data.get("reasons", ())),
        error=data.get("error", ""),
        at=datetime.fromisoformat(data["at"]),
    )


class PerformanceLog:
    def __init__(self, path=DEFAULT_LOG_PATH):
        self.path = Path(path)

    def append(self, entry: PerformanceLogEntry) -> bool:
        """Record the entry. Returns True if a line was added, False if
        this exact entry was already logged. Raises
        PerformanceLogSaveError if the write itself fails - it never
        returns True unless the line is really on disk."""
        try:
            existing_keys = {existing.key for existing in self.read()}
            if entry.key in existing_keys:
                return False
            self._write(_to_line(entry))
        except (OSError, ValueError, PerformanceLogError) as err:
            raise PerformanceLogSaveError(
                f"Could not save the {entry.kind} entry to {self.path}: {err}") from err
        return True

    def read(self) -> list:
        """All complete entries, oldest first. A half-written last line
        is skipped. A broken line anywhere else raises PerformanceLogError."""
        if not self.path.exists():
            return []
        try:
            data = self.path.read_bytes()
        except OSError as err:
            raise PerformanceLogError(f"Could not read {self.path}: {err}") from err
        complete = data[: data.rfind(b"\n") + 1]  # everything up to the last newline
        entries = []
        for number, raw in enumerate(complete.splitlines(), start=1):
            try:
                entries.append(_to_entry(json.loads(raw.decode("utf-8"))))
            except (ValueError, KeyError, TypeError, AttributeError) as err:
                raise PerformanceLogError(f"{self.path}: line {number} is corrupt: {err!r}") from err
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
