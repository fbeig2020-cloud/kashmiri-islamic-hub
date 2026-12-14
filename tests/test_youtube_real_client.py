"""Tests for src.youtube.real_client.RealYouTubeClient, with no real
network call. Every Google API resource is a fake injected via
build_service(); HttpError is the real googleapiclient exception type so
the KnownRejectionError/UnknownOutcomeError translation is tested
against the real thing it has to catch."""

import unittest
from unittest import mock

import httplib2
from googleapiclient.errors import HttpError

from src.youtube.client import KnownRejectionError, UnknownOutcomeError
from src.youtube.real_client import RealYouTubeClient


def _http_error(status=400):
    resp = httplib2.Response({"status": str(status)})
    return HttpError(resp, b'{"error": "bad request"}')


class _FakeExecute:
    def __init__(self, result=None, error=None):
        self._result = result
        self._error = error

    def execute(self, num_retries=0):
        if self._error is not None:
            raise self._error
        return self._result


class _FakeVideosResource:
    def __init__(self, outcome):
        self._outcome = outcome

    def insert(self, part, body, media_body):
        return self._outcome


class _FakeThumbnailsResource:
    def __init__(self, outcome):
        self._outcome = outcome

    def set(self, videoId, media_body):
        return self._outcome


class _FakeCaptionsResource:
    def __init__(self, outcome):
        self._outcome = outcome

    def insert(self, part, body, media_body):
        return self._outcome


class _FakeService:
    def __init__(self, outcome):
        self._outcome = outcome

    def videos(self):
        return _FakeVideosResource(self._outcome)

    def thumbnails(self):
        return _FakeThumbnailsResource(self._outcome)

    def captions(self):
        return _FakeCaptionsResource(self._outcome)


def _service_builder(outcome):
    return lambda: _FakeService(outcome)


class UploadVideoTests(unittest.TestCase):
    def setUp(self):
        self._video_file = mock.patch(
            "src.youtube.real_client.MediaFileUpload", return_value="media").start()
        self.addCleanup(mock.patch.stopall)

    def test_succeeds_and_returns_the_youtube_video_id(self):
        client = RealYouTubeClient(
            credentials=object(),
            build_service=_service_builder(_FakeExecute(result={"id": "abc123"})))
        video_id = client.upload_video("v.mp4", "Title", "Desc", "private", timeout=5)
        self.assertEqual(video_id, "abc123")

    def test_missing_id_in_response_is_an_unknown_outcome(self):
        client = RealYouTubeClient(
            credentials=object(),
            build_service=_service_builder(_FakeExecute(result={})))
        with self.assertRaises(UnknownOutcomeError):
            client.upload_video("v.mp4", "Title", "Desc", "private", timeout=5)

    def test_http_error_is_a_known_rejection(self):
        client = RealYouTubeClient(
            credentials=object(),
            build_service=_service_builder(_FakeExecute(error=_http_error())))
        with self.assertRaises(KnownRejectionError):
            client.upload_video("v.mp4", "Title", "Desc", "private", timeout=5)

    def test_unexpected_error_is_an_unknown_outcome(self):
        client = RealYouTubeClient(
            credentials=object(),
            build_service=_service_builder(_FakeExecute(error=TimeoutError("timed out"))))
        with self.assertRaises(UnknownOutcomeError):
            client.upload_video("v.mp4", "Title", "Desc", "private", timeout=5)


class SetThumbnailTests(unittest.TestCase):
    def setUp(self):
        mock.patch("src.youtube.real_client.MediaFileUpload", return_value="media").start()
        self.addCleanup(mock.patch.stopall)

    def test_succeeds(self):
        client = RealYouTubeClient(
            credentials=object(), build_service=_service_builder(_FakeExecute(result={})))
        client.set_thumbnail("yt-id", "thumb.png", timeout=5)  # must not raise

    def test_http_error_is_a_known_rejection(self):
        client = RealYouTubeClient(
            credentials=object(),
            build_service=_service_builder(_FakeExecute(error=_http_error())))
        with self.assertRaises(KnownRejectionError):
            client.set_thumbnail("yt-id", "thumb.png", timeout=5)

    def test_unexpected_error_is_an_unknown_outcome(self):
        client = RealYouTubeClient(
            credentials=object(),
            build_service=_service_builder(_FakeExecute(error=ConnectionResetError())))
        with self.assertRaises(UnknownOutcomeError):
            client.set_thumbnail("yt-id", "thumb.png", timeout=5)


class UploadCaptionsTests(unittest.TestCase):
    def setUp(self):
        mock.patch("src.youtube.real_client.MediaFileUpload", return_value="media").start()
        self.addCleanup(mock.patch.stopall)

    def test_succeeds(self):
        client = RealYouTubeClient(
            credentials=object(), build_service=_service_builder(_FakeExecute(result={})))
        client.upload_captions("yt-id", "subs.srt", "en", timeout=5)  # must not raise

    def test_http_error_is_a_known_rejection(self):
        client = RealYouTubeClient(
            credentials=object(),
            build_service=_service_builder(_FakeExecute(error=_http_error())))
        with self.assertRaises(KnownRejectionError):
            client.upload_captions("yt-id", "subs.srt", "en", timeout=5)

    def test_unexpected_error_is_an_unknown_outcome(self):
        client = RealYouTubeClient(
            credentials=object(),
            build_service=_service_builder(_FakeExecute(error=RuntimeError("boom"))))
        with self.assertRaises(UnknownOutcomeError):
            client.upload_captions("yt-id", "subs.srt", "en", timeout=5)


if __name__ == "__main__":
    unittest.main()
