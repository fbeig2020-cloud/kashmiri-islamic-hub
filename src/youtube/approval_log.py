"""Append-only JSON-lines log of video approval decisions
(default: data/youtube_approval_log.jsonl).

Same design as src/scripts/audit_log.py, copied rather than imported so
this story never has to edit an older story's file:
  - One JSON object per line. Lines are only ever added, never edited.
  - A line only counts once it ends with a newline. The newline is written
    last, so a crash mid-write leaves a partial tail that the next read
    skips and the next save cuts off.

One entry per combined fingerprint (see src.youtube.approval):
  - Saving the same decision again, by the same reviewer, with the same
    note, adds nothing and returns False.
  - Saving a DIFFERENT decision, or the same decision by a different
    reviewer or with a different note, for the SAME fingerprint, raises
    ApprovalConflictError. A decision on one exact combination is final.

If a save fails, append() raises ApprovalSaveError. It never returns True
unless the line is on disk.

If read() cannot be read or is corrupt, it raises ApprovalLogError.
Callers that must fail closed (treat "cannot tell" as "not approved")
catch that themselves -- see src.youtube.approval.is_approved.

data/ is in .gitignore: this log is working data and must not be committed.
"""

import json
import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_LOG_PATH = Path("data") / "youtube_approval_log.jsonl"


class ApprovalSaveError(Exception):
    """A decision could not be saved to the log."""


class ApprovalConflictError(Exception):
    """The log already has a decision for this fingerprint, with a
    different decision, reviewer or note."""


class ApprovalLogError(Exception):
    """The log could not be read."""


@dataclass(frozen=True)
class ApprovalEntry:
    fingerprint: str   # the combined fingerprint; see src.youtube.approval
    video_id: str
    decision: str       # "approved" or "rejected"
    reviewer: str
    note: str = ""
    at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def __post_init__(self):
        object.__setattr__(self, "reviewer", self.reviewer.strip())
        for name in ("fingerprint", "video_id", "decision", "reviewer"):
            if not getattr(self, name).strip():
                raise ValueError(f"An approval entry needs a {name}")

    @property
    def key(self) -> str:
        return self.fingerprint


def _to_line(entry: ApprovalEntry) -> bytes:
    data = {
        "fingerprint": entry.fingerprint,
        "video_id": entry.video_id,
        "decision": entry.decision,
        "reviewer": entry.reviewer,
        "note": entry.note,
        "at": entry.at.isoformat(),
    }
    return (json.dumps(data, ensure_ascii=False) + "\n").encode("utf-8")


def _to_entry(data: dict) -> ApprovalEntry:
    return ApprovalEntry(
        fingerprint=data["fingerprint"],
        video_id=data["video_id"],
        decision=data["decision"],
        reviewer=data["reviewer"],
        note=data.get("note", ""),
        at=datetime.fromisoformat(data["at"]),
    )


class ApprovalLog:
    def __init__(self, path=DEFAULT_LOG_PATH):
        self.path = Path(path)

    def append(self, entry: ApprovalEntry) -> bool:
        """Record the decision.

        Returns True if a line was added, False if this exact decision was
        already recorded. Raises ApprovalConflictError if a different
        decision is already on record for this fingerprint, and
        ApprovalSaveError if the write itself fails.
        """
        try:
            for existing in self.read():
                if existing.key != entry.key:
                    continue
                if (existing.decision, existing.reviewer, existing.note) == (
                        entry.decision, entry.reviewer, entry.note):
                    return False
                raise ApprovalConflictError(
                    f"A decision is already recorded for fingerprint {entry.fingerprint!r} "
                    f"by {existing.reviewer!r} ({existing.decision}); decisions are final")
            self._write(_to_line(entry))
        except ApprovalConflictError:
            raise
        except (OSError, ValueError, ApprovalLogError) as err:
            raise ApprovalSaveError(
                f"Could not save the decision for fingerprint {entry.fingerprint!r} "
                f"to {self.path}: {err}") from err
        return True

    def read(self) -> list:
        """All complete entries, oldest first. A half-written last line is
        skipped. A broken line anywhere else raises ApprovalLogError."""
        if not self.path.exists():
            return []
        try:
            data = self.path.read_bytes()
        except OSError as err:
            raise ApprovalLogError(f"Could not read {self.path}: {err}") from err
        complete = data[: data.rfind(b"\n") + 1]  # everything up to the last newline
        entries = []
        for number, raw in enumerate(complete.splitlines(), start=1):
            try:
                entries.append(_to_entry(json.loads(raw.decode("utf-8"))))
            except (ValueError, KeyError, TypeError, AttributeError) as err:
                raise ApprovalLogError(f"{self.path}: line {number} is corrupt: {err!r}") from err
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
