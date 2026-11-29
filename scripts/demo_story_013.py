"""Demo for STORY-013: flag -> approve -> publish -> audit trail.

Run from the repo root:

    python scripts/demo_story_013.py

It works only in a TEMPORARY folder that is deleted when the demo ends, never
in the real data/ folder. The scripts come from a stub, not a real AI, all the
names are made up, and "publish" is only a local record.
"""

import contextlib
import json
import shutil
import sys
import tempfile
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPTS_DIR.parent
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(SCRIPTS_DIR))

import publish_script  # noqa: E402  (the command-line scripts, next to this file)
import review_scripts  # noqa: E402
from src.ideas.generator import make_idea  # noqa: E402
from src.scripts.audit_log import AuditLog  # noqa: E402
from src.scripts.generator import StubScriptGenerator  # noqa: E402
from src.scripts.log import ScriptLog  # noqa: E402
from src.scripts.pipeline import run_script_pipeline  # noqa: E402

MANAGER = "Example Manager One"
MANAGERS = [MANAGER, "Example Manager Two"]
NOT_A_MANAGER = "Example Visitor"
PUBLISHER = "Example Publisher"

IDEAS = {
    "A": make_idea("The story behind a well-known hadith on kindness", "Hadith"),
    "B": make_idea("Lessons from Surah Yusuf", "Quran"),
    "C": make_idea("A hadith about being a good neighbour", "Hadith"),
}


class DemoFailed(Exception):
    """A step did not behave as the demo says it will."""


def heading(text):
    print(f"\n=== {text} ===")


def command(module, data, expected_exit, *args):
    """Run a real command-line script, show its output and check the result."""
    name = Path(module.__file__).name
    print(f"\n$ {name} " + " ".join(f'"{a}"' if " " in a else a for a in args))
    with contextlib.redirect_stderr(sys.stdout):
        code = module.main(["--data-dir", str(data), *args])
    print(f"(exit code {code})")
    if code != expected_exit:
        raise DemoFailed(f"{name} gave exit code {code}, expected {expected_exit}")


def generate(log, label):
    result = run_script_pipeline(StubScriptGenerator(), IDEAS[label], log)
    if not result.flagged:
        raise DemoFailed(f"Script {label} was not flagged")
    print(f"Script {label} = {result.script.id}  \"{result.script.title}\"")
    print(f"  {result.script.status.value}: "
          + "; ".join(reason.detail for reason in result.reasons))
    return result.script.id


def print_audit_log(data, labels):
    entries = AuditLog(data / "audit_log.jsonl").read()
    for number, entry in enumerate(entries, start=1):
        print(f"{number}. {entry.at:%H:%M:%S} UTC  {entry.event.value:<19} "
              f"script {labels[entry.script_id]}  by {entry.actor}")
        for key, value in entry.details.items():
            if value:
                if key == "approved_at":
                    value = value[:19].replace("T", " ") + " UTC"
                print(f"     {key.replace('_', ' ')}: {value}")


def run_flow(data):
    data.mkdir(parents=True)
    (data / "content_managers.json").write_text(
        json.dumps({"content_managers": MANAGERS}), encoding="utf-8")
    log = ScriptLog(data / "scripts.jsonl")
    print(f"Content managers for this demo (made up): {', '.join(MANAGERS)}")

    def publish(script_id, expected_exit):
        command(publish_script, data, expected_exit, script_id, "--publisher", PUBLISHER)

    def review(decision, script_id, reviewer, note):
        command(review_scripts, data, 0, decision, script_id,
                "--reviewer", reviewer, "--note", note)

    heading("1. Generate script A; it is flagged. Publishing now is refused")
    a = generate(log, "A")
    publish(a, 1)

    heading("2. A content manager approves A; publishing works")
    review("approve", a, MANAGER, "Checked against the source.")
    publish(a, 0)

    heading("3. Publishing A again adds nothing")
    publish(a, 0)

    heading("4. Script B is rejected; publishing is refused")
    b = generate(log, "B")
    review("reject", b, MANAGER, "No verse is actually given.")
    publish(b, 1)

    heading("5. Script C is approved by someone who is not a manager")
    print("The approval is accepted, but publishing is refused.")
    c = generate(log, "C")
    review("approve", c, NOT_A_MANAGER, "Looks fine to me.")
    publish(c, 1)

    heading("6. The audit log")
    print_audit_log(data, {a: "A", b: "B", c: "C"})
    print("\nRefused publish attempts are not recorded.")


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    print("NOTE: the script maker is a STUB, not real AI. Names are made up.")
    print("\"Publish\" is a local record only; nothing is sent anywhere.")

    folder = Path(tempfile.mkdtemp(prefix="story013-demo-"))
    print(f"Temporary folder: {folder}\nYour real data/ folder is not touched.")
    try:
        run_flow(folder / "data")
    except DemoFailed as err:
        print(f"\nDEMO FAILED: {err}")
        return 1
    finally:
        shutil.rmtree(folder)
        print(f"\nTemporary folder deleted: {not folder.exists()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
