import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from src.analytics.gemini_client import (
    ConnectionProblem,
    GeminiClient,
    GeminiKeyError,
    GeminiRequestError,
    GeminiTransport,
    read_api_key,
)


def ok_body(text: str) -> str:
    return json.dumps({"candidates": [{"content": {"parts": [{"text": text}]}}]})


class FakeTransport(GeminiTransport):
    """A canned, scripted transport - never touches the network."""

    def __init__(self, responses):
        # responses: list of (status, text) tuples, or an Exception instance,
        # consumed in order, one per post() call.
        self._responses = list(responses)
        self.calls = []

    def post(self, url, headers, body, timeout):
        self.calls.append({"url": url, "headers": headers, "body": body, "timeout": timeout})
        outcome = self._responses.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


class TestReadApiKey(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)

    def test_missing_key_file_raises(self):
        with self.assertRaises(GeminiKeyError):
            read_api_key(self.dir / "nope.txt")

    def test_empty_key_file_raises(self):
        path = self.dir / "key.txt"
        path.write_text("   \n", encoding="utf-8")
        with self.assertRaises(GeminiKeyError):
            read_api_key(path)

    def test_good_key_file_is_read_and_stripped(self):
        path = self.dir / "key.txt"
        path.write_text("  my-test-key  \n", encoding="utf-8")
        self.assertEqual(read_api_key(path), "my-test-key")


class TestGeminiClient(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.key_path = Path(self._tmp.name) / "key.txt"
        self.key_path.write_text("test-key-123", encoding="utf-8")

    def _client(self, transport, max_tries=3):
        return GeminiClient(
            model="gemini-3.5-flash-lite", transport=transport, timeout=1,
            max_tries=max_tries, api_key_path=self.key_path)

    def test_success_on_first_try(self):
        transport = FakeTransport([(200, ok_body("hello"))])
        client = self._client(transport)

        result = client.generate_text("prompt")

        self.assertEqual(result, "hello")
        self.assertEqual(len(transport.calls), 1)

    def test_key_sent_in_header_not_url(self):
        transport = FakeTransport([(200, ok_body("hello"))])
        client = self._client(transport)

        client.generate_text("prompt")

        call = transport.calls[0]
        self.assertEqual(call["headers"]["x-goog-api-key"], "test-key-123")
        self.assertNotIn("test-key-123", call["url"])

    def test_retries_on_connection_problem_then_succeeds(self):
        transport = FakeTransport([ConnectionProblem("timed out"), (200, ok_body("hi"))])
        client = self._client(transport)

        result = client.generate_text("prompt")

        self.assertEqual(result, "hi")
        self.assertEqual(len(transport.calls), 2)

    def test_retries_on_503_then_succeeds(self):
        transport = FakeTransport([(503, "unavailable"), (200, ok_body("hi"))])
        client = self._client(transport)

        result = client.generate_text("prompt")

        self.assertEqual(result, "hi")
        self.assertEqual(len(transport.calls), 2)

    def test_gives_up_after_max_tries(self):
        transport = FakeTransport([(503, "a"), (503, "b"), (503, "c")])
        client = self._client(transport, max_tries=3)

        with self.assertRaises(GeminiRequestError):
            client.generate_text("prompt")
        self.assertEqual(len(transport.calls), 3)

    def test_non_retryable_status_fails_on_first_try(self):
        transport = FakeTransport([(401, "unauthorized"), (200, ok_body("should not be reached"))])
        client = self._client(transport, max_tries=3)

        with self.assertRaises(GeminiRequestError):
            client.generate_text("prompt")
        self.assertEqual(len(transport.calls), 1)  # never retried

    def test_malformed_response_shape_raises(self):
        transport = FakeTransport([(200, json.dumps({"unexpected": "shape"}))])
        client = self._client(transport)

        with self.assertRaises(GeminiRequestError):
            client.generate_text("prompt")

    def test_missing_key_file_raises_before_any_network_call(self):
        transport = FakeTransport([(200, ok_body("hi"))])
        client = GeminiClient(
            model="gemini-3.5-flash-lite", transport=transport, timeout=1,
            api_key_path=Path(self._tmp.name) / "missing.txt")

        with self.assertRaises(GeminiKeyError):
            client.generate_text("prompt")
        self.assertEqual(len(transport.calls), 0)

    def test_without_thinking_level_the_request_body_is_unchanged(self):
        """STORY-008 never sets thinking_level, so it must keep getting
        exactly the request body it always has - no generationConfig at
        all."""
        transport = FakeTransport([(200, ok_body("hello"))])
        client = self._client(transport)  # thinking_level not passed -> default None

        client.generate_text("prompt")

        body = transport.calls[0]["body"]
        self.assertEqual(body, {"contents": [{"parts": [{"text": "prompt"}]}]})
        self.assertNotIn("generationConfig", body)

    def test_thinking_level_is_opt_in_and_adds_generation_config(self):
        transport = FakeTransport([(200, ok_body("hello"))])
        client = GeminiClient(
            model="gemini-3.5-flash-lite", transport=transport, timeout=1,
            api_key_path=self.key_path, thinking_level="low")

        client.generate_text("prompt")

        body = transport.calls[0]["body"]
        self.assertEqual(body["generationConfig"], {"thinkingConfig": {"thinkingLevel": "low"}})

    def test_generate_text_with_finish_reason_returns_both(self):
        body_with_reason = json.dumps({
            "candidates": [{"content": {"parts": [{"text": "hello"}]}, "finishReason": "STOP"}],
        })
        transport = FakeTransport([(200, body_with_reason)])
        client = self._client(transport)

        text, finish_reason = client.generate_text_with_finish_reason("prompt")

        self.assertEqual(text, "hello")
        self.assertEqual(finish_reason, "STOP")

    def test_malformed_response_shape_mentions_finish_reason_when_present(self):
        body = json.dumps({"candidates": [{"finishReason": "MAX_TOKENS"}]})
        transport = FakeTransport([(200, body)])
        client = self._client(transport)

        with self.assertRaises(GeminiRequestError) as ctx:
            client.generate_text("prompt")
        self.assertIn("MAX_TOKENS", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
