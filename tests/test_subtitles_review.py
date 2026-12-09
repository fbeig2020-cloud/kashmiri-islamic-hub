import unittest

from src.ideas.moderation import load_rules
from src.subtitles.model import SubtitleLine, SubtitleLineStatus
from src.subtitles.review import FlagCode, review_subtitle_lines


def line(number=1, text="A plain line of subtitle text.", status=SubtitleLineStatus.DRAFT, **changes):
    fields = dict(
        id=f"video-1-{number}",
        video_id="video-1",
        number=number,
        text=text,
        start=float(number),
        end=float(number) + 1.0,
        status=status,
    )
    fields.update(changes)
    return SubtitleLine(**fields)


class SubtitleReviewTest(unittest.TestCase):
    def setUp(self):
        self.rules = load_rules()

    def codes_for(self, result):
        return [r.code for r in result.reasons]

    def test_happy_path_is_flagged_with_needs_human_check(self):
        result, = review_subtitle_lines((line(),), self.rules)

        self.assertEqual(result.line.status, SubtitleLineStatus.FLAGGED)
        self.assertEqual(self.codes_for(result), [FlagCode.NEEDS_HUMAN_CHECK])

    def test_quran_marker_word_is_flagged(self):
        result, = review_subtitle_lines((line(text="Listen to this verse."),), self.rules)

        self.assertIn(FlagCode.POSSIBLE_QURAN, self.codes_for(result))

    def test_hadith_marker_word_is_flagged(self):
        result, = review_subtitle_lines((line(text="This hadith teaches patience."),), self.rules)

        self.assertIn(FlagCode.POSSIBLE_HADITH, self.codes_for(result))

    def test_long_quotation_on_one_line_is_flagged(self):
        result, = review_subtitle_lines(
            (line(text='He said "this is a rather long quoted sentence indeed".'),), self.rules
        )

        self.assertIn(FlagCode.POSSIBLE_QUOTATION, self.codes_for(result))

    def test_arabic_text_is_flagged(self):
        result, = review_subtitle_lines((line(text="بسم الله"),), self.rules)

        self.assertIn(FlagCode.POSSIBLE_ARABIC, self.codes_for(result))

    def test_blocklist_hit_is_flagged(self):
        blocked_term = self.rules.blocked_terms[0]
        result, = review_subtitle_lines((line(text=f"This mentions {blocked_term} directly."),), self.rules)

        self.assertIn(FlagCode.BLOCKED_WORD, self.codes_for(result))

    def test_needs_correction_line_stays_needs_correction(self):
        result, = review_subtitle_lines((line(status=SubtitleLineStatus.NEEDS_CORRECTION),), self.rules)

        self.assertEqual(result.line.status, SubtitleLineStatus.NEEDS_CORRECTION)
        self.assertIn(FlagCode.TIMING_NEEDS_CHECK, self.codes_for(result))

    def test_needs_correction_line_also_gets_other_reasons(self):
        result, = review_subtitle_lines(
            (line(text="This hadith teaches patience.", status=SubtitleLineStatus.NEEDS_CORRECTION),),
            self.rules,
        )

        codes = self.codes_for(result)
        self.assertIn(FlagCode.TIMING_NEEDS_CHECK, codes)
        self.assertIn(FlagCode.POSSIBLE_HADITH, codes)

    def test_approved_line_is_rejected_back_to_flagged(self):
        result, = review_subtitle_lines((line(status=SubtitleLineStatus.APPROVED),), self.rules)

        self.assertEqual(result.line.status, SubtitleLineStatus.FLAGGED)
        self.assertIn(FlagCode.PRE_APPROVED, self.codes_for(result))

    def test_quote_closed_within_one_line_does_not_trigger_cross_line_reason(self):
        lines = (
            line(number=1, text='He said "a short quote" here.'),
            line(number=2, text="A plain second line."),
        )
        first, second = review_subtitle_lines(lines, self.rules)

        self.assertNotIn(FlagCode.POSSIBLE_QUOTATION, self.codes_for(second))

    def test_quote_opening_and_closing_on_adjacent_lines_flags_both(self):
        lines = (
            line(number=1, text='He said, "this quote starts here'),
            line(number=2, text='and finishes on the next line."'),
        )
        first, second = review_subtitle_lines(lines, self.rules)

        self.assertIn(FlagCode.POSSIBLE_QUOTATION, self.codes_for(first))
        self.assertIn(FlagCode.POSSIBLE_QUOTATION, self.codes_for(second))

    def test_quote_running_over_three_or_more_lines_flags_every_line_in_it(self):
        lines = (
            line(number=1, text="Before the quote."),
            line(number=2, text='He began, "this quote'),
            line(number=3, text="keeps going here,"),
            line(number=4, text="and keeps going still,"),
            line(number=5, text='and finally ends here."'),
            line(number=6, text="After the quote."),
        )
        results = review_subtitle_lines(lines, self.rules)

        self.assertNotIn(FlagCode.POSSIBLE_QUOTATION, self.codes_for(results[0]))
        for i in (1, 2, 3, 4):
            self.assertIn(FlagCode.POSSIBLE_QUOTATION, self.codes_for(results[i]))
        self.assertNotIn(FlagCode.POSSIBLE_QUOTATION, self.codes_for(results[5]))

    def test_quote_that_never_closes_flags_to_the_end_and_says_so(self):
        lines = (
            line(number=1, text="Before the quote."),
            line(number=2, text='He began, "this quote never closes'),
            line(number=3, text="and just keeps going"),
            line(number=4, text="right to the last line."),
        )
        results = review_subtitle_lines(lines, self.rules)

        self.assertNotIn(FlagCode.POSSIBLE_QUOTATION, self.codes_for(results[0]))
        for i in (1, 2, 3):
            self.assertIn(FlagCode.POSSIBLE_QUOTATION, self.codes_for(results[i]))
        detail = next(
            r.detail for r in results[1].reasons if r.code == FlagCode.POSSIBLE_QUOTATION
        )
        self.assertIn("never closed", detail)

    def test_text_and_times_are_never_changed(self):
        original = line(text="Do not touch this text.", start=3.0, end=4.5)
        result, = review_subtitle_lines((original,), self.rules)

        self.assertEqual(result.line.text, original.text)
        self.assertEqual(result.line.start, original.start)
        self.assertEqual(result.line.end, original.end)

    def test_every_line_gets_at_least_one_reason(self):
        results = review_subtitle_lines((line(number=1), line(number=2)), self.rules)

        for result in results:
            self.assertGreaterEqual(len(result.reasons), 1)


if __name__ == "__main__":
    unittest.main()
