"""What a YouTube client must do, and the two kinds of failure that
matter to the upload logic.

This file defines no real network calls -- this story builds a FAKE
client only (src.youtube.fake_client). A real client, when built later,
raises these same two exceptions so src.youtube.upload does not need to
change: it only cares whether YouTube is known to have rejected the
upload, or whether that is unknown.

A client must offer three methods, each taking an explicit timeout in
seconds and never waiting forever:
  upload_video(path, title, description, privacy, timeout) -> youtube_video_id (str)
  set_thumbnail(youtube_video_id, image_path, timeout) -> None
  upload_captions(youtube_video_id, subtitle_path, language, timeout) -> None
"""


class YouTubeClientError(Exception):
    """Base class for an error a YouTube client raises."""


class KnownRejectionError(YouTubeClientError):
    """YouTube told us, clearly, that it did not accept the upload (bad
    auth, quota exceeded, invalid request, and the like). We KNOW the
    bytes were not received. Safe to retry."""


class UnknownOutcomeError(YouTubeClientError):
    """The call did not finish cleanly (a timeout, a dropped connection)
    and we cannot tell whether YouTube received the upload. NOT safe to
    retry automatically."""
