import unittest

from src.content.generator import (
    ContentGenerationError,
    StubContentGenerator,
    generate_content,
    make_content_id,
)
from src.content.model import Content, ContentStatus
from src.scripts.model import Script


def full_script(**changes):
    fields = dict(
        id="script-1",
        idea_id="idea-1",
        title="The patience of Prophet Ayyub",
        theme="Prophets",
        intro="Welcome. Today we look at patience.",
        sections=("Who Ayyub was.", "How he stayed patient."),
        conclusion="Thank you for watching.",
    )
    fields.update(changes)
    return Script(**fields)


class StubContentGeneratorTest(unittest.TestCase):
    def test_generates_content_for_the_script(self):
        script = full_script()
        content = generate_content(StubContentGenerator(), script)

        self.assertEqual(content.script_id, "script-1")
        self.assertEqual(content.status, ContentStatus.DRAFT)
        self.assertTrue(content.body)

    def test_same_script_gives_same_content_id(self):
        script = full_script()

        first = generate_content(StubContentGenerator(), script)
        second = generate_content(StubContentGenerator(), script)

        self.assertEqual(first.id, second.id)
        self.assertEqual(first.id, make_content_id(script.id))

    def test_body_does_not_invent_quran_or_hadith_text(self):
        script = full_script()
        content = generate_content(StubContentGenerator(), script)

        joined = " ".join(content.body).lower()
        self.assertIn("teacher should add the verified", joined)

    def test_script_with_no_sections_raises(self):
        script = full_script(sections=())

        with self.assertRaises(ContentGenerationError):
            generate_content(StubContentGenerator(), script)

    def test_missing_script_raises(self):
        with self.assertRaises(ContentGenerationError):
            generate_content(StubContentGenerator(), None)

    def test_generator_returning_none_raises(self):
        class NoneGenerator:
            def generate(self, script):
                return None

        with self.assertRaises(ContentGenerationError):
            generate_content(NoneGenerator(), full_script())

    def test_generator_returning_empty_body_raises(self):
        class EmptyGenerator:
            def generate(self, script):
                return Content(id="x", script_id=script.id, title=script.title, theme=script.theme, body=())

        with self.assertRaises(ContentGenerationError):
            generate_content(EmptyGenerator(), full_script())

    def test_generator_returning_approved_is_passed_through(self):
        # generate_content() does not itself police "approved" -- that is
        # the pipeline's job (src/content/pipeline.py), which downgrades
        # any pre-approved content to FLAGGED before it is ever returned
        # to a caller outside the pipeline.
        class ApprovedGenerator:
            def generate(self, script):
                return Content(
                    id="x",
                    script_id=script.id,
                    title=script.title,
                    theme=script.theme,
                    body=("Something.",),
                    status=ContentStatus.APPROVED,
                )

        content = generate_content(ApprovedGenerator(), full_script())
        self.assertEqual(content.status, ContentStatus.APPROVED)

    def test_generator_returning_wrong_script_id_raises(self):
        class WrongScriptGenerator:
            def generate(self, script):
                return Content(id="x", script_id="other-script", title="T", theme="X", body=("Something.",))

        with self.assertRaises(ContentGenerationError):
            generate_content(WrongScriptGenerator(), full_script())


if __name__ == "__main__":
    unittest.main()
