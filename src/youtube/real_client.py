"""The real YouTube client -- implements src.youtube.client's contract
using the actual YouTube Data API v3.

Only reached for a "--real" upload (scripts/youtube.py), and only after
every other safety check already passed: approval (is_approved()),
privacy=private, and the channel safety lock
(src.youtube.auth.require_allowed_channel()). This file does none of
those checks itself -- it only makes the three calls and translates
their outcome.

Every Google API error becomes exactly one of the two outcomes
src.youtube.upload understands:
  KnownRejectionError   YouTube told us clearly it did not accept this
                        (HttpError: bad request, quota, auth, etc). We
                        KNOW nothing landed. Safe to retry.
  UnknownOutcomeError   anything else -- a timeout, a dropped
                        connection, a bug we did not anticipate. Never
                        retried here; src.youtube.upload logs "unknown"
                        and stops.

A timeout is applied with src.youtube.client.socket_timeout(), because
this version of the Google API client has no per-call timeout
parameter.

Video metadata settings (made-for-kids, category, languages) come from
src.youtube.video_settings, decided once there and shown to a content
manager before they approve.
"""

from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaFileUpload

from src.youtube import video_settings
from src.youtube.client import KnownRejectionError, UnknownOutcomeError, socket_timeout


class RealYouTubeClient:
    """Talks to the real YouTube Data API v3, using credentials already
    produced by src.youtube.auth.login() / load_credentials().

    build_service lets a test inject a fake service object instead of a
    real network call; it defaults to a real one built from
    `credentials`.
    """

    def __init__(self, credentials, build_service=None):
        self._credentials = credentials
        self._build_service = build_service or (
            lambda: build("youtube", "v3", credentials=self._credentials, cache_discovery=False))

    def _service(self):
        return self._build_service()

    def upload_video(self, path, title, description, privacy, timeout):
        body = {
            "snippet": {
                "title": title,
                "description": description,
                "categoryId": video_settings.CATEGORY_ID,
                "defaultLanguage": video_settings.METADATA_LANGUAGE,
            },
            "status": {
                "privacyStatus": privacy,
                "selfDeclaredMadeForKids": video_settings.MADE_FOR_KIDS,
            },
        }
        if video_settings.AUDIO_LANGUAGE:
            body["snippet"]["defaultAudioLanguage"] = video_settings.AUDIO_LANGUAGE

        try:
            with socket_timeout(timeout):
                response = self._service().videos().insert(
                    part="snippet,status", body=body,
                    media_body=MediaFileUpload(path, chunksize=-1, resumable=False),
                ).execute(num_retries=0)
        except HttpError as err:
            raise KnownRejectionError(str(err)) from err
        except Exception as err:
            raise UnknownOutcomeError(str(err)) from err

        video_id = response.get("id")
        if not video_id:
            raise UnknownOutcomeError(f"YouTube did not return a video id: {response!r}")
        return video_id

    def set_thumbnail(self, youtube_video_id, image_path, timeout):
        try:
            with socket_timeout(timeout):
                self._service().thumbnails().set(
                    videoId=youtube_video_id,
                    media_body=MediaFileUpload(image_path, resumable=False),
                ).execute(num_retries=0)
        except HttpError as err:
            raise KnownRejectionError(str(err)) from err
        except Exception as err:
            raise UnknownOutcomeError(str(err)) from err

    def upload_captions(self, youtube_video_id, subtitle_path, language, timeout):
        body = {
            "snippet": {
                "videoId": youtube_video_id,
                "language": language,
                "name": "",
                "isDraft": False,
            }
        }
        try:
            with socket_timeout(timeout):
                self._service().captions().insert(
                    part="snippet", body=body,
                    media_body=MediaFileUpload(subtitle_path, resumable=False),
                ).execute(num_retries=0)
        except HttpError as err:
            raise KnownRejectionError(str(err)) from err
        except Exception as err:
            raise UnknownOutcomeError(str(err)) from err
