"""Find the spoken parts of an audio file by asking ffmpeg where the silences are.

This only reads the audio file; it never writes to it or changes it. ffmpeg's
output goes to the null device, and the file is only ever passed as an input.
"""

import re
import subprocess
from pathlib import Path

_DURATION_RE = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")
_SILENCE_START_RE = re.compile(r"silence_start:\s*(-?\d+(?:\.\d+)?)")
_SILENCE_END_RE = re.compile(r"silence_end:\s*(-?\d+(?:\.\d+)?)")


class PauseDetectionError(Exception):
    """Base class for every way finding speech segments can fail."""


class AudioFileNotFoundError(PauseDetectionError):
    pass


class FFmpegNotFoundError(PauseDetectionError):
    pass


class BadAudioFileError(PauseDetectionError):
    pass


class FFmpegTimeoutError(PauseDetectionError):
    pass


class DurationNotFoundError(PauseDetectionError):
    pass


class NoSpeechFoundError(PauseDetectionError):
    pass


def _run_ffmpeg(audio_path: str, noise_db: float, min_silence: float, timeout: float, retries: int):
    command = [
        "ffmpeg", "-nostdin", "-i", str(audio_path),
        "-af", f"silencedetect=noise={noise_db}dB:d={min_silence}",
        "-f", "null", "-",
    ]
    attempts = retries + 1
    last_timeout = None
    for attempt in range(attempts):
        try:
            return subprocess.run(
                command, capture_output=True, text=True, timeout=timeout, check=False,
            )
        except FileNotFoundError as err:
            raise FFmpegNotFoundError("ffmpeg was not found. Is it installed and on PATH?") from err
        except subprocess.TimeoutExpired as err:
            last_timeout = err
            continue
    raise FFmpegTimeoutError(
        f"ffmpeg did not finish within {timeout} seconds, even after {attempts} attempts."
    ) from last_timeout


def _parse_duration(stderr: str) -> float:
    match = _DURATION_RE.search(stderr)
    if not match:
        raise DurationNotFoundError(
            "Could not find the audio length in ffmpeg's output. Refusing to guess."
        )
    hours, minutes, seconds = match.groups()
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


def _parse_silences(stderr: str, duration: float) -> list:
    """Returns a list of (start, end) silence intervals, clipped to [0, duration]."""
    silences = []
    pending_start = None
    for line in stderr.splitlines():
        start_match = _SILENCE_START_RE.search(line)
        if start_match:
            if pending_start is not None:
                silences.append((pending_start, duration))
            pending_start = max(0.0, float(start_match.group(1)))
            continue
        end_match = _SILENCE_END_RE.search(line)
        if end_match and pending_start is not None:
            silences.append((pending_start, float(end_match.group(1))))
            pending_start = None
    if pending_start is not None:
        silences.append((pending_start, duration))
    return silences


def _invert(silences: list, duration: float, min_speech: float) -> tuple:
    """Turns silence intervals into the speech segments between them, dropping
    any segment shorter than min_speech (a click, a cough, a stray noise)."""
    silences = sorted(silences)
    segments = []
    cursor = 0.0
    for start, end in silences:
        if start > cursor:
            segments.append((cursor, start))
        cursor = max(cursor, end)
    if cursor < duration:
        segments.append((cursor, duration))
    return tuple(seg for seg in segments if seg[1] - seg[0] >= min_speech)


def find_speech_segments(
    audio_path,
    *,
    noise_db: float = -30,
    min_silence: float = 0.5,
    min_speech: float = 0.2,
    timeout: float = 300,
    retries: int = 2,
) -> tuple:
    """Returns a tuple of (start, end) seconds for each spoken part of audio_path.

    Raises a PauseDetectionError subclass for every way this can fail: the
    file is missing, ffmpeg is missing, the file is bad, ffmpeg is too slow,
    or no speech is found in it.
    """
    if not Path(audio_path).is_file():
        raise AudioFileNotFoundError(f"No audio file at {audio_path!r}")

    result = _run_ffmpeg(audio_path, noise_db, min_silence, timeout, retries)

    if result.returncode != 0:
        tail = "\n".join(result.stderr.strip().splitlines()[-5:])
        raise BadAudioFileError(f"ffmpeg could not read {audio_path!r}:\n{tail}")

    duration = _parse_duration(result.stderr)
    silences = _parse_silences(result.stderr, duration)
    segments = _invert(silences, duration, min_speech)

    if not segments:
        raise NoSpeechFoundError(f"No speech was found in {audio_path!r}")

    return segments
