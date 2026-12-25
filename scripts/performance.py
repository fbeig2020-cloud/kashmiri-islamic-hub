"""Simple commands for the video performance monitoring and review workflow.

    py -3 scripts/performance.py monitor <data_file> [--real]

    py -3 scripts/performance.py list

    py -3 scripts/performance.py waiting

    py -3 scripts/performance.py review <row_key> --reviewer "Name" \
        --decision correct|needs_correction [--note "..."]

    py -3 scripts/performance.py flagged

PRACTICE EXPLAINER IS THE DEFAULT: "monitor" always calculates metrics
with plain code (src.analytics.performance_model) and checks them with
plain code (src.analytics.performance_checker) -- an AI never touches a
number. On top of that, every row also gets a short, plain-English
comment from PracticeExplainer (src.analytics.performance_explainer), a
stub with no network calls, printed with a "PRACTICE" label so it is
never mistaken for a real AI's comment.

"--real" uses GeminiExplainer (src.analytics.performance_gemini_explainer)
for the comments instead, and prints "GEMINI". It reads the API key from
~/.kih-secrets/gemini_api_key.txt and never prints it. Gemini is on the
free tier, so --real REFUSES any data that is not marked SAMPLE -- real
video numbers are never sent to it. If Gemini fails or times out on one
video, that video's numbers are kept exactly as monitored, the failure is
logged, and a short message is shown -- the rest of the videos are still
explained.

SAMPLE DATA IS LABELLED FROM THE FILE ITSELF: a data file written as
{"is_sample": true, "records": [...]} (see src.analytics.performance_loader)
makes "monitor" print "SAMPLE data" on its own.

"monitor" only ever calls src.analytics.performance_monitor.run_and_log_monitoring()
for the numbers and src.analytics.performance_explanation_runner.run_and_log_explanations()
for the comments, so every row (or failure) is logged -- there is no way
to monitor without logging through this command. "review" only ever
calls src.analytics.performance_review.review_row(), so the
content-manager check and the note rule are always enforced; nothing
here re-implements them.

NO ROW AND NO AI COMMENT IS EVER "APPROVED": each is either
"needs_review" or "suspect" until a content manager reviews it; this
command never prints "approved".

--data-dir changes where the performance log, review log and content
manager list live; it defaults to this repo's data/ folder. Mainly
useful for tests.

Exit code 0: the action happened (or had already, identically).
Exit code 1: refused, or something could not be read or saved.
Exit code 2: the command was typed wrongly.
"""

import argparse
import sys
import unicodedata
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPTS_DIR.parent
sys.path.insert(0, str(REPO_ROOT))

from src.analytics.performance_explainer import PracticeExplainer  # noqa: E402
from src.analytics.performance_explanation_log import ExplanationLog  # noqa: E402
from src.analytics.performance_explanation_runner import run_and_log_explanations  # noqa: E402
from src.analytics.performance_gemini_explainer import GeminiExplainer  # noqa: E402
from src.analytics.performance_loader import PerformanceDataError, load_performance_data  # noqa: E402
from src.analytics.performance_log import (  # noqa: E402
    PerformanceLog,
    PerformanceLogEntry,
    PerformanceLogError,
    PerformanceLogSaveError,
)
from src.analytics.performance_monitor import run_and_log_monitoring  # noqa: E402
from src.analytics.performance_review import (  # noqa: E402
    InvalidReviewerError,
    NoteRequiredError,
    UnknownRowError,
    list_awaiting_review,
    list_needs_correction,
    review_row,
)
from src.analytics.review_log import (  # noqa: E402
    ReviewConflictError,
    ReviewDecision,
    ReviewLog,
    ReviewLogError,
    ReviewSaveError,
)
from src.scripts.publisher import ManagerListError, NotAManagerError, load_content_managers  # noqa: E402

DEFAULT_DATA_DIR = REPO_ROOT / "data"


def clean(text: str) -> str:
    """Show control characters instead of obeying them, so a reason or
    note cannot hide or overwrite what you see in the terminal."""
    return "".join(
        repr(c)[1:-1] if unicodedata.category(c) == "Cc" and c not in "\n\t" else c
        for c in text
    )


def _perf_log(data_dir: Path) -> PerformanceLog:
    return PerformanceLog(data_dir / "video_performance_log.jsonl")


def _review_log(data_dir: Path) -> ReviewLog:
    return ReviewLog(data_dir / "video_performance_review_log.jsonl")


def _explanation_log(data_dir: Path) -> ExplanationLog:
    return ExplanationLog(data_dir / "video_performance_explanation_log.jsonl")


def _managers(data_dir: Path):
    return load_content_managers(data_dir / "content_managers.json")


def _tag(is_sample: bool) -> str:
    return "SAMPLE data" if is_sample else "real data"


def _num(value) -> str:
    """"none" for a metric that could not be soundly computed, never a
    made-up number."""
    return "none" if value is None else str(value)


def _print_row(entry) -> None:
    print(f"  key: {entry.key} [{_tag(entry.is_sample)}]")
    print(f"    video:           {clean(entry.video_title)}")
    print(f"    views/likes/comments: {entry.views}/{entry.likes}/{entry.comments}")
    print(f"    engagement_rate: {_num(entry.engagement_rate)}")
    print(f"    view_growth:     {_num(entry.view_growth)}")
    print(f"    status:          {entry.status}")
    for reason in entry.reasons:
        print(f"    reason:          {clean(reason)}")


def _print_explanation(entry, tag: str) -> None:
    print(f"    AI comment [{tag}]: {clean(entry.statement)}")
    print(f"      metric_focus: {entry.metric_focus}")
    print(f"      status:       {entry.status}")
    for reason in entry.reasons:
        print(f"      reason:       {clean(reason)}")


