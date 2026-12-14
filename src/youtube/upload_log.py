"""Append-only JSON-lines log of YouTube upload attempts
(default: data/youtube_upload_log.jsonl).

Same shape as the other logs in src/youtube/:
  - One JSON object per line. Lines are only ever added, never edited.
  - A line only counts once it ends with a newline. The newline is
    written last, so a crash mid-write leaves a partial tail that the
    next read skips and the next save cuts off.

This is a plain HISTORY, not a final-decision log like
src.youtube.approval_log: every attempt of every part gets its own line,
and nothing here refuses a second line for the same video. The rule that
a video fingerprint is only ever uploaded once lives in src.youtube.upload
(it checks has_attempt() before trying), not in this file.

One line per attempt of one part of one video:
  video_hash          fingerprint of the video file (src.youtube.fingerprint)
  kind                "video", "thumbnail" or "subtitles"
  attempt             1, 2, 3, ... which try this is
  status              "started", "succeeded", "failed" or "unknown"
  youtube_video_id    the id YouTube gave the video, once the video
                       upload has succeeded; "" before that
  detail              the error message, if any; "" otherwise
  reviewer            the content manager's name, only for a line written
                       by record_manual_resolution() (src.youtube.upload);
                       "" for a line the code wrote on its own
  at                  when this line was written

If a save fails, append() raises UploadSaveError. It never returns
normally unless the line is on disk.
If the log is corrupt or unreadable, read() raises UploadLogError.

data/ is in .gitignore: this log is working data and must not be committed.
"""

import json
import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_LOG_PATH = Path("data") / "youtube_upload_log.jsonl"

STARTED = "started"
SUCCEEDED = "succeeded"
FAILED = "failed"
UNKNOWN = "unknown"


class UploadSaveError(Exception):
    """An upload attempt could not be saved to the log."""


class UploadLogError(Exception):
    """The upload log could not be read."""


@dataclass(frozen=True)
class UploadLogEntry:
    video_hash: str
    kind: str              # "video", "thumbnail" or "subtitles"
    attempt: int
    status: str            # started / succeeded / failed / unknown
    youtube_video_id: str = ""
    detail: str = ""
    reviewer: str = ""
    at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def __post_init__(self):
        for name in ("video_hash", "kind", "status"):
            if not getattr(self, name).strip():
                raise ValueError(f"An upload log entry needs a {name}")
        if self.attempt < 1:
            raise ValueError("attempt must be 1 or more")


def _to_line(entry: UploadLogEntry) -> bytes:
    data = {
        "video_hash": entry.video_hash,
        "kind": entry.kind,
        "attempt": entry.attempt,
        "status": entry.status,
        "youtube_video_id": entry.youtube_video_id,
        "detail": entry.detail,
        "reviewer": entry.reviewer,
        "at": entry.at.isoformat(),
    }
    return (json.dumps(data, ensure_ascii=False) + "\n").encode("utf-8")


def _to_entry(data: dict) -> UploadLogEntry:
    return UploadLogEntry(
        video_hash=data["video_hash"],
        kind=data["kind"],
        attempt=data["attempt"],
        status=data["status"],
        youtube_video_id=data.get("youtube_video_id", ""),
        detail=data.get("detail", ""),
        reviewer=data.get("reviewer", ""),
        at=datetime.fromisoformat(data["at"]),
    )


class UploadLog:
    def __init__(self, path=DEFAULT_LOG_PATH):
        self.path = Path(path)

    def append(self, entry: UploadLogEntry) -> bool:
        """Record one attempt. Always returns True, or raises
        UploadSaveError if the write itself fails. Never returns
        normally unless the line is on disk."""
        try:
            self._write(_to_line(entry))
        except OSError as err:
            raise UploadSaveError(
                f"Could not save the {entry.status!r} entry for {entry.video_hash!r} "
                f"({entry.kind}, attempt {entry.attempt}) to {self.path}: {err}") from err
        return True

    def read(self) -> list:
        """All complete entries, oldest first. A half-written last line is
        skipped. A broken line anywhere else raises UploadLogError."""
        if not self.path.exists():
            return []
        try:
            data = self.path.read_bytes()
        except OSError as err:
            raise UploadLogError(f"Could not read {self.path}: {err}") from err
        complete = data[: data.rfind(b"\n") + 1]
        entries = []
        for number, raw in enumerate(complete.splitlines(), start=1):
            try:
                entries.append(_to_entry(json.loads(raw.decode("utf-8"))))
            except (ValueError, KeyError, TypeError, AttributeError) as err:
                raise UploadLogError(f"{self.path}: line {number} is corrupt: {err!r}") from err
        return entries

    def has_attempt(self, video_hash: str, kind: str) -> bool:
        """True if any line at all has ever been logged for this video
        fingerprint and part -- started, succeeded, failed or unknown."""
        return any(e.video_hash == video_hash and e.kind == kind for e in self.read())

    def latest(self, video_hash: str, kind: str):
        """The most recent entry for this fingerprint and part, or None."""
        matching = [e for e in self.read() if e.video_hash == video_hash and e.kind == kind]
        return matching[-1] if matching else None

    def succeeded_youtube_video_id(self, video_hash: str):
        """The youtube_video_id from the video upload that succeeded for
        this fingerprint, or None if there is no such entry."""
        for entry in self.read():
            if entry.video_hash == video_hash and entry.kind == "video" and entry.status == SUCCEEDED:
                return entry.youtube_video_id
        return None

    def _write(self, line: bytes) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.touch(exist_ok=True)
        with open(self.path, "r+b") as f:
            data = f.read()
            if data and not data.endswith(b"\n"):
                f.truncate(data.rfind(b"\n") + 1)
            f.seek(0, os.SEEK_END)
            f.write(line)
            f.flush()
            os.fsync(f.fileno())
