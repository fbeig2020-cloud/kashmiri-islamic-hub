"""Thumbnail generation.

ThumbnailGenerator is the interface. The stub below needs no API key and no
network; a real AI generator can replace it later by providing the same
`generate(content)` method. Use `generate_thumbnail()` to call any
generator: it refuses to hand back nothing, or a thumbnail made for a
different content item.

The stub draws only text, colour blocks and a simple geometric tiling (an
8-point star motif, common in Islamic geometric art) -- never people,
faces, prophets or any other living being. It never embeds an <image>, a
<script>, a <foreignObject>, or a link to an outside address: the SVG is
built entirely from <rect>, <polygon>, <line> and <text> elements with
literal, escaped text.

Deterministic: the same content item always produces the exact same SVG
text, byte for byte, so running it twice never creates two different
thumbnails and the log's idempotency key never changes under it.
"""

from xml.sax.saxutils import escape as _xml_escape

_QUOTE_ENTITIES = {'"': "&quot;", "'": "&apos;"}


def _escape(text: str) -> str:
    return _xml_escape(text, _QUOTE_ENTITIES)

from src.content.model import Content
from src.thumbnails.model import HEIGHT, WIDTH, Thumbnail, make_thumbnail_id
from typing import Protocol

_COLOURS = ("#0B3D2E", "#D4A017", "#F5F1E6")  # deep green, gold, cream
_STAR_SIZE = 80


class ThumbnailGenerationError(Exception):
    """A generator returned no usable thumbnail, or was given nothing to work with."""


class ThumbnailGenerator(Protocol):
    def generate(self, content: Content):
        """Return (Thumbnail, svg_text) for the content item."""
        ...


def _eight_point_star(cx, cy, size, colour):
    """One 8-point star as two overlapping squares (a classic Islamic
    geometric motif), drawn as <polygon> only."""
    import math

    points_a = []
    points_b = []
    for i in range(4):
        angle_a = math.radians(90 * i)
        angle_b = math.radians(90 * i + 45)
        points_a.append((cx + size * math.cos(angle_a), cy + size * math.sin(angle_a)))
        points_b.append((cx + size * math.cos(angle_b), cy + size * math.sin(angle_b)))

    def _fmt(points):
        return " ".join(f"{x:.1f},{y:.1f}" for x, y in points)

    return (
        f'<polygon points="{_fmt(points_a)}" fill="{colour}" opacity="0.5" />'
        f'<polygon points="{_fmt(points_b)}" fill="{colour}" opacity="0.5" />'
    )


def _star_pattern(width, height, size, colours):
    """A simple tiled pattern of 8-point stars across the canvas."""
    shapes = []
    colour_index = 0
    y = size // 2
    while y < height:
        x = size // 2
        while x < width:
            colour = colours[colour_index % len(colours)]
            shapes.append(_eight_point_star(x, y, size // 2, colour))
            colour_index += 1
            x += size
        y += size
    return "".join(shapes)


def make_thumbnail_svg(title: str, theme: str, width: int = WIDTH, height: int = HEIGHT) -> str:
    """Build the SVG text for a thumbnail. Pure text + colour blocks + a
    geometric tiling. title and theme are escaped so no character in them
    can break out of the SVG markup."""
    safe_title = _escape(title)
    safe_theme = _escape(theme)

    pattern = _star_pattern(width, height, _STAR_SIZE, _COLOURS)

    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}">'
        f'<rect x="0" y="0" width="{width}" height="{height}" fill="{_COLOURS[0]}" />'
        f"{pattern}"
        f'<rect x="0" y="{height - 220}" width="{width}" height="220" fill="{_COLOURS[0]}" opacity="0.75" />'
        f'<text x="60" y="{height - 130}" font-family="sans-serif" font-size="56" '
        f'font-weight="bold" fill="{_COLOURS[2]}">{safe_title}</text>'
        f'<text x="60" y="{height - 70}" font-family="sans-serif" font-size="32" '
        f'fill="{_COLOURS[1]}">{safe_theme}</text>'
        f"</svg>"
    )


class StubThumbnailGenerator:
    """Builds a fixed, deterministic SVG thumbnail from the content item's
    title and theme. It is not a real AI generator."""

    def generate(self, content: Content) -> Thumbnail:
        if not content.title or not content.title.strip():
            raise ThumbnailGenerationError(
                f"Content {content.id!r} has no title; there is nothing to draw a thumbnail from")
        if not content.theme or not content.theme.strip():
            raise ThumbnailGenerationError(
                f"Content {content.id!r} has no theme; there is nothing to draw a thumbnail from")

        svg = make_thumbnail_svg(content.title, content.theme)

        return Thumbnail(
            id=make_thumbnail_id(content.id),
            content_id=content.id,
            title=content.title,
            theme=content.theme,
        ), svg


def generate_thumbnail(generator: ThumbnailGenerator, content: Content):
    """Call any generator and return (Thumbnail, svg_text). Raises
    ThumbnailGenerationError if content is missing, the generator returns
    nothing, or the thumbnail is for a different content item."""
    if content is None:
        raise ThumbnailGenerationError("No content was given; there is nothing to draw a thumbnail from")

    result = generator.generate(content)
    if result is None:
        raise ThumbnailGenerationError(f"The generator returned no thumbnail for content {content.id!r}")

    thumbnail, svg = result
    if thumbnail is None or not svg or not svg.strip():
        raise ThumbnailGenerationError(f"The generator returned an empty thumbnail for content {content.id!r}")
    if thumbnail.content_id != content.id:
        raise ThumbnailGenerationError(
            f"The generator returned a thumbnail for content {thumbnail.content_id!r}, "
            f"but the content was {content.id!r}"
        )
    return thumbnail, svg
