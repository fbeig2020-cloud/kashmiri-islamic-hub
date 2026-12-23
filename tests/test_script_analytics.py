"""Tests for scripts/analytics.py, the analyze/list/review/flagged
command-line tool."""

import contextlib
import importlib.util
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT_PATH = REPO_ROOT / "scripts" / "analytics.py"

_spec = importlib.util.spec_from_file_location("analytics_cli", SCRIPT_PATH)
analytics_cli = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(analytics_cli)


class AnalyticsCliTestCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data_dir = Path(tmp.name) / "data"
        self.data_dir.mkdir(parents=True)
        (self.data_dir / "content_managers.json").write_text(
            '{"content_managers": ["Aisha Manager"]}', encoding="utf-8")

        self.data_file = self.data_dir / "audience.json"
        self.data_file.write_text(json.dumps([
            {
                "video_title": "The Five Pillars Explained",
                "topic": "pillars_of_islam",
                "views": 1200,
                "likes": 150,
                "comments": ["great video"],
            },
            {
                "video_title": "Kashmiri Du'a for Travel",
                "topic": "dua",
                "views": 430,
                "likes": 60,
                "comments": ["helped me"],
            },
        ]), encoding="utf-8")

    def run_cli(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = analytics_cli.main(argv)
        return code, out.getvalue(), err.getvalue()

    def analyze(self, sample=True):
        argv = ["--data-dir", str(self.data_dir), "analyze", str(self.data_file)]
        if sample:
            argv.append("--sample")
        return self.run_cli(argv)

    def _first_key(self, analyze_output: str) -> str:
        for line in analyze_output.splitlines():
            line = line.strip()
            if line.startswith("key:"):
                return line.split("key:", 1)[1].strip()
        self.fail(f"no 'key:' line found in: {analyze_output!r}")

    def test_analyze_labels_practice_and_sample(self):
        code, out, err = self.analyze(sample=True)
        self.assertEqual(code, 0, err)
        self.assertIn("PRACTICE analyzer", out)
        self.assertIn("SAMPLE data", out)
        self.assertIn("pillars_of_islam", out)

    def test_analyze_without_sample_flag_has_no_sample_label(self):
        code, out, err = self.analyze(sample=False)
        self.assertEqual(code, 0, err)
        self.assertIn("PRACTICE analyzer", out)
        self.assertNotIn("SAMPLE data", out)

    def test_file_marked_is_sample_shows_label_even_without_flag(self):
        wrapped_file = self.data_dir / "audience_wrapped.json"
        wrapped_file.write_text(json.dumps({
            "is_sample": True,
            "records": [
                {
                    "video_title": "The Five Pillars Explained",
                    "topic": "pillars_of_islam",
                    "views": 1200,
                    "likes": 150,
                    "comments": ["great video"],
                },
            ],
        }), encoding="utf-8")

        # no --sample flag at all: the file itself says it is sample data
        argv = ["--data-dir", str(self.data_dir), "analyze", str(wrapped_file)]
        code, out, err = self.run_cli(argv)

        self.assertEqual(code, 0, err)
        self.assertIn("SAMPLE data", out)

    def test_analyze_shows_insight_key(self):
        code, out, err = self.analyze()
        self.assertEqual(code, 0, err)
        key = self._first_key(out)
        self.assertTrue(key)

    def test_analyze_missing_data_file_gives_clear_error(self):
        argv = ["--data-dir", str(self.data_dir), "analyze", str(self.data_dir / "nope.json")]
        code, out, err = self.run_cli(argv)
        self.assertEqual(code, 1)
        self.assertIn("Refused:", err)
        self.assertNotIn("Traceback", err)

    def test_list_shows_insight_awaiting_review(self):
        self.analyze()
        code, out, err = self.run_cli(["--data-dir", str(self.data_dir), "list"])
        self.assertEqual(code, 0, err)
        self.assertIn("pillars_of_islam", out)

    def test_list_is_empty_after_review(self):
        _, out, _ = self.analyze()
        key = self._first_key(out)
        self.run_cli(["--data-dir", str(self.data_dir), "review", key,
                      "--reviewer", "Aisha Manager", "--decision", "correct"])

        code, out, err = self.run_cli(["--data-dir", str(self.data_dir), "list"])
        self.assertEqual(code, 0, err)
        self.assertIn("No insights are waiting", out)

    def test_review_by_non_manager_is_refused(self):
        _, out, _ = self.analyze()
        key = self._first_key(out)

        code, out, err = self.run_cli(
            ["--data-dir", str(self.data_dir), "review", key,
             "--reviewer", "Not A Manager", "--decision", "correct"])
        self.assertEqual(code, 1)
        self.assertIn("Refused:", err)

    def test_review_needs_correction_without_note_is_refused(self):
        _, out, _ = self.analyze()
        key = self._first_key(out)

        code, out, err = self.run_cli(
            ["--data-dir", str(self.data_dir), "review", key,
             "--reviewer", "Aisha Manager", "--decision", "needs_correction"])
        self.assertEqual(code, 1)
        self.assertIn("Refused:", err)

    def test_review_unknown_key_is_refused(self):
        code, out, err = self.run_cli(
            ["--data-dir", str(self.data_dir), "review", "not-a-real-key",
             "--reviewer", "Aisha Manager", "--decision", "correct"])
        self.assertEqual(code, 1)
        self.assertIn("Refused:", err)

    def test_flagged_shows_needs_correction_with_note(self):
        _, out, _ = self.analyze()
        key = self._first_key(out)
        self.run_cli(
            ["--data-dir", str(self.data_dir), "review", key,
             "--reviewer", "Aisha Manager", "--decision", "needs_correction",
             "--note", "topic is wrong"])

        code, out, err = self.run_cli(["--data-dir", str(self.data_dir), "flagged"])
        self.assertEqual(code, 0, err)
        self.assertIn("topic is wrong", out)
        self.assertIn("Aisha Manager", out)

    def test_flagged_is_empty_when_nothing_flagged(self):
        code, out, err = self.run_cli(["--data-dir", str(self.data_dir), "flagged"])
        self.assertEqual(code, 0, err)
        self.assertIn("No insights are flagged", out)

    def test_real_flag_uses_gemini_and_labels_it(self):
        good_reply = json.dumps([
            {
                "statement": "Pillars of Islam content is most popular",
                "topic": "pillars_of_islam",
                "support": ["The Five Pillars Explained", "1200 total views"],
            }
        ])

        class FakeClient:
            model = "gemini-3.5-flash-lite"

            def generate_text(self, prompt):
                return good_reply

        real_cls = analytics_cli.GeminiAnalyzer

        def fake_gemini_analyzer(is_sample, insight_log=None):
            return real_cls(is_sample=is_sample, insight_log=insight_log, client=FakeClient())

        with patch.object(analytics_cli, "GeminiAnalyzer", fake_gemini_analyzer):
            argv = ["--data-dir", str(self.data_dir), "analyze", str(self.data_file),
                    "--sample", "--real"]
            code, out, err = self.run_cli(argv)

        self.assertEqual(code, 0, err)
        self.assertIn("GEMINI", out)
        self.assertIn("SAMPLE data", out)
        self.assertIn("pillars_of_islam", out)

    def test_real_flag_refuses_non_sample_data(self):
        class FakeClient:
            model = "gemini-3.5-flash-lite"

            def generate_text(self, prompt):
                raise AssertionError("Gemini must not be called when the data is not SAMPLE")

        real_cls = analytics_cli.GeminiAnalyzer

        def fake_gemini_analyzer(is_sample, insight_log=None):
            return real_cls(is_sample=is_sample, insight_log=insight_log, client=FakeClient())

        with patch.object(analytics_cli, "GeminiAnalyzer", fake_gemini_analyzer):
            argv = ["--data-dir", str(self.data_dir), "analyze", str(self.data_file), "--real"]
            code, out, err = self.run_cli(argv)

        self.assertEqual(code, 1)
        self.assertIn("Refused:", err)

    def test_missing_content_manager_list_gives_clear_error(self):
        (self.data_dir / "content_managers.json").unlink()
        _, out, _ = self.analyze()
        key = self._first_key(out)

        code, out, err = self.run_cli(
            ["--data-dir", str(self.data_dir), "review", key,
             "--reviewer", "Aisha Manager", "--decision", "correct"])
        self.assertEqual(code, 1)
        self.assertIn("Error:", err)
        self.assertNotIn("Traceback", err)


if __name__ == "__main__":
    unittest.main()
