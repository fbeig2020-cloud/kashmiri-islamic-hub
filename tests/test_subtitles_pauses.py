import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.subtitles.pauses import (
    AudioFileNotFoundError,
    BadAudioFileError,
    DurationNotFoundError,
    FFmpegNotFoundError,
    FFmpegTimeoutError,
    NoSpeechFoundError,
    find_speech_segments,
)

DURATION = "  Duration: 00:00:10.00, start: 0.000000, bitrate: 128 kb/s\n"


def ffmpeg_output(*lines: str, duration: str = DURATION) -> str:
    return duration + "\n".join(lines)


def completed(stderr: str, returncode: int = 0) -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess(args=["ffmpeg"], returncode=returncode, stdout="", stderr=stderr)


class SubtitlePausesTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
        self._tmp.close()
        self.audio_path = self._tmp.name
        self.addCleanup(lambda: Path(self.audio_path).unlink(missing_ok=True))

    def run_with(self, stderr: str, returncode: int = 0, **kwargs):
        with patch("src.subtitles.pauses.subprocess.run", return_value=completed(stderr, returncode)) as mock_run:
            result = find_speech_segments(self.audio_path, **kwargs)
            return result, mock_run

    def test_missing_file_is_rejected_before_running_ffmpeg(self):
        with patch("src.subtitles.pauses.subprocess.run") as mock_run:
            with self.assertRaises(AudioFileNotFoundError):
                find_speech_segments("/no/such/file.wav")
            mock_run.assert_not_called()

    def test_silence_in_the_middle_gives_two_speech_segments(self):
        output = ffmpeg_output(
            "[silencedetect] silence_start: 3.0",
            "[silencedetect] silence_end: 5.0 | silence_duration: 2.0",
        )
        segments, _ = self.run_with(output)

        self.assertEqual(segments, ((0.0, 3.0), (5.0, 10.0)))

    def test_silence_at_the_start_is_handled(self):
        output = ffmpeg_output(
            "[silencedetect] silence_start: 0.0",
            "[silencedetect] silence_end: 2.0 | silence_duration: 2.0",
        )
        segments, _ = self.run_with(output)

        self.assertEqual(segments, ((2.0, 10.0),))

    def test_silence_at_the_end_is_handled(self):
        output = ffmpeg_output(
            "[silencedetect] silence_start: 8.0",
            "[silencedetect] silence_end: 10.0 | silence_duration: 2.0",
        )
        segments, _ = self.run_with(output)

        self.assertEqual(segments, ((0.0, 8.0),))

    def test_no_silence_at_all_gives_one_whole_segment(self):
        segments, _ = self.run_with(ffmpeg_output())

        self.assertEqual(segments, ((0.0, 10.0),))

    def test_all_silence_raises_no_speech_found(self):
        output = ffmpeg_output(
            "[silencedetect] silence_start: 0.0",
            "[silencedetect] silence_end: 10.0 | silence_duration: 10.0",
        )
        with self.assertRaises(NoSpeechFoundError):
            self.run_with(output)

    def test_silence_start_with_no_matching_end_runs_to_the_end_of_file(self):
        output = ffmpeg_output("[silencedetect] silence_start: 6.0")
        segments, _ = self.run_with(output)

        self.assertEqual(segments, ((0.0, 6.0),))

    def test_slightly_negative_silence_start_is_treated_as_zero(self):
        output = ffmpeg_output(
            "[silencedetect] silence_start: -0.002",
            "[silencedetect] silence_end: 2.0 | silence_duration: 2.0",
        )
        segments, _ = self.run_with(output)

        self.assertEqual(segments, ((2.0, 10.0),))

    def test_very_short_sound_between_pauses_is_ignored(self):
        output = ffmpeg_output(
            "[silencedetect] silence_start: 2.0",
            "[silencedetect] silence_end: 2.1 | silence_duration: 0.1",
            "[silencedetect] silence_start: 2.15",
            "[silencedetect] silence_end: 6.0 | silence_duration: 3.85",
        )
        segments, _ = self.run_with(output, min_speech=0.2)

        self.assertEqual(segments, ((0.0, 2.0), (6.0, 10.0)))

    def test_missing_duration_raises_a_clear_error(self):
        with patch(
            "src.subtitles.pauses.subprocess.run",
            return_value=completed("[silencedetect] silence_start: 1.0"),
        ):
            with self.assertRaises(DurationNotFoundError):
                find_speech_segments(self.audio_path)

    def test_nonzero_exit_is_a_bad_audio_file(self):
        with patch(
            "src.subtitles.pauses.subprocess.run",
            return_value=completed("Invalid data found when processing input", returncode=1),
        ):
            with self.assertRaises(BadAudioFileError):
                find_speech_segments(self.audio_path)

    def test_ffmpeg_not_installed_is_a_clear_error(self):
        with patch("src.subtitles.pauses.subprocess.run", side_effect=FileNotFoundError()):
            with self.assertRaises(FFmpegNotFoundError):
                find_speech_segments(self.audio_path)

    def test_ffmpeg_too_slow_is_retried_then_raises(self):
        with patch(
            "src.subtitles.pauses.subprocess.run",
            side_effect=subprocess.TimeoutExpired(cmd="ffmpeg", timeout=1),
        ) as mock_run:
            with self.assertRaises(FFmpegTimeoutError):
                find_speech_segments(self.audio_path, timeout=1, retries=2)
            self.assertEqual(mock_run.call_count, 3)

    def test_default_timeout_is_three_hundred_seconds(self):
        with patch(
            "src.subtitles.pauses.subprocess.run", return_value=completed(ffmpeg_output())
        ) as mock_run:
            find_speech_segments(self.audio_path)

            self.assertEqual(mock_run.call_args.kwargs["timeout"], 300)

    def test_the_audio_file_is_never_opened_for_writing(self):
        with patch(
            "src.subtitles.pauses.subprocess.run", return_value=completed(ffmpeg_output())
        ) as mock_run:
            find_speech_segments(self.audio_path)

            command = mock_run.call_args.args[0]
            self.assertIn(self.audio_path, command)
            self.assertNotIn("-y", command)
            before = Path(self.audio_path).read_bytes()
            self.assertEqual(before, b"")


if __name__ == "__main__":
    unittest.main()
