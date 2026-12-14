"""Tests for scripts/youtube.py, the show/approve/reject/upload/status/
resolve command-line tool."""

import contextlib
import importlib.util
import io
import json
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT_PATH = REPO_ROOT / "scripts" / "youtube.py"

_spec = importlib.util.spec_from_file_location("youtube_cli", SCRIPT_PATH)
youtube_cli = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(youtube_cli)


class YoutubeCliTestCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data_dir = Path(tmp.name) / "data"
        self.data_dir.mkdir(parents=True)
        (self.data_dir / "content_managers.json").write_text(
            '{"content_managers": ["Aisha Manager"]}', encoding="utf-8")

        self.video = self._write(self.data_dir / "vid.mp4", b"video bytes")
        self.thumb = self._write(self.data_dir / "vid.png", b"thumb bytes")
        self.srt = self._write(self.data_dir / "vid.srt", "1\n00:00:00,000 --> 00:00:01,000\nHi\n")

    def _write(self, path, content):
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content, encoding="utf-8")
        return path

    def _request_args(self):
        """The video_id and --video/--thumbnail/--subtitle/--title tokens
        that come AFTER the subcommand name; --data-dir is global and
        must come before it (argparse subparser rules)."""
        return [
            "vid-1", "--video", str(self.video), "--thumbnail", str(self.thumb),
            "--subtitle", str(self.srt), "--title", "A Title",
        ]

    def args_for(self, command, *extra):
        return ["--data-dir", str(self.data_dir), command, *self._request_args(), *extra]

    def run_cli(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = youtube_cli.main(argv)
        return code, out.getvalue(), err.getvalue()

    def approve(self, reviewer="Aisha Manager"):
        code, out, err = self.run_cli(self.args_for("show"))  # sanity: show works first
        self.assertEqual(code, 0)
        code, out, err = self.run_cli(self.args_for("approve", "--reviewer", reviewer))
        return code, out, err


class ShowCommandTests(YoutubeCliTestCase):
    def test_show_reports_paths_and_fields(self):
        code, out, err = self.run_cli(self.args_for("show"))

        self.assertEqual(code, 0)
        self.assertIn("A Title", out)
        self.assertIn("(OK)", out)
        self.assertIn("private", out)
        self.assertIn("Approved right now", out)
        self.assertIn("no", out)  # not approved yet

    def test_show_flags_a_missing_file(self):
        argv = ["--data-dir", str(self.data_dir), "show", "vid-1",
                "--video", str(self.data_dir / "missing.mp4"),
                "--thumbnail", str(self.thumb), "--subtitle", str(self.srt),
                "--title", "A Title"]

        code, out, err = self.run_cli(argv)

        self.assertEqual(code, 0)
        self.assertIn("(MISSING)", out)


class ApproveRejectCommandTests(YoutubeCliTestCase):
    def test_approve_by_a_manager_then_show_says_approved(self):
        code, out, err = self.approve()
        self.assertEqual(code, 0)
        self.assertIn("Approved", out)

        code, out, err = self.run_cli(self.args_for("show"))
        self.assertIn("YES", out)

    def test_approve_by_a_non_manager_is_refused(self):
        code, out, err = self.approve(reviewer="Random Person")

        self.assertEqual(code, 1)
        self.assertIn("Refused", err)
        self.assertNotIn("Traceback", err)

    def test_reject_is_recorded(self):
        code, out, err = self.run_cli(
            self.args_for("reject", "--reviewer", "Aisha Manager"))

        self.assertEqual(code, 0)
        self.assertIn("Rejected", out)


class UploadCommandTests(YoutubeCliTestCase):
    def test_upload_without_approval_is_refused_but_still_says_practice(self):
        code, out, err = self.run_cli(self.args_for("upload"))

        self.assertEqual(code, 1)
        self.assertIn("PRACTICE", out)
        self.assertIn("Refused", err)
        self.assertNotIn("Traceback", err)

    def test_approved_upload_succeeds_in_practice_and_attaches_parts(self):
        self.approve()

        code, out, err = self.run_cli(self.args_for("upload"))

        self.assertEqual(code, 0)
        self.assertIn("PRACTICE - nothing was sent to YouTube.", out)
        self.assertIn("Video 'uploaded' (practice)", out)
        self.assertIn("Thumbnail 'attached' (practice)", out)
        self.assertIn("Subtitles 'attached' (practice)", out)

    def test_practice_upload_never_touches_the_real_upload_log(self):
        self.approve()
        self.run_cli(self.args_for("upload"))

        practice_log = self.data_dir / "youtube_practice" / "upload_log.jsonl"
        real_log = self.data_dir / "youtube_upload_log.jsonl"
        self.assertTrue(practice_log.exists())
        self.assertFalse(real_log.exists())

    def test_uploading_the_same_video_twice_is_refused_on_the_second_try(self):
        self.approve()
        self.run_cli(self.args_for("upload"))

        code, out, err = self.run_cli(self.args_for("upload"))

        self.assertEqual(code, 1)
        self.assertIn("Refused", err)


class StatusCommandTests(YoutubeCliTestCase):
    def test_status_with_nothing_recorded_yet(self):
        code, out, err = self.run_cli(["--data-dir", str(self.data_dir), "status"])

        self.assertEqual(code, 0)
        self.assertIn("PRACTICE", out)
        self.assertIn("No practice upload attempts recorded yet.", out)

    def test_status_shows_entries_after_an_upload(self):
        self.approve()
        self.run_cli(self.args_for("upload"))

        code, out, err = self.run_cli(["--data-dir", str(self.data_dir), "status"])

        self.assertEqual(code, 0)
        self.assertIn("video attempt 1: SUCCEEDED", out)
        self.assertIn("thumbnail attempt 1: SUCCEEDED", out)
        self.assertIn("subtitles attempt 1: SUCCEEDED", out)

    def test_status_can_be_filtered_to_one_video(self):
        self.approve()
        self.run_cli(self.args_for("upload"))

        code, out, err = self.run_cli(
            ["--data-dir", str(self.data_dir), "status", "--video", str(self.video)])

        self.assertEqual(code, 0)
        self.assertIn("SUCCEEDED", out)


class ResolveCommandTests(YoutubeCliTestCase):
    def _leave_unresolved(self):
        from src.youtube.fingerprint import hash_file
        from src.youtube.upload_log import STARTED, UploadLog, UploadLogEntry

        video_hash = hash_file(self.video)
        log = UploadLog(self.data_dir / "youtube_practice" / "upload_log.jsonl")
        log.append(UploadLogEntry(video_hash=video_hash, kind="video", attempt=1, status=STARTED))
        return video_hash

    def test_upload_blocked_until_resolved(self):
        self.approve()
        self._leave_unresolved()

        code, out, err = self.run_cli(self.args_for("upload"))

        self.assertEqual(code, 1)
        self.assertIn("Refused", err)

    def test_resolve_not_on_youtube_unblocks_a_fresh_upload(self):
        self.approve()
        self._leave_unresolved()

        code, out, err = self.run_cli([
            "--data-dir", str(self.data_dir), "resolve", "--video", str(self.video),
            "--resolution", "not_on_youtube", "--reviewer", "Aisha Manager",
        ])
        self.assertEqual(code, 0)
        self.assertIn("PRACTICE", out)

        code, out, err = self.run_cli(self.args_for("upload"))
        self.assertEqual(code, 0)

    def test_resolve_on_youtube_blocks_upload_forever(self):
        self.approve()
        self._leave_unresolved()

        code, out, err = self.run_cli([
            "--data-dir", str(self.data_dir), "resolve", "--video", str(self.video),
            "--resolution", "on_youtube", "--reviewer", "Aisha Manager",
            "--youtube-video-id", "yt-found-by-hand",
        ])
        self.assertEqual(code, 0)

        code, out, err = self.run_cli(self.args_for("upload"))
        self.assertEqual(code, 1)
        self.assertIn("Refused", err)

    def test_resolve_refuses_a_non_manager(self):
        self._leave_unresolved()

        code, out, err = self.run_cli([
            "--data-dir", str(self.data_dir), "resolve", "--video", str(self.video),
            "--resolution", "not_on_youtube", "--reviewer", "Random Person",
        ])

        self.assertEqual(code, 1)
        self.assertIn("Refused", err)

    def test_resolve_on_youtube_without_an_id_is_refused(self):
        self._leave_unresolved()

        code, out, err = self.run_cli([
            "--data-dir", str(self.data_dir), "resolve", "--video", str(self.video),
            "--resolution", "on_youtube", "--reviewer", "Aisha Manager",
        ])

        self.assertEqual(code, 1)
        self.assertIn("Refused", err)


class ArgumentErrorTests(YoutubeCliTestCase):
    def test_missing_required_argument_exits_with_code_2(self):
        with self.assertRaises(SystemExit) as caught:
            self.run_cli(["approve", "vid-1", "--video", str(self.video)])
        self.assertEqual(caught.exception.code, 2)

    def test_unknown_command_exits_with_code_2(self):
        with self.assertRaises(SystemExit) as caught:
            self.run_cli(["not-a-real-command"])
        self.assertEqual(caught.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
