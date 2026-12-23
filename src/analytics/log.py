"""Append-only JSON-lines log of audience insights
(default: data/audience_insight_log.jsonl).

Same design as src/youtube/approval_log.py, copied rather than imported so
this story never has to edit an older story's file:
  - One JSON object per line. Lines are only ever added, never edited.
  - A line only counts once it ends with a newline. The newline is written
    last, so a crash mid-write leaves a partial tail that the next read
    skips and the next save cuts off.

Every insight is logged, whether it is needs_review or suspect (with its
reasons) - nothing is dropped. A failed analysis is logged too, as a
"failure" entry, so a run that produced nothing still leaves a trail.

Idempotency: the key is a hash of everything that makes an entry what it
is (its kind, and its content). Logging the exact same insight, or the
exact same failure, twice adds nothing - this is what makes running the
same analysis on the same data twice safe.

If a save fails, append() raises AudienceInsightSaveError. It never
returns True unless the line is really on disk.

data/ is in .gitignore: this log is working data and must not be committed.
"""

import hashlib
import json
import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_LOG_PATH = Path("data") / "audience_insight_log.jsonl"


class AudienceInsightSaveError(Exception):
    """An entry could not be saved to the log."""


class AudienceInsightLogError(Exception):
    """The log could not be read."""


@dataclass(frozen=True)
class InsightLogEntry:
    """One logged outcome: either a logged insight (kind="insight") or a
    logged analysis failure (kind="failure").

    model and data_key are used to recognize "this exact analyzer and
    model already analyzed this exact data" (see src.analytics.gemini_analyzer):
    model is the AI model name, if any; data_key is a fingerprint of the
    AudienceRecords that were analyzed. Both are "" for an analyzer, such
    as the practice one, that does not need this."""
    kind: str                       # "insight" or "failure"
    analyzer_name: str
    is_sample: bool
    statement: str = ""
    topic: str = ""
    support: tuple = field(default_factory=tuple)
    status: str = ""
    suspect_reasons: tuple = field(default_factory=tuple)
    error: str = ""
    model: str = ""
    data_key: str = ""
    at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    @property
    def key(self) -> str:
        payload = json.dumps({
            "kind": self.kind,
            "analyzer_name": self.analyzer_name,
            "is_sample": self.is_sample,
            "statement": self.statement,
            "topic": self.topic,
            "support": list(self.support),
            "status": self.status,
            "suspect_reasons": list(self.suspect_reasons),
            "error": self.error,
            "model": self.model,
            "data_key": self.data_key,
        }, sort_keys=True)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    @staticmethod
    def for_insight(insight, analyzer_name: str, is_sample: bool,
                     model: str = "", data_key: str = "") -> "InsightLogEntry":
        return InsightLogEntry(
            kind="insight",
            analyzer_name=analyzer_name,
            is_sample=is_sample,
            statement=insight.statement,
            topic=insight.topic,
            support=tuple(insight.support),
            status=insight.status.value,
            suspect_reasons=tuple(insight.suspect_reasons),
            model=model,
            data_key=data_key,
        )

    @staticmethod
    def for_failure(error: str, analyzer_name: str, is_sample: bool,
                     model: str = "", data_key: str = "") -> "InsightLogEntry":
        return InsightLogEntry(
            kind="failure",
            analyzer_name=analyzer_name,
            is_sample=is_sample,
            error=error,
            model=model,
            data_key=data_key,
        )


def _to_line(entry: InsightLogEntry) -> bytes:
    data = {
        "key": entry.key,
        "kind": entry.kind,
        "analyzer_name": entry.analyzer_name,
        "is_sample": entry.is_sample,
        "statement": entry.statement,
        "topic": entry.topic,
        "support": list(entry.support),
        "status": entry.status,
        "suspect_reasons": list(entry.suspect_reasons),
        "error": entry.error,
        "model": entry.model,
        "data_key": entry.data_key,
        "at": entry.at.isoformat(),
    }
    return (json.dumps(data, ensure_ascii=False) + "\n").encode("utf-8")


def _to_entry(data: dict) -> InsightLogEntry:
    return InsightLogEntry(
        kind=data["kind"],
        analyzer_name=data["analyzer_name"],
        is_sample=data["is_sample"],
        statement=data.get("statement", ""),
        topic=data.get("topic", ""),
        support=tuple(data.get("support", ())),
        status=data.get("status", ""),
        suspect_reasons=tuple(data.get("suspect_reasons", ())),
        error=data.get("error", ""),
        model=data.get("model", ""),
        data_key=data.get("data_key", ""),
        at=datetime.fromisoformat(data["at"]),
    )


class AudienceInsightLog:
    def __init__(self, path=DEFAULT_LOG_PATH):
        self.path = Path(path)

    def append(self, entry: InsightLogEntry) -> bool:
        """Record the entry. Returns True if a line was added, False if
        this exact entry was already logged. Raises AudienceInsightSaveError
        if the write itself fails."""
        try:
            existing_keys = {existing.key for existing in self.read()}
            if entry.key in existing_keys:
                return False
            self._write(_to_line(entry))
        except (OSError, ValueError, AudienceInsightLogError) as err:
            raise AudienceInsightSaveError(
                f"Could not save the {entry.kind} entry to {self.path}: {err}") from err
        return True

    def read(self) -> list:
        """All complete entries, oldest first. A half-written last line is
        skipped. A broken line anywhere else raises AudienceInsightLogError."""
        if not self.path.exists():
            return []
        try:
            data = self.path.read_bytes()
        except OSError as err:
            raise AudienceInsightLogError(f"Could not read {self.path}: {err}") from err
        complete = data[: data.rfind(b"\n") + 1]  # everything up to the last newline
        entries = []
        for number, raw in enumerate(complete.splitlines(), start=1):
            try:
                entries.append(_to_entry(json.loads(raw.decode("utf-8"))))
            except (ValueError, KeyError, TypeError, AttributeError) as err:
                raise AudienceInsightLogError(f"{self.path}: line {number} is corrupt: {err!r}") from err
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
