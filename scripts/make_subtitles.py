"""Build a DRAFT English SRT subtitle file from an audio file and a script.

    py scripts/make_subtitles.py <audio_path> <script_path> <video_id>

Runs the subtitle pipeline (src/subtitles/pipeline.py): finds the spoken
parts of the audio with ffmpeg, lines your script's sentences up against
them, logs the draft and the reviewed set to data/subtitles.jsonl, and
writes a DRAFT .srt file. Nothing here is AI, and nothing here is approved
-- every line still needs a human to check it.

Safe to run twice on the same files: nothing new is added to the log if
nothing changed.

Exit code 0: finished (whether or not anything new was logged).
Exit code 1: refused, or a file could not be read or saved.
Exit code 2: the command was typed wrongly.
"""

import argparse
import sys
import unicodedata
from functools import partial
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPTS_DIR.parent
sys.path.insert(0, str(REPO_ROOT))

from src.subtitles.generator import GeneratorError  # noqa: E402
from src.subtitles.log import SubtitleLog  # noqa: E402
from src.subtitles.pauses import PauseDetectionError, find_speech_segments  # noqa: E402
from src.subtitles.pipeline import SubtitlePipelineError, run_subtitle_pipeline  # noqa: E402

DEFAULT_DATA_DIR = REPO_ROOT / "data"


def clean(text: str) -> str:
    """Show control characters instead of obeying them, so script text or
    reasons cannot hide or overwrite what you see in the terminal."""
    return "".join(
        repr(c)[1:-1] if unicodedata.category(c) == "Cc" and c not in "\n\t" else c
        for c in text
    )


def parse_args(argv):
    parser = argparse.ArgumentParser(description="Build a DRAFT subtitle file from audio and a script.")
    parser.add_argument("audio_path", type=Path)
    parser.add_argument("script_path", type=Path)
    parser.add_argument("video_id")
    parser.add_argument("--noise-db", type=float, default=-30, help="silence level in dB (default -30)")
    parser.add_argument("--min-silence", type=float, default=0.5, help="shortest pause in seconds (default 0.5)")
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    return parser.parse_args(argv)


def _format_timestamp(seconds: float) -> str:
    whole_ms = round(seconds * 1000)
    hours, whole_ms = divmod(whole_ms, 3600_000)
    minutes, whole_ms = divmod(whole_ms, 60_000)
    secs, millis = divmod(whole_ms, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"


def run(args) -> None:
    find_pauses = partial(find_speech_segments, noise_db=args.noise_db, min_silence=args.min_silence)
    log = SubtitleLog(path=args.data_dir / "subtitles.jsonl")

    result = run_subtitle_pipeline(
        str(args.audio_path), str(args.script_path), args.video_id, log,
        find_pauses=find_pauses, srt_dir=args.data_dir,
    )

    sentence_count = len(result.lines)
    print(f"Found {sentence_count} line(s) of English text.")
    print("A warning:" if result.warning else "No timing warning: the counts matched.")
    if result.warning:
        print(f"  {clean(result.warning)}")
    print()

    for line in result.lines:
        reasons = result.reasons.get(line.id, ())
        reason_text = ", ".join(
            (reason.detail if hasattr(reason, "detail") else reason.get("detail", ""))
            for reason in reasons
        ) or "no reasons recorded"
        start = _format_timestamp(line.start)
        end = _format_timestamp(line.end)
        print(f"Line {line.number} ({start} --> {end}): {clean(line.text)}")
        print(f"  status: {line.status.value} -- {clean(reason_text)}")

    print()
    if result.logged:
        print("Saved a new draft and review to the log.")
    else:
        print("Nothing changed, so nothing new was saved to the log.")
    print(f"Draft SRT file: {result.srt_path}")


def main(argv=None) -> int:
    # Windows terminals often default to an encoding that cannot print
    # Arabic or Kashmiri text; this makes sure it can.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")

    args = parse_args(argv)
    try:
        run(args)
    except (SubtitlePipelineError, GeneratorError, PauseDetectionError) as err:
        print(f"Error: {clean(str(err))}", file=sys.stderr)
        return 1
    except Exception as err:  # last resort: no traceback, and no unknown text
        print(f"Error: unexpected {type(err).__name__}. Check your audio and script files "
              "before trying again.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
