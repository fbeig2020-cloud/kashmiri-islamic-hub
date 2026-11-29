"""Append-only JSON-lines audit trail for scripts
(default: data/audit_log.jsonl).

This file is the project's "audit log table". It is not a database table.

Same design as the other logs:
  - One JSON object per line. Lines are only ever added, never edited.
  - A line only counts once it ends with a newline. The newline is written
    last, so a crash mid-write leaves a partial tail that readers skip and the
    next save cuts off.

One entry per event, script id and text hash:
  - Saving it again with the same actor and details adds nothing and returns
    False. The time is not compared; the first one recorded is kept.
  - Saving it again with a different actor or details raises
    AuditConflictError.

If a save fails, append() raises AuditSaveError. It never returns True unless
the line is on disk.

This log records what it is told. It does not check who the actor is or whether
the event was allowed.

KNOWN LIMITS: one writer at a time. "Append-only" is how this code behaves; the
file itself is not protected against editing. data/ is in .gitignore.
"""

import json
import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path

DEFAULT_AUDIT_LOG_PATH = Path("data") / "audit_log.jsonl"


class AuditEvent(str, Enum):
    APPROVAL_REQUESTED = "approval_requested"
    APPROVED = "approved"
    REJECTED = "rejected"
    PUBLISHED = "published"


class AuditSaveError(Exception):
    """An audit entry could not be saved to the log."""


class AuditConflictError(Exception):
    """The log already has this event, with a different actor or details."""


@dataclass(frozen=True)
class AuditEntry:
    event: AuditEvent
    script_id: str
    actor: str          # who did it, as given; not verified
    content_hash: str   # fingerprint of the script text the event is about
    at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    details: dict = field(default_factory=dict)  # text keys and text values

    def __post_init__(self):
        object.__setattr__(self, "event", AuditEvent(self.event))
        object.__setattr__(self, "actor", self.actor.strip())
        for name in ("script_id", "actor", "content_hash"):
            if not getattr(self, name).strip():
                raise ValueError(f"An audit entry needs a {name}")
        details = dict(self.details)
        if not all(isinstance(x, str) for pair in details.items() for x in pair):
            raise ValueError("Audit details must be text keys and text values")
        object.__setattr__(self, "details", details)

    @property
    def key(self) -> tuple:
        return (self.event, self.script_id, self.content_hash)


def _to_line(entry: AuditEntry) -> bytes:
    data = {
        "event": entry.event.value,
        "script_id": entry.script_id,
        "actor": entry.actor,
        "content_hash": entry.content_hash,
        "at": entry.at.isoformat(),
        "details": entry.details,
    }
    return (json.dumps(data, ensure_ascii=False) + "\n").encode("utf-8")


def _to_entry(data: dict) -> AuditEntry:
    return AuditEntry(
        event=data["event"],
        script_id=data["script_id"],
        actor=data["actor"],
        content_hash=data["content_hash"],
        at=datetime.fromisoformat(data["at"]),
        details=data["details"],
    )


class AuditLog:
    def __init__(self, path=DEFAULT_AUDIT_LOG_PATH):
        self.path = Path(path)

    def append(self, entry: AuditEntry) -> bool:
        """Record the entry.

        Returns True if a line was added, False if it was already recorded.
        Raises AuditConflictError or AuditSaveError (see the module notes).
        """
        try:
            for existing in self.read():
                if existing.key != entry.key:
                    continue
                if (existing.actor, existing.details) == (entry.actor, entry.details):
                    return False
                raise AuditConflictError(
                    f"{entry.event.value!r} is already recorded for {entry.script_id!r} "
                    f"by {existing.actor!r} with different actor or details")
            self._write(_to_line(entry))
        except (OSError, ValueError) as err:  # ValueError: corrupt log, see read()
            raise AuditSaveError(
                f"Could not save the {entry.event.value!r} entry for {entry.script_id!r} "
                f"to {self.path}: {err}") from err
        return True

    def read(self) -> list:
        """All complete entries, oldest first. A half-written last line is
        skipped. A broken line anywhere else raises ValueError."""
        if not self.path.exists():
            return []
        data = self.path.read_bytes()
        complete = data[: data.rfind(b"\n") + 1]  # everything up to the last newline
        entries = []
        for number, raw in enumerate(complete.splitlines(), start=1):
            try:
                entries.append(_to_entry(json.loads(raw.decode("utf-8"))))
            except (ValueError, KeyError, TypeError, AttributeError) as err:
                raise ValueError(f"{self.path}: line {number} is corrupt: {err!r}") from err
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
