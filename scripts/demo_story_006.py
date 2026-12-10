"""Demo for STORY-006: content -> AI-drawn thumbnail -> review -> log.

Run from the repo root:

    py -3 scripts/demo_story_006.py

It writes only to a TEMPORARY log and a TEMPORARY output folder, both
deleted when the demo ends, never to the real data/ folder. Nothing is
approved; only a human ever sets NEEDS_REDESIGN. The stub generator is not
a real AI. It shows:
  1. a STORY-004 content item turning into a 1280x720 SVG thumbnail
  2. the thumbnail ending FLAGGED, with its reasons, and nothing approved
  3. a bad thumbnail (clickbait title + an <image> tag) flagged INAPPROPRIATE
  4. a human reviewer calling flag_for_redesign, twice (no duplicate)
  5. a second run of the same content writing nothing new
  6. the whole log, one line per entry; statuses never 'approved'
"""

import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from src.content.model import Content  # noqa: E402
from src.thumbnails.generator import StubThumbnailGenerator  # noqa: E402
from src.thumbnails.log import ThumbnailLog  # noqa: E402
from src.thumbnails.model import ThumbnailStatus, make_thumbnail_id  # noqa: E402
from src.thumbnails.pipeline import ThumbnailPipelineError, run_thumbnail_pipeline  # noqa: E402

# A real STORY-004 content item. STORY-004 files are only imported here,
# never edited.
CONTENT = Content(
    id="content-sabr-001",
    script_id="script-sabr-001",
    title="The patience of Prophet Ayyub",
    theme="Prophets",
    body=(
        "(Stub draft, not real AI output.) Educational content for: The patience of Prophet Ayyub.",
        "Topics to cover, based on the script: his illness; his patience; his restoration.",
    ),
)


class BadGenerator:
    """DEMO ONLY: stands in for an AI that drew a clickbait title and tried
    to smuggle in a raster image -- exactly what the safety checks exist
    to catch."""

    def generate(self, content):
        from dataclasses import replace
        thumbnail, _ = StubThumbnailGenerator().generate(content)
        bad_title = "You Won't Believe What Happened to Him!"
        bad_svg = (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="1280" height="720">'
            f'<image href="smuggled.png" /></svg>'
        )
        return replace(thumbnail, title=bad_title), bad_svg


def heading(text):
    print(f"\n=== {text} ===")


def main():
    with tempfile.TemporaryDirectory() as tmp:
        log_path = Path(tmp) / "thumbnails.jsonl"
        output_dir = Path(tmp) / "thumbnails"
        log = ThumbnailLog(log_path)
        print("Using a temporary log and output folder (deleted at the end). "
              "The real data/ is not touched.")

        heading("1. A content item turning into an SVG thumbnail")
        result = run_thumbnail_pipeline(StubThumbnailGenerator(), CONTENT, log, output_dir=output_dir)
        thumbnail_id = make_thumbnail_id(CONTENT.id)
        svg_path = output_dir / f"{thumbnail_id}.svg"
        svg_text = svg_path.read_text(encoding="utf-8")
        print(f'Content: "{CONTENT.title}"  (theme: {CONTENT.theme})')
        print(f"Thumbnail file: {svg_path}")
        print(f"File size on disk: {svg_path.stat().st_size} bytes")
        print(f'Declared size: width="1280" height="720" in markup: '
              f'{"1280" in svg_text and "720" in svg_text}')

        heading("2. The thumbnail ends FLAGGED, nothing is approved")
        for reason in result.reasons:
            print(f"  FLAGGED because: [{reason.code.value}] {reason.detail}")
        print("Status is 'flagged' -- never 'approved'. Only a human sets NEEDS_REDESIGN.")

        heading("3. A bad thumbnail: clickbait title + a smuggled <image> tag")
        bad_content = Content(
            id="content-bad-001", script_id="script-bad-001",
            title="You Won't Believe What Happened to Him!", theme="Prophets",
            body=("placeholder",),
        )
        bad_result = run_thumbnail_pipeline(BadGenerator(), bad_content, log, output_dir=output_dir)
        codes = [r.code.value for r in bad_result.reasons]
        print(f"Reasons flagged: {codes}")
        print(f"INAPPROPRIATE present: {'inappropriate' in codes}")
        print(f"CLICKBAIT present: {'clickbait' in codes}")

        heading("4. A human reviewer sends the first thumbnail back for redesign")
        reason = "pattern is too plain; needs a stronger geometric motif"
        added = log.flag_for_redesign(thumbnail_id, reason)
        print(f"flag_for_redesign({thumbnail_id!r}, ...) -> added new line: {added}")
        print(f"  reason recorded: {reason}")
        again = log.flag_for_redesign(thumbnail_id, reason)
        print(f"Doing the exact same redesign flag again -> added new line: {again} (no duplicate)")

        heading("5. Running the same content twice adds nothing new")
        before_lines = len(log.read())
        before_files = len(list(output_dir.glob(f"{thumbnail_id}*.svg")))
        run_thumbnail_pipeline(StubThumbnailGenerator(), CONTENT, log, output_dir=output_dir)
        after_lines = len(log.read())
        after_files = len(list(output_dir.glob(f"{thumbnail_id}*.svg")))
        print(f"Log lines before: {before_lines}   after: {after_lines}")
        print(f"SVG files for this thumbnail before: {before_files}   after: {after_files}")
        print("Unchanged." if (before_lines, before_files) == (after_lines, after_files)
              else "PROBLEM: duplicates were created.")

        heading("6. The whole log")
        entries = log.read()
        for n, entry in enumerate(entries, start=1):
            t = entry["thumbnail"]
            print(f"{n:>2}. {entry['logged_at']}  {t['status']:<16} id: {t['id']}")
            for r in entry["reasons"]:
                print(f"      reason: [{r['code']}] {r['detail']}")
        print(f"\n{len(entries)} log lines in total -- every produced item is on record.")

        statuses = {entry["thumbnail"]["status"] for entry in entries}
        print(f"Statuses in the log: {sorted(statuses)}  (never 'approved')")
        known_statuses = {s.value for s in ThumbnailStatus}
        print(f"All logged statuses are known thumbnail statuses: {statuses <= known_statuses}")


if __name__ == "__main__":
    main()
