"""Show, flag, fix and approve subtitle lines from the command line.

    py scripts/review_subtitles.py show <video_id>
    py scripts/review_subtitles.py flag <video_id> <line_number> --reason "..."
    py scripts/review_subtitles.py fix <video_id> <line_number> --by "Your Name" --reason "..." \
        [--text "new text"] [--start SECONDS] [--end SECONDS]
    py scripts/review_subtitles.py approve <video_id> <line_number> --by "Your Name"

Every action acts on the line's CURRENT text and times (after any earlier
fix), never on the original generated text. Approving requires --by to be
on the content manager list (data/content_managers.json, see
src/scripts/publisher.py, STORY-013 -- reused here, not changed).

After flag, fix or approve, the DRAFT SRT file is safely rewritten from the
current lines. If that rewrite fails, the action is still saved -- you are
told plainly that the SRT file is now out of date, and running the exact
same command again will repair it.

Exit code 0: the action was recorded (or had already been).
Exit code 1: refused, or a file could not be read or saved.
Exit code 2: the command was typed wrongly.
"""

import argparse
import sys
import unicodedata
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPTS_DIR.parent
sys.path.insert(0, str(REPO_ROOT))

from src.ideas.moderation import load_rules  # noqa: E402
from src.scripts.publisher import ManagerListError, load_content_managers  # noqa: E402
from src.subtitles.log import (  # noqa: E402
    NotReadyForApprovalError,
    OverlappingTimesError,
    SubtitleLog,
    SubtitleSaveError,
    UnknownSubtitleLineError,
)
from src.subtitles.model import SubtitleLine, SubtitleLineStatus  # noqa: E402
from src.subtitles.pipeline import SubtitlePipelineError, rewrite_srt  # noqa: E402
from src.subtitles.review import review_subtitle_lines  # noqa: E402

DEFAULT_DATA_DIR = REPO_ROOT / "data"


def clean(text: str) -> str:
    """Show control characters instead of obeying them, so script text or
    reasons cannot hide or overwrite what you see in the terminal."""
    return "".join(
        repr(c)[1:-1] if unicodedata.category(c) == "Cc" and c not in "\n\t" else c
        for c in text
    )


