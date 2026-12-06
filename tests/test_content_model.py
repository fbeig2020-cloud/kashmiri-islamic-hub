import unittest

from src.content.model import Content, ContentStatus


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


class ContentModelTest(unittest.TestCase):
    def test_content_can_be_created_and_starts_as_draft(self):
        content = full_content()

        self.assertEqual(content.script_id, "script-1")
        self.assertEqual(content.status, ContentStatus.DRAFT)
        self.assertEqual(len(content.body), 3)

    def test_complete_content_has_no_missing_parts(self):
        content = full_content()

        self.assertEqual(content.missing_parts(), ())
        self.assertTrue(content.is_complete)

    def test_empty_content_is_incomplete(self):
        content = Content(id="c", script_id="s", title="T", theme="Quran")

        self.assertEqual(content.missing_parts(), ("body",))
        self.assertFalse(content.is_complete)

    def test_blank_paragraph_is_reported(self):
        content = full_content(body=("Real paragraph.", "   "))

        self.assertEqual(content.missing_parts(), ("blank paragraph",))
        self.assertFalse(content.is_complete)

    def test_content_is_immutable(self):
        content = full_content()

        with self.assertRaises(Exception):
            content.status = ContentStatus.APPROVED


if __name__ == "__main__":
    unittest.main()
