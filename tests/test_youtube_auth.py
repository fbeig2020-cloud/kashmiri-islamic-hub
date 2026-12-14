"""Tests for src.youtube.auth: login/channel-lookup plumbing, with no
real network call. Every Google API call is replaced by a fake
build_service()/service object; nothing here ever contacts YouTube."""

import unittest
from unittest.mock import patch

from src.youtube.auth import (
    AuthError,
    WrongChannelError,
    get_channel_title,
    load_credentials,
    login,
    require_allowed_channel,
)


class _FakeExecuteResult:
    def __init__(self, data):
        self._data = data

    def execute(self, num_retries=0):
        return self._data


class _FakeChannelsResource:
    def __init__(self, data):
        self._data = data

    def list(self, part, mine):
        return _FakeExecuteResult(self._data)


class _FakeService:
    def __init__(self, data):
        self._data = data

    def channels(self):
        return _FakeChannelsResource(self._data)


def _service_with_title(title):
    return lambda: _FakeService({"items": [{"snippet": {"title": title}}]})


def _service_with_no_items():
    return lambda: _FakeService({"items": []})


def _service_that_raises(exc):
    def build_service():
        raise exc
    return build_service


class LoadCredentialsTests(unittest.TestCase):
    def test_missing_token_raises_AuthError(self):
        with patch("src.youtube.auth.TOKEN_PATH") as fake_path:
            fake_path.exists.return_value = False
            with self.assertRaises(AuthError):
                load_credentials()


class LoginTests(unittest.TestCase):
    def test_missing_client_secret_raises_AuthError(self):
        with patch("src.youtube.auth.CLIENT_SECRET_PATH") as fake_path:
            fake_path.exists.return_value = False
            with self.assertRaises(AuthError):
                login()


class GetChannelTitleTests(unittest.TestCase):
    def test_returns_title_from_the_connected_channel(self):
        creds = object()
        title = get_channel_title(creds, build_service=_service_with_title("KIH Test"))
        self.assertEqual(title, "KIH Test")

    def test_no_channel_raises_AuthError(self):
        creds = object()
        with self.assertRaises(AuthError):
            get_channel_title(creds, build_service=_service_with_no_items())

    def test_unexpected_error_raises_AuthError_not_the_original(self):
        creds = object()
        with self.assertRaises(AuthError):
            get_channel_title(creds, build_service=_service_that_raises(RuntimeError("boom")))


class RequireAllowedChannelTests(unittest.TestCase):
    def test_allowed_channel_passes_and_returns_its_title(self):
        creds = object()
        title = require_allowed_channel(creds, build_service=_service_with_title("KIH Test"))
        self.assertEqual(title, "KIH Test")

    def test_other_channel_is_refused(self):
        creds = object()
        with self.assertRaises(WrongChannelError):
            require_allowed_channel(creds, build_service=_service_with_title("Someone Else's Channel"))


if __name__ == "__main__":
    unittest.main()
