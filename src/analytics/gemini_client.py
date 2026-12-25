"""A thin, swappable transport for calling the Gemini API.

Endpoint and auth follow Google's own docs (ai.google.dev/gemini-api/docs):
POST https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent
with the API key in the "x-goog-api-key" HEADER - never in the URL, and
never printed, logged or committed anywhere.

GeminiTransport is the seam tests replace with a fake: nothing in this
module, or in src.analytics.gemini_analyzer, makes a real network call in
a test. UrllibHttpTransport is the only implementation that does.

Retries: at most MAX_TRIES attempts, only for TEMPORARY problems - a
timeout, a connection error, or HTTP 429/500/502/503/504. Anything else
(400, 401, 403, 404, a malformed response) fails on the first try: retrying
a request that is wrong, not just slow, would only waste the free quota.
"""

import json
import urllib.error
import urllib.request
from pathlib import Path

API_KEY_PATH = Path.home() / ".kih-secrets" / "gemini_api_key.txt"
API_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/models"
DEFAULT_TIMEOUT_SECONDS = 20
MAX_TRIES = 3
_RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}


class GeminiError(Exception):
    """Something about the Gemini request or response was not usable."""


class GeminiKeyError(GeminiError):
    """The API key file is missing, empty, or unreadable."""


class GeminiRequestError(GeminiError):
    """The request failed and retrying would not help (a non-retryable
    HTTP status, or every retryable attempt was exhausted)."""


def read_api_key(path=API_KEY_PATH) -> str:
    """Read the Gemini API key from disk. Never prints, logs, or returns
    anything but the raw key text; raises GeminiKeyError if it cannot be
    read or is blank. Callers must not print this value."""
    path = Path(path)
    if not path.exists():
        raise GeminiKeyError(f"Gemini API key file not found: {path}")
    try:
        key = path.read_text(encoding="utf-8").strip()
    except OSError as err:
        raise GeminiKeyError(f"Could not read the Gemini API key file: {err}") from err
    if not key:
        raise GeminiKeyError(f"Gemini API key file is empty: {path}")
    return key


class GeminiTransport:
    """The interface a Gemini HTTP call must follow. post() returns
    (status_code, response_text); it must never raise for an HTTP error
    status, only for a real connection problem (timeout, DNS, refused)."""

    def post(self, url: str, headers: dict, body: dict, timeout: float):
        raise NotImplementedError


class ConnectionProblem(Exception):
    """Raised by a GeminiTransport.post() implementation when the request
    could not even complete (timeout, DNS, connection refused) - always
    treated as retryable."""


class UrllibHttpTransport(GeminiTransport):
    """The real transport: stdlib urllib, no extra dependency."""

    def post(self, url: str, headers: dict, body: dict, timeout: float):
        data = json.dumps(body).encode("utf-8")
        request = urllib.request.Request(url, data=data, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return response.status, response.read().decode("utf-8")
        except urllib.error.HTTPError as err:
            return err.code, err.read().decode("utf-8", errors="replace")
        except (urllib.error.URLError, TimeoutError, OSError) as err:
            raise ConnectionProblem(str(err)) from err


class GeminiClient:
    """Calls one Gemini model's generateContent endpoint, with a timeout
    and capped retries. The API key is read once per call and sent only
    in the x-goog-api-key header; it is never placed in the URL and this
    client never prints or logs it.

    thinking_level is OPTIONAL and defaults to None, which sends no
    generationConfig at all - the exact request this client has always
    sent. Passing it (e.g. "low") adds generationConfig.thinkingConfig.
    thinkingLevel to the request; this is the field name Gemini 3 models
    (our model, gemini-3.5-flash-lite, is one) use to limit how much of
    the output budget the model spends on invisible "thinking" before
    writing its actual reply - see
    https://ai.google.dev/gemini-api/docs/thinking (older Gemini 2.5
    models use a different field, thinkingBudget, in token counts; that
    is not what this is). A caller that never sets thinking_level gets
    byte-for-byte the same request body as before this was added."""

    def __init__(self, model: str, transport: GeminiTransport = None,
                 timeout: float = DEFAULT_TIMEOUT_SECONDS, max_tries: int = MAX_TRIES,
                 api_key_path=API_KEY_PATH, thinking_level: str = None):
        self.model = model
        self.transport = transport or UrllibHttpTransport()
        self.timeout = timeout
        self.max_tries = max_tries
        self.api_key_path = api_key_path
        self.thinking_level = thinking_level

    def generate_text(self, prompt: str) -> str:
        """Send prompt as the sole content part. Returns the model's text
        reply. Raises GeminiKeyError if the key cannot be read, or
        GeminiRequestError if every attempt failed."""
        return _extract_text(self._generate(prompt))

    def generate_text_with_finish_reason(self, prompt: str):
        """Same as generate_text(), but also returns Gemini's own
        finishReason for this reply (e.g. "STOP", "MAX_TOKENS"), or None
        if the response did not carry one - so a caller whose own,
        further parsing of the text fails can still say *why* Gemini
        stopped, not just that parsing broke. Returns (text, finish_reason)."""
        raw = self._generate(prompt)
        return _extract_text(raw), _finish_reason(raw)

    def _generate(self, prompt: str) -> str:
        """Does the actual HTTP call with its timeout and capped
        retries. Returns the raw response body text on a 200; raises
        GeminiKeyError / GeminiRequestError otherwise."""
        api_key = read_api_key(self.api_key_path)
        url = f"{API_BASE_URL}/{self.model}:generateContent"
        headers = {"Content-Type": "application/json", "x-goog-api-key": api_key}
        body = {"contents": [{"parts": [{"text": prompt}]}]}
        if self.thinking_level is not None:
            body["generationConfig"] = {"thinkingConfig": {"thinkingLevel": self.thinking_level}}

        last_error = None
        for attempt in range(1, self.max_tries + 1):
            try:
                status, text = self.transport.post(url, headers, body, self.timeout)
            except ConnectionProblem as err:
                last_error = f"connection problem: {err}"
                continue  # always retryable, up to max_tries

            if status == 200:
                return text

            if status not in _RETRYABLE_STATUS_CODES:
                raise GeminiRequestError(f"Gemini request failed with HTTP {status}: {_short(text)}")
            last_error = f"HTTP {status}: {_short(text)}"

        raise GeminiRequestError(
            f"Gemini request failed after {self.max_tries} attempts: {last_error}")


def _short(text: str, limit: int = 300) -> str:
    text = text or ""
    return text if len(text) <= limit else text[:limit] + "..."


def _finish_reason(response_text: str):
    """Gemini's own finishReason for the first candidate, or None if the
    response did not have one (e.g. it was not shaped as expected)."""
    try:
        data = json.loads(response_text)
        return data["candidates"][0].get("finishReason")
    except (ValueError, KeyError, IndexError, TypeError):
        return None


def _extract_text(response_text: str) -> str:
    try:
        data = json.loads(response_text)
        return data["candidates"][0]["content"]["parts"][0]["text"]
    except (ValueError, KeyError, IndexError, TypeError) as err:
        finish_reason = _finish_reason(response_text)
        reason_note = f" (finishReason={finish_reason})" if finish_reason else ""
        raise GeminiRequestError(
            f"Gemini response did not have the expected shape{reason_note}: "
            f"{err}: {_short(response_text)}") from err
