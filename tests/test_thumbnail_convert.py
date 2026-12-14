import tempfile
import unittest
from pathlib import Path

from PIL import Image

from src.thumbnails.generator import make_thumbnail_svg
from src.thumbnails.model import HEIGHT, WIDTH, Thumbnail, ThumbnailStatus
from src.youtube.thumbnail_convert import (
    MAX_PNG_BYTES,
    ThumbnailConversionError,
    convert_svg_to_png,
    convert_thumbnail,
)


class ConvertSvgToPngTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def _write_svg(self, title="A Short Title", theme="A Theme", name="thumb.svg"):
        svg_path = self.tmp_path / name
        svg_path.write_text(make_thumbnail_svg(title, theme), encoding="utf-8")
        return svg_path

    def test_converts_to_the_expected_size(self):
        svg_path = self._write_svg()
        png_path = self.tmp_path / "thumb.png"

        result = convert_svg_to_png(svg_path, png_path)

        self.assertEqual(result, png_path)
        self.assertTrue(png_path.exists())
        with Image.open(png_path) as img:
            self.assertEqual(img.size, (WIDTH, HEIGHT))

    def test_png_is_under_the_size_limit(self):
        svg_path = self._write_svg()
        png_path = self.tmp_path / "thumb.png"

        convert_svg_to_png(svg_path, png_path)

        self.assertLess(png_path.stat().st_size, MAX_PNG_BYTES)

    def test_title_text_is_actually_drawn_not_blank_or_cut_off(self):
        # A long title runs close to the right edge in the SVG; if it got
        # rendered then cropped by the PNG conversion, the drawn pixels in
        # the text band would stop well short of where the SVG puts them.
        long_title = "A Reasonably Long Title About The Quran And Hadith"
        svg_path = self._write_svg(title=long_title)
        png_path = self.tmp_path / "thumb.png"

        convert_svg_to_png(svg_path, png_path)

        with Image.open(png_path) as img:
            rgb = img.convert("RGB")
            band_y = HEIGHT - 130  # the title's baseline row, from generator.py
            background = rgb.getpixel((WIDTH - 5, band_y))
            # scan the title's text row for any pixel that is not the
            # dark background colour -- that is drawn text
            text_pixel_columns = [
                x for x in range(40, WIDTH - 40)
                if rgb.getpixel((x, band_y)) != background
            ]
            self.assertTrue(text_pixel_columns, "no text pixels found on the title's row")
            # text must reach reasonably far across for a long title --
            # not stop after only a sliver (which would mean clipping)
            self.assertGreater(max(text_pixel_columns), WIDTH // 2)

    def test_missing_svg_file_raises(self):
        png_path = self.tmp_path / "thumb.png"

        with self.assertRaises(ThumbnailConversionError):
            convert_svg_to_png(self.tmp_path / "does_not_exist.svg", png_path)
        self.assertFalse(png_path.exists())

    def test_corrupt_svg_raises_and_leaves_no_png(self):
        svg_path = self.tmp_path / "broken.svg"
        svg_path.write_text("<svg><this is not valid xml", encoding="utf-8")
        png_path = self.tmp_path / "thumb.png"

        with self.assertRaises(ThumbnailConversionError):
            convert_svg_to_png(svg_path, png_path)
        self.assertFalse(png_path.exists())

    def test_wrong_expected_size_is_refused(self):
        svg_path = self._write_svg()
        png_path = self.tmp_path / "thumb.png"

        with self.assertRaises(ThumbnailConversionError):
            convert_svg_to_png(svg_path, png_path, width=640, height=360)
        self.assertFalse(png_path.exists())

    def test_rerunning_overwrites_cleanly(self):
        svg_path = self._write_svg()
        png_path = self.tmp_path / "thumb.png"

        convert_svg_to_png(svg_path, png_path)
        first_size = png_path.stat().st_size
        convert_svg_to_png(svg_path, png_path)

        self.assertEqual(png_path.stat().st_size, first_size)
        with Image.open(png_path) as img:
            self.assertEqual(img.size, (WIDTH, HEIGHT))


class ConvertThumbnailTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def _flagged_thumbnail(self, status=ThumbnailStatus.FLAGGED):
        svg_path = self.tmp_path / "thumb-1.svg"
        svg_path.write_text(make_thumbnail_svg("Title", "Theme"), encoding="utf-8")
        return Thumbnail(
            id="thumb-1", content_id="content-1", title="Title", theme="Theme",
            svg_path=str(svg_path), status=status,
        )

    def test_converts_a_flagged_thumbnail(self):
        thumbnail = self._flagged_thumbnail()

        png_path = convert_thumbnail(thumbnail)

        self.assertTrue(png_path.exists())
        with Image.open(png_path) as img:
            self.assertEqual(img.size, (WIDTH, HEIGHT))

    def test_needs_redesign_is_refused(self):
        thumbnail = self._flagged_thumbnail(status=ThumbnailStatus.NEEDS_REDESIGN)

        with self.assertRaises(ThumbnailConversionError):
            convert_thumbnail(thumbnail)

    def test_needs_redesign_is_refused_even_if_a_png_was_made_earlier(self):
        thumbnail = self._flagged_thumbnail(status=ThumbnailStatus.FLAGGED)
        convert_thumbnail(thumbnail)  # succeeds while flagged

        sent_back = Thumbnail(
            id=thumbnail.id, content_id=thumbnail.content_id, title=thumbnail.title,
            theme=thumbnail.theme, svg_path=thumbnail.svg_path,
            status=ThumbnailStatus.NEEDS_REDESIGN,
        )

        with self.assertRaises(ThumbnailConversionError):
            convert_thumbnail(sent_back)

    def test_missing_svg_path_is_refused(self):
        thumbnail = Thumbnail(id="thumb-2", content_id="content-2", title="T", theme="Th")

        with self.assertRaises(ThumbnailConversionError):
            convert_thumbnail(thumbnail)

    def test_png_dir_puts_the_file_in_the_given_folder(self):
        thumbnail = self._flagged_thumbnail()
        png_dir = self.tmp_path / "pngs"

        png_path = convert_thumbnail(thumbnail, png_dir=png_dir)

        self.assertEqual(png_path.parent, png_dir)
        self.assertEqual(png_path.name, "thumb-1.png")


if __name__ == "__main__":
    unittest.main()
