"""Publish an approved video script from the command line.

    python scripts/publish_script.py <script_id> --publisher "Name"

"Publish" is a LOCAL RECORD ONLY: one entry in the audit log. Nothing is sent
anywhere (YouTube is STORY-007).

It uses the repo's data/ folder, and the content manager list in
data/content_managers.json (see config/content_managers.example.json).
--data-dir points both somewhere else, for tests and demos.

Exit code 0: published now, or this publisher had already published it.
Exit code 1: refused, or a file could not be read or saved.
Exit code 2: the command was typed wrongly.

The publisher name is not checked (there is no login).
"""

import argparse
import sys
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPTS_DIR.parent
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(SCRIPTS_DIR))

from review_scripts import clean  # noqa: E402  (shows control characters safely)
from src.scripts.action_log import ActionLog  # noqa: E402
from src.scripts.audit_log import AuditSaveError  # noqa: E402
from src.scripts.log import ScriptLog, ScriptSaveError  # noqa: E402
from src.scripts.publisher import PublishError, load_content_managers, publish  # noqa: E402
from src.scripts.review_queue import QueueReadError, ReviewQueue  # noqa: E402

DEFAULT_DATA_DIR = REPO_ROOT / "data"


def parse_args(argv):
    parser = argparse.ArgumentParser(description="Publish one approved script.")
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    parser.add_argument("script_id")
    parser.add_argument("--publisher", required=True, help="your name")
    return parser.parse_args(argv)


def run(args) -> None:
    managers = load_content_managers(args.data_dir / "content_managers.json")
    queue = ReviewQueue(
        ScriptLog(args.data_dir / "scripts.jsonl"),
        ActionLog(args.data_dir / "review_actions.jsonl"),
    )
    if publish(queue, args.script_id, args.publisher, managers):
        print("Published (a local record only; nothing was sent anywhere).")
    else:
        print("Already published, nothing changed.")
    print(f"  Script:    {clean(args.script_id)}")
    print(f"  Publisher: {clean(args.publisher.strip())}")


def main(argv=None) -> int:
    # Windows terminals often default to an encoding that cannot print Arabic.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")

    args = parse_args(argv)
    try:
        run(args)
    except PublishError as err:
        print(f"Refused: {clean(str(err))}", file=sys.stderr)
        return 1
    except (QueueReadError, ScriptSaveError, AuditSaveError) as err:
        print(f"Error: {clean(str(err))}", file=sys.stderr)
        return 1
    except Exception as err:  # last resort: no traceback, and no unknown text
        print(f"Error: unexpected {type(err).__name__}. Check the audit log before "
              "trying again.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
