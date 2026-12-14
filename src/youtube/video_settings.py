"""Fixed YouTube metadata settings for every real upload in this project.

Decided once here, and shown by "scripts/youtube.py show" so a content
manager sees them before they approve -- not buried inside the real
client.

MADE_FOR_KIDS: False. Chosen by the project owner; changes what YouTube
features work (comments, notifications, personalised ads).

CATEGORY_ID "27" is YouTube's id for the "Education" category, chosen by
the project owner.

AUDIO_LANGUAGE "ks": the voice heard in the video is Kashmiri. This is an
ISO 639-1 code, but has not been confirmed against a real YouTube upload
yet. If a real upload is refused because of this field, clear it to ""
here and tell the project owner -- never silently mark the audio as
English.

METADATA_LANGUAGE "en": the language of the title and description, which
match the English subtitles.
"""

MADE_FOR_KIDS = False
CATEGORY_ID = "27"
CATEGORY_NAME = "Education"
AUDIO_LANGUAGE = "ks"
METADATA_LANGUAGE = "en"
