import unittest

from src.content.model import Content
from src.thumbnails.generator import (
    ThumbnailGenerationError,
    StubThumbnailGenerator,
    generate_thumbnail,
    make_thumbnail_svg,
)
from src.thumbnails.model import HEIGHT, WIDTH, make_thumbnail_id


def _content(**overrides):
    defaults = dict(id="content-1", script_id="script-1", title="Sabr", theme="Patience")
    defaults.update(overrides)
    return Content(**defaults)


class StubThumbnailGeneratorTests(unittest.TestCase):
    def setUp(self):
        self.generator = StubThumbnailGenerator()

    def test_generates_thumbnail_with_matching_content_id(self):
        content = _content()
        thumbnail, svg = generate_thumbnail(self.generator, content)
        self.assertEqual(thumbnail.content_id, content.id)
        self.assertEqual(thumbnail.id, make_thumbnail_id(content.id))

    def test_svg_is_youtube_size(self):
        content = _content()
        _, svg = generate_thumbnail(self.generator, content)
        self.assertIn(f'width="{WIDTH}"', svg)
        self.assertIn(f'height="{HEIGHT}"', svg)

    def test_same_content_gives_byte_identical_svg(self):
        content = _content()
        _, svg_a = generate_thumbnail(self.generator, content)
        _, svg_b = generate_thumbnail(self.generator, content)
        self.assertEqual(svg_a, svg_b)

    def test_no_raster_image_elements(self):
        _, svg = generate_thumbnail(self.generator, _content())
        self.assertNotIn("<image", svg.lower())

    def test_no_script_elements(self):
        _, svg = generate_thumbnail(self.generator, _content())
        self.assertNotIn("<script", svg.lower())

    def test_no_foreign_object_elements(self):
        _, svg = generate_thumbnail(self.generator, _content())
        self.assertNotIn("<foreignobject", svg.lower())

    def test_no_outside_links(self):
        _, svg = generate_thumbnail(self.generator, _content())
        # The required xmlns namespace URI is not a hyperlink; strip it
        # before checking that no other outside link or href is present.
        without_namespace = svg.replace("http://www.w3.org/2000/svg", "")
        self.assertNotIn("http://", without_namespace.lower())
        self.assertNotIn("https://", without_namespace.lower())
        self.assertNotIn("href", svg.lower())

    def test_missing_title_raises(self):
        content = _content(title="")
        with self.assertRaises(ThumbnailGenerationError):
            generate_thumbnail(self.generator, content)

    def test_missing_theme_raises(self):
        content = _content(theme="   ")
        with self.assertRaises(ThumbnailGenerationError):
            generate_thumbnail(self.generator, content)

    def test_none_content_raises(self):
        with self.assertRaises(ThumbnailGenerationError):
            generate_thumbnail(self.generator, None)

    def test_mismatched_content_id_raises(self):
        class WrongIdGenerator:
            def generate(self, content):
                thumbnail, svg = StubThumbnailGenerator().generate(content)
                from dataclasses import replace
                return replace(thumbnail, content_id="content-other"), svg

        with self.assertRaises(ThumbnailGenerationError):
            generate_thumbnail(WrongIdGenerator(), _content())

    def test_generator_returning_none_raises(self):
        class EmptyGenerator:
            def generate(self, content):
                return None

        with self.assertRaises(ThumbnailGenerationError):
            generate_thumbnail(EmptyGenerator(), _content())

    def test_generator_returning_blank_svg_raises(self):
        class BlankSvgGenerator:
            def generate(self, content):
                thumbnail, _ = StubThumbnailGenerator().generate(content)
                return thumbnail, "   "

        with self.assertRaises(ThumbnailGenerationError):
            generate_thumbnail(BlankSvgGenerator(), _content())


class EscapingTests(unittest.TestCase):
    def test_special_characters_in_title_and_theme_are_escaped(self):
        svg = make_thumbnail_svg('Sabr & <Patience>', 'Trust "in" Allah\'s plan')

        self.assertNotIn("Sabr & <Patience>", svg)
        self.assertIn("Sabr &amp; &lt;Patience&gt;", svg)
        self.assertIn("Trust &quot;in&quot; Allah&apos;s plan", svg)

        # No raw '&', '<' or '>' survives outside of escaped entities / markup tags.
        import re
        # Strip the known tag structure to inspect only text content: simplest
        # check is that every '&' starts a valid entity.
        for match in re.finditer(r"&(?!amp;|lt;|gt;|quot;|apos;)", svg):
            self.fail(f"Unescaped '&' found at position {match.start()}")

    def test_escaped_svg_still_parses_as_xml(self):
        import xml.etree.ElementTree as ET

        svg = make_thumbnail_svg('Sabr & <Patience>', 'Trust "in" Allah\'s plan')
        ET.fromstring(svg)  # raises ParseError if malformed


if __name__ == "__main__":
    unittest.main()
