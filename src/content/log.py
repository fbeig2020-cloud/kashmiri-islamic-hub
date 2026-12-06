"""Append-only JSON-lines log of content (default: data/content.jsonl).

Same design as the script log (src/scripts/log.py), copied rather than
imported so this story never has to edit a STORY-002 file:
  - One JSON object per line. Lines are only ever added, never edited.
  - A line only counts once it ends with a newline. The newline is written
    last, so a crash mid-write leaves a partial tail that readers skip.
  - Each line has an idempotency key (content id + status, plus the reason
    for a needs_correction line). Logging the same thing twice adds nothing.
    A status change (for example DRAFT -> FLAGGED) is a new key, so it
    appends a new line and the history is kept.
  - The full content body is logged, because a reviewer needs to read it,
    together with the reasons it was flagged.
  - No secrets are stored: only the content id, script id, title, theme,
    status, body text and flag reasons.

If a save fails for ANY reason, append() and flag_for_correction() raise
ContentSaveError. Neither returns normally unless the line is on disk, so
content is never treated as saved when it is not.

data/ is in .gitignore: content is working data and must not be committed.
"""

import json
import os
from datetime import datetime, timezone
from pathlib import Path

from src.content.model import Content, ContentStatus

DEFAULT_LOG_PATH = Path("data") / "content.jsonl"

_NEEDS_CORRECTION = ContentStatus.NEEDS_CORRECTION.value


class ContentSaveError(Exception):
    """Content could not be saved to the log."""


class UnknownContentError(Exception):
    """flag_for_correction() was called for a content id the log has never seen."""


def idempotency_key(content: Content) -> str:
    return f"{content.id}:{content.status.value}"


def _correction_key(content_id: str, reason: str) -> str:
    return f"{content_id}:{_NEEDS_CORRECTION}:{reason}"


class ContentLog:
    def __init__(self, path=DEFAULT_LOG_PATH):
        self.path = Path(path)

    def append(self, content: Content, reasons=(), now=None) -> bool:
        """Log the content with the flag reasons (FlagReason objects, if any).

        Returns True if a line was added, False if this exact content+status
        was already logged. Raises ContentSaveError if it could not be saved.
        """
        try:
            key = idempotency_key(content)
            entry = {
                "key": key,
                "logged_at": (now or datetime.now(timezone.utc)).isoformat(),
                "content": {
                    "id": content.id,
                    "script_id": content.script_id,
                    "title": content.title,
                    "theme": content.theme,
                    "body": list(content.body),
                    "status": content.status.value,
                },
                "reasons": [
                    {"code": reason.code.value, "detail": reason.detail} for reason in reasons
                ],
            }
            return self._append_if_new(key, entry)
        except (OSError, ValueError) as err:  # ValueError: corrupt log, see read()
            raise ContentSaveError(
                f"Could not save content {content.id!r} to {self.path}: {err}") from err

    def flag_for_correction(self, content_id: str, reason: str, now=None) -> bool:
        """Record that a human found this content incorrect. Appends a
        needs_correction line with the reason. Never edits or deletes an
        earlier line. Returns True if a line was added, False if this exact
        content id + reason was already logged this way. Raises
        UnknownContentError if content_id was never logged at all, and
        ContentSaveError if the write itself fails."""
        try:
            entries = self.read()
        except (OSError, ValueError) as err:
            raise ContentSaveError(f"Could not read {self.path}: {err}") from err

        if not any(entry["content"]["id"] == content_id for entry in entries):
            raise UnknownContentError(
                f"Content {content_id!r} was never logged; cannot flag it for correction")

        key = _correction_key(content_id, reason)
        entry = {
            "key": key,
            "logged_at": (now or datetime.now(timezone.utc)).isoformat(),
            "content": {"id": content_id, "status": _NEEDS_CORRECTION},
            "reasons": [{"code": "needs_correction", "detail": reason}],
        }
        try:
            return self._append_if_new(key, entry, existing=entries)
        except (OSError, ValueError) as err:
            raise ContentSaveError(
                f"Could not save correction flag for {content_id!r} to {self.path}: {err}") from err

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
