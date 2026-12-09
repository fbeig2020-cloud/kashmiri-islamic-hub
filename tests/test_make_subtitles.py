import importlib
import io
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

make_subtitles = importlib.import_module("make_subtitles")


class MakeSubtitlesTest(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.base = Path(self._dir.name)
        self.data_dir = self.base / "data"

        self.audio_path = self.base / "audio.wav"
        self.audio_path.write_bytes(b"")
        self.script_path = self.base / "script.txt"
        self.script_path.write_text("First sentence.\nSecond sentence.\n", encoding="utf-8")

    def run_main(self, *extra_args):
        argv = [str(self.audio_path), str(self.script_path), "video-1", "--data-dir", str(self.data_dir)]
        argv.extend(extra_args)
        out, err = io.StringIO(), io.StringIO()
        with patch.object(make_subtitles, "find_speech_segments", return_value=((0.0, 2.0), (2.5, 4.0))):
            with redirect_stdout(out), redirect_stderr(err):
                code = make_subtitles.main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_normal_run_prints_counts_lines_and_srt_path_and_exits_zero(self):
        code, out, err = self.run_main()

        self.assertEqual(code, 0)
        self.assertIn("Found 2 line(s)", out)
        self.assertIn("No timing warning", out)
        self.assertIn("First sentence.", out)
        self.assertIn("Second sentence.", out)
        self.assertIn("Draft SRT file:", out)
        self.assertEqual(err, "")

    def test_bad_video_id_prints_short_error_and_exits_one(self):
        argv = [str(self.audio_path), str(self.script_path), "bad id!", "--data-dir", str(self.data_dir)]
        out, err = io.StringIO(), io.StringIO()
        with patch.object(make_subtitles, "find_speech_segments", return_value=((0.0, 2.0),)):
            with redirect_stdout(out), redirect_stderr(err):
                code = make_subtitles.main(argv)

        self.assertEqual(code, 1)
        self.assertIn("Error:", err.getvalue())
        self.assertNotIn("Traceback", err.getvalue())

    def test_missing_script_prints_short_error_and_exits_one(self):
        missing = self.base / "no_such_script.txt"
        argv = [str(self.audio_path), str(missing), "video-1", "--data-dir", str(self.data_dir)]
        out, err = io.StringIO(), io.StringIO()
        with patch.object(make_subtitles, "find_speech_segments", return_value=((0.0, 2.0),)):
            with redirect_stdout(out), redirect_stderr(err):
                code = make_subtitles.main(argv)

        self.assertEqual(code, 1)
        self.assertIn("Error:", err.getvalue())
        self.assertNotIn("Traceback", err.getvalue())

    def test_arabic_and_kashmiri_text_does_not_crash(self):
        self.script_path.write_text("بسم الله الرحمن الرحيم\nSecond line.\n", encoding="utf-8")

        code, out, err = self.run_main()

        self.assertEqual(code, 0)
        self.assertIn("بسم الله الرحمن الرحيم", out)

    def test_wrong_number_of_arguments_exits_two(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            with self.assertRaises(SystemExit) as ctx:
                make_subtitles.main([str(self.audio_path)])

        self.assertEqual(ctx.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
