import math
import unittest

from src.subtitles.model import SubtitleLine, SubtitleLineStatus


def full_line(**changes):
    fields = dict(
        id="line-1",
        video_id="video-1",
        number=1,
        text="Peace be upon you.",
        start=0.0,
        end=2.5,
    )
    fields.update(changes)
    return SubtitleLine(**fields)


class SubtitleLineModelTest(unittest.TestCase):
    def test_line_can_be_created_and_starts_as_draft(self):
        line = full_line()

        self.assertEqual(line.video_id, "video-1")
        self.assertEqual(line.number, 1)
        self.assertEqual(line.status, SubtitleLineStatus.DRAFT)

    def test_line_is_immutable(self):
        line = full_line()

        with self.assertRaises(Exception):
            line.status = SubtitleLineStatus.APPROVED

    def test_empty_text_is_rejected(self):
        with self.assertRaises(ValueError):
            full_line(text="")

    def test_blank_text_is_rejected(self):
        with self.assertRaises(ValueError):
            full_line(text="   ")

    def test_negative_start_is_rejected(self):
        with self.assertRaises(ValueError):
            full_line(start=-1.0)

    def test_negative_end_is_rejected(self):
        with self.assertRaises(ValueError):
            full_line(end=-1.0)

    def test_end_equal_to_start_is_rejected(self):
        with self.assertRaises(ValueError):
            full_line(start=2.0, end=2.0)

    def test_end_before_start_is_rejected(self):
        with self.assertRaises(ValueError):
            full_line(start=2.0, end=1.0)

    def test_empty_video_id_is_rejected(self):
        with self.assertRaises(ValueError):
            full_line(video_id="")

    def test_number_less_than_one_is_rejected(self):
        with self.assertRaises(ValueError):
            full_line(number=0)

    def test_nan_start_is_rejected(self):
        with self.assertRaises(ValueError):
            full_line(start=math.nan)

    def test_infinite_end_is_rejected(self):
        with self.assertRaises(ValueError):
            full_line(end=math.inf)


if __name__ == "__main__":
    unittest.main()
