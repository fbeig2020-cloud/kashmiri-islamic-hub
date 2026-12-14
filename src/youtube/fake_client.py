"""A fake YouTube client for building and testing the upload logic
without any network call, any key, or any installed library.

Give it a list of OUTCOMES for each method. Each call to that method
takes the next outcome off the front of its list:
  "succeeded"          the call pretends to work
  an Exception instance  the call raises exactly that exception

If a method's outcome list runs out, it keeps repeating the last outcome
given (so a test that only cares about the first call can pass a
one-item list).

This is a stand-in. A real client (not built in this story) would call
the actual YouTube Data API and translate its errors into
KnownRejectionError or UnknownOutcomeError; nothing in src.youtube.upload
would need to change.
"""

from src.youtube.client import KnownRejectionError, UnknownOutcomeError

FAKE_VIDEO_ID = "yt-fake-video-id"


class FakeYouTubeClient:
    def __init__(self, video_outcomes=None, thumbnail_outcomes=None, caption_outcomes=None):
        self._video_outcomes = list(video_outcomes or ["succeeded"])
        self._thumbnail_outcomes = list(thumbnail_outcomes or ["succeeded"])
        self._caption_outcomes = list(caption_outcomes or ["succeeded"])
        self.calls = []  # (method, kwargs) for every call made, for tests to inspect

    def _next(self, outcomes):
        outcome = outcomes.pop(0) if len(outcomes) > 1 else outcomes[0]
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    def upload_video(self, path, title, description, privacy, timeout):
        self.calls.append(("upload_video", {
            "path": path, "title": title, "description": description,
            "privacy": privacy, "timeout": timeout,
        }))
        self._next(self._video_outcomes)
        return FAKE_VIDEO_ID

    def set_thumbnail(self, youtube_video_id, image_path, timeout):
        self.calls.append(("set_thumbnail", {
            "youtube_video_id": youtube_video_id, "image_path": image_path, "timeout": timeout,
        }))
        self._next(self._thumbnail_outcomes)

    def upload_captions(self, youtube_video_id, subtitle_path, language, timeout):
        self.calls.append(("upload_captions", {
            "youtube_video_id": youtube_video_id, "subtitle_path": subtitle_path,
            "language": language, "timeout": timeout,
        }))
        self._next(self._caption_outcomes)