def _latest_explanation_by_title(explanation_log: ExplanationLog) -> dict:
    """The most recent logged explanation per video title. If a video's
    numbers changed, the newest explanation is the relevant one."""
    latest = {}
    for entry in explanation_log.read():
        if entry.kind == "explanation":
            latest[entry.video_title] = entry  # log is oldest-first; last write wins
    return latest


# -- commands --

def cmd_monitor(args) -> None:
    perf_log = _perf_log(args.data_dir)
    checked_rows = run_and_log_monitoring(args.data_file, log=perf_log)

    # Print from the entries' own shape (video + checked metrics + the
    # record's raw numbers), computed fresh from the same data file the
    # monitoring run just read, not by searching the log back for a match.
    dataset = load_performance_data(args.data_file)

    explanation_log = _explanation_log(args.data_dir)
    if args.real:
        explainer = GeminiExplainer(is_sample=dataset.is_sample, explanation_log=explanation_log)
        tag = "GEMINI"
    else:
        explainer = PracticeExplainer()
        tag = "PRACTICE"
    results = run_and_log_explanations(
        dataset.records, explainer, is_sample=dataset.is_sample, log=explanation_log)
    explained_by_title = {title: (explanation, error) for title, explanation, error in results}

    print(f"Monitored {len(checked_rows)} row(s).")
    for record, checked in zip(dataset.records, checked_rows):
        entry = PerformanceLogEntry.for_checked(record, checked, dataset.is_sample)
        _print_row(entry)
        explanation, error = explained_by_title.get(record.video_title, (None, None))
        if error is not None:
            print(f"    AI comment [{tag}]: failed -- {clean(error)}")
        elif explanation is not None:
            exp_entry = _latest_explanation_by_title(explanation_log).get(record.video_title)
            if exp_entry is not None:
                _print_explanation(exp_entry, tag)


def cmd_list(args) -> None:
    perf_log = _perf_log(args.data_dir)
    entries = [e for e in perf_log.read() if e.kind == "metric"]
    explanations = _latest_explanation_by_title(_explanation_log(args.data_dir))

    if not entries:
        print("No video performance rows have been logged yet.")
        return
    for entry in entries:
        _print_row(entry)
        exp_entry = explanations.get(entry.video_title)
        if exp_entry is not None:
            exp_tag = "PRACTICE" if exp_entry.explainer_name == "practice" else "GEMINI"
            _print_explanation(exp_entry, exp_tag)


def cmd_waiting(args) -> None:
    perf_log = _perf_log(args.data_dir)
    review_log = _review_log(args.data_dir)
    waiting = list_awaiting_review(perf_log, review_log)

    if not waiting:
        print("No rows are waiting for review.")
        return
    for entry in waiting:
        _print_row(entry)


def cmd_review(args) -> None:
    perf_log = _perf_log(args.data_dir)
    review_log = _review_log(args.data_dir)
    managers = _managers(args.data_dir)

    recorded = review_row(
        args.row_key, ReviewDecision(args.decision), args.reviewer, note=args.note or "",
        perf_log=perf_log, review_log=review_log, managers=managers)
    print("Review recorded." if recorded else "Already recorded exactly like this; nothing changed.")


def cmd_flagged(args) -> None:
    perf_log = _perf_log(args.data_dir)
    review_log = _review_log(args.data_dir)
    pairs = list_needs_correction(perf_log, review_log)

    if not pairs:
        print("No rows are flagged for correction.")
        return
    for row, review in pairs:
        print(f"  key: {row.key}")
        print(f"    video:    {clean(row.video_title)}")
        print(f"    reviewer: {clean(review.reviewer)}")
        print(f"    note:     {clean(review.note)}")


# -- argument parsing --

def parse_args(argv):
    parser = argparse.ArgumentParser(description="Video performance monitoring and review commands.")
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    sub = parser.add_subparsers(dest="command", required=True)

    monitor = sub.add_parser("monitor", help="check a data file's metrics and log every row")
    monitor.add_argument("data_file", help="path to a JSON video performance data file")
    monitor.add_argument("--real", action="store_true",
                          help="use the real Gemini explainer for the AI comment instead of "
                               "the practice one; refuses any data not marked SAMPLE")

    sub.add_parser("list", help="every logged row")

    sub.add_parser("waiting", help="rows waiting for review")

    review = sub.add_parser("review", help="record a content manager's review of one row")
    review.add_argument("row_key")
    review.add_argument("--reviewer", required=True, help="a content manager's name")
    review.add_argument("--decision", required=True, choices=[d.value for d in ReviewDecision])
    review.add_argument("--note", default="")

    sub.add_parser("flagged", help="rows that need correction, with notes")

    return parser.parse_args(argv)


def run(args) -> None:
    {
        "monitor": cmd_monitor,
        "list": cmd_list,
        "waiting": cmd_waiting,
        "review": cmd_review,
        "flagged": cmd_flagged,
    }[args.command](args)


# Known errors that mean "refused" or "could not read/save", shown as a
# plain one-line message -- never a traceback.
_REFUSED_ERRORS = (
    PerformanceDataError, InvalidReviewerError, NotAManagerError,
    UnknownRowError, NoteRequiredError, ReviewConflictError, ValueError,
)
_IO_ERRORS = (
    ManagerListError, PerformanceLogError, PerformanceLogSaveError,
    ReviewLogError, ReviewSaveError,
)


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
    except _REFUSED_ERRORS as err:
        print(f"Refused: {clean(str(err))}", file=sys.stderr)
        return 1
    except _IO_ERRORS as err:
        print(f"Error: {clean(str(err))}", file=sys.stderr)
        return 1
    except Exception as err:  # last resort: no traceback, and no unknown text
        print(f"Error: unexpected {type(err).__name__}. Check your files before trying again.",
              file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
