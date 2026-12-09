import tempfile
import unittest
from pathlib import Path

from src.subtitles.generator import (
    EmptyScriptError,
    NoSpeechSegmentsError,
    ScriptEncodingError,
    ScriptNotFoundError,
    generate_subtitle_lines,
    to_srt,
)
from src.subtitles.model import SubtitleLineStatus


class GeneratorTest(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)

    def write_script(self, text: str) -> str:
        path = Path(self._dir.name) / "script.txt"
        path.write_text(text, encoding="utf-8")
        return str(path)

    def test_utf8_bom_gives_no_hidden_character_in_first_line_or_srt(self):
        path = Path(self._dir.name) / "script_bom.txt"
        path.write_bytes(b"\xef\xbb\xbfHello there.\nSecond line.\n")

        lines, _ = generate_subtitle_lines(str(path), ((0.0, 1.0), (1.0, 2.0)), "video-1")

        self.assertEqual(lines[0].text, "Hello there.")
        srt = to_srt(lines)
        self.assertIn("Hello there.", srt)
        self.assertNotIn("﻿", srt)

    def test_non_utf8_script_raises_a_clear_encoding_error(self):
        path = Path(self._dir.name) / "script_latin1.txt"
        path.write_bytes("Café résumé naïve.".encode("latin-1"))

        with self.assertRaises(ScriptEncodingError):
            generate_subtitle_lines(str(path), ((0.0, 1.0),), "video-1")

    def test_missing_script_raises_a_clear_error(self):
        with self.assertRaises(ScriptNotFoundError):
            generate_subtitle_lines("/no/such/script.txt", ((0.0, 1.0),), "video-1")

    def test_empty_script_raises_a_clear_error(self):
        script = self.write_script("\n\n   \n")

        with self.assertRaises(EmptyScriptError):
            generate_subtitle_lines(script, ((0.0, 1.0),), "video-1")

    def test_no_speech_segments_raises_a_clear_error(self):
        script = self.write_script("Hello.")

        with self.assertRaises(NoSpeechSegmentsError):
            generate_subtitle_lines(script, (), "video-1")

    def test_blank_lines_are_skipped_and_do_not_affect_numbering(self):
        script = self.write_script("First.\n\nSecond.\n   \nThird.\n")
        segments = ((0.0, 1.0), (1.0, 2.0), (2.0, 3.0))

        lines, warning = generate_subtitle_lines(script, segments, "video-1")

        self.assertIsNone(warning)
        self.assertEqual([line.text for line in lines], ["First.", "Second.", "Third."])
        self.assertEqual([line.number for line in lines], [1, 2, 3])

    def test_matching_counts_pair_sentences_to_segments_in_order(self):
        script = self.write_script("One.\nTwo.\n")
        segments = ((0.0, 1.0), (1.5, 2.5))

        lines, warning = generate_subtitle_lines(script, segments, "video-1")

        self.assertIsNone(warning)
        self.assertEqual((lines[0].start, lines[0].end), (0.0, 1.0))
        self.assertEqual((lines[1].start, lines[1].end), (1.5, 2.5))
        self.assertTrue(all(line.status == SubtitleLineStatus.DRAFT for line in lines))

    def test_words_are_copied_verbatim_never_edited(self):
        text = "This exact sentence must not change."
        script = self.write_script(text + "\n")

        lines, _ = generate_subtitle_lines(script, ((0.0, 1.0),), "video-1")

        self.assertEqual(lines[0].text, text)

    def test_same_script_and_segments_give_the_same_ids_and_times(self):
        script = self.write_script("One.\nTwo.\nThree.\n")
        segments = ((0.0, 1.0), (1.0, 2.0))

        first, _ = generate_subtitle_lines(script, segments, "video-1")
        second, _ = generate_subtitle_lines(script, segments, "video-1")

        self.assertEqual([l.id for l in first], [l.id for l in second])
        self.assertEqual([(l.start, l.end) for l in first], [(l.start, l.end) for l in second])

    def test_more_sentences_than_segments_spreads_all_of_them_and_warns(self):
        script = self.write_script("Short.\nA much longer sentence here.\nMid one.\n")
        segments = ((2.0, 3.0),)  # only one spoken part found

        lines, warning = generate_subtitle_lines(script, segments, "video-1")

        self.assertEqual(len(lines), 3)
        self.assertIn("3 sentences but 1 spoken part", warning)
        self.assertIn("need checking", warning)
        self.assertTrue(all(line.status == SubtitleLineStatus.NEEDS_CORRECTION for line in lines))

    def test_estimated_times_never_start_or_end_outside_the_detected_speech(self):
        script = self.write_script("Short.\nA much longer sentence here.\nMid one.\n")
        segments = ((2.0, 3.0), (10.0, 11.0))  # two parts, three sentences -> mismatch

        lines, warning = generate_subtitle_lines(script, segments, "video-1")

        self.assertIsNotNone(warning)
        for line in lines:
            self.assertGreaterEqual(line.start, segments[0][0])
            self.assertLessEqual(line.end, segments[-1][1])

    def test_estimated_times_never_overlap_and_are_in_order(self):
        script = self.write_script("A.\nBB.\nCCC.\nDDDD.\n")
        segments = ((0.0, 10.0),)  # one spoken part, four sentences -> mismatch

        lines, _ = generate_subtitle_lines(script, segments, "video-1")

        for earlier, later in zip(lines, lines[1:]):
            self.assertLessEqual(earlier.end, later.start)

    def test_longer_sentences_get_more_estimated_time(self):
        script = self.write_script("Hi.\nThis one is a much much longer sentence.\n")
        segments = ((0.0, 10.0),)  # one spoken part, two sentences -> mismatch

        lines, _ = generate_subtitle_lines(script, segments, "video-1")

        short_duration = lines[0].end - lines[0].start
        long_duration = lines[1].end - lines[1].start
        self.assertGreater(long_duration, short_duration)

    def test_last_estimated_line_ends_exactly_at_the_last_spoken_part(self):
        script = self.write_script("One.\nTwo.\nThree.\n")
        segments = ((0.0, 1.0), (4.0, 7.3))  # mismatch: two parts, three sentences

        lines, _ = generate_subtitle_lines(script, segments, "video-1")

        self.assertEqual(lines[-1].end, 7.3)

    def test_more_segments_than_sentences_still_warns_and_keeps_every_sentence(self):
        script = self.write_script("Only one line.\n")
        segments = ((0.0, 1.0), (1.0, 2.0), (2.0, 3.0))

        lines, warning = generate_subtitle_lines(script, segments, "video-1")

        self.assertEqual(len(lines), 1)
        self.assertIn("1 sentences but 3 spoken parts", warning)

    def test_srt_rendering_uses_comma_milliseconds_format(self):
        script = self.write_script("Hello there.\n")
        segments = ((1.5, 3.25),)

        lines, _ = generate_subtitle_lines(script, segments, "video-1")
        srt = to_srt(lines)

        self.assertIn("00:00:01,500 --> 00:00:03,250", srt)
        self.assertIn("Hello there.", srt)
        self.assertTrue(srt.strip().startswith("1\n"))


if __name__ == "__main__":
    unittest.main()
