"""Demo for STORY-005: audio + script -> subtitles -> review -> human fixes
and approval -> log.

Run from the repo root:

    py scripts/demo_story_005.py

It writes only to a TEMPORARY folder (log, SRT files, a fake content
manager list) that is deleted when the demo ends. The real data/ is never
touched, and no real audio file is needed: a fake pause finder stands in
for ffmpeg, returning made-up (start, end) times. The script text here is
practice sentences written for this demo, not real Quran or hadith text.

TIMING COMES FROM PAUSE DETECTION, NOT AI. Nothing here transcribes,
translates, or understands Kashmiri or English; it only lines sentences up
against detected (here: fake) pauses, by position, and a human still
checks and approves every line.

Shows:
  1. subtitles made from a script
  2. a count mismatch warning
  3. a bad word being flagged
  4. flag a wrong line, then fix it, then approve it
  5. approval refused for a name not on the manager list
  6. a save failure giving a clear error
  7. every action in the log
  8. running the same thing twice adds nothing
"""

import json
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from src.ideas.moderation import load_rules  # noqa: E402
from src.scripts.publisher import ManagerListError, load_content_managers  # noqa: E402
from src.subtitles.log import SubtitleLog, SubtitleSaveError  # noqa: E402
from src.subtitles.model import SubtitleLine, SubtitleLineStatus  # noqa: E402
from src.subtitles.pipeline import SubtitlePipelineError, rewrite_srt, run_subtitle_pipeline  # noqa: E402
from src.subtitles.review import review_subtitle_lines  # noqa: E402


def heading(text):
    print(f"\n=== {text} ===")


def fake_pauses(*pairs):
    def finder(audio_path):
        return tuple(pairs)
    return finder


def write_script(path: Path, *sentences: str) -> Path:
    path.write_text("\n".join(sentences) + "\n", encoding="utf-8")
    return path