def _format_timestamp(seconds: float) -> str:
    whole_ms = round(seconds * 1000)
    hours, whole_ms = divmod(whole_ms, 3600_000)
    minutes, whole_ms = divmod(whole_ms, 60_000)
    secs, millis = divmod(whole_ms, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"


def _reason_detail(reason) -> str:
    return reason["detail"] if isinstance(reason, dict) else reason.detail


def _find_line(lines: list, number: int) -> dict:
    for line in lines:
        if line["number"] == number:
            return line
    raise LookupError(f"There is no line {number} for this video")


def _reasons_for_new_text(current: list, target_id: str, new_text: str, rules) -> tuple:
    """Fresh safety-check reasons for one line's new text, computed in the
    context of all the video's current lines (so a quote spanning several
    lines is still caught). Only that line's reasons are returned; the
    others' statuses from this throwaway review are discarded."""
    throwaway_lines = tuple(
        SubtitleLine(
            id=line["id"], video_id=line["video_id"], number=line["number"],
            text=(new_text if line["id"] == target_id else line["text"]),
            start=line["start"], end=line["end"], status=SubtitleLineStatus.DRAFT,
        )
        for line in current
    )
    results = review_subtitle_lines(throwaway_lines, rules)
    return next(result.reasons for result in results if result.line.id == target_id)


def cmd_show(log: SubtitleLog, video_id: str) -> None:
    lines = log.latest(video_id)
    if not lines:
        print(f"No subtitles have been logged yet for video {video_id!r}.")
        return
    for line in lines:
        start = _format_timestamp(line["start"])
        end = _format_timestamp(line["end"])
        reasons = ", ".join(_reason_detail(r) for r in line["reasons"]) or "no reasons recorded"
        print(f"Line {line['number']} ({start} --> {end}) [{line['status']}]: {clean(line['text'])}")
        print(f"  {clean(reasons)}")


def _rewrite_and_report(video_id: str, log: SubtitleLog, data_dir: Path) -> None:
    try:
        path = rewrite_srt(video_id, log, srt_dir=data_dir)
    except SubtitlePipelineError as err:
        print(
            f"Saved, but could not refresh the DRAFT SRT file: {clean(str(err))}\n"
            "Run this same command again to repair the file.", file=sys.stderr,
        )
        return
    if path is not None:
        print(f"DRAFT SRT file refreshed: {path}")


def cmd_flag(log: SubtitleLog, video_id: str, number: int, reason: str, data_dir: Path) -> None:
    lines = log.latest(video_id)
    target = _find_line(lines, number)
    added = log.flag_for_correction(video_id, target["id"], target["text"], target["start"], target["end"], reason)
    print(f"Line {number} flagged for correction." if added else f"Line {number} was already flagged for that reason.")
    _rewrite_and_report(video_id, log, data_dir)


def cmd_fix(
    log: SubtitleLog, video_id: str, number: int, by: str, reason: str,
    text, start, end, rules, data_dir: Path,
) -> None:
    lines = log.latest(video_id)
    target = _find_line(lines, number)
    new_text = text if text is not None else target["text"]
    new_start = start if start is not None else target["start"]
    new_end = end if end is not None else target["end"]

    reasons = _reasons_for_new_text(lines, target["id"], new_text, rules)
    added = log.correct_line(
        video_id, target["id"], target["text"], target["start"], target["end"],
        new_text, new_start, new_end, by, reason, reasons=reasons,
    )
    print(f"Line {number} fixed." if added else f"Line {number} already had that exact fix on record.")
    print(f"  New reasons: {', '.join(r.detail for r in reasons) or 'no reasons recorded'}")
    _rewrite_and_report(video_id, log, data_dir)


def cmd_approve(log: SubtitleLog, video_id: str, number: int, by: str, data_dir: Path) -> None:
    try:
        managers = load_content_managers(data_dir / "content_managers.json")
    except ManagerListError:
        print(
            "No usable content manager list was found. Nothing was approved.\n"
            f"Create {data_dir / 'content_managers.json'} yourself, like this:\n"
            '  {"content_managers": ["Name One", "Name Two"]}',
            file=sys.stderr,
        )
        raise SystemExit(1)

    by = by.strip()
    if by not in managers:
        print(f"Refused: {clean(by)!r} is not on the content manager list; cannot approve.", file=sys.stderr)
        raise SystemExit(1)

    lines = log.latest(video_id)
    target = _find_line(lines, number)
    added = log.approve_line(video_id, target["id"], target["text"], target["start"], target["end"], by)
    print(f"Line {number} approved by {clean(by)}." if added else f"Line {number} was already approved by {clean(by)}.")
    _rewrite_and_report(video_id, log, data_dir)


def parse_args(argv):
    parser = argparse.ArgumentParser(description="Show, flag, fix and approve subtitle lines.")
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    sub = parser.add_subparsers(dest="command", required=True)

    show = sub.add_parser("show")
    show.add_argument("video_id")

    flag = sub.add_parser("flag")
    flag.add_argument("video_id")
    flag.add_argument("number", type=int)
    flag.add_argument("--reason", required=True)

    fix = sub.add_parser("fix")
    fix.add_argument("video_id")
    fix.add_argument("number", type=int)
    fix.add_argument("--by", required=True)
    fix.add_argument("--reason", required=True)
    fix.add_argument("--text", default=None)
    fix.add_argument("--start", type=float, default=None)
    fix.add_argument("--end", type=float, default=None)

    approve = sub.add_parser("approve")
    approve.add_argument("video_id")
    approve.add_argument("number", type=int)
    approve.add_argument("--by", required=True)

    return parser.parse_args(argv)


def run(args) -> None:
    log = SubtitleLog(path=args.data_dir / "subtitles.jsonl")

    if args.command == "show":
        cmd_show(log, args.video_id)
    elif args.command == "flag":
        cmd_flag(log, args.video_id, args.number, args.reason, args.data_dir)
    elif args.command == "fix":
        rules = load_rules()
        cmd_fix(log, args.video_id, args.number, args.by.strip(), args.reason,
                args.text, args.start, args.end, rules, args.data_dir)
    elif args.command == "approve":
        cmd_approve(log, args.video_id, args.number, args.by, args.data_dir)


def main(argv=None) -> int:
    # Windows terminals often default to an encoding that cannot print
    # Arabic or Kashmiri text; this makes sure it can.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")

    args = parse_args(argv)
    try:
        run(args)
    except SystemExit as err:
        return err.code
    except LookupError as err:
        print(f"Error: {clean(str(err))}", file=sys.stderr)
        return 1
    except (UnknownSubtitleLineError, OverlappingTimesError, NotReadyForApprovalError, SubtitleSaveError) as err:
        print(f"Error: {clean(str(err))}", file=sys.stderr)
        return 1
    except Exception as err:  # last resort: no traceback, and no unknown text
        print(f"Error: unexpected {type(err).__name__}. Check your files before trying again.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
