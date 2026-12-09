"""Append-only JSON-lines log of subtitle sets and human review actions
(default: data/subtitles.jsonl).

Same low-level design as src/content/log.py (copied, not imported, so this
story never edits a STORY-004 file):
  - One JSON object per line. Lines are only ever added, never edited.
  - A line only counts once it ends with a newline. The newline is written
    last, so a crash mid-write leaves a partial tail that readers skip.

Four kinds of record live in the same file:

  "set" -- one whole set of subtitle lines for a video_id, saved together as
  a single record (the machine-generated and reviewed draft). append_set()
  compares the new set only against the LATEST set already logged for that
  video_id: if it is exactly the same, nothing is added. Otherwise the whole
  new set is appended, replacing the old one as "latest". Older sets are
  never deleted -- logging A, then B, then A again keeps all three records,
  and the latest SET is the most recent one (A).

  "correction" -- a human flagged one exact line (by id, text and times) as
  needing a fix, with a reason.

  "fix" -- a human changed one exact line's text and/or times. The new text
  is run back through the safety checks (bad words, Quran, hadith, quotes)
  and those fresh reasons are stored with the fix. A fixed line's status is
  "flagged" again -- not needs_correction, and not approved -- so it can be
  reviewed and approved like any other flagged line.

  "approval" -- a human approved one exact line (by id, text and times).
  Refused if that line is currently needs_correction.

Every human action is tied to the EXACT id, text and times it acted on, as
they stand right now -- not just in the original generated set. latest()
replays, in order, every correction/fix/approval that was logged after the
latest set and matches the line's state at that point, so:
  - regenerating the same set again never discards a correction, fix or
    approval (they are separate records, layered back on afterwards);
  - a fix always needs a fresh approval, because it moves the line's status
    back to "flagged" and gives it a new text/times identity;
  - doing the exact same action twice adds nothing.

If a save fails for ANY reason, the methods below raise SubtitleSaveError.
None of them return normally unless the record is on disk, so an action is
never treated as saved when it is not.

data/ is in .gitignore: this is working data and must not be committed.
"""

import json
import os
from datetime import datetime, timezone
from pathlib import Path

from src.subtitles.model import SubtitleLine, SubtitleLineStatus

DEFAULT_LOG_PATH = Path("data") / "subtitles.jsonl"


class SubtitleSaveError(Exception):
    """A subtitle set or human action could not be saved to the log."""


class UnknownSubtitleLineError(Exception):
    """A human action named a line id, text and times that do not exactly
    match any line in the current subtitle lines for that video."""


class OverlappingTimesError(Exception):
    """A fix's new times would overlap another line's current times."""


class NotReadyForApprovalError(Exception):
    """A line cannot be approved because it currently needs correction."""


def _line_payload(line, reasons) -> dict:
    return {
        "number": line.number,
        "id": line.id,
        "video_id": line.video_id,
        "text": line.text,
        "start": line.start,
        "end": line.end,
        "status": line.status.value,
        "reasons": [{"code": reason.code.value, "detail": reason.detail} for reason in reasons],
    }


def _set_key(lines_payload: list) -> str:
    return json.dumps(lines_payload, sort_keys=True, ensure_ascii=False)


def _normalize_reasons(reasons) -> list:
    normalized = []
    for reason in reasons:
        if isinstance(reason, dict):
            normalized.append(reason)
        else:
            normalized.append({"code": reason.code.value, "detail": reason.detail})
    return normalized


