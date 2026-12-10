import unittest

from src.content.model import Content
from src.ideas.moderation import load_rules
from src.thumbnails.generator import StubThumbnailGenerator, generate_thumbnail
from src.thumbnails.safety import FlagCode, review_thumbnail_safety


def _content(**overrides):
    defaults = dict(id="content-1", script_id="script-1", title="Sabr", theme="Patience")
    defaults.update(overrides)
    return Content(**defaults)


class NormalSvgNotInappropriateTests(unittest.TestCase):
    def test_normal_generator_svg_is_not_flagged_inappropriate(self):
        content = _content()
        thumbnail, svg = generate_thumbnail(StubThumbnailGenerator(), content)
        result = review_thumbnail_safety(
            thumbnail.title, thumbnail.theme, svg,
            content_title=content.title, content_theme=content.theme,
        )
        codes = {reason.code for reason in result.reasons}
        self.assertNotIn(FlagCode.INAPPROPRIATE, codes)


class StructuralChecksTests(unittest.TestCase):
    def test_image_tag_is_flagged_inappropriate(self):
        svg = '<svg xmlns="http://www.w3.org/2000/svg"><image href="pic.png"/></svg>'
        result = review_thumbnail_safety("Sabr", "Patience", svg)
        codes = {reason.code for reason in result.reasons}
        self.assertIn(FlagCode.INAPPROPRIATE, codes)

    def test_href_attribute_is_flagged_inappropriate(self):
        svg = '<svg xmlns="http://www.w3.org/2000/svg"><a href="http://example.com"></a></svg>'
        result = review_thumbnail_safety("Sabr", "Patience", svg)
        codes = {reason.code for reason in result.reasons}
        self.assertIn(FlagCode.INAPPROPRIATE, codes)

    def test_script_tag_is_flagged_inappropriate(self):
        svg = '<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
        result = review_thumbnail_safety("Sabr", "Patience", svg)
        codes = {reason.code for reason in result.reasons}
        self.assertIn(FlagCode.INAPPROPRIATE, codes)

    def test_foreign_object_tag_is_flagged_inappropriate(self):
        svg = '<svg xmlns="http://www.w3.org/2000/svg"><foreignObject></foreignObject></svg>'
        result = review_thumbnail_safety("Sabr", "Patience", svg)
        codes = {reason.code for reason in result.reasons}
        self.assertIn(FlagCode.INAPPROPRIATE, codes)

    def test_xlink_href_is_flagged_inappropriate(self):
        svg = '<svg xmlns="http://www.w3.org/2000/svg"><use xlink:href="#other.svg"/></svg>'
        result = review_thumbnail_safety("Sabr", "Patience", svg)
        codes = {reason.code for reason in result.reasons}
        self.assertIn(FlagCode.INAPPROPRIATE, codes)

    def test_src_attribute_is_flagged_inappropriate(self):
        svg = '<svg xmlns="http://www.w3.org/2000/svg"><foo src="pic.png"/></svg>'
        result = review_thumbnail_safety("Sabr", "Patience", svg)
        codes = {reason.code for reason in result.reasons}
        self.assertIn(FlagCode.INAPPROPRIATE, codes)

    def test_url_function_outside_namespace_is_flagged_inappropriate(self):
        svg = '<svg xmlns="http://www.w3.org/2000/svg"><rect fill="url(http://evil.com/x.png)"/></svg>'
        result = review_thumbnail_safety("Sabr", "Patience", svg)
        codes = {reason.code for reason in result.reasons}
        self.assertIn(FlagCode.INAPPROPRIATE, codes)


class ClickbaitTests(unittest.TestCase):
    def test_clickbait_title_is_flagged(self):
        svg = '<svg xmlns="http://www.w3.org/2000/svg"></svg>'
        result = review_thumbnail_safety(
            "You Won't Believe What Happens", "Patience", svg,
            content_title="You Won't Believe What Happens", content_theme="Patience",
        )
        codes = {reason.code for reason in result.reasons}
        self.assertIn(FlagCode.CLICKBAIT, codes)

    def test_banned_is_not_clickbait(self):
        svg = '<svg xmlns="http://www.w3.org/2000/svg"></svg>'
        result = review_thumbnail_safety(
            "What is Banned in Ramadan", "Fasting", svg,
            content_title="What is Banned in Ramadan", content_theme="Fasting",
        )
        codes = {reason.code for reason in result.reasons}
        self.assertNotIn(FlagCode.CLICKBAIT, codes)


