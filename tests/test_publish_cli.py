"""The publish command, and the demo that uses it."""

import contextlib
import importlib.util
import io
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from src.ideas.generator import make_idea
from src.scripts.action_log import ActionLog
from src.scripts.actions import Decision
from src.scripts.audit_log import AuditEvent, AuditLog
from src.scripts.generator import StubScriptGenerator, make_script_id
from src.scripts.log import ScriptLog
from src.scripts.pipeline import run_script_pipeline
from src.scripts.review_queue import ReviewQueue

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
IDEA = make_idea("The story behind a well-known hadith on kindness", "Hadith")
SCRIPT_ID = make_script_id(IDEA.id)


def load(name):
    spec = importlib.util.spec_from_file_location(f"{name}_under_test", SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


cli = load("publish_script")
demo = load("demo_story_013")


def captured(function, *args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = function(*args)
    return code, out.getvalue(), err.getvalue()


class PublishCommandTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name) / "data"  # never the real data/
        self.log = ScriptLog(self.data / "scripts.jsonl")
        run_script_pipeline(StubScriptGenerator(), IDEA, self.log)
        self.managers = self.data / "content_managers.json"
        self.managers.write_text('{"content_managers": ["Aisha"]}', encoding="utf-8")

    def approve(self):
        ReviewQueue(self.log, ActionLog(self.data / "review_actions.jsonl")).review(
            SCRIPT_ID, Decision.APPROVED, "Aisha")

    def publish(self):
        return captured(cli.main, [
            "--data-dir", str(self.data), SCRIPT_ID, "--publisher", "Bilal"])

    def published(self):
        return [e for e in AuditLog(self.data / "audit_log.jsonl").read()
                if e.event == AuditEvent.PUBLISHED]

    def assertFailsCleanly(self, start):
        code, out, err = self.publish()
        self.assertEqual((code, out), (1, ""))
        self.assertTrue(err.startswith(start), err)
        self.assertEqual(err.count("\n"), 1, err)  # one line, so no traceback
        return err

    def test_an_approved_script_is_published_once(self):
        self.approve()

        code, out, err = self.publish()
        self.assertEqual((code, err), (0, ""))
        self.assertIn("Published (a local record only", out)

        code, out, err = self.publish()
        self.assertEqual((code, err), (0, ""))
        self.assertIn("Already published, nothing changed.", out)
        self.assertEqual([(e.script_id, e.actor) for e in self.published()],
                         [(SCRIPT_ID, "Bilal")])

    def test_not_approved_is_refused(self):
        err = self.assertFailsCleanly("Refused: ")

        self.assertIn("not been approved", err)
        self.assertEqual(self.published(), [])

    def test_a_missing_manager_list_is_refused_and_named(self):
        self.approve()
        self.managers.unlink()

        err = self.assertFailsCleanly("Refused: ")

        self.assertIn(str(self.managers), err)
        self.assertEqual(self.published(), [])

    def test_a_broken_audit_log_is_reported_and_named(self):
        (self.data / "audit_log.jsonl").write_bytes(b"not json\n")

        err = self.assertFailsCleanly("Error: ")

        self.assertIn(str(self.data / "audit_log.jsonl"), err)

    def test_an_unexpected_error_shows_its_type_but_not_its_text(self):
        with mock.patch.object(cli, "publish", side_effect=RuntimeError("token=abc123")):
            err = self.assertFailsCleanly("Error: unexpected RuntimeError")

        self.assertNotIn("abc123", err)

    def test_the_real_command_runs_and_refuses_without_a_traceback(self):
        done = subprocess.run(
            [sys.executable, str(SCRIPTS / "publish_script.py"),
             "--data-dir", str(self.data), SCRIPT_ID, "--publisher", "Bilal"],
            capture_output=True, text=True, encoding="utf-8", timeout=60)

        self.assertEqual(done.returncode, 1)
        self.assertTrue(done.stderr.startswith("Refused: "), done.stderr)
        self.assertNotIn("Traceback", done.stderr)

    def test_a_missing_publisher_is_a_typing_error(self):
        with self.assertRaises(SystemExit) as caught:
            captured(cli.main, [SCRIPT_ID])

        self.assertEqual(caught.exception.code, 2)


class DemoTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name) / "demo"

    def make_folder(self, **_):
        self.folder.mkdir()
        return str(self.folder)

    def test_the_demo_runs_and_deletes_its_folder(self):
        with mock.patch.object(demo.tempfile, "mkdtemp", self.make_folder):
            code, out, _ = captured(demo.main)

        self.assertEqual(code, 0, out)
        self.assertIn("STUB, not real AI", out)
        self.assertFalse(self.folder.exists())

    def test_the_folder_is_deleted_even_when_the_demo_crashes(self):
        with mock.patch.object(demo.tempfile, "mkdtemp", self.make_folder), \
                mock.patch.object(demo, "run_flow", side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                captured(demo.main)

        self.assertFalse(self.folder.exists())


if __name__ == "__main__":
    unittest.main()
