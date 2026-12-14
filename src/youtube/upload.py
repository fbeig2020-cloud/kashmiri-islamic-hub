"""Upload a video, its thumbnail and its subtitles to YouTube.

This story builds this against a FAKE client only
(src.youtube.fake_client) -- no real network call, no key, nothing
installed. A real client is a later story; it only has to raise the same
two errors (src.youtube.client) for everything below to keep working.

Nothing uploads unless a content manager has approved this EXACT
combination right now:
  - is_approved() (src.youtube.approval) is checked again here, not
    trusted from earlier, because time passes between approval and the
    moment this runs.
  - The thumbnail's status is checked again too, right before upload,
    for the same reason: a thumbnail can be sent back for redesign after
    it was approved and before the upload runs.

THE CENTRAL RULE -- what the LAST result for a video's fingerprint means
for trying again:
  - "succeeded": never upload this fingerprint again. Ever.
  - "failed" (YouTube clearly said no, every time): a fresh upload_video()
    call is allowed. Approval is checked again first, as always, so an
    old approval that no longer matches cannot slip through.
  - "started" with nothing after it, or "unknown" (a timeout or a
    crash -- we do not know what YouTube did): BLOCKED. Nobody, not even
    a retry, may call upload_video() for this fingerprint until a content
    manager checks YouTube Studio by hand and records what they found,
    with record_manual_resolution(). That call turns the block into
    either "failed" (it is not on YouTube; retry is now allowed) or
    "succeeded" (it is on YouTube; this records the YouTube video id so
    the thumbnail and subtitles can still be attached to it, and makes
    sure it is never uploaded a second time).
A different video file has a different fingerprint and is always a fresh
upload, regardless of any of the above.

KNOWN vs UNKNOWN failure -- the whole safety story:
  - KnownRejectionError: YouTube told us, before or instead of taking the
    bytes, that it did not accept the upload. We KNOW nothing landed.
    Safe to retry, up to max_attempts times, inside the SAME call.
  - Anything else -- UnknownOutcomeError, a timeout, a crash, a bug we
    did not anticipate: we do NOT know whether YouTube received it. The
    only safe thing is to stop at once, log "unknown", and tell a human
    to check YouTube Studio by hand. This is never retried automatically;
    retrying here could create a duplicate upload, which is worse than
    asking a human to look.

Order, so a crash never hides what happened:
  1. Log "started" for this attempt BEFORE calling the client. If that
     write itself fails, nothing is uploaded -- refuse rather than
     upload something this code could not account for.
  2. Call the client, with an explicit timeout.
  3. Log the outcome ("succeeded", "failed" or "unknown") once the call
     returns or raises.

The thumbnail and the subtitles are uploaded as separate steps, AFTER
the video upload has succeeded (YouTube needs the video id first). Each
is logged and retried on its own: retrying a failed thumbnail attempt
never re-uploads the video, and never touches the subtitles, and the
other way round.
"""

from enum import Enum

from src.scripts.publisher import load_content_managers
from src.thumbnails.model import ThumbnailStatus
from src.youtube.approval import (
    InvalidReviewerError,
    NotAManagerError,
    Privacy,
    ThumbnailNeedsRedesignError,
    is_approved,
)
from src.youtube.client import KnownRejectionError
from src.youtube.fingerprint import hash_file
from src.youtube.upload_log import FAILED, STARTED, SUCCEEDED, UNKNOWN, UploadLogEntry

DEFAULT_TIMEOUT_SECONDS = 30
MAX_ATTEMPTS = 3


class ManualResolution(str, Enum):
    """What a content manager found after checking YouTube Studio by
    hand for a fingerprint stuck on "started" or "unknown"."""
    NOT_ON_YOUTUBE = "not_on_youtube"   # safe to retry
    ON_YOUTUBE = "on_youtube"           # never upload again; id is on record


class UploadError(Exception):
    """An upload was refused or could not be completed. See the specific
    subclass for why."""


class NotApprovedError(UploadError):
    """is_approved() said no for this exact combination, right now."""


class AlreadyUploadedError(UploadError):
    """This video fingerprint already succeeded. Never uploaded twice."""


class UnresolvedUploadError(UploadError):
    """The last attempt for this fingerprint ended "started" or
    "unknown" and a content manager has not yet resolved it by checking
    YouTube Studio and calling record_manual_resolution(). Blocked until
    then."""


class UploadUnknownOutcomeError(UploadError):
    """We could not tell whether YouTube received this part. It was
    logged as "unknown" and NOT retried. Check YouTube Studio by hand."""


