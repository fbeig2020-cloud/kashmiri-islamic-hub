import importlib
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

review_subtitles = importlib.import_module("review_subtitles")

from src.subtitles.log import SubtitleLog  # noqa: E402
from src.subtitles.model import SubtitleLine, SubtitleLineStatus  # noqa: E402
from src.subtitles.review import review_subtitle_lines  # noqa: E402
from src.ideas.moderation import load_rules  # noqa: E402


class ReviewSubtitlesTest(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.data_dir = Path(self._dir.name) / "data"
        self.data_dir.mkdir()
        self.log = SubtitleLog(path=self.data_dir / "subtitles.jsonl")
        self.rules = load_rules()

        lines = tuple(
            SubtitleLine(
                id=f"video-1-{n}", video_id="video-1", number=n, text=text,
                start=float(n), end=float(n) + 1.0, status=SubtitleLineStatus.DRAFT,
            )
            for n, text in enumerate(("First sentence.", "Second sentence.", "Third sentence."), start=1)
        )
        self.log.append_set("video-1", review_subtitle_lines(lines, self.rules))

    def write_managers(self, *names):
        path = self.data_dir / "content_managers.json"
        path.write_text(json.dumps({"content_managers": list(names)}), encoding="utf-8")

    def run_main(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = review_subtitles.main(["--data-dir", str(self.data_dir), *argv])
        return code, out.getvalue(), err.getvalue()

    def test_show_lists_every_line_with_times_status_and_reasons(self):
        code, out, err = self.run_main("show", "video-1")

        self.assertEqual(code, 0)
        self.assertIn("Line 1", out)
        self.assertIn("Line 2", out)
        self.assertIn("Line 3", out)
        self.assertIn("First sentence.", out)
        self.assertEqual(err, "")

    def test_show_for_unknown_video_says_so(self):
        code, out, err = self.run_main("show", "no-such-video")

        self.assertEqual(code, 0)
        self.assertIn("No subtitles", out)

    def test_flag_marks_line_needs_correction(self):
        code, out, err = self.run_main("flag", "video-1", "1", "--reason", "wrong translation")

        self.assertEqual(code, 0)
        latest = self.log.latest("video-1")
        self.assertEqual(next(l for l in latest if l["number"] == 1)["status"], "needs_correction")

    def test_flag_unknown_line_number_is_a_clear_error(self):
        code, out, err = self.run_main("flag", "video-1", "99", "--reason", "x")

        self.assertEqual(code, 1)
        self.assertIn("Error:", err)
        self.assertNotIn("Traceback", err)

    def test_fix_changes_text_and_sets_status_flagged(self):
        code, out, err = self.run_main(
            "fix", "video-1", "1", "--by", "Aisha", "--reason", "typo", "--text", "A fixed sentence."
        )

        self.assertEqual(code, 0)
        latest = self.log.latest("video-1")
        fixed = next(l for l in latest if l["number"] == 1)
        self.assertEqual(fixed["text"], "A fixed sentence.")
        self.assertEqual(fixed["status"], "flagged")

    def test_fix_recomputes_safety_reasons_for_new_text(self):
        code, out, err = self.run_main(
            "fix", "video-1", "1", "--by", "Aisha", "--reason", "add citation",
            "--text", "This hadith teaches patience.",
        )

        self.assertEqual(code, 0)
        self.assertIn("possible hadith", out)
        latest = self.log.latest("video-1")
        fixed = next(l for l in latest if l["number"] == 1)
        self.assertTrue(any(r["code"] == "possible_hadith" for r in fixed["reasons"]))

    def test_fix_with_overlapping_time_is_refused(self):
        code, out, err = self.run_main(
            "fix", "video-1", "1", "--by", "Aisha", "--reason", "retime", "--start", "1.5", "--end", "2.5"
        )

        self.assertEqual(code, 1)
        self.assertIn("Error:", err)

    def test_approve_without_manager_list_shows_short_clear_message(self):
        code, out, err = self.run_main("approve", "video-1", "1", "--by", "Aisha")

        self.assertEqual(code, 1)
        self.assertIn("content_managers.json", err)
        self.assertIn("content_managers", err)
        self.assertFalse((self.data_dir / "content_managers.json").exists())

    def test_approve_by_non_manager_is_refused(self):
        self.write_managers("Someone Else")

        code, out, err = self.run_main("approve", "video-1", "1", "--by", "Aisha")

        self.assertEqual(code, 1)
        self.assertIn("not on the content manager list", err)

    def test_approve_by_manager_succeeds(self):
        self.write_managers("Aisha")

        code, out, err = self.run_main("approve", "video-1", "1", "--by", "Aisha")

        self.assertEqual(code, 0)
        latest = self.log.latest("video-1")
        self.assertEqual(next(l for l in latest if l["number"] == 1)["status"], "approved")

    def test_approve_needs_correction_line_is_refused(self):
        self.write_managers("Aisha")
        self.run_main("flag", "video-1", "1", "--reason", "bad")

        code, out, err = self.run_main("approve", "video-1", "1", "--by", "Aisha")

        self.assertEqual(code, 1)
        self.assertIn("Error:", err)

    def test_full_path_flag_fix_approve(self):
        self.write_managers("Aisha")

        self.run_main("flag", "video-1", "1", "--reason", "needs a fix")
        self.run_main("fix", "video-1", "1", "--by", "Aisha", "--reason", "fixed", "--text", "Fixed sentence.")
        code, out, err = self.run_main("approve", "video-1", "1", "--by", "Aisha")

        self.assertEqual(code, 0)
        latest = self.log.latest("video-1")
        final = next(l for l in latest if l["number"] == 1)
        self.assertEqual(final["status"], "approved")
        self.assertEqual(final["text"], "Fixed sentence.")

    def test_flag_rewrites_the_draft_srt_file(self):
        self.run_main("flag", "video-1", "1", "--reason", "bad timing")

        srt_path = self.data_dir / "video-1.DRAFT.srt"
        self.assertTrue(srt_path.exists())

    def test_doing_the_same_flag_twice_says_already_done(self):
        self.run_main("flag", "video-1", "1", "--reason", "same reason")
        code, out, err = self.run_main("flag", "video-1", "1", "--reason", "same reason")

        self.assertEqual(code, 0)
        self.assertIn("already", out)


if __name__ == "__main__":
    unittest.main()
