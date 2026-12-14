"""Logging into the real YouTube channel, and the safety lock that
checks which channel that is.

Nothing here uploads anything. It only:
  - runs the one-time browser login (login()),
  - saves and reloads the login token OUTSIDE the repo, at
    ~/.kih-secrets/token.json, never printed and never committed,
  - answers "which channel is this?" (get_channel_title()), and
  - refuses to go further unless that channel is exactly
    ALLOWED_CHANNEL_TITLE (require_allowed_channel()) -- the SAFETY LOCK
    that scripts/youtube.py checks again right before every real upload.

The client secret file (from Google Cloud, Desktop app type) is read
from ~/.kih-secrets/client_secret.json and never copied anywhere else.

Scopes are the minimum YouTube requires for what this project does:
  - youtube.upload       upload a video, update it, set its thumbnail
  - youtube.force-ssl    needed for captions.insert (uploading subtitles);
                         YouTube does not offer a narrower scope for that
Neither scope grants anything about other Google data (Gmail, Drive,
etc.) -- these are YouTube-only.
"""

from pathlib import Path

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from src.youtube.client import socket_timeout

SECRETS_DIR = Path.home() / ".kih-secrets"
CLIENT_SECRET_PATH = SECRETS_DIR / "client_secret.json"
TOKEN_PATH = SECRETS_DIR / "token.json"

SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.force-ssl",
]

ALLOWED_CHANNEL_TITLE = "KIH Test"
DEFAULT_TIMEOUT_SECONDS = 30


class AuthError(Exception):
    """Could not log in, or could not use the saved login."""


class WrongChannelError(Exception):
    """The connected channel is not ALLOWED_CHANNEL_TITLE. Refusing."""


def _save_credentials(creds) -> None:
    SECRETS_DIR.mkdir(parents=True, exist_ok=True)
    TOKEN_PATH.write_text(creds.to_json(), encoding="utf-8")
    try:
        TOKEN_PATH.chmod(0o600)  # best-effort on Windows; harmless if it does nothing
    except OSError:
        pass


def load_credentials():
    """The saved login, refreshed if it has expired. Raises AuthError if
    there is no saved login yet, or it cannot be refreshed."""
    if not TOKEN_PATH.exists():
        raise AuthError(f"No saved login at {TOKEN_PATH}. Run the 'login' command first.")
    try:
        creds = Credentials.from_authorized_user_file(str(TOKEN_PATH), SCOPES)
        if creds.expired and creds.refresh_token:
            creds.refresh(Request())
            _save_credentials(creds)
    except Exception as err:
        raise AuthError(f"Could not use the saved login at {TOKEN_PATH}: {err}") from err
    return creds


def login(build_service=None):
    """Run the one-time browser login and save the token outside the
    repo. Returns the connected channel's title -- this does NOT apply
    the safety lock; see require_allowed_channel() for that.

    Raises AuthError if the client secret file is missing or the login
    could not be confirmed.
    """
    if not CLIENT_SECRET_PATH.exists():
        raise AuthError(
            f"No client secret file at {CLIENT_SECRET_PATH}. Put the file Google gave you "
            "there, then try again.")
    try:
        flow = InstalledAppFlow.from_client_secrets_file(str(CLIENT_SECRET_PATH), SCOPES)
        creds = flow.run_local_server(port=0)
    except Exception as err:
        raise AuthError(f"Login did not complete: {err}") from err
    _save_credentials(creds)
    return get_channel_title(creds, timeout=DEFAULT_TIMEOUT_SECONDS, build_service=build_service)


def get_channel_title(creds, timeout=DEFAULT_TIMEOUT_SECONDS, build_service=None) -> str:
    """Ask YouTube which channel these credentials are connected to.

    build_service lets a test inject a fake service object instead of a
    real network call; it defaults to a real one.
    """
    builder = build_service or (
        lambda: build("youtube", "v3", credentials=creds, cache_discovery=False))
    try:
        with socket_timeout(timeout):
            service = builder()
            response = service.channels().list(part="snippet", mine=True).execute(num_retries=0)
    except HttpError as err:
        raise AuthError(f"Could not confirm the connected channel: {err}") from err
    except Exception as err:
        raise AuthError(f"Could not confirm the connected channel: {err}") from err

    items = response.get("items", [])
    if not items:
        raise AuthError("This login has no YouTube channel.")
    return items[0]["snippet"]["title"]


def require_allowed_channel(creds, timeout=DEFAULT_TIMEOUT_SECONDS, build_service=None) -> str:
    """THE SAFETY LOCK. Returns the channel title if it is exactly
    ALLOWED_CHANNEL_TITLE; raises WrongChannelError otherwise. Call this
    again right before every real upload -- never trust an earlier
    check, since the connected login could change between calls."""
    title = get_channel_title(creds, timeout=timeout, build_service=build_service)
    if title != ALLOWED_CHANNEL_TITLE:
        raise WrongChannelError(
            f"Connected channel is {title!r}, not {ALLOWED_CHANNEL_TITLE!r}. Refusing.")
    return title
