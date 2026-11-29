"""The publish gate: a flagged script is published only after a content manager
approved it.

"Publishing" is a LOCAL RECORD ONLY: one "published" entry in the audit log.
Nothing is sent anywhere. YouTube is STORY-007.

publish() refuses unless all of these hold, checked in this order:
  1. The audit log can be brought up to date (ReviewQueue.items() runs
     sync_audit()).
  2. The script is flagged.
  3. Its stored decision is "approved", for the text that would be published.
  4. The audit log holds "approval_requested" and "approved" for that text, and
     the "approved" entry matches the stored decision.
  5. The approver is on the content manager list. The publisher need not be.

The "published" entry's actor is the publisher; its details say who approved,
when, and their note. Publishing again by the same publisher adds nothing. A
different publisher is refused.

The content manager list is data/content_managers.json (git-ignored):
    {"content_managers": ["Name One", "Name Two"]}
If it is missing, unreadable or empty, nothing can be published.

KNOWN LIMITS:
  - Manager and publisher are names, not a login. Names must match exactly,
    ignoring spaces at either end.
  - Two publishes at the same moment could write two entries.
  - Only flagged scripts can be reviewed, so an unflagged one cannot be
    published.
"""

import json
from pathlib import Path

from src.scripts.actions import Decision, content_hash
from src.scripts.audit_log import AuditConflictError, AuditEntry, AuditEvent

DEFAULT_MANAGERS_PATH = Path("data") / "content_managers.json"


class PublishError(Exception):
    """Publishing was refused. No "published" entry was written."""


class ManagerListError(PublishError):
    pass


class NotApprovedError(PublishError):
    pass


class AuditMissingError(PublishError):
    pass


class NotAManagerError(PublishError):
    pass


class AlreadyPublishedError(PublishError):
    pass


def load_content_managers(path=DEFAULT_MANAGERS_PATH) -> frozenset:
    """The content manager names. Raises ManagerListError, never returns an
    empty set."""
    path = Path(path)
    try:
        # utf-8-sig: Windows editors often add a byte order mark.
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as err:
        raise ManagerListError(
            f"Could not read the content manager list {path}: {err}") from err

    names = data.get("content_managers") if isinstance(data, dict) else None
    if (not isinstance(names, list) or not names
            or not all(isinstance(n, str) and n.strip() for n in names)):
        raise ManagerListError(
            f'The content manager list {path} must look like '
            '{"content_managers": ["Name"]}, with at least one name and no blanks')
    return frozenset(n.strip() for n in names)


def publish(queue, script_id: str, publisher: str, managers) -> bool:
    """Publish one approved script (see the module notes).

    queue     a ReviewQueue
    managers  the content manager names, from load_content_managers()

    Returns True if it was published now, False if this publisher already had.
    Raises PublishError if refused. If a log cannot be read or written, raises
    QueueReadError (including AuditSyncError), ScriptSaveError or
    AuditSaveError; nothing is published then either.
    """
    publisher = (publisher or "").strip()
    if not publisher:
        raise PublishError("A publisher name is required")
    if isinstance(managers, str) or not managers:
        raise ManagerListError("No content managers are listed; nothing can be published")

    # items() recovers lost flags and then runs sync_audit(), before any check.
    item = next((i for i in queue.items() if i.script.id == script_id), None)
    if item is None:
        raise NotApprovedError(
            f"Script {script_id!r} is not a flagged script, so it has no approval")

    action = item.action
    if action is None:
        raise NotApprovedError(f"Script {script_id!r} has not been approved yet")
    if action.decision != Decision.APPROVED:
        raise NotApprovedError(f"Script {script_id!r} was rejected by {action.reviewer!r}")
    text_hash = content_hash(item.script)
    if action.content_hash != text_hash:
        raise NotApprovedError(
            f"Script {script_id!r} changed after it was approved")

    # Read the audit log again: trust what is in the file, not that sync ran.
    recorded = {entry.key: entry for entry in queue.audit_log.read()}
    request = recorded.get((AuditEvent.APPROVAL_REQUESTED, script_id, text_hash))
    approval = recorded.get((AuditEvent.APPROVED, script_id, text_hash))
    if request is None:
        raise AuditMissingError(
            f"{queue.audit_log.path} has no approval_requested entry for {script_id!r}")
    if approval is None or (approval.actor, approval.details) != (
            action.reviewer, {"note": action.note}):
        raise AuditMissingError(
            f"{queue.audit_log.path} has no approved entry for {script_id!r} "
            "that matches the stored decision")

    managers = {name.strip() for name in managers}
    if action.reviewer not in managers:
        raise NotAManagerError(
            f"Script {script_id!r} was approved by {action.reviewer!r}, "
            "who is not a content manager")

    try:
        return queue.audit_log.append(AuditEntry(
            event=AuditEvent.PUBLISHED,
            script_id=script_id,
            actor=publisher,
            content_hash=text_hash,
            details={
                "approved_by": action.reviewer,
                "approved_at": action.decided_at.isoformat(),
                "note": action.note,
            },
        ))
    except AuditConflictError as err:
        raise AlreadyPublishedError(
            f"Script {script_id!r} was already published: {err}") from err