class UploadPermanentFailureError(UploadError):
    """Every retry was a known rejection; max_attempts was reached
    without success. The fingerprint is left at "failed", so a later
    call to upload_video() may try again."""


class NoSuchVideoUploadError(UploadError):
    """There is no successful video upload on record for this
    fingerprint, so a thumbnail or subtitles cannot be attached."""


def _check_can_attempt(video_hash: str, upload_log) -> None:
    """Apply THE CENTRAL RULE for the video part only, based on the last
    logged result for this fingerprint. Raises AlreadyUploadedError or
    UnresolvedUploadError; returns normally if a fresh attempt is
    allowed (no record yet, or the last one is "failed")."""
    latest = upload_log.latest(video_hash, "video")
    if latest is None or latest.status == FAILED:
        return
    if latest.status == SUCCEEDED:
        raise AlreadyUploadedError(
            f"Video fingerprint {video_hash!r} already succeeded "
            f"(youtube_video_id={latest.youtube_video_id!r}); never uploaded again.")
    raise UnresolvedUploadError(
        f"The last attempt for fingerprint {video_hash!r} ended {latest.status!r} and "
        "has not been resolved. A content manager must check YouTube Studio by hand "
        "and call record_manual_resolution() before this can be tried again.")


def record_manual_resolution(
    upload_log,
    video_hash: str,
    resolution: ManualResolution,
    reviewer: str,
    youtube_video_id: str = "",
    note: str = "",
    managers=None,
) -> None:
    """A content manager checked YouTube Studio by hand for a fingerprint
    that was stuck on "started" or "unknown", and tells us what they
    found.

    resolution=NOT_ON_YOUTUBE: it is not there. This is recorded as
      "failed", so upload_video() may try this fingerprint again
      (approval is still re-checked then, as always).
    resolution=ON_YOUTUBE: it is already there. This is recorded as
      "succeeded" with youtube_video_id on record, so upload_video()
      never tries this fingerprint again, and upload_thumbnail() /
      upload_subtitles() can still attach to that id.

    Only a content manager may record this -- the same list STORY-013
    and src.youtube.approval use (src.scripts.publisher.load_content_managers()
    by default; pass managers to use a specific set instead, mainly for
    tests).

    Raises InvalidReviewerError if reviewer is blank, NotAManagerError if
    reviewer is not on the content manager list, ManagerListError if the
    list itself cannot be read, ValueError if resolution is ON_YOUTUBE
    and youtube_video_id is blank, and UploadSaveError if the log write
    fails.
    """
    reviewer = (reviewer or "").strip()
    if not reviewer:
        raise InvalidReviewerError("A reviewer name is required to record a manual resolution")
    managers = managers if managers is not None else load_content_managers()
    if reviewer not in {name.strip() for name in managers}:
        raise NotAManagerError(
            f"{reviewer!r} is not a content manager; only a content manager may "
            "record a manual resolution")
    resolution = ManualResolution(resolution)
    youtube_video_id = (youtube_video_id or "").strip()
    if resolution == ManualResolution.ON_YOUTUBE and not youtube_video_id:
        raise ValueError("youtube_video_id is required when resolution is ON_YOUTUBE")

    latest = upload_log.latest(video_hash, "video")
    next_attempt = (latest.attempt + 1) if latest else 1
    status = SUCCEEDED if resolution == ManualResolution.ON_YOUTUBE else FAILED
    detail = f"manually resolved: {resolution.value}" + (f" -- {note}" if note else "")

    upload_log.append(UploadLogEntry(
        video_hash=video_hash, kind="video", attempt=next_attempt, status=status,
        youtube_video_id=youtube_video_id if resolution == ManualResolution.ON_YOUTUBE else "",
        detail=detail, reviewer=reviewer,
    ))


