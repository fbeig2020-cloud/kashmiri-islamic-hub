"""Tests for scripts/performance.py, the monitor/list/waiting/review/flagged
command-line tool."""

import contextlib
import importlib.util
import io
import json
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT_PATH = REPO_ROOT / "scripts" / "performance.py"

_spec = importlib.util.spec_from_file_location("performance_cli", SCRIPT_PATH)
performance_cli = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(performance_cli)


class PerformanceCliTestCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data_dir = Path(tmp.name) / "data"
        self.data_dir.mkdir(parents=True)
        (self.data_dir / "content_managers.json").write_text(
            '{"content_managers": ["Aisha Manager"]}', encoding="utf-8")

        self.data_file = self.data_dir / "performance.json"
        self.data_file.write_text(json.dumps({
            "is_sample": True,
            "records": [
                {"video_title": "Good Video", "views": 1000, "likes": 100, "comments": 10, "previous_views": 800},
                {"video_title": "Bad Video", "views": 500, "likes": 800, "comments": 5, "previous_views": 500},
            ],
        }), encoding="utf-8")

    def run_cli(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = performance_cli.main(argv)
        return code, out.getvalue(), err.getvalue()

    def monitor(self):
        return self.run_cli(["--data-dir", str(self.data_dir), "monitor", str(self.data_file)])

    def _first_key(self, monitor_output: str) -> str:
        for line in monitor_output.splitlines():
            line = line.strip()
            if line.startswith("key:"):
                return line.split("key:", 1)[1].split("[")[0].strip()
        self.fail(f"no 'key:' line found in: {monitor_output!r}")

    def test_monitor_logs_and_labels_sample_data(self):
        code, out, err = self.monitor()
        self.assertEqual(code, 0, err)
        self.assertIn("SAMPLE data", out)
        self.assertIn("Monitored 2 row(s).", out)
        self.assertIn("needs_review", out)
        self.assertIn("suspect", out)
        self.assertIn("bigger than views", out)

    def test_monitor_defaults_to_practice_ai_comment_for_every_row(self):
        code, out, err = self.monitor()
        self.assertEqual(code, 0, err)
        self.assertEqual(out.count("AI comment [PRACTICE]:"), 2)  # every row, not just suspect ones
        self.assertNotIn("GEMINI", out)

    def test_monitor_real_refuses_non_sample_data_per_row_but_keeps_numbers(self):
        non_sample_file = self.data_dir / "real_performance.json"
        non_sample_file.write_text(json.dumps({
            "is_sample": False,
            "records": [
                {"video_title": "Real Video", "views": 100, "likes": 10, "comments": 1},
            ],
        }), encoding="utf-8")

        code, out, err = self.run_cli(
            ["--data-dir", str(self.data_dir), "monitor", str(non_sample_file), "--real"])

        self.assertEqual(code, 0, err)
        self.assertIn("Monitored 1 row(s).", out)  # numbers are still logged
        self.assertIn("AI comment [GEMINI]: failed", out)  # but no AI comment
        self.assertIn("refusing to send data to Gemini", out)

    def test_monitor_twice_does_not_duplicate_the_log(self):
        self.monitor()
        self.monitor()

        code, out, err = self.run_cli(["--data-dir", str(self.data_dir), "list"])
        self.assertEqual(code, 0, err)
        self.assertEqual(out.count("key:"), 2)  # still just the two rows

    def test_list_shows_the_logged_ai_comment_too(self):
        self.monitor()

        code, out, err = self.run_cli(["--data-dir", str(self.data_dir), "list"])

        self.assertEqual(code, 0, err)
        self.assertEqual(out.count("AI comment [PRACTICE]:"), 2)

    def test_list_with_nothing_logged_says_so(self):
        code, out, err = self.run_cli(["--data-dir", str(self.data_dir), "list"])
        self.assertEqual(code, 0, err)
        self.assertIn("No video performance rows have been logged yet.", out)

    def test_missing_data_file_shows_simple_error_not_a_traceback(self):
        code, out, err = self.run_cli(
            ["--data-dir", str(self.data_dir), "monitor", str(self.data_dir / "nope.json")])
        self.assertEqual(code, 1)
        self.assertIn("Refused:", err)
        self.assertNotIn("Traceback", err)

    def test_waiting_lists_both_rows_before_any_review(self):
        self.monitor()

        code, out, err = self.run_cli(["--data-dir", str(self.data_dir), "waiting"])

        self.assertEqual(code, 0, err)
        self.assertEqual(out.count("key:"), 2)

    def test_review_records_decision_and_then_row_is_not_waiting(self):
        _, monitor_out, _ = self.monitor()
        key = self._first_key(monitor_out)

        code, out, err = self.run_cli([
            "--data-dir", str(self.data_dir), "review", key,
            "--reviewer", "Aisha Manager", "--decision", "correct",
        ])
        self.assertEqual(code, 0, err)
        self.assertIn("Review recorded.", out)

        code, out, err = self.run_cli(["--data-dir", str(self.data_dir), "waiting"])
        self.assertEqual(code, 0, err)
        self.assertEqual(out.count("key:"), 1)

    def test_review_needs_correction_without_note_is_refused_with_simple_message(self):
        _, monitor_out, _ = self.monitor()
        key = self._first_key(monitor_out)

        code, out, err = self.run_cli([
            "--data-dir", str(self.data_dir), "review", key,
            "--reviewer", "Aisha Manager", "--decision", "needs_correction",
        ])

        self.assertEqual(code, 1)
        self.assertIn("Refused:", err)
        self.assertNotIn("Traceback", err)

    def test_review_by_non_manager_is_refused(self):
        _, monitor_out, _ = self.monitor()
        key = self._first_key(monitor_out)

        code, out, err = self.run_cli([
            "--data-dir", str(self.data_dir), "review", key,
            "--reviewer", "Random Person", "--decision", "correct",
        ])

        self.assertEqual(code, 1)
        self.assertIn("Refused:", err)

    def test_flagged_shows_rows_marked_needs_correction_with_note(self):
        _, monitor_out, _ = self.monitor()
        key = self._first_key(monitor_out)

        self.run_cli([
            "--data-dir", str(self.data_dir), "review", key,
            "--reviewer", "Aisha Manager", "--decision", "needs_correction",
            "--note", "the real numbers are different",
        ])

        code, out, err = self.run_cli(["--data-dir", str(self.data_dir), "flagged"])

        self.assertEqual(code, 0, err)
        self.assertIn("the real numbers are different", out)
        self.assertIn("Aisha Manager", out)

    def test_flagged_with_nothing_flagged_says_so(self):
        code, out, err = self.run_cli(["--data-dir", str(self.data_dir), "flagged"])
        self.assertEqual(code, 0, err)
        self.assertIn("No rows are flagged for correction.", out)


if __name__ == "__main__":
    unittest.main()
