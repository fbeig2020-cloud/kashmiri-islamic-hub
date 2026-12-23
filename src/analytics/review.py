"""Human review of logged audience insights.

Only a content manager may review (src.scripts.publisher.load_content_managers(),
reading data/content_managers.json - the same list STORY-013 and the
YouTube approval step use; this module keeps no list of its own).

A review decision is either:
  - "correct"           the insight is right as logged
  - "needs_correction"  the insight is wrong; a note must say what is wrong

A note is also required to mark a "suspect" insight "correct" - trusting
something the system itself flagged as unsupported needs a reason on
record, not a silent override.

Decisions are saved in their own append-only log (src.analytics.review_log),
never in the insight log (src.analytics.log) - nothing here ever edits a
logged insight. Reviewing the same insight with the identical decision,
reviewer and note again is a no-op. A DIFFERENT decision, reviewer or note
for the SAME insight is refused: once reviewed, a decision is final, same
as every other review log in this project.

An insight that was never logged (see src.analytics.log) cannot be
reviewed at all.
"""

from src.analytics.log import AudienceInsightLog
from src.analytics.review_log import (
    ReviewConflictError,
    ReviewDecision,
    ReviewEntry,
    ReviewLog,
)
from src.scripts.publisher import ManagerListError, NotAManagerError, load_content_managers


class InvalidReviewerError(Exception):
    """No reviewer name was given."""


class UnknownInsightError(Exception):
    """This insight key was never logged, so it cannot be reviewed."""


class NoteRequiredError(Exception):
    """This decision needs a note explaining what is wrong."""


def _check_reviewer(reviewer: str, managers) -> str:
    reviewer = (reviewer or "").strip()
    if not reviewer:
        raise InvalidReviewerError("A reviewer name is required")
    managers = managers if managers is not None else load_content_managers()
    if reviewer not in {name.strip() for name in managers}:
        raise NotAManagerError(
            f"{reviewer!r} is not a content manager; only a content manager "
            "may review an insight")
    return reviewer


def review_insight(
    insight_key: str,
    decision: ReviewDecision,
    reviewer: str,
    note: str = "",
    insight_log: AudienceInsightLog = None,
    review_log: ReviewLog = None,
    managers=None,
) -> bool:
    """Record a content manager's review of one logged insight.

    Returns True if the decision was recorded now, False if this identical
    decision already was.

    Raises:
      InvalidReviewerError  reviewer is blank
      NotAManagerError      reviewer is not on the content manager list
      ManagerListError      the content manager list could not be read
      UnknownInsightError   insight_key was never logged as an insight
      NoteRequiredError     needs_correction has no note, or correct is
                             being given to a suspect insight with no note
      ReviewConflictError   a different decision is already on record
      AudienceInsightSaveError / AudienceInsightLogError  the insight log
                             could not be read (it is never written to)
      ReviewSaveError       the review decision could not be saved
    """
    decision = ReviewDecision(decision)
    reviewer = _check_reviewer(reviewer, managers)
    note = (note or "").strip()

    insight_log = insight_log or AudienceInsightLog()
    review_log = review_log or ReviewLog()

    logged = {entry.key: entry for entry in insight_log.read() if entry.kind == "insight"}
    insight_entry = logged.get(insight_key)
    if insight_entry is None:
        raise UnknownInsightError(
            f"Insight {insight_key!r} was never logged; it cannot be reviewed")

    if decision == ReviewDecision.NEEDS_CORRECTION and not note:
        raise NoteRequiredError("needs_correction requires a note saying what is wrong")
    if decision == ReviewDecision.CORRECT and insight_entry.status == "suspect" and not note:
        raise NoteRequiredError(
            "marking a suspect insight correct requires a note explaining why")

    entry = ReviewEntry(
        insight_key=insight_key,
        decision=decision.value,
        reviewer=reviewer,
        note=note,
    )
    return review_log.append(entry)


def list_awaiting_review(insight_log: AudienceInsightLog = None, review_log: ReviewLog = None) -> tuple:
    """Logged insights (needs_review or suspect) that have no review
    decision on record yet."""
    insight_log = insight_log or AudienceInsightLog()
    review_log = review_log or ReviewLog()

    reviewed_keys = {entry.insight_key for entry in review_log.read()}
    insights = (entry for entry in insight_log.read() if entry.kind == "insight")
    return tuple(entry for entry in insights if entry.key not in reviewed_keys)


def list_needs_correction(insight_log: AudienceInsightLog = None, review_log: ReviewLog = None) -> tuple:
    """(insight, review) pairs for every insight a reviewer has flagged
    needs_correction."""
    insight_log = insight_log or AudienceInsightLog()
    review_log = review_log or ReviewLog()

    insights_by_key = {entry.key: entry for entry in insight_log.read() if entry.kind == "insight"}
    pairs = []
    for review in review_log.read():
        if review.decision != ReviewDecision.NEEDS_CORRECTION.value:
            continue
        insight = insights_by_key.get(review.insight_key)
        if insight is not None:
            pairs.append((insight, review))
    return tuple(pairs)
