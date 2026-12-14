"""Video approval: a content manager checks the video, thumbnail, English
subtitles, title, description and privacy setting TOGETHER, and either
approves or rejects that exact combination.

Nothing here uploads anything. This only answers: "has a content manager
approved exactly this video, with this thumbnail, these subtitles, this
title, this description and this privacy setting?" That answer is
src.youtube.approval.is_approved().

The approval is tied to the exact files and text, not just a video id.
It is one combined fingerprint, built from:
  - the video file's fingerprint   (src.youtube.fingerprint.hash_file)
  - the thumbnail file's fingerprint (the PNG/JPG, not the SVG)
  - the subtitle file's fingerprint (the .srt)
  - the title text
  - the description text
  - the privacy setting

Change any one of those -- re-render the video, swap the thumbnail, fix a
subtitle line, reword the title or description, change privacy -- and the
combined fingerprint changes. The old approval does not match the new
fingerprint, so it no longer counts for anything; the video goes back to
not-approved until a content manager approves the new combination.

Only a content manager may approve or reject. "Content manager" means the
same list STORY-013 uses: src.scripts.publisher.load_content_managers(),
reading data/content_managers.json. This module does not keep its own
list.

A thumbnail whose current status is ThumbnailStatus.NEEDS_REDESIGN is
refused outright by approve(): that thumbnail already failed a human's
review, so it must not be the one a video gets approved with. Rejecting
is always allowed, whatever the thumbnail's status -- rejecting cannot
make anything more wrong.

Decisions are recorded in an append-only log (src.youtube.approval_log).
Approving or rejecting the identical combination again, by the same
reviewer with the same note, is a no-op. A different decision, reviewer
or note for the SAME fingerprint is refused: once a content manager has
decided on an exact combination, that decision is final, same as the
script review log this project already has.

FAIL CLOSED: if the approval log cannot be read, is_approved() does not
raise -- it returns False. "Cannot tell if it was approved" and "was not
approved" must look the same to any code that is about to upload a video.
approve()/reject() do raise if the log cannot be read or written, because
there the caller needs to know their decision was not recorded.
"""

import hashlib
import json
from dataclasses import dataclass
from enum import Enum

from src.scripts.publisher import ManagerListError, load_content_managers
from src.thumbnails.model import ThumbnailStatus
from src.youtube.approval_log import (
    ApprovalConflictError,
    ApprovalEntry,
    ApprovalLog,
    ApprovalLogError,
    ApprovalSaveError,
)
from src.youtube.fingerprint import FingerprintError, hash_file


class Privacy(str, Enum):
    PRIVATE = "private"
    UNLISTED = "unlisted"
    PUBLIC = "public"


class Decision(str, Enum):
    APPROVED = "approved"
    REJECTED = "rejected"


class VideoApprovalError(Exception):
    """A video approval decision was refused. Nothing was logged."""


class ThumbnailNeedsRedesignError(VideoApprovalError):
    pass


class NotAManagerError(VideoApprovalError):
    pass


class InvalidReviewerError(VideoApprovalError):
    pass


@dataclass(frozen=True)
class VideoApprovalRequest:
    """What a content manager is being asked to approve, as the exact
    files and text that will be used if they say yes."""
    video_id: str
    video_path: str
    thumbnail_path: str   # the PNG/JPG, not the SVG
    subtitle_path: str    # the .srt
    title: str
    description: str
    privacy: Privacy = Privacy.PRIVATE


def fingerprint_request(request: VideoApprovalRequest) -> str:
    """The combined fingerprint for this exact request.

    Raises FingerprintError if the video, thumbnail or subtitle file
    cannot be read.
    """
    parts = {
        "video_hash": hash_file(request.video_path),
        "thumbnail_hash": hash_file(request.thumbnail_path),
        "subtitle_hash": hash_file(request.subtitle_path),
        "title": request.title,
        "description": request.description,
        "privacy": Privacy(request.privacy).value,
    }
    return hashlib.sha256(
        json.dumps(parts, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()


def _check_reviewer(reviewer: str, managers) -> str:
    reviewer = (reviewer or "").strip()
    if not reviewer:
        raise InvalidReviewerError("A reviewer name is required")
    managers = managers if managers is not None else load_content_managers()
    if reviewer not in {name.strip() for name in managers}:
        raise NotAManagerError(
            f"{reviewer!r} is not a content manager; only a content manager "
            "may approve or reject a video")
    return reviewer


def decide(
    request: VideoApprovalRequest,
    decision: Decision,
    reviewer: str,
    log: ApprovalLog,
    thumbnail_status: ThumbnailStatus = ThumbnailStatus.FLAGGED,
    note: str = "",
    managers=None,
) -> bool:
    """Record one content manager's decision on this exact combination.

    Returns True if the decision was recorded now, False if this identical
    decision already was.

    Raises:
      InvalidReviewerError    reviewer is blank
      NotAManagerError        reviewer is not on the content manager list
      ManagerListError        the content manager list itself could not be
                               read (propagates from load_content_managers())
      ThumbnailNeedsRedesignError  decision is APPROVED and the thumbnail
                               is currently marked needs_redesign
      FingerprintError        the video, thumbnail or subtitle file could
                               not be read
      ApprovalConflictError   a different decision is already on record
                               for this exact combination
      ApprovalSaveError       the decision could not be saved
    """
    decision = Decision(decision)
    reviewer = _check_reviewer(reviewer, managers)

    if decision == Decision.APPROVED and thumbnail_status == ThumbnailStatus.NEEDS_REDESIGN:
        raise ThumbnailNeedsRedesignError(
            f"Thumbnail for video {request.video_id!r} is marked needs_redesign; "
            "it cannot be used to approve this video")

    fingerprint = fingerprint_request(request)
    entry = ApprovalEntry(
        fingerprint=fingerprint,
        video_id=request.video_id,
        decision=decision.value,
        reviewer=reviewer,
        note=note,
    )
    return log.append(entry)


def approve(request, reviewer, log, thumbnail_status=ThumbnailStatus.FLAGGED, note="", managers=None) -> bool:
    """decide() with decision=APPROVED. See decide() for the raised errors."""
    return decide(request, Decision.APPROVED, reviewer, log, thumbnail_status, note, managers)


def reject(request, reviewer, log, note="", managers=None) -> bool:
    """decide() with decision=REJECTED. A rejection is never blocked by the
    thumbnail's status. See decide() for the raised errors."""
    return decide(request, Decision.REJECTED, reviewer, log,
                  thumbnail_status=ThumbnailStatus.FLAGGED, note=note, managers=managers)


def is_approved(request: VideoApprovalRequest, log: ApprovalLog) -> bool:
    """Has a content manager approved exactly this combination of files
    and text, as they stand right now?

    Fails closed: if any file is missing or unreadable, or the approval
    log cannot be read, this returns False rather than raising. "Cannot
    tell" must never be mistaken for "approved".
    """
    try:
        fingerprint = fingerprint_request(request)
        entries = log.read()
    except (FingerprintError, ApprovalLogError):
        return False

    matching = [e for e in entries if e.fingerprint == fingerprint]
    if not matching:
        return False
    return matching[-1].decision == Decision.APPROVED.value
