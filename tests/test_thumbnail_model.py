import unittest

from src.thumbnails.model import (
    HEIGHT,
    WIDTH,
    Thumbnail,
    ThumbnailStatus,
    make_thumbnail_id,
)


class MakeThumbnailIdTests(unittest.TestCase):
    def test_same_content_id_gives_same_thumbnail_id(self):
        self.assertEqual(make_thumbnail_id("content-abc"), make_thumbnail_id("content-abc"))

    def test_different_content_ids_give_different_thumbnail_ids(self):
        self.assertNotEqual(make_thumbnail_id("content-abc"), make_thumbnail_id("content-xyz"))

    def test_id_has_expected_prefix(self):
        self.assertTrue(make_thumbnail_id("content-abc").startswith("thumb-"))


class ThumbnailDefaultsTests(unittest.TestCase):
    def test_defaults_to_draft_status(self):
        thumb = Thumbnail(id="thumb-1", content_id="content-1", title="t", theme="th")
        self.assertEqual(thumb.status, ThumbnailStatus.DRAFT)

    def test_defaults_to_youtube_size(self):
        thumb = Thumbnail(id="thumb-1", content_id="content-1", title="t", theme="th")
        self.assertEqual((thumb.width, thumb.height), (1280, 720))
        self.assertEqual((thumb.width, thumb.height), (WIDTH, HEIGHT))

    def test_svg_path_empty_until_saved(self):
        thumb = Thumbnail(id="thumb-1", content_id="content-1", title="t", theme="th")
        self.assertEqual(thumb.svg_path, "")


class MissingPartsTests(unittest.TestCase):
    def test_complete_when_title_and_theme_present(self):
        thumb = Thumbnail(id="thumb-1", content_id="content-1", title="t", theme="th")
        self.assertEqual(thumb.missing_parts(), ())
        self.assertTrue(thumb.is_complete)

    def test_missing_title(self):
        thumb = Thumbnail(id="thumb-1", content_id="content-1", title="", theme="th")
        self.assertIn("title", thumb.missing_parts())
        self.assertFalse(thumb.is_complete)

    def test_missing_theme(self):
        thumb = Thumbnail(id="thumb-1", content_id="content-1", title="t", theme="   ")
        self.assertIn("theme", thumb.missing_parts())
        self.assertFalse(thumb.is_complete)

    def test_missing_both(self):
        thumb = Thumbnail(id="thumb-1", content_id="content-1", title="", theme="")
        self.assertEqual(set(thumb.missing_parts()), {"title", "theme"})


class ThumbnailStatusTests(unittest.TestCase):
    def test_no_approved_status_exists(self):
        self.assertNotIn("APPROVED", ThumbnailStatus.__members__)

    def test_statuses_are_draft_flagged_needs_redesign(self):
        self.assertEqual(
            set(ThumbnailStatus.__members__),
            {"DRAFT", "FLAGGED", "NEEDS_REDESIGN"},
        )


if __name__ == "__main__":
    unittest.main()
