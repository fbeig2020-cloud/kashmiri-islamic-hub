"""Demo for STORY-004: script -> educational content -> review -> log.

Run from the repo root:

    python scripts/demo_story_004.py

It writes only to a TEMPORARY log that is deleted when the demo ends, never
to the real data/ folder. Nothing is approved; only a human ever approves
content. The stub generator is not a real AI. It shows:
  1. a script turning into educational content
  2. the content ending FLAGGED, with its reasons, and nothing approved
  3. a human reviewer flagging a piece of content for correction
  4. a generator that returns nothing: the pipeline stops, nothing is logged
  5. a second run writing nothing new
  6. the whole log, one line per entry
"""

import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from src.content.log import ContentLog  # noqa: E402
from src.content.pipeline import ContentPipelineError, run_content_pipeline  # noqa: E402
from src.ideas.generator import make_idea  # noqa: E402
from src.scripts.generator import StubScriptGenerator  # noqa: E402

# Real STORY-002 objects: an idea, then a script written for it by the
# existing STORY-002 stub generator. STORY-002 files are only imported here,
# never edited.
IDEA = make_idea("The patience of Prophet Ayyub", "Prophets")
SCRIPT = StubScriptGenerator().generate(IDEA)


class ContentGenerator:
    """Our normal stub generator for this story (src/content/generator.py)."""

    def __init__(self):
        from src.content.generator import StubContentGenerator
        self._inner = StubContentGenerator()

    def generate(self, script):
        return self._inner.generate(script)


class NothingGenerator:
    """DEMO ONLY: stands in for an AI service that comes back with nothing
    at all -- a real failure mode (timeout, outage, empty response)."""

    def generate(self, script):
        return None


def heading(text):
    print(f"\n=== {text} ===")


def main():
    with tempfile.TemporaryDirectory() as tmp:
        log_path = Path(tmp) / "content.jsonl"
        log = ContentLog(log_path)
        print("Using a temporary log (deleted at the end). The real data/ is not touched.")

        heading("1. A script turning into educational content")
        result = run_content_pipeline(ContentGenerator(), SCRIPT, log)
        content = result.content
        print(f'Script: "{SCRIPT.title}"  (theme: {SCRIPT.theme})')
        print(f"Content: {content.id}   status: {content.status.value}")
        for line in content.body[:2]:
            print(f"  {line}")
        print("  ...")

        heading("2. The content ends FLAGGED, nothing is approved")
        for reason in result.reasons:
            print(f"  FLAGGED because: {reason.detail}")
        print(f"Status is {content.status.value!r} -- never 'approved'. Only a human approves.")

        heading("3. A human reviewer says this content is wrong")
        reason = "the hadith citation needs a scholar's check before this is taught"
        added = log.flag_for_correction(content.id, reason)
        print(f"flag_for_correction({content.id!r}, ...) -> added new line: {added}")
        print(f"  reason recorded: {reason}")
        again = log.flag_for_correction(content.id, reason)
        print(f"Doing the exact same correction again -> added new line: {again} (no duplicate)")

        heading("4. A generator that returns nothing")
        failing_idea = make_idea("A video on seeking knowledge", "Knowledge")
        failing_script = StubScriptGenerator().generate(failing_idea)
        before = log.read()
        try:
            run_content_pipeline(NothingGenerator(), failing_script, log)
            print("PROBLEM: this should have raised an error.")
        except ContentPipelineError as err:
            print(f"Pipeline stopped with a clear error: {err}")
        after = log.read()
        print(f"Log lines before: {len(before)}   after: {len(after)}  (nothing silently logged)")

        heading("5. Running the same script twice adds nothing new")
        before = len(log.read())
        run_content_pipeline(ContentGenerator(), SCRIPT, log)
        after = len(log.read())
        print(f"Log lines before: {before}   after: {after}")
        print("Log unchanged." if before == after else "PROBLEM: the log grew.")

        heading("6. The whole log")
        entries = log.read()
        for n, entry in enumerate(entries, start=1):
            c = entry["content"]
            print(f"{n:>2}. {entry['logged_at']}  {c['status']:<16} id: {c['id']}")
            for r in entry["reasons"]:
                print(f"      reason: [{r['code']}] {r['detail']}")
        print(f"\n{len(entries)} log lines in total -- every produced item is on record.")

        statuses = {entry["content"]["status"] for entry in entries}
        print(f"Statuses in the log: {sorted(statuses)}  (never 'approved')")


if __name__ == "__main__":
    main()
