"""Append-only JSON-lines log of AI (or practice) performance
explanations (default: data/video_performance_explanation_log.jsonl).

Same design as src/analytics/performance_log.py, copied rather than
imported so this module never has to edit an older module's file. This
is a SEPARATE log from the performance log itself - the performance
log's numbers are never touched here; this only records what an
explainer said about them.

Every row's explanation is logged, whether needs_review or suspect
(with its reasons). A row an explainer failed on (e.g. Gemini timed
out) is logged too, as a "failure" entry, so the numbers for that video
are kept (they are in the performance log, untouched) while this log
honestly records that no explanation was produced.

Idempotency: the key is a hash of everything that makes an entry what
it is (not the time). Logging the exact same explanation twice adds
nothing. If a video's numbers change, data_key changes too, so the new
explanation is logged as a new entry.

If a save fails, append() raises ExplanationLogSaveError. It never
returns True unless the line is really on disk.

data/ is in .gitignore: this log is working data and must not be committed.
"""

import hashlib
import json
import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_LOG_PATH = Path("data") / "video_performance_explanation_log.jsonl"


class ExplanationLogSaveError(Exception):
    """An entry could not be saved to the log."""


class ExplanationLogError(Exception):
    """The log could not be read."""


@dataclass(frozen=True)
class ExplanationLogEntry:
    """One logged outcome: either a logged explanation (kind="explanation")
    or a logged failure (kind="failure", e.g. Gemini timed out)."""
    kind: str                       # "explanation" or "failure"
    explainer_name: str
    is_sample: bool
    video_title: str = ""
    statement: str = ""
    metric_focus: str = ""
    status: str = ""
    reasons: tuple = field(default_factory=tuple)
    error: str = ""
    model: str = ""
    data_key: str = ""
    at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    @property
    def key(self) -> str:
        payload = json.dumps({
            "kind": self.kind,
            "explainer_name": self.explainer_name,
            "is_sample": self.is_sample,
            "video_title": self.video_title,
            "statement": self.statement,
            "metric_focus": self.metric_focus,
            "status": self.status,
            "reasons": list(self.reasons),
            "error": self.error,
            "model": self.model,
            "data_key": self.data_key,
        }, sort_keys=True)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    @staticmethod
    def for_explanation(explanation, model: str = "", data_key: str = "") -> "ExplanationLogEntry":
        return ExplanationLogEntry(
            kind="explanation",
            explainer_name=explanation.explainer_name,
            is_sample=explanation.is_sample,
            video_title=explanation.video_title,
            statement=explanation.statement,
            metric_focus=explanation.metric_focus,
            status=explanation.status.value,
            reasons=tuple(explanation.reasons),
            model=model,
            data_key=data_key,
        )

    @staticmethod
    def for_failure(video_title: str, error: str, explainer_name: str, is_sample: bool,
                     model: str = "", data_key: str = "") -> "ExplanationLogEntry":
        return ExplanationLogEntry(
            kind="failure",
            explainer_name=explainer_name,
            is_sample=is_sample,
            video_title=video_title,
            error=error,
            model=model,
            data_key=data_key,
        )


def _to_line(entry: ExplanationLogEntry) -> bytes:
    data = {
        "key": entry.key,
        "kind": entry.kind,
        "explainer_name": entry.explainer_name,
        "is_sample": entry.is_sample,
        "video_title": entry.video_title,
        "statement": entry.statement,
        "metric_focus": entry.metric_focus,
        "status": entry.status,
        "reasons": list(entry.reasons),
        "error": entry.error,
        "model": entry.model,
        "data_key": entry.data_key,
        "at": entry.at.isoformat(),
    }
    return (json.dumps(data, ensure_ascii=False) + "\n").encode("utf-8")


def _to_entry(data: dict) -> ExplanationLogEntry:
    return ExplanationLogEntry(
        kind=data["kind"],
        explainer_name=data["explainer_name"],
        is_sample=data["is_sample"],
        video_title=data.get("video_title", ""),
        statement=data.get("statement", ""),
        metric_focus=data.get("metric_focus", ""),
        status=data.get("status", ""),
        reasons=tuple(data.get("reasons", ())),
        error=data.get("error", ""),
        model=data.get("model", ""),
        data_key=data.get("data_key", ""),
        at=datetime.fromisoformat(data["at"]),
    )


class ExplanationLog:
    def __init__(self, path=DEFAULT_LOG_PATH):
        self.path = Path(path)

    def append(self, entry: ExplanationLogEntry) -> bool:
        """Record the entry. Returns True if a line was added, False if
        this exact entry was already logged. Raises
        ExplanationLogSaveError if the write itself fails."""
        try:
            existing_keys = {existing.key for existing in self.read()}
            if entry.key in existing_keys:
                return False
            self._write(_to_line(entry))
        except (OSError, ValueError, ExplanationLogError) as err:
            raise ExplanationLogSaveError(
                f"Could not save the {entry.kind} entry to {self.path}: {err}") from err
        return True

    def read(self) -> list:
        """All complete entries, oldest first. A half-written last line
        is skipped. A broken line anywhere else raises ExplanationLogError."""
        if not self.path.exists():
            return []
        try:
            data = self.path.read_bytes()
        except OSError as err:
            raise ExplanationLogError(f"Could not read {self.path}: {err}") from err
        complete = data[: data.rfind(b"\n") + 1]  # everything up to the last newline
        entries = []
        for number, raw in enumerate(complete.splitlines(), start=1):
            try:
                entries.append(_to_entry(json.loads(raw.decode("utf-8"))))
            except (ValueError, KeyError, TypeError, AttributeError) as err:
                raise ExplanationLogError(f"{self.path}: line {number} is corrupt: {err!r}") from err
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
