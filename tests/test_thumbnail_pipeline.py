import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from src.content.model import Content
from src.thumbnails.generator import StubThumbnailGenerator, ThumbnailGenerationError
from src.thumbnails.log import ThumbnailLog
from src.thumbnails.model import Thumbnail, ThumbnailStatus, make_thumbnail_id
from src.thumbnails.pipeline import ThumbnailPipelineError, run_thumbnail_pipeline
from src.thumbnails.safety import FlagCode


def a_content(**changes):
    fields = dict(id="content-a", script_id="script-a", title="Sabr", theme="Patience")
    fields.update(changes)
    return Content(**fields)


class ThumbnailPipelineTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)
        self.log_path = self.dir / "data" / "thumbnails.jsonl"
        self.output_dir = self.dir / "data" / "thumbnails"
        self.log = ThumbnailLog(self.log_path)
        self.generator = StubThumbnailGenerator()

    def run_pipeline(self, content=None):
        return run_thumbnail_pipeline(
            self.generator, content or a_content(), self.log, output_dir=self.output_dir)

    # happy path

    def test_happy_path_saves_file_and_logs_draft_then_flagged(self):
        result = self.run_pipeline()

        thumbnail_id = make_thumbnail_id("content-a")
        svg_path = self.output_dir / f"{thumbnail_id}.svg"
        self.assertTrue(svg_path.exists())
        self.assertIn("<svg", svg_path.read_text(encoding="utf-8"))

        entries = self.log.read()
        statuses = [e["thumbnail"]["status"] for e in entries]
        self.assertEqual(statuses, ["draft", "flagged"])

        self.assertGreaterEqual(len(result.reasons), 1)

    # generator failure

    def test_generator_failure_saves_and_logs_nothing(self):
        content = a_content(title="")  # stub generator rejects a missing title

        with self.assertRaises(ThumbnailPipelineError):
            self.run_pipeline(content)

        self.assertEqual(self.log.read(), [])
        self.assertFalse(self.output_dir.exists() and any(self.output_dir.iterdir()))

    def test_generator_crash_is_wrapped_with_a_clear_error(self):
        class CrashingGenerator:
            def generate(self, content):
                raise RuntimeError("boom")

        with self.assertRaises(ThumbnailPipelineError) as caught:
            run_thumbnail_pipeline(CrashingGenerator(), a_content(), self.log, output_dir=self.output_dir)

        self.assertIn("content-a", str(caught.exception))
        self.assertEqual(self.log.read(), [])

    # SVG save failure

    def test_svg_save_failure_logs_nothing(self):
        blocker = self.dir / "data" / "thumbnails"
        blocker.parent.mkdir(parents=True, exist_ok=True)
        blocker.write_text("not a folder")  # output_dir cannot be created: a file is in the way

        with self.assertRaises(ThumbnailPipelineError) as caught:
            self.run_pipeline()

        self.assertIn("content-a", str(caught.exception))
        self.assertEqual(self.log.read(), [])

    # draft logging failure

    def test_draft_log_failure_stops_before_review(self):
        with mock.patch("builtins.open", side_effect=PermissionError("disk is read-only")):
            with self.assertRaises(ThumbnailPipelineError) as caught:
                self.run_pipeline()

        self.assertIn("content-a", str(caught.exception))
        # the SVG file was still saved (that step already succeeded)
        thumbnail_id = make_thumbnail_id("content-a")
        svg_path = self.output_dir / f"{thumbnail_id}.svg"
        self.assertTrue(svg_path.exists())

    # pre-flagged generator output

    def test_pre_flagged_generator_output_is_forced_to_flagged_with_reason(self):
        class PreFlaggedGenerator:
            def generate(self, content):
                thumbnail, svg = StubThumbnailGenerator().generate(content)
                return replace(thumbnail, status=ThumbnailStatus.FLAGGED), svg

        result = run_thumbnail_pipeline(
            PreFlaggedGenerator(), a_content(), self.log, output_dir=self.output_dir)

        codes = {reason.code for reason in result.reasons}
        self.assertIn(FlagCode.PRE_PUBLISH_REVIEW, codes)
        pre_approved_reason = next(r for r in result.reasons if r.code == FlagCode.PRE_PUBLISH_REVIEW)
        self.assertIn("pre-approved", pre_approved_reason.detail)

        entries = self.log.read()
        self.assertEqual(entries[-1]["thumbnail"]["status"], "flagged")

    # idempotency: running twice

    def test_running_same_content_twice_creates_no_duplicate_file_or_log_lines(self):
        self.run_pipeline()
        self.run_pipeline()

        thumbnail_id = make_thumbnail_id("content-a")
        svg_files = list(self.output_dir.glob(f"{thumbnail_id}*.svg"))
        self.assertEqual(len(svg_files), 1)

        entries = self.log.read()
        self.assertEqual(len(entries), 2)  # one draft, one flagged -- not four


if __name__ == "__main__":
    unittest.main()
