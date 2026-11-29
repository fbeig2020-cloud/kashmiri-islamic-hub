"""The review queue: what reviewers see, and how their decision is recorded.

items()       every flagged script, with its full text, the flag reasons and
              whether it is pending, approved or rejected
review()      load one script, apply the rules (actions.py), save the decision
              (action_log.py)
sync_audit()  write any audit entry (audit_log.py) the saved logs call for and
              the audit log does not have yet

Recovery after a crash while flagging:
  The pipeline logs the draft first and the flag second. If it stops in
  between, only the draft is logged. So items() runs the review checks again on
  every script that has a draft line and no flag line, and writes the missing
  flag line for those that should have one. Listing twice writes nothing new.
  A change to the rules or blocklist therefore also flags older drafts.

If a log cannot be read this raises QueueReadError, never an empty list. If a
recovered flag cannot be saved, ScriptSaveError is raised.

Audit trail:
  Each flag line calls for an "approval_requested" entry (actor "system", the
  flag line's time) and each stored decision for an "approved" or "rejected"
  entry. The decision is saved first and is the source of truth. Entries are
  built only from the saved logs, so a missing one is filled in later exactly as
  it should have been. items() syncs. review() syncs after saving a decision,
  and also when it records nothing (a repeat or a refusal).
  If the audit log cannot be read or written, AuditSyncError names the file and
  says why. It is a kind of QueueReadError. review() accepts no new decision if
  the audit log is unreadable, or exists and cannot be opened for writing.

KNOWN LIMITS:
  - A script that was flagged ONLY because the generator marked it approved
    (pre_approved) is NOT recovered: the draft line does not record that. It
    stays out of the list until the pipeline is run again for that idea. If it
    had other reasons too, it is recovered with those, without pre_approved.
  - Recovery only has the script's title and theme, not the idea's. If a
    generator changed them, a blocked word in the idea alone is missed.
  - Audit entries are written when the queue is next used, not at the moment a
    script is flagged. The entry carries the flag line's time (for a recovered
    flag, the time of recovery).
  - An audit entry with no matching flag or decision is not detected.
  - Two processes writing at once can still log two flag lines for one script
    (log.py has no lock). For the same text, the audit entry keeps the first
    line's reasons, while items() shows the last line's.
  - A write that fails only when attempted (disk full, or a new audit file that
    cannot be created) is found after the decision is saved. The error says so
    and the entry is filled in later.
"""

from dataclasses import dataclass
from datetime import datetime

from src.ideas.model import Idea
from src.ideas.moderation import load_rules
from src.scripts.action_log import ActionLog
from src.scripts.actions import Decision, ReviewActionError, content_hash, decide
from src.scripts.audit_log import (
    AuditConflictError,
    AuditEntry,
    AuditEvent,
    AuditLog,
    AuditSaveError,
)
from src.scripts.log import ScriptLog
from src.scripts.model import Script, ScriptStatus
from src.scripts.review import FlagCode, FlagReason, review_script

PENDING = "pending"
SYSTEM_ACTOR = "system"  # who asks for approval: the code, not a person


class QueueReadError(Exception):
    """The script log or the decision log could not be read."""


class AuditSyncError(QueueReadError):
    """The audit log could not be brought up to date. A QueueReadError, so
    callers that already report those report this one too."""


@dataclass(frozen=True)
class ReviewItem:
    script: Script   # the text as logged when it was flagged
    reasons: tuple   # of FlagReason
    action: object = None  # the ReviewAction, or None while pending

    @property
    def status(self) -> str:
        return self.action.decision.value if self.action else PENDING


def _to_script(data: dict) -> Script:
    return Script(
        id=data["id"],
        idea_id=data["idea_id"],
        title=data["title"],
        theme=data["theme"],
        intro=data["intro"],
        sections=tuple(data["sections"]),
        conclusion=data["conclusion"],
        status=ScriptStatus(data["status"]),
    )


def _request_entry(logged: dict) -> AuditEntry:
    """The audit entry for one flag line of the script log."""
    script = _to_script(logged["script"])
    return AuditEntry(
        event=AuditEvent.APPROVAL_REQUESTED,
        script_id=script.id,
        actor=SYSTEM_ACTOR,
        content_hash=content_hash(script),
        at=datetime.fromisoformat(logged["logged_at"]),
        details={"reasons": "; ".join(
            f"{r['code']}: {r['detail']}" for r in logged["reasons"])},
    )


def _decision_entry(action) -> AuditEntry:
    """The audit entry for one stored ReviewAction."""
    return AuditEntry(
        event=AuditEvent(action.decision.value),
        script_id=action.script_id,
        actor=action.reviewer,
        content_hash=action.content_hash,
        at=action.decided_at,
        details={"note": action.note},
    )


