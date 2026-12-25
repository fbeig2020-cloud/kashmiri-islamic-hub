"""Human review of logged video performance rows.

Reuses STORY-008's review log as-is (src.analytics.review_log -
ReviewEntry, ReviewLog, ReviewDecision), just pointed at this story's own
log file, so this module adds no new review-log format and does not
touch how STORY-008 works.

Only a content manager may review (src.scripts.publisher.load_content_managers(),
same list STORY-008, STORY-013 and the YouTube approval step use).

A reviewer can mark ANY logged row "correct" or "needs_correction" -
not just the ones the automatic checker already called "suspect". A
wrong number can still look normal to the checker.

A review decision is either:
  - "correct"           the row is right as logged
  - "needs_correction"  the row is wrong; a note must say what is wrong

Decisions are saved in their own append-only log, never in the
performance log (src.analytics.performance_log) - nothing here ever
edits a logged row. Reviewing the same row with the identical decision,
reviewer and note again is a no-op. A DIFFERENT decision, reviewer or
note for the SAME row is refused: once reviewed, a decision is final.

A row that was never logged (see src.analytics.performance_log) cannot
be reviewed at all. If a video's numbers change, that is a new logged
row with its own key, and it needs its own review - a decision never
carries over to different numbers.
"""

from src.analytics.performance_log import PerformanceLog
from src.analytics.review_log import (
    ReviewConflictError,
    ReviewDecision,
    ReviewEntry,
    ReviewLog,
)
from src.scripts.publisher import ManagerListError, NotAManagerError, load_content_managers

DEFAULT_REVIEW_LOG_PATH = "data/video_performance_review_log.jsonl"


class InvalidReviewerError(Exception):
    """No reviewer name was given."""


class UnknownRowError(Exception):
    """This row key was never logged, so it cannot be reviewed."""


class NoteRequiredError(Exception):
    """needs_correction needs a note explaining what is wrong."""


def _check_reviewer(reviewer: str, managers) -> str:
    reviewer = (reviewer or "").strip()
    if not reviewer:
        raise InvalidReviewerError("A reviewer name is required")
    managers = managers if managers is not None else load_content_managers()
    if reviewer not in {name.strip() for name in managers}:
        raise NotAManagerError(
            f"{reviewer!r} is not a content manager; only a content manager "
            "may review a performance row")
    return reviewer


def _default_review_log() -> ReviewLog:
    return ReviewLog(DEFAULT_REVIEW_LOG_PATH)


def review_row(
    row_key: str,
    decision: ReviewDecision,
    reviewer: str,
    note: str = "",
    perf_log: PerformanceLog = None,
    review_log: ReviewLog = None,
    managers=None,
) -> bool:
    """Record a content manager's review of one logged performance row.

    Returns True if the decision was recorded now, False if this
    identical decision already was.

    Raises:
      InvalidReviewerError  reviewer is blank
      NotAManagerError      reviewer is not on the content manager list
      ManagerListError      the content manager list could not be read
      UnknownRowError       row_key was never logged as a metric row
      NoteRequiredError     needs_correction has no note
      ReviewConflictError   a different decision is already on record
      PerformanceLogError / PerformanceLogSaveError  the performance log
                             could not be read (it is never written to)
      ReviewSaveError       the review decision could not be saved
    """
    decision = ReviewDecision(decision)
    reviewer = _check_reviewer(reviewer, managers)
    note = (note or "").strip()

    perf_log = perf_log or PerformanceLog()
    review_log = review_log or _default_review_log()

    logged = {entry.key: entry for entry in perf_log.read() if entry.kind == "metric"}
    row_entry = logged.get(row_key)
    if row_entry is None:
        raise UnknownRowError(
            f"Row {row_key!r} was never logged; it cannot be reviewed")

    if decision == ReviewDecision.NEEDS_CORRECTION and not note:
        raise NoteRequiredError("needs_correction requires a note saying what is wrong")

    entry = ReviewEntry(
        insight_key=row_key,
        decision=decision.value,
        reviewer=reviewer,
        note=note,
    )
    return review_log.append(entry)


def list_awaiting_review(perf_log: PerformanceLog = None, review_log: ReviewLog = None) -> tuple:
    """Logged rows that have no review decision on record yet."""
    perf_log = perf_log or PerformanceLog()
    review_log = review_log or _default_review_log()

    reviewed_keys = {entry.insight_key for entry in review_log.read()}
    rows = (entry for entry in perf_log.read() if entry.kind == "metric")
    return tuple(entry for entry in rows if entry.key not in reviewed_keys)


def list_needs_correction(perf_log: PerformanceLog = None, review_log: ReviewLog = None) -> tuple:
    """(row, review) pairs for every row a reviewer has flagged
    needs_correction."""
    perf_log = perf_log or PerformanceLog()
    review_log = review_log or _default_review_log()

    rows_by_key = {entry.key: entry for entry in perf_log.read() if entry.kind == "metric"}
    pairs = []
    for review in review_log.read():
        if review.decision != ReviewDecision.NEEDS_CORRECTION.value:
            continue
        row = rows_by_key.get(review.insight_key)
        if row is not None:
            pairs.append((row, review))
    return tuple(pairs)
