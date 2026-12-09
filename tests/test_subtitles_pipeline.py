import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.subtitles.log import SubtitleLog, SubtitleSaveError
from src.subtitles.model import SubtitleLineStatus
from src.subtitles.pauses import PauseDetectionError
from src.subtitles.pipeline import (
    InvalidVideoIdError,
    SubtitlePipelineError,
    rewrite_srt,
    run_subtitle_pipeline,
)


def fake_pauses(*pairs):
    def finder(audio_path):
        return tuple(pairs)
    return finder


class SubtitlePipelineTest(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.base = Path(self._dir.name)
        self.log = SubtitleLog(path=self.base / "subtitles.jsonl")
        self.srt_dir = self.base / "out"

        self.audio_path = self.base / "audio.wav"
        self.audio_path.write_bytes(b"")
        self.script_path = self.base / "script.txt"
        self.script_path.write_text("First sentence.\nSecond sentence.\n", encoding="utf-8")

    def run_pipeline(self, pauses=((0.0, 2.0), (2.5, 4.0)), **kwargs):
        return run_subtitle_pipeline(
            str(self.audio_path), str(self.script_path), "video-1", self.log,
            find_pauses=fake_pauses(*pauses), srt_dir=self.srt_dir, **kwargs,
        )

    def test_normal_run_logs_draft_then_reviewed_then_writes_srt(self):
        result = self.run_pipeline()

        entries = self.log.read()
        self.assertEqual(len(entries), 2)
        self.assertEqual(entries[0]["lines"][0]["status"], SubtitleLineStatus.DRAFT.value)
        self.assertNotEqual(entries[1]["lines"][0]["status"], SubtitleLineStatus.DRAFT.value)

        self.assertTrue(result.srt_path.is_file())
        srt_text = result.srt_path.read_text(encoding="utf-8")
        self.assertIn("First sentence.", srt_text)
        self.assertIn("00:00:00,000 --> 00:00:02,000", srt_text)
        self.assertTrue(result.logged)
        self.assertIn("DRAFT", result.srt_path.name)

    def test_running_the_same_input_twice_adds_nothing_to_the_log(self):
        self.run_pipeline()
        before = len(self.log.read())

        result = self.run_pipeline()

        self.assertEqual(len(self.log.read()), before)
        self.assertFalse(result.logged)
        self.assertTrue(result.srt_path.is_file())

    def test_mismatch_warning_is_reported_and_reported_again_on_rerun(self):
        result1 = self.run_pipeline(pauses=((0.0, 2.0),))
        self.assertIsNotNone(result1.warning)
        self.assertIn("2 sentences but 1 spoken part", result1.warning)

        result2 = self.run_pipeline(pauses=((0.0, 2.0),))
        self.assertIsNotNone(result2.warning)
        self.assertIn("2 sentences but 1 spoken part", result2.warning)

    def test_pause_finder_failure_logs_and_writes_nothing(self):
        def broken_finder(audio_path):
            raise PauseDetectionError("ffmpeg exploded")

        with self.assertRaises(SubtitlePipelineError):
            run_subtitle_pipeline(
                str(self.audio_path), str(self.script_path), "video-1", self.log,
                find_pauses=broken_finder, srt_dir=self.srt_dir,
            )

        self.assertEqual(self.log.read(), [])
        self.assertFalse((self.srt_dir / "video-1.DRAFT.srt").exists())

    def test_draft_log_failure_stops_before_review_and_writes_no_srt(self):
        with patch.object(SubtitleLog, "append_set", side_effect=SubtitleSaveError("disk full")):
            with self.assertRaises(SubtitlePipelineError):
                self.run_pipeline()

        self.assertEqual(self.log.read(), [])
        self.assertFalse((self.srt_dir / "video-1.DRAFT.srt").exists())

    def test_reviewed_log_failure_keeps_draft_but_writes_no_srt(self):
        real_append_set = SubtitleLog.append_set
        calls = {"n": 0}

        def flaky_append_set(self, *args, **kwargs):
            calls["n"] += 1
            if calls["n"] == 2:
                raise SubtitleSaveError("disk full")
            return real_append_set(self, *args, **kwargs)

        with patch.object(SubtitleLog, "append_set", flaky_append_set):
            with self.assertRaises(SubtitlePipelineError):
                self.run_pipeline()

        entries = self.log.read()
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["lines"][0]["status"], SubtitleLineStatus.DRAFT.value)
        self.assertFalse((self.srt_dir / "video-1.DRAFT.srt").exists())

    def test_resumes_after_a_run_that_only_logged_the_draft(self):
        real_append_set = SubtitleLog.append_set
        calls = {"n": 0}

        def flaky_append_set(self, *args, **kwargs):
            calls["n"] += 1
            if calls["n"] == 2:
                raise SubtitleSaveError("disk full")
            return real_append_set(self, *args, **kwargs)

        with patch.object(SubtitleLog, "append_set", flaky_append_set):
            with self.assertRaises(SubtitlePipelineError):
                self.run_pipeline()

        result = self.run_pipeline()

        entries = self.log.read()
        self.assertEqual(len(entries), 2)
        self.assertNotEqual(entries[1]["lines"][0]["status"], SubtitleLineStatus.DRAFT.value)
        self.assertTrue(result.logged)
        self.assertTrue(result.srt_path.is_file())

    def test_invalid_video_id_is_rejected_before_anything_is_logged(self):
        with self.assertRaises(InvalidVideoIdError):
            run_subtitle_pipeline(
                str(self.audio_path), str(self.script_path), "video/1 bad!", self.log,
                find_pauses=fake_pauses((0.0, 2.0), (2.5, 4.0)), srt_dir=self.srt_dir,
            )

        self.assertEqual(self.log.read(), [])
        self.assertFalse(self.srt_dir.exists())

    def test_valid_video_ids_with_dash_and_underscore_are_accepted(self):
        result = run_subtitle_pipeline(
            str(self.audio_path), str(self.script_path), "video-1_ok", self.log,
            find_pauses=fake_pauses((0.0, 2.0), (2.5, 4.0)), srt_dir=self.srt_dir,
        )

        self.assertTrue(result.srt_path.is_file())
        self.assertIn("video-1_ok", result.srt_path.name)

    def test_audio_and_script_files_are_never_opened_for_writing(self):
        self.run_pipeline()

        self.assertEqual(self.audio_path.read_bytes(), b"")
        self.assertEqual(
            self.script_path.read_text(encoding="utf-8"), "First sentence.\nSecond sentence.\n")

    def test_rerun_after_human_review_with_same_input_changes_nothing_and_errors_not(self):
        self.run_pipeline()
        lines = self.log.latest("video-1")
        a_line = lines[0]
        self.log.approve_line("video-1", a_line["id"], a_line["text"], a_line["start"], a_line["end"], "Aisha")
        before = self.log.read()

        result = self.run_pipeline()

        self.assertEqual(self.log.read(), before)
        self.assertFalse(result.logged)
        approved = next(l for l in self.log.latest("video-1") if l["id"] == a_line["id"])
        self.assertEqual(approved["status"], "approved")

    def test_rerun_after_human_review_with_different_input_is_refused(self):
        self.run_pipeline()
        lines = self.log.latest("video-1")
        a_line = lines[0]
        self.log.approve_line("video-1", a_line["id"], a_line["text"], a_line["start"], a_line["end"], "Aisha")

        with self.assertRaises(SubtitlePipelineError):
            self.run_pipeline(pauses=((0.0, 1.0), (1.5, 4.0)))  # different timings now

        # The approval must still be intact.
        still_approved = next(l for l in self.log.latest("video-1") if l["id"] == a_line["id"])
        self.assertEqual(still_approved["status"], "approved")

    def test_rewrite_srt_reflects_human_corrections(self):
        self.run_pipeline()
        lines = self.log.latest("video-1")
        a_line = lines[0]
        self.log.correct_line(
            "video-1", a_line["id"], a_line["text"], a_line["start"], a_line["end"],
            "A corrected first sentence.", a_line["start"], a_line["end"], "Aisha", "typo",
        )

        path = rewrite_srt("video-1", self.log, srt_dir=self.srt_dir)

        self.assertIn("A corrected first sentence.", path.read_text(encoding="utf-8"))

    def test_rewrite_srt_returns_none_when_nothing_logged(self):
        self.assertIsNone(rewrite_srt("no-such-video", self.log, srt_dir=self.srt_dir))

    def test_failed_srt_write_leaves_no_partial_file(self):
        target = self.srt_dir / "video-1.DRAFT.srt"
        with patch("src.subtitles.pipeline.os.replace", side_effect=OSError("disk full")):
            with self.assertRaises(SubtitlePipelineError):
                self.run_pipeline()

        self.assertFalse(target.exists())
        self.assertFalse(target.with_name(target.name + ".tmp").exists())


if __name__ == "__main__":
    unittest.main()