class ReviewQueue:
    def __init__(self, script_log=None, action_log=None, rules=None, audit_log=None):
        self.script_log = script_log or ScriptLog()
        self.action_log = action_log or ActionLog()
        # Beside the decision log, so a queue on another folder stays there.
        self.audit_log = audit_log or AuditLog(
            self.action_log.path.with_name("audit_log.jsonl"))
        self.rules = rules if rules is not None else load_rules()

    def items(self) -> list:
        """All flagged scripts, in the order they were logged, after recovering
        any missing flag lines and audit entries."""
        items = self._load_items()
        self.sync_audit()
        return items

    def _load_items(self) -> list:
        """items() without the audit sync."""
        drafts, flagged = self._logged_scripts()

        for script_id, script in drafts.items():
            if script_id in flagged:
                continue
            idea = Idea(id=script.idea_id, title=script.title, theme=script.theme)
            result = review_script(script, idea, self.rules)
            if result.flagged:
                # ScriptLog ignores a line it already has, so this cannot
                # create a second flag line.
                self.script_log.append(result.script, result.reasons)
                flagged[script_id] = (result.script, result.reasons)

        try:
            return [
                ReviewItem(script, reasons, self.action_log.get(script_id))
                for script_id, (script, reasons) in flagged.items()
            ]
        except (OSError, ValueError) as err:
            raise QueueReadError(f"Could not read the decision log: {err}") from err

    def sync_audit(self) -> list:
        """Write every missing audit entry. Returns the entries added.

        Raises QueueReadError if the script or decision log cannot be read, and
        AuditSyncError if the audit log cannot be read or written.
        """
        expected = self._expected_audit_entries()
        try:
            self.audit_log.read()  # report a broken log even with nothing to add
            return [entry for entry in expected if self.audit_log.append(entry)]
        except (OSError, ValueError, AuditSaveError, AuditConflictError) as err:
            raise self._audit_error(err) from err

    def _check_audit_log(self) -> None:
        """Before accepting a decision: the audit log must be readable, and
        writable if it exists. Writes nothing."""
        try:
            self.audit_log.read()
            if self.audit_log.path.exists():
                with open(self.audit_log.path, "r+b"):
                    pass
        except (OSError, ValueError) as err:
            raise self._audit_error(err) from err

    def _audit_error(self, err) -> AuditSyncError:
        return AuditSyncError(
            f"The audit log {self.audit_log.path} could not be brought up to date: {err}")

    def _expected_audit_entries(self) -> list:
        """What the audit log should hold, built from the saved logs."""
        try:
            by_text = {}  # one request per script text; the first flag line wins
            for logged in self.script_log.read():
                if logged["script"]["status"] == ScriptStatus.FLAGGED.value:
                    entry = _request_entry(logged)
                    by_text.setdefault(entry.key, entry)
            requests = list(by_text.values())
        except (OSError, ValueError, KeyError, TypeError) as err:
            raise QueueReadError(f"Could not read the script log: {err}") from err
        try:
            first = {}  # one decision per script, and the first one wins
            for action in self.action_log.read():
                first.setdefault(action.script_id, action)
            return requests + [_decision_entry(action) for action in first.values()]
        except (OSError, ValueError) as err:
            raise QueueReadError(f"Could not read the decision log: {err}") from err

    def review(self, script_id: str, decision: Decision, reviewer: str, note: str = "") -> bool:
        """Record one reviewer's decision.

        Returns True if it was recorded, False if this identical decision
        already was. Raises a ReviewActionError if the rules refuse it,
        QueueReadError if a log cannot be read, ActionSaveError or
        ScriptSaveError if something cannot be saved, and AuditSyncError if the
        audit log cannot be updated (the message says if the decision was saved).
        """
        item = next((i for i in self._load_items() if i.script.id == script_id), None)
        if item is not None:
            script, codes, existing = item.script, [r.code for r in item.reasons], item.action
        else:  # not flagged: either a clean draft or an unknown id
            script, codes, existing = self._logged_scripts()[0].get(script_id), [], None

        try:
            action = decide(script_id, script, codes, decision, reviewer, existing, note)
        except ReviewActionError:
            self.sync_audit()  # a refusal still fills any gap
            raise
        if action is None:
            self.sync_audit()
            return False
        self._check_audit_log()
        saved = self.action_log.append(action)
        try:
            self.sync_audit()
        except QueueReadError as err:
            raise AuditSyncError(
                f"The decision on {script_id!r} was saved, but its audit entry may be "
                f"missing. {err}") from err
        return saved

    def _logged_scripts(self):
        """({id: draft script}, {id: (flagged script, reasons)}) from the log."""
        drafts, flagged = {}, {}
        try:
            for entry in self.script_log.read():
                script = _to_script(entry["script"])
                if script.status == ScriptStatus.DRAFT:
                    drafts[script.id] = script
                elif script.status == ScriptStatus.FLAGGED:
                    flagged[script.id] = (script, tuple(
                        FlagReason(FlagCode(r["code"]), r["detail"]) for r in entry["reasons"]))
        except (OSError, ValueError, KeyError, TypeError) as err:
            raise QueueReadError(f"Could not read the script log: {err}") from err
        return drafts, flagged
