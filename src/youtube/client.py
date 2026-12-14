"""What a YouTube client must do, and the two kinds of failure that
matter to the upload logic.

Two clients implement this contract:
  - src.youtube.fake_client.FakeYouTubeClient -- no network, used by
    tests and by "practice" uploads.
  - src.youtube.real_client.RealYouTubeClient -- the real YouTube Data
    API v3, used only for a "--real" upload (see scripts/youtube.py).
Both raise exactly the two exceptions below, so src.youtube.upload never
needs to know which one it is talking to: it only cares whether YouTube
is known to have rejected the upload, or whether that is unknown.

A client must offer three methods, each taking an explicit timeout in
seconds and never waiting forever:
  upload_video(path, title, description, privacy, timeout) -> youtube_video_id (str)
  set_thumbnail(youtube_video_id, image_path, timeout) -> None
  upload_captions(youtube_video_id, subtitle_path, language, timeout) -> None
"""

import contextlib
import socket


@contextlib.contextmanager
def socket_timeout(seconds):
    """Apply `seconds` as a timeout to any network call made inside the
    block, then restore whatever the timeout was before.

    The Google API client used by src.youtube.real_client and
    src.youtube.auth has no per-call timeout parameter, so this is how
    "every external call gets an explicit timeout" (CLAUDE.md) is
    enforced for those calls.
    """
    previous = socket.getdefaulttimeout()
    socket.setdefaulttimeout(seconds)
    try:
        yield
    finally:
        socket.setdefaulttimeout(previous)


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
