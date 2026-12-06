"""Content generation.

ContentGenerator is the interface. The stub below needs no API key and no
network; a real AI generator can replace it later by providing the same
`generate(script)` method. Use `generate_content()` to call any generator:
it refuses to hand back nothing, or content written for a different script.

The stub never writes an actual Quran verse or hadith text — it is not a
scholar and must not be mistaken for one. It only points at the topic and
tells a human teacher to add the verified text themselves.
"""

import hashlib
from typing import Protocol

from src.content.model import Content, ContentStatus
from src.scripts.model import Script


class ContentGenerationError(Exception):
    """A generator returned no usable content, or was given nothing to work with."""


class ContentGenerator(Protocol):
    def generate(self, script: Script) -> Content:
        """Return educational content for the script."""
        ...


def make_content_id(script_id: str) -> str:
    """Deterministic id: the same script always gives the same content id, so
    processing a script twice cannot create two different content items."""
    return "content-" + hashlib.sha256(script_id.encode("utf-8")).hexdigest()[:12]


class StubContentGenerator:
    """Builds fixed, generic educational content from the script's title,
    theme and sections. It is not a real AI, and says so in the body so
    nobody mistakes it for one. It never invents Quran or hadith text."""

    def generate(self, script: Script) -> Content:
        if not script.sections:
            raise ContentGenerationError(
                f"Script {script.id!r} has no sections; there is nothing to produce content from")

        topics = "; ".join(script.sections)
        return Content(
            id=make_content_id(script.id),
            script_id=script.id,
            title=script.title,
            theme=script.theme,
            body=(
                f"(Stub draft, not real AI output.) Educational content for: {script.title}.",
                f"Topics to cover, based on the script: {topics}.",
                "The teacher should add the verified Quran verse or hadith text here "
                "before this is used; no verse or hadith text is generated automatically.",
                "This draft has not been checked by a human and must not be taught from as-is.",
            ),
        )


def generate_content(generator: ContentGenerator, script: Script) -> Content:
    if script is None:
        raise ContentGenerationError("No script was given; there is nothing to produce content from")

    content = generator.generate(script)
    if content is None:
        raise ContentGenerationError(f"The generator returned no content for script {script.id!r}")
    if content.script_id != script.id:
        raise ContentGenerationError(
            f"The generator returned content for script {content.script_id!r}, "
            f"but the script was {script.id!r}"
        )
    if not content.body or all(not paragraph.strip() for paragraph in content.body):
        raise ContentGenerationError(f"The generator returned empty content for script {script.id!r}")
    return content
