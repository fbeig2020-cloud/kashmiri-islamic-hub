import tempfile
import unittest
from pathlib import Path
from unittest import mock

from src.content.log import ContentLog
from src.content.model import Content, ContentStatus
from src.content.pipeline import ContentPipelineError, run_content_pipeline
from src.content.review import FlagCode
from src.ideas.moderation import load_rules
from src.scripts.model import Script


def a_script(**changes):
    fields = dict(
        id="script-a",
        idea_id="idea-a",
        title="The patience of Prophet Ayyub",
        theme="Prophets",
        intro="Welcome.",
        sections=("Who Ayyub was.", "How he stayed patient."),
        conclusion="Thank you.",
    )
    fields.update(changes)
    return Script(**fields)


class CleanGenerator:
    """Returns content with none of the quote/blocklist markers, so the
    only reason it ends up flagged is the default one."""

    def generate(self, script):
        return Content(
            id=f"content-for-{script.id}",
            script_id=script.id,
            title=script.title,
            theme=script.theme,
            body=("We learned about patience today.", "Be kind to your neighbours."),
        )


class NoneGenerator:
    def generate(self, script):
        return None


class RaisingGenerator:
    def generate(self, script):
        raise RuntimeError("the AI service is down")


class PreApprovedGenerator:
    def generate(self, script):
        return Content(
            id=f"content-for-{script.id}",
            script_id=script.id,
            title=script.title,
            theme=script.theme,
            body=("Some finished-looking paragraph about patience.",),
            status=ContentStatus.APPROVED,
        )


class ContentPipelineTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = Path(self._tmp.name) / "data" / "content.jsonl"  # never the real data/
        self.log = ContentLog(self.path)
        self.rules = load_rules()

    def test_happy_path_logs_a_draft_then_a_flagged_line(self):
        script = a_script()

        result = run_content_pipeline(CleanGenerator(), script, self.log, self.rules)

        entries = self.log.read()
        self.assertEqual([e["content"]["status"] for e in entries], ["draft", "flagged"])
        self.assertEqual(result.content.status, ContentStatus.FLAGGED)
        self.assertTrue(result.reasons)

    def test_generator_returning_none_raises_and_logs_nothing(self):
        script = a_script()

        with self.assertRaises(ContentPipelineError):
            run_content_pipeline(NoneGenerator(), script, self.log, self.rules)

        self.assertEqual(self.log.read(), [])

    def test_generator_raising_an_error_raises_and_logs_nothing(self):
        script = a_script()

        with self.assertRaises(ContentPipelineError):
            run_content_pipeline(RaisingGenerator(), script, self.log, self.rules)

        self.assertEqual(self.log.read(), [])

    def test_log_save_failure_means_nothing_is_reviewed_or_returned(self):
        script = a_script()

        with mock.patch("builtins.open", side_effect=PermissionError("disk is read-only")):
            with self.assertRaises(ContentPipelineError):
                run_content_pipeline(CleanGenerator(), script, self.log, self.rules)

        self.assertEqual(self.log.read(), [])

    def test_pre_approved_content_is_flagged_with_pre_approved_reason(self):
        script = a_script()

        result = run_content_pipeline(PreApprovedGenerator(), script, self.log, self.rules)

        self.assertEqual(result.content.status, ContentStatus.FLAGGED)
        codes = [r.code for r in result.reasons]
        self.assertIn(FlagCode.PRE_APPROVED, codes)
        self.assertNotIn("approved", [e["content"]["status"] for e in self.log.read()])

    def test_running_the_same_script_twice_adds_no_new_lines(self):
        script = a_script()

        run_content_pipeline(CleanGenerator(), script, self.log, self.rules)
        first_count = len(self.log.read())

        run_content_pipeline(CleanGenerator(), script, self.log, self.rules)

        self.assertEqual(len(self.log.read()), first_count)

    def test_clean_looking_item_still_ends_flagged(self):
        script = a_script()

        result = run_content_pipeline(CleanGenerator(), script, self.log, self.rules)

        self.assertEqual(result.content.status, ContentStatus.FLAGGED)
        self.assertEqual(len(result.reasons), 1)
        self.assertEqual(result.reasons[0].code, FlagCode.NEEDS_ACCURACY_CHECK)

    def test_result_never_approved_or_draft(self):
        script = a_script()

        for gen in (CleanGenerator(), PreApprovedGenerator()):
            fresh_script = a_script(id=f"script-{id(gen)}")
            result = run_content_pipeline(gen, fresh_script, self.log, self.rules)
            self.assertNotIn(result.content.status, (ContentStatus.APPROVED, ContentStatus.DRAFT))


if __name__ == "__main__":
    unittest.main()