class SubtitleLog:
    def __init__(self, path=DEFAULT_LOG_PATH):
        self.path = Path(path)

    # ---------------------------------------------------------------- sets

    def append_set(self, video_id: str, results, now=None) -> bool:
        """Save one whole set of subtitle lines for a video as one record.
        `results` is what src.subtitles.review.review_subtitle_lines()
        returns: an iterable of (line, reasons) pairs. Returns True if a
        record was added, False if this set is identical to the latest one
        already logged for this video_id. Raises SubtitleSaveError if the
        write fails."""
        try:
            lines_payload = sorted(
                (_line_payload(result.line, result.reasons) for result in results),
                key=lambda payload: payload["number"],
            )
            if any(payload["video_id"] != video_id for payload in lines_payload):
                raise ValueError("Every line in a set must belong to the given video_id")

            entries = self.read()
            _, latest_set = self._latest_set(entries, video_id)
            new_key = _set_key(lines_payload)
            if latest_set is not None and _set_key(latest_set["lines"]) == new_key:
                return False

            entry = {
                "kind": "set",
                "video_id": video_id,
                "logged_at": (now or datetime.now(timezone.utc)).isoformat(),
                "lines": lines_payload,
            }
            self._append_entry(entry)
            return True
        except (OSError, ValueError) as err:
            raise SubtitleSaveError(
                f"Could not save subtitle set for {video_id!r} to {self.path}: {err}") from err

    def latest_generated_set(self, video_id: str) -> list:
        """The lines of the most recently logged SET for this video, exactly
        as generated and machine-reviewed, with no human correction, fix or
        approval applied. [] if nothing has been logged for this video."""
        _, entry = self._latest_set(self.read(), video_id)
        return [dict(line) for line in entry["lines"]] if entry else []

    def has_human_review(self, video_id: str) -> bool:
        """True if any correction, fix or approval has ever been logged for
        this video."""
        return any(
            entry.get("kind") in ("correction", "fix", "approval") and entry.get("video_id") == video_id
            for entry in self.read()
        )

    # ------------------------------------------------------------ actions

    def flag_for_correction(
        self, video_id: str, line_id: str, text: str, start: float, end: float, reason: str, now=None
    ) -> bool:
        """Record a human's correction of the exact line identified by
        line_id + text + start + end, as it currently stands. Returns True
        if a record was added, False if this exact correction was already
        logged. Raises UnknownSubtitleLineError if no current line matches
        exactly, and SubtitleSaveError if the write fails."""
        try:
            entries = self.read()
            current = {line["id"]: line for line in self._compose(entries, video_id)}
            if not self._matches(current, line_id, text, start, end):
                raise UnknownSubtitleLineError(
                    f"No line {line_id!r} with that exact text and times is in the "
                    f"current subtitle lines for {video_id!r}; cannot flag it")

            key = f"{line_id}:{text}:{start}:{end}:{reason}"
            if any(entry.get("kind") == "correction" and entry.get("key") == key for entry in entries):
                return False

            entry = {
                "kind": "correction",
                "key": key,
                "video_id": video_id,
                "line_id": line_id,
                "text": text,
                "start": start,
                "end": end,
                "reason": reason,
                "logged_at": (now or datetime.now(timezone.utc)).isoformat(),
            }
            self._append_entry(entry)
            return True
        except (OSError, ValueError) as err:
            raise SubtitleSaveError(
                f"Could not save correction for {line_id!r} to {self.path}: {err}") from err

    def correct_line(
        self, video_id: str, line_id: str, old_text: str, old_start: float, old_end: float,
        new_text: str, new_start: float, new_end: float, corrected_by: str, reason: str,
        reasons=(), now=None,
    ) -> bool:
        """Record a human's fix of the exact line identified by
        line_id + old_text + old_start + old_end, as it currently stands,
        replacing its text and/or times. `reasons` are the fresh safety-check
        reasons for the new text (computed by the caller, since this log
        does not do review itself). Returns True if a record was added,
        False if this exact fix was already logged. Raises
        UnknownSubtitleLineError if no current line matches exactly,
        OverlappingTimesError if the new times would overlap another
        current line, and SubtitleSaveError if the write fails."""
        try:
            # Reuse the model's own rules (non-empty text, real times, end after start).
            SubtitleLine(
                id=line_id, video_id=video_id, number=1,
                text=new_text, start=new_start, end=new_end,
            )

            entries = self.read()
            key = f"{line_id}:{old_text}:{old_start}:{old_end}:fix:{new_text}:{new_start}:{new_end}"
            if any(entry.get("kind") == "fix" and entry.get("key") == key for entry in entries):
                # Already applied exactly this fix (even though its old identity
                # no longer matches the CURRENT state, since this fix moved it).
                return False

            current_list = self._compose(entries, video_id)
            current = {line["id"]: line for line in current_list}
            if not self._matches(current, line_id, old_text, old_start, old_end):
                raise UnknownSubtitleLineError(
                    f"No line {line_id!r} with that exact text and times is in the "
                    f"current subtitle lines for {video_id!r}; cannot fix it")

            for other in current_list:
                if other["id"] == line_id:
                    continue
                if new_start < other["end"] and other["start"] < new_end:
                    raise OverlappingTimesError(
                        f"The new times {new_start}-{new_end} for {line_id!r} would overlap "
                        f"line {other['number']} ({other['start']}-{other['end']})")

            entry = {
                "kind": "fix",
                "key": key,
                "video_id": video_id,
                "line_id": line_id,
                "old_text": old_text, "old_start": old_start, "old_end": old_end,
                "new_text": new_text, "new_start": new_start, "new_end": new_end,
                "reasons": _normalize_reasons(reasons),
                "corrected_by": corrected_by,
                "reason": reason,
                "logged_at": (now or datetime.now(timezone.utc)).isoformat(),
            }
            self._append_entry(entry)
            return True
        except (OSError, ValueError) as err:
            raise SubtitleSaveError(
                f"Could not save the fix for {line_id!r} to {self.path}: {err}") from err

    def approve_line(
        self, video_id: str, line_id: str, text: str, start: float, end: float, approved_by: str, now=None
    ) -> bool:
        """Record a human's approval of the exact line identified by
        line_id + text + start + end, as it currently stands. Returns True
        if a record was added, False if this exact approval was already
        logged. Raises UnknownSubtitleLineError if no current line matches
        exactly, NotReadyForApprovalError if that line is currently
        needs_correction, and SubtitleSaveError if the write fails."""
        try:
            entries = self.read()
            current = {line["id"]: line for line in self._compose(entries, video_id)}
            if not self._matches(current, line_id, text, start, end):
                raise UnknownSubtitleLineError(
                    f"No line {line_id!r} with that exact text and times is in the "
                    f"current subtitle lines for {video_id!r}; cannot approve it")
            if current[line_id]["status"] == SubtitleLineStatus.NEEDS_CORRECTION.value:
                raise NotReadyForApprovalError(
                    f"Line {line_id!r} needs correction; fix it before it can be approved")

            key = f"{line_id}:{text}:{start}:{end}:approved_by:{approved_by}"
            if any(entry.get("kind") == "approval" and entry.get("key") == key for entry in entries):
                return False

            entry = {
                "kind": "approval",
                "key": key,
                "video_id": video_id,
                "line_id": line_id,
                "text": text, "start": start, "end": end,
                "approved_by": approved_by,
                "logged_at": (now or datetime.now(timezone.utc)).isoformat(),
            }
            self._append_entry(entry)
            return True
        except (OSError, ValueError) as err:
            raise SubtitleSaveError(
                f"Could not save the approval for {line_id!r} to {self.path}: {err}") from err

    # ------------------------------------------------------------- reading

    def latest(self, video_id: str) -> list:
        """The current state of every line in the latest set for this video:
        the generated/reviewed set, with every correction, fix and approval
        that has happened since replayed on top, in order. Returns [] if
        nothing has been logged for this video."""
        return self._compose(self.read(), video_id)

    def _compose(self, entries: list, video_id: str) -> list:
        index, base = self._latest_set(entries, video_id)
        if base is None:
            return []

        current = {line["id"]: dict(line) for line in base["lines"]}
        for entry in entries[index + 1:]:
            if entry.get("video_id") != video_id:
                continue
            kind = entry.get("kind")
            if kind == "correction":
                self._apply_correction(current, entry)
            elif kind == "fix":
                self._apply_fix(current, entry)
            elif kind == "approval":
                self._apply_approval(current, entry)
        return sorted(current.values(), key=lambda line: line["number"])

    @staticmethod
    def _matches(current: dict, line_id: str, text: str, start: float, end: float) -> bool:
        line = current.get(line_id)
        return line is not None and line["text"] == text and line["start"] == start and line["end"] == end

    @staticmethod
    def _apply_correction(current: dict, entry: dict) -> None:
        line_id = entry["line_id"]
        if not SubtitleLog._matches(current, line_id, entry["text"], entry["start"], entry["end"]):
            return
        current[line_id] = dict(
            current[line_id],
            status=SubtitleLineStatus.NEEDS_CORRECTION.value,
            reasons=[{"code": "needs_correction", "detail": entry["reason"]}],
        )

    @staticmethod
    def _apply_fix(current: dict, entry: dict) -> None:
        line_id = entry["line_id"]
        if not SubtitleLog._matches(current, line_id, entry["old_text"], entry["old_start"], entry["old_end"]):
            return
        current[line_id] = dict(
            current[line_id],
            text=entry["new_text"], start=entry["new_start"], end=entry["new_end"],
            status=SubtitleLineStatus.FLAGGED.value,
            reasons=entry["reasons"],
        )

    @staticmethod
    def _apply_approval(current: dict, entry: dict) -> None:
        line_id = entry["line_id"]
        if not SubtitleLog._matches(current, line_id, entry["text"], entry["start"], entry["end"]):
            return
        current[line_id] = dict(current[line_id], status=SubtitleLineStatus.APPROVED.value)

    @staticmethod
    def _latest_set(entries: list, video_id: str):
        """Returns (index, entry) of the most recent "set" record for this
        video_id, or (None, None) if there is none."""
        for i in range(len(entries) - 1, -1, -1):
            entry = entries[i]
            if entry.get("kind") == "set" and entry.get("video_id") == video_id:
                return i, entry
        return None, None

    def _append_entry(self, entry) -> None:
        line = json.dumps(entry, ensure_ascii=False) + "\n"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.touch(exist_ok=True)
        with open(self.path, "r+b") as f:
            self._drop_partial_tail(f)
            f.seek(0, os.SEEK_END)
            f.write(line.encode("utf-8"))
            f.flush()
            os.fsync(f.fileno())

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
