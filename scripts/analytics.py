"""Simple commands for the audience-insight analysis and review workflow.

    py -3 scripts/analytics.py analyze <data_file> [--sample] [--real]

    py -3 scripts/analytics.py list

    py -3 scripts/analytics.py review <insight_key> --reviewer "Name" \
        --decision correct|needs_correction [--note "..."]

    py -3 scripts/analytics.py flagged

PRACTICE ANALYZER IS THE DEFAULT: every insight is produced by
PracticeAnalyzer (src.analytics.analyzer), which does no network calls
and uses no API key. "analyze" always prints "PRACTICE analyzer" so you
never mistake a stub result for a real AI's.

"--real" uses GeminiAnalyzer (src.analytics.gemini_analyzer) instead, and
"analyze" then prints "GEMINI" instead of "PRACTICE analyzer". It reads
the API key from ~/.kih-secrets/gemini_api_key.txt and never prints it.
Gemini is on the free tier, so --real REFUSES any data that is not marked
SAMPLE (file-level is_sample, or --sample) -- real audience data is never
sent to it. If the exact same data was already analyzed by Gemini before,
the logged result is shown again and Gemini is not called a second time.

SAMPLE DATA IS LABELLED FROM THE FILE ITSELF: a data file written as
{"is_sample": true, "records": [...]} (see src.analytics.loader) makes
"analyze" print "SAMPLE data" on its own - --sample only adds that label
for an older, plain-array file that cannot say so itself. --sample is
never NEEDED to show the label; forgetting it cannot make sample data
look real.

"analyze" only ever calls src.analytics.insights.run_and_log_analysis(),
so every insight (or failure) is logged -- there is no way to analyze
without logging through this command. "review" only ever calls
src.analytics.review.review_insight(), so the content-manager check and
the note rules are always enforced; nothing here re-implements them.

--data-dir changes where the insight log, review log and content manager
list live; it defaults to this repo's data/ folder. Mainly useful for
tests.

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

from src.analytics.analyzer import PracticeAnalyzer  # noqa: E402
from src.analytics.gemini_analyzer import (  # noqa: E402
    GeminiAnalyzer,
    GeminiBadResponseError,
    GeminiRefusedError,
)
from src.analytics.gemini_client import GeminiError  # noqa: E402
from src.analytics.insights import AnalysisError, run_and_log_analysis  # noqa: E402
from src.analytics.loader import AudienceDataError, load_audience_data  # noqa: E402
from src.analytics.log import (  # noqa: E402
    AudienceInsightLog,
    AudienceInsightLogError,
    AudienceInsightSaveError,
    InsightLogEntry,
)
from src.analytics.review import (  # noqa: E402
    InvalidReviewerError,
    NoteRequiredError,
    UnknownInsightError,
    list_awaiting_review,
    list_needs_correction,
    review_insight,
)
from src.analytics.review_log import (  # noqa: E402
    ReviewConflictError,
    ReviewDecision,
    ReviewLog,
    ReviewLogError,
    ReviewSaveError,
)
from src.analytics.model import fingerprint_records  # noqa: E402
from src.scripts.publisher import ManagerListError, NotAManagerError, load_content_managers  # noqa: E402

DEFAULT_DATA_DIR = REPO_ROOT / "data"


def clean(text: str) -> str:
    """Show control characters instead of obeying them, so a statement or
    note cannot hide or overwrite what you see in the terminal."""
    return "".join(
        repr(c)[1:-1] if unicodedata.category(c) == "Cc" and c not in "\n\t" else c
        for c in text
    )


def _insight_log(data_dir: Path) -> AudienceInsightLog:
    return AudienceInsightLog(data_dir / "audience_insight_log.jsonl")


def _review_log(data_dir: Path) -> ReviewLog:
    return ReviewLog(data_dir / "audience_insight_review_log.jsonl")


def _managers(data_dir: Path):
    return load_content_managers(data_dir / "content_managers.json")


def _labels(is_sample: bool, analyzer_tag: str = "PRACTICE analyzer") -> str:
    tags = [analyzer_tag]
    if is_sample:
        tags.append("SAMPLE data")
    return " / ".join(tags)


# -- commands --

def cmd_analyze(args) -> None:
    dataset = load_audience_data(args.data_file)
    insight_log = _insight_log(args.data_dir)
    is_sample = dataset.is_sample or args.sample

    if args.real:
        analyzer = GeminiAnalyzer(is_sample=is_sample, insight_log=insight_log)
        analyzer_tag = "GEMINI"
    else:
        analyzer = PracticeAnalyzer()
        analyzer_tag = "PRACTICE analyzer"

    print(f"[{_labels(is_sample, analyzer_tag)}]")
    insights = run_and_log_analysis(
        dataset.records, analyzer, is_sample=is_sample, log=insight_log)

    model = getattr(analyzer, "model", "")
    data_key = fingerprint_records(dataset.records) if model else ""

    for insight in insights:
        key = InsightLogEntry.for_insight(
            insight, insight.analyzer_name, insight.is_sample, model=model, data_key=data_key).key
        print(f"  key: {key}")
        print(f"    statement: {clean(insight.statement)}")
        print(f"    topic:     {clean(insight.topic)}")
        print(f"    status:    {insight.status.value}")
        if insight.suspect_reasons:
            for reason in insight.suspect_reasons:
                print(f"    reason:    {clean(reason)}")
        print(f"    support:   {', '.join(clean(str(s)) for s in insight.support)}")


def cmd_list(args) -> None:
    insight_log = _insight_log(args.data_dir)
    review_log = _review_log(args.data_dir)
    waiting = list_awaiting_review(insight_log, review_log)

    if not waiting:
        print("No insights are waiting for review.")
        return
    for entry in waiting:
        analyzer_tag = "PRACTICE analyzer" if entry.analyzer_name == "practice" else "GEMINI"
        tag = _labels(entry.is_sample, analyzer_tag)
        print(f"  key: {entry.key} [{tag}]")
        print(f"    statement: {clean(entry.statement)}")
        print(f"    topic:     {clean(entry.topic)}")
        print(f"    status:    {entry.status}")
        for reason in entry.suspect_reasons:
            print(f"    reason:    {clean(reason)}")


def cmd_review(args) -> None:
    insight_log = _insight_log(args.data_dir)
    review_log = _review_log(args.data_dir)
    managers = _managers(args.data_dir)

    recorded = review_insight(
        args.insight_key, ReviewDecision(args.decision), args.reviewer, note=args.note or "",
        insight_log=insight_log, review_log=review_log, managers=managers)
    print("Review recorded." if recorded else "Already recorded exactly like this; nothing changed.")


def cmd_flagged(args) -> None:
    insight_log = _insight_log(args.data_dir)
    review_log = _review_log(args.data_dir)
    pairs = list_needs_correction(insight_log, review_log)

    if not pairs:
        print("No insights are flagged for correction.")
        return
    for insight, review in pairs:
        print(f"  key: {insight.key}")
        print(f"    statement: {clean(insight.statement)}")
        print(f"    topic:     {clean(insight.topic)}")
        print(f"    reviewer:  {clean(review.reviewer)}")
        print(f"    note:      {clean(review.note)}")


# -- argument parsing --

def parse_args(argv):
    parser = argparse.ArgumentParser(description="Audience insight analysis and review commands.")
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    sub = parser.add_subparsers(dest="command", required=True)

    analyze = sub.add_parser("analyze", help="run the practice analyzer over a data file and log it")
    analyze.add_argument("data_file", help="path to a JSON audience data file")
    analyze.add_argument("--sample", action="store_true",
                          help="mark the run as SAMPLE data; not needed if the file "
                               "itself already says {\"is_sample\": true, ...}")
    analyze.add_argument("--real", action="store_true",
                          help="use the real Gemini analyzer instead of the practice one; "
                               "refuses any data not marked SAMPLE")

    sub.add_parser("list", help="insights waiting for review")

    review = sub.add_parser("review", help="record a content manager's review of one insight")
    review.add_argument("insight_key")
    review.add_argument("--reviewer", required=True, help="a content manager's name")
    review.add_argument("--decision", required=True, choices=[d.value for d in ReviewDecision])
    review.add_argument("--note", default="")

    sub.add_parser("flagged", help="insights that need correction, with notes")

    return parser.parse_args(argv)


def run(args) -> None:
    {
        "analyze": cmd_analyze,
        "list": cmd_list,
        "review": cmd_review,
        "flagged": cmd_flagged,
    }[args.command](args)


# Known errors that mean "refused" or "could not read/save", shown as a
# plain one-line message -- never a traceback.
_REFUSED_ERRORS = (
    AnalysisError, AudienceDataError, InvalidReviewerError, NotAManagerError,
    UnknownInsightError, NoteRequiredError, ReviewConflictError, ValueError,
    GeminiRefusedError, GeminiBadResponseError,
)
_IO_ERRORS = (
    ManagerListError, AudienceInsightLogError, AudienceInsightSaveError,
    ReviewLogError, ReviewSaveError, GeminiError,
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
