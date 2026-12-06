import unittest

from src.content.model import Content, ContentStatus
from src.content.review import FlagCode, review_content
from src.ideas.moderation import load_rules


def full_content(**changes):
    fields = dict(
        id="content-1",
        script_id="script-1",
        title="The patience of Prophet Ayyub",
        theme="Prophets",
        body=("Who Ayyub was.", "How he stayed patient.", "What we learn from him."),
    )
    fields.update(changes)
    return Content(**fields)


class ContentReviewTest(unittest.TestCase):
    def setUp(self):
        self.rules = load_rules()

    def test_happy_path_is_flagged(self):
        content = full_content()
        result = review_content(content, self.rules)

        self.assertEqual(result.content.status, ContentStatus.FLAGGED)
        self.assertTrue(result.reasons)

    def test_missing_parts_are_named(self):
        content = Content(id="c", script_id="s", title="T", theme="Quran")
        result = review_content(content, self.rules)

        codes = [r.code for r in result.reasons]
        self.assertIn(FlagCode.MISSING_PARTS, codes)
        detail = next(r.detail for r in result.reasons if r.code == FlagCode.MISSING_PARTS)
        self.assertIn("body", detail)

    def test_blocklist_hit_is_flagged(self):
        blocked_term = self.rules.blocked_terms[0]
        content = full_content(body=(f"This paragraph mentions {blocked_term} in it.",))
        result = review_content(content, self.rules)

        codes = [r.code for r in result.reasons]
        self.assertIn(FlagCode.BLOCKED_WORD, codes)

    def test_quote_pattern_is_flagged(self):
        content = full_content(body=("The Messenger of Allah said something important here.",))
        result = review_content(content, self.rules)

        codes = [r.code for r in result.reasons]
        self.assertIn(FlagCode.POSSIBLE_HADITH, codes)

    def test_arabic_text_is_flagged(self):
        content = full_content(body=("Some text with Arabic: بسم الله الرحمن الرحيم here.",))
        result = review_content(content, self.rules)

        codes = [r.code for r in result.reasons]
        self.assertIn(FlagCode.POSSIBLE_ARABIC, codes)

    def test_clean_looking_item_is_still_flagged_with_default_reason(self):
        # Plain text with none of the quote words, no blocked terms, no
        # missing parts, and no Arabic script -- the default reason must
        # be the only reason given.
        content = full_content(
            body=(
                "We learned about patience today.",
                "Try to be kind to your family and your neighbours.",
                "Thank you for your time.",
            )
        )
        result = review_content(content, self.rules)

        self.assertEqual(result.content.status, ContentStatus.FLAGGED)
        self.assertEqual(len(result.reasons), 1)
        self.assertEqual(result.reasons[0].code, FlagCode.NEEDS_ACCURACY_CHECK)

    def test_review_never_returns_approved_or_draft(self):
        for content in (
            full_content(),
            Content(id="c", script_id="s", title="T", theme="Quran"),
            full_content(body=("Plain safe text about kindness.",)),
        ):
            result = review_content(content, self.rules)
            self.assertNotIn(result.content.status, (ContentStatus.APPROVED, ContentStatus.DRAFT))


if __name__ == "__main__":
    unittest.main()