class QuranHadithTests(unittest.TestCase):
    def test_citation_pattern_is_flagged_possible_quran(self):
        svg = '<svg xmlns="http://www.w3.org/2000/svg"></svg>'
        result = review_thumbnail_safety(
            "Surah 2:255 Explained", "Faith", svg,
            content_title="Surah 2:255 Explained", content_theme="Faith",
        )
        codes = {reason.code for reason in result.reasons}
        self.assertIn(FlagCode.POSSIBLE_QURAN, codes)

    def test_hadith_word_is_flagged_possible_hadith(self):
        svg = '<svg xmlns="http://www.w3.org/2000/svg"></svg>'
        result = review_thumbnail_safety(
            "A Hadith About Kindness", "Kindness", svg,
            content_title="A Hadith About Kindness", content_theme="Kindness",
        )
        codes = {reason.code for reason in result.reasons}
        self.assertIn(FlagCode.POSSIBLE_HADITH, codes)

    def test_arabic_script_is_flagged(self):
        svg = '<svg xmlns="http://www.w3.org/2000/svg"></svg>'
        result = review_thumbnail_safety(
            "بسم الله", "Faith", svg,
            content_title="بسم الله", content_theme="Faith",
        )
        codes = {reason.code for reason in result.reasons}
        self.assertIn(FlagCode.POSSIBLE_ARABIC_TEXT, codes)


class BlockedWordTests(unittest.TestCase):
    def test_blocked_term_is_flagged(self):
        rules = load_rules()
        if not rules.blocked_terms:
            self.skipTest("no blocked terms configured")
        term = rules.blocked_terms[0]
        svg = '<svg xmlns="http://www.w3.org/2000/svg"></svg>'
        result = review_thumbnail_safety(
            f"Title with {term} in it", "Theme", svg,
            content_title=f"Title with {term} in it", content_theme="Theme",
        )
        codes = {reason.code for reason in result.reasons}
        self.assertIn(FlagCode.BLOCKED_WORD, codes)


class IrrelevanceTests(unittest.TestCase):
    def test_unrelated_text_is_flagged_possibly_irrelevant(self):
        svg = '<svg xmlns="http://www.w3.org/2000/svg"></svg>'
        result = review_thumbnail_safety(
            "Completely Unrelated Words", "Nothing Alike", svg,
            content_title="Sabr", content_theme="Patience",
        )
        codes = {reason.code for reason in result.reasons}
        self.assertIn(FlagCode.POSSIBLE_IRRELEVANT, codes)

    def test_matching_text_is_not_flagged_irrelevant(self):
        svg = '<svg xmlns="http://www.w3.org/2000/svg"></svg>'
        result = review_thumbnail_safety(
            "Sabr", "Patience", svg,
            content_title="Sabr", content_theme="Patience",
        )
        codes = {reason.code for reason in result.reasons}
        self.assertNotIn(FlagCode.POSSIBLE_IRRELEVANT, codes)


class AlwaysFlaggedTests(unittest.TestCase):
    def test_clean_relevant_thumbnail_still_ends_flagged_with_pre_publish_review(self):
        content = _content()
        thumbnail, svg = generate_thumbnail(StubThumbnailGenerator(), content)
        result = review_thumbnail_safety(
            thumbnail.title, thumbnail.theme, svg,
            content_title=content.title, content_theme=content.theme,
        )
        self.assertTrue(len(result.reasons) >= 1)
        codes = {reason.code for reason in result.reasons}
        self.assertEqual(codes, {FlagCode.PRE_PUBLISH_REVIEW})

    def test_reasons_are_never_empty(self):
        svg = '<svg xmlns="http://www.w3.org/2000/svg"></svg>'
        result = review_thumbnail_safety("Anything", "Anything", svg)
        self.assertGreater(len(result.reasons), 0)


if __name__ == "__main__":
    unittest.main()
