"""Append-only JSON-lines log of thumbnails (default: data/thumbnails.jsonl).

Same design as src/content/log.py, copied rather than imported so this
story never has to edit a STORY-004 file:
  - One JSON object per line. Lines are only ever added, never edited.
  - A line only counts once it ends with a newline. The newline is written
    last, so a crash mid-write leaves a partial tail that readers skip.
  - Each line has an idempotency key (thumbnail id + status, plus the
    reason for a needs_redesign line). Logging the same thing twice adds
    nothing. A status change (for example DRAFT -> FLAGGED) is a new key,
    so it appends a new line and the history is kept.
  - The flag reasons and a timestamp are recorded on every line.
  - No secrets are stored: only the thumbnail id, content id, title,
    theme, svg path, status, reasons and timestamp.

If a save fails for ANY reason, append() and flag_for_redesign() raise
ThumbnailSaveError. Neither returns normally unless the line is on disk, so
a thumbnail is never treated as logged when it is not.

data/ is in .gitignore: thumbnails are working data and must not be
committed.
"""

import json
import os
from datetime import datetime, timezone
from pathlib import Path

from src.thumbnails.model import Thumbnail, ThumbnailStatus

DEFAULT_LOG_PATH = Path("data") / "thumbnails.jsonl"

_NEEDS_REDESIGN = ThumbnailStatus.NEEDS_REDESIGN.value


class ThumbnailSaveError(Exception):
    """A thumbnail could not be saved to the log."""


class UnknownThumbnailError(Exception):
    """flag_for_redesign() was called for a thumbnail id the log has never seen."""


def idempotency_key(thumbnail: Thumbnail) -> str:
    return f"{thumbnail.id}:{thumbnail.status.value}"


def _redesign_key(thumbnail_id: str, reason: str) -> str:
    return f"{thumbnail_id}:{_NEEDS_REDESIGN}:{reason}"


class ThumbnailLog:
    def __init__(self, path=DEFAULT_LOG_PATH):
        self.path = Path(path)

    def append(self, thumbnail: Thumbnail, reasons=(), now=None) -> bool:
        """Log the thumbnail with the flag reasons (FlagReason objects, if
        any). Returns True if a line was added, False if this exact
        thumbnail+status was already logged. Raises ThumbnailSaveError if
        it could not be saved."""
        try:
            key = idempotency_key(thumbnail)
            entry = {
                "key": key,
                "logged_at": (now or datetime.now(timezone.utc)).isoformat(),
                "thumbnail": {
                    "id": thumbnail.id,
                    "content_id": thumbnail.content_id,
                    "title": thumbnail.title,
                    "theme": thumbnail.theme,
                    "svg_path": thumbnail.svg_path,
                    "status": thumbnail.status.value,
                },
                "reasons": [
                    {"code": reason.code.value, "detail": reason.detail} for reason in reasons
                ],
            }
            return self._append_if_new(key, entry)
        except (OSError, ValueError) as err:  # ValueError: corrupt log, see read()
            raise ThumbnailSaveError(
                f"Could not save thumbnail {thumbnail.id!r} to {self.path}: {err}") from err

    def flag_for_redesign(self, thumbnail_id: str, reason: str, now=None) -> bool:
        """Record that a human found this thumbnail wrong. Appends a
        needs_redesign line with the reason. Never edits or deletes an
        earlier line. Returns True if a line was added, False if this exact
        thumbnail id + reason was already logged this way. Raises
        UnknownThumbnailError if thumbnail_id was never logged at all,
        ValueError if reason is blank, and ThumbnailSaveError if the write
        itself fails."""
        if not reason or not reason.strip():
            raise ValueError("reason must not be blank")

        try:
            entries = self.read()
        except (OSError, ValueError) as err:
            raise ThumbnailSaveError(f"Could not read {self.path}: {err}") from err

        if not any(entry["thumbnail"]["id"] == thumbnail_id for entry in entries):
            raise UnknownThumbnailError(
                f"Thumbnail {thumbnail_id!r} was never logged; cannot flag it for redesign")

        key = _redesign_key(thumbnail_id, reason)
        entry = {
            "key": key,
            "logged_at": (now or datetime.now(timezone.utc)).isoformat(),
            "thumbnail": {"id": thumbnail_id, "status": _NEEDS_REDESIGN},
            "reasons": [{"code": "needs_redesign", "detail": reason}],
        }
        try:
            return self._append_if_new(key, entry, existing=entries)
        except (OSError, ValueError) as err:
            raise ThumbnailSaveError(
                f"Could not save redesign flag for {thumbnail_id!r} to {self.path}: {err}") from err

    def _append_if_new(self, key, entry, existing=None) -> bool:
        entries = existing if existing is not None else self.read()
        if key in {e["key"] for e in entries}:
            return False

        line = json.dumps(entry, ensure_ascii=False) + "\n"

        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.touch(exist_ok=True)
        with open(self.path, "r+b") as f:
            self._drop_partial_tail(f)
            f.seek(0, os.SEEK_END)
            f.write(line.encode("utf-8"))
            f.flush()
            os.fsync(f.fileno())
        return True

    def read(self) -> list:
        """Return all complete entries. A half-written last line is skipped.
        A broken line anywhere else raises, because that is real corruption."""
        if not self.path.exists():
            return []
        data = self.path.read_bytes()
        complete = data[: data.rfind(b"\n") + 1]  # everything up to the last newline
        entries = []
        for number, raw in enumerate(complete.splitlines(), start=1):
            try:
                entries.append(json.loads(raw.decode("utf-8")))
            except ValueError as err:  # includes UnicodeDecodeError
                raise ValueError(f"{self.path}: line {number} is corrupt: {err}") from err
        return entries

    @staticmethod
    def _drop_partial_tail(f) -> None:
        """If the file does not end in a newline, cut off the unfinished
        last line so the next record starts cleanly."""
        data = f.read()
        if data and not data.endswith(b"\n"):
            f.truncate(data.rfind(b"\n") + 1)
