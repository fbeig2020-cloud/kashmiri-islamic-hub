"""Builds SubtitleLine entries by lining up script sentences with detected spoken parts.

This is NOT artificial intelligence. It does not transcribe, translate, or
understand Kashmiri or English in any way. It only takes the sentences you
already wrote, in the order you wrote them, and lines them up against the
spoken-part times someone else found (see src/subtitles/pauses.py), by
position alone. Sentence 1 goes with spoken part 1, sentence 2 with spoken
part 2, and so on.

HOOK FOR REAL AI LATER: all of the pairing logic lives in the one function
_align() below. A smarter aligner (for example one based on real speech
recognition) can replace just that function without touching anything else
in this file.
"""

from pathlib import Path

from src.subtitles.model import SubtitleLine, SubtitleLineStatus


class GeneratorError(Exception):
    """Base class for every way generating subtitle lines can fail."""


class ScriptNotFoundError(GeneratorError):
    pass


class EmptyScriptError(GeneratorError):
    pass


class NoSpeechSegmentsError(GeneratorError):
    pass


class ScriptEncodingError(GeneratorError):
    pass


def read_sentences(script_path) -> tuple:
    """One sentence per non-blank line of the script file, in order.

    Reads as UTF-8, and strips a UTF-8 byte-order mark if Notepad or another
    editor added one -- it would otherwise show up as a hidden character
    stuck to the first sentence.
    """
    path = Path(script_path)
    if not path.is_file():
        raise ScriptNotFoundError(f"No script file at {script_path!r}")

    try:
        text = path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as err:
        raise ScriptEncodingError(
            f"{script_path} is not a UTF-8 text file. In Notepad, use "
            "File > Save As, and choose \"UTF-8\" as the encoding, then try again."
        ) from err

    lines = text.splitlines()
    sentences = tuple(line.strip() for line in lines if line.strip())
    if not sentences:
        raise EmptyScriptError(f"The script at {script_path!r} has no sentences in it")
    return sentences


def _spread_proportionally(sentences: tuple, start: float, end: float) -> tuple:
    """Estimated (start, end) times for every sentence, fit inside [start, end],
    each sentence given a share of the span proportional to its character count.
    Sentences never overlap, and the last one ends exactly at `end`."""
    total_chars = sum(len(sentence) for sentence in sentences)
    span = end - start
    times = []
    cursor = start
    for sentence in sentences:
        duration = span * (len(sentence) / total_chars)
        times.append((cursor, cursor + duration))
        cursor += duration
    # Floating point drift could leave the last end a hair off `end`; pin it down.
    last_start, _ = times[-1]
    times[-1] = (last_start, end)
    return tuple(times)


def _align(sentences: tuple, segments: tuple):
    """Returns (pairs, warning) where pairs is a tuple of (sentence, start, end,
    needs_check) and warning is None, or a message when the counts didn't match.

    This is the one place that decides which sentence gets which time. Replace
    this function, and only this function, to plug in a smarter aligner later.
    """
    if len(sentences) == len(segments):
        pairs = tuple(
            (sentence, start, end, False)
            for sentence, (start, end) in zip(sentences, segments)
        )
        return pairs, None

    first_start = segments[0][0]
    last_end = segments[-1][1]
    estimated_times = _spread_proportionally(sentences, first_start, last_end)
    pairs = tuple(
        (sentence, start, end, True)
        for sentence, (start, end) in zip(sentences, estimated_times)
    )
    warning = (
        f"{len(sentences)} sentences but {len(segments)} spoken parts were found. "
        f"All {len(sentences)} lines were given estimated times and all need checking."
    )
    return pairs, warning


def generate_subtitle_lines(script_path, segments: tuple, video_id: str):
    """Returns (lines, warning): a tuple of SubtitleLine built from the script's
    sentences and the given spoken-part segments, and a warning message (or
    None) telling you whether the counts matched.

    segments is a tuple of (start, end) spoken-part times, such as
    src.subtitles.pauses.find_speech_segments() returns. This function never
    calls ffmpeg itself, so tests can pass in fake segments.
    """
    sentences = read_sentences(script_path)
    if not segments:
        raise NoSpeechSegmentsError("No spoken parts were given; cannot place any subtitle")

    pairs, warning = _align(sentences, segments)

    lines = tuple(
        SubtitleLine(
            id=f"{video_id}-{number}",
            video_id=video_id,
            number=number,
            text=sentence,
            start=start,
            end=end,
            status=SubtitleLineStatus.NEEDS_CORRECTION if needs_check else SubtitleLineStatus.DRAFT,
        )
        for number, (sentence, start, end, needs_check) in enumerate(pairs, start=1)
    )
    return lines, warning


def _format_timestamp(seconds: float) -> str:
    whole_ms = round(seconds * 1000)
    hours, whole_ms = divmod(whole_ms, 3600_000)
    minutes, whole_ms = divmod(whole_ms, 60_000)
    secs, millis = divmod(whole_ms, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"


def to_srt(lines: tuple) -> str:
    """Renders subtitle lines as standard SRT text, times like 00:00:01,500."""
    blocks = []
    for line in lines:
        blocks.append(
            f"{line.number}\n"
            f"{_format_timestamp(line.start)} --> {_format_timestamp(line.end)}\n"
            f"{line.text}\n"
        )
    return "\n".join(blocks)