def _attempt_with_retry(kind: str, video_hash: str, upload_log, call, max_attempts: int):
    """Run call() with the started/outcome logging and the retry rule
    described in the module notes. Returns call()'s result on success."""
    last_detail = ""
    for attempt in range(1, max_attempts + 1):
        # Step 1: log "started" BEFORE calling. If this fails, we refuse
        # to call at all -- see UploadSaveError, which is allowed to
        # propagate here and abort the whole attempt.
        upload_log.append(UploadLogEntry(
            video_hash=video_hash, kind=kind, attempt=attempt, status=STARTED))

        try:
            result = call()
        except KnownRejectionError as err:
            last_detail = str(err)
            upload_log.append(UploadLogEntry(
                video_hash=video_hash, kind=kind, attempt=attempt,
                status=FAILED, detail=last_detail))
            if attempt == max_attempts:
                raise UploadPermanentFailureError(
                    f"{kind} for fingerprint {video_hash!r} was rejected by YouTube "
                    f"{max_attempts} time(s) in a row; giving up: {last_detail}")
            continue  # YouTube definitely did not receive it; safe to try again
        except Exception as err:  # UnknownOutcomeError, a timeout, or anything unexpected
            upload_log.append(UploadLogEntry(
                video_hash=video_hash, kind=kind, attempt=attempt,
                status=UNKNOWN, detail=str(err)))
            raise UploadUnknownOutcomeError(
                f"Could not tell whether YouTube received the {kind} for fingerprint "
                f"{video_hash!r} (attempt {attempt}): {err}. This was NOT retried "
                "automatically. Please check YouTube Studio by hand."
            ) from err

        youtube_video_id = result if isinstance(result, str) else ""
        upload_log.append(UploadLogEntry(
            video_hash=video_hash, kind=kind, attempt=attempt,
            status=SUCCEEDED, youtube_video_id=youtube_video_id))
        return result


def upload_video(
    request,
    approval_log,
    thumbnail_status: ThumbnailStatus,
    upload_log,
    client,
    timeout=DEFAULT_TIMEOUT_SECONDS,
    max_attempts=MAX_ATTEMPTS,
) -> str:
    """Upload the main video file. Returns the YouTube video id.

    Raises NotApprovedError, ThumbnailNeedsRedesignError,
    AlreadyUploadedError, UnresolvedUploadError, UploadUnknownOutcomeError,
    UploadPermanentFailureError, and lets UploadSaveError propagate if
    the log itself cannot be written.
    """
    if not is_approved(request, approval_log):
        raise NotApprovedError(
            f"Video {request.video_id!r} is not approved for exactly this video, "
            "thumbnail, subtitles, title, description and privacy setting; refusing "
            "to upload")

    if thumbnail_status == ThumbnailStatus.NEEDS_REDESIGN:
        raise ThumbnailNeedsRedesignError(
            f"Thumbnail for video {request.video_id!r} is marked needs_redesign "
            "right now; refusing to upload")

    video_hash = hash_file(request.video_path)
    _check_can_attempt(video_hash, upload_log)

    return _attempt_with_retry(
        "video", video_hash, upload_log,
        call=lambda: client.upload_video(
            request.video_path, request.title, request.description,
            Privacy(request.privacy).value, timeout=timeout),
        max_attempts=max_attempts,
    )


def upload_thumbnail(request, upload_log, client, timeout=DEFAULT_TIMEOUT_SECONDS,
                      max_attempts=MAX_ATTEMPTS) -> None:
    """Attach the thumbnail to the video that was already uploaded for
    this request's video file. Raises NoSuchVideoUploadError if the video
    itself has not succeeded yet. Retrying this never touches the video
    or the subtitles."""
    video_hash = hash_file(request.video_path)
    youtube_video_id = upload_log.succeeded_youtube_video_id(video_hash)
    if youtube_video_id is None:
        raise NoSuchVideoUploadError(
            f"No successful video upload on record for fingerprint {video_hash!r}; "
            "cannot attach a thumbnail yet")

    _attempt_with_retry(
        "thumbnail", video_hash, upload_log,
        call=lambda: client.set_thumbnail(youtube_video_id, request.thumbnail_path, timeout=timeout),
        max_attempts=max_attempts,
    )


def upload_subtitles(request, upload_log, client, language="en",
                      timeout=DEFAULT_TIMEOUT_SECONDS, max_attempts=MAX_ATTEMPTS) -> None:
    """Attach the English subtitles to the video that was already
    uploaded for this request's video file. Raises NoSuchVideoUploadError
    if the video itself has not succeeded yet. Retrying this never
    touches the video or the thumbnail."""
    video_hash = hash_file(request.video_path)
    youtube_video_id = upload_log.succeeded_youtube_video_id(video_hash)
    if youtube_video_id is None:
        raise NoSuchVideoUploadError(
            f"No successful video upload on record for fingerprint {video_hash!r}; "
            "cannot attach subtitles yet")

    _attempt_with_retry(
        "subtitles", video_hash, upload_log,
        call=lambda: client.upload_captions(
            youtube_video_id, request.subtitle_path, language, timeout=timeout),
        max_attempts=max_attempts,
    )