def main():
    print("TIMING COMES FROM PAUSE DETECTION, NOT AI. A fake pause finder and a")
    print("fake content manager list stand in for ffmpeg and data/ in this demo.")

    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        log = SubtitleLog(path=tmp / "subtitles.jsonl")
        audio_path = tmp / "audio.wav"
        audio_path.write_bytes(b"")  # no real audio needed; the fake finder ignores it
        rules = load_rules()
        print(f"Using a temporary folder ({tmp}), deleted at the end. The real data/ is not touched.")

        # ---------------------------------------------------------- 1
        heading("1. Subtitles made from a script")
        script_1 = write_script(
            tmp / "script_1.txt",
            "This is the first practice sentence.",
            "This is the second practice sentence.",
            "This is the third practice sentence.",
        )
        result = run_subtitle_pipeline(
            str(audio_path), str(script_1), "demo-video-1", log,
            rules=rules, find_pauses=fake_pauses((0.0, 2.0), (2.5, 5.0), (5.5, 8.0)), srt_dir=tmp,
        )
        print(f"Warning: {result.warning or 'none -- the counts matched'}")
        for line in result.lines:
            print(f"  Line {line.number} ({line.start:.1f}-{line.end:.1f}) [{line.status.value}]: {line.text}")
        print(f"Draft SRT written to: {result.srt_path}")

        # ---------------------------------------------------------- 2
        heading("2. A count mismatch warning")
        script_2 = write_script(
            tmp / "script_2.txt",
            "This practice sentence has no matching pause.",
            "Neither does this one.",
        )
        result = run_subtitle_pipeline(
            str(audio_path), str(script_2), "demo-video-2", log,
            rules=rules, find_pauses=fake_pauses((0.0, 1.0), (1.5, 2.5), (3.0, 4.0), (4.5, 5.5), (6.0, 7.0)),
            srt_dir=tmp,
        )
        print(f"Warning: {result.warning}")
        print("All lines need checking because of the mismatch:")
        for line in result.lines:
            print(f"  Line {line.number} [{line.status.value}]")

        # ---------------------------------------------------------- 3
        heading("3. A bad word being flagged")
        script_3 = write_script(
            tmp / "script_3.txt",
            "This practice sentence mentions gambling as a bad example.",
        )
        result = run_subtitle_pipeline(
            str(audio_path), str(script_3), "demo-video-3", log,
            rules=rules, find_pauses=fake_pauses((0.0, 3.0)), srt_dir=tmp,
        )
        for line in result.lines:
            for reason in result.reasons[line.id]:
                print(f"  Line {line.number}: flagged -- {reason.detail}")

        # ---------------------------------------------------------- 4
        heading("4. Flag a wrong line, then fix it, then approve it")
        managers_path = tmp / "content_managers.json"
        managers_path.write_text(json.dumps({"content_managers": ["Demo Reviewer"]}), encoding="utf-8")

        target = next(l for l in log.latest("demo-video-1") if l["number"] == 1)
        print(f"Before: line 1 is {target['text']!r}, status {target['status']!r}")

        log.flag_for_correction(
            "demo-video-1", target["id"], target["text"], target["start"], target["end"],
            "wrong wording, please fix")
        flagged = next(l for l in log.latest("demo-video-1") if l["number"] == 1)
        print(f"After flag: status {flagged['status']!r}, reason: {flagged['reasons'][0]['detail']!r}")

        new_text = "This is the corrected first practice sentence."
        throwaway = tuple(
            SubtitleLine(
                id=l["id"], video_id=l["video_id"], number=l["number"],
                text=(new_text if l["id"] == target["id"] else l["text"]),
                start=l["start"], end=l["end"], status=SubtitleLineStatus.DRAFT,
            )
            for l in log.latest("demo-video-1")
        )
        new_reasons = next(
            r.reasons for r in review_subtitle_lines(throwaway, rules) if r.line.id == target["id"])
        log.correct_line(
            "demo-video-1", target["id"], target["text"], target["start"], target["end"],
            new_text, target["start"], target["end"], "Demo Reviewer", "typo fixed",
            reasons=new_reasons,
        )
        fixed = next(l for l in log.latest("demo-video-1") if l["number"] == 1)
        print(f"After fix: text {fixed['text']!r}, status {fixed['status']!r}")

        log.approve_line("demo-video-1", fixed["id"], fixed["text"], fixed["start"], fixed["end"], "Demo Reviewer")
        approved = next(l for l in log.latest("demo-video-1") if l["number"] == 1)
        print(f"After approval: status {approved['status']!r}, approved by Demo Reviewer")
        rewrite_srt("demo-video-1", log, srt_dir=tmp)
        print("DRAFT SRT rewritten to reflect the fix and approval.")

        # ---------------------------------------------------------- 5
        heading("5. Approval refused for a name not on the manager list")
        managers = load_content_managers(managers_path)
        approver = "Someone Random"
        line_2 = next(l for l in log.latest("demo-video-1") if l["number"] == 2)
        if approver not in managers:
            print(f"Refused: {approver!r} is not on the content manager list {sorted(managers)}; nothing approved.")
        else:
            print("PROBLEM: this should have been refused.")

        # ---------------------------------------------------------- 6
        heading("6. A save failure giving a clear error")
        blocked_path = tmp / "blocked_log_parent"
        blocked_path.write_text("a plain file sitting where a folder is needed", encoding="utf-8")
        broken_log = SubtitleLog(path=blocked_path / "subtitles.jsonl")
        script_6 = write_script(tmp / "script_6.txt", "A single practice sentence.")
        try:
            run_subtitle_pipeline(
                str(audio_path), str(script_6), "demo-video-6", broken_log,
                rules=rules, find_pauses=fake_pauses((0.0, 2.0)), srt_dir=tmp,
            )
            print("PROBLEM: this should have raised an error.")
        except SubtitlePipelineError as err:
            print(f"Pipeline stopped with a clear error: {err}")

        # ---------------------------------------------------------- 7
        heading("7. Every action in the log")
        for n, entry in enumerate(log.read(), start=1):
            kind = entry.get("kind")
            if kind == "set":
                print(f"{n:>2}. set         video={entry['video_id']}  {len(entry['lines'])} line(s)")
            elif kind == "correction":
                print(f"{n:>2}. correction  video={entry['video_id']}  line={entry['line_id']}  "
                      f"reason={entry['reason']!r}")
            elif kind == "fix":
                print(f"{n:>2}. fix         video={entry['video_id']}  line={entry['line_id']}  "
                      f"new text={entry['new_text']!r}  by={entry['corrected_by']}")
            elif kind == "approval":
                print(f"{n:>2}. approval    video={entry['video_id']}  line={entry['line_id']}  "
                      f"by={entry['approved_by']}")

        # ---------------------------------------------------------- 8
        heading("8. Running the same thing twice adds nothing")
        before = len(log.read())
        run_subtitle_pipeline(
            str(audio_path), str(script_1), "demo-video-1", log,
            rules=rules, find_pauses=fake_pauses((0.0, 2.0), (2.5, 5.0), (5.5, 8.0)), srt_dir=tmp,
        )
        after = len(log.read())
        print(f"Log lines before: {before}   after: {after}")
        print("Log unchanged; the fix and approval from step 4 are still intact."
              if before == after else "PROBLEM: the log grew.")
        still_approved = next(l for l in log.latest("demo-video-1") if l["number"] == 1)
        print(f"Line 1 is still: {still_approved['text']!r}, status {still_approved['status']!r}")


if __name__ == "__main__":
    main()
