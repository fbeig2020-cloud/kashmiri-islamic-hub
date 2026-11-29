"""The review queue writes the audit trail, and fills gaps in it."""

import contextlib
import importlib.util
import io
import json
import stat
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from src.ideas.generator import make_idea
from src.scripts.action_log import ActionLog, ActionSaveError
from src.scripts.actions import AlreadyDecidedError, Decision, content_hash
from src.scripts.audit_log import AuditEntry, AuditEvent, AuditLog
from src.scripts.generator import StubScriptGenerator, make_script_id
from src.scripts.log import ScriptLog, ScriptSaveError
from src.scripts.model import ScriptStatus
from src.scripts.pipeline import run_script_pipeline
from src.scripts.review_queue import AuditSyncError, QueueReadError, ReviewQueue

HADITH_IDEA = make_idea("The story behind a well-known hadith on kindness", "Hadith")
VERSE_IDEA = make_idea("Lessons from Surah Yusuf", "Quran")
CLEAN_IDEA = make_idea("The patience of Prophet Ayyub", "Prophets")
HADITH_ID = make_script_id(HADITH_IDEA.id)
VERSE_ID = make_script_id(VERSE_IDEA.id)

_spec = importlib.util.spec_from_file_location(
    "review_cli_for_audit",
    Path(__file__).resolve().parent.parent / "scripts" / "review_scripts.py")
cli = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cli)


class FailsToWrite(AuditLog):
    """A real audit log whose disk write fails for the given events."""

    def __init__(self, path, *events):
        super().__init__(path)
        self.events = {event.value for event in events}

    def _write(self, line):
        if json.loads(line)["event"] in self.events:
            raise OSError("disk full")
        super()._write(line)


class CrashesBeforeFlagging(ScriptLog):
    saves = 0

    def append(self, script, reasons=(), now=None):
        self.saves += 1
        if self.saves == 2:
            raise ScriptSaveError("crash")
        return super().append(script, reasons, now)


class OtherProcessRunsMidAppend(ScriptLog):
    """The pipeline's log. While it saves the flag, another process runs after
    it has checked for an existing line and before it writes its own."""

    def __init__(self, path, other_process):
        super().__init__(path)
        self.other_process = other_process
        self.reads = 0

    def read(self):
        entries = super().read()
        self.reads += 1
        if self.reads == 2:  # 1st read: saving the draft. 2nd: saving the flag.
            self.other_process()
        return entries


class PreApproved:
    def generate(self, idea):
        return replace(StubScriptGenerator().generate(idea), status=ScriptStatus.APPROVED)


class WiringTestCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name) / "data"  # never the real data/
        self.script_log = ScriptLog(self.folder / "scripts.jsonl")
        self.action_log = ActionLog(self.folder / "review_actions.jsonl")
        self.audit_path = self.folder / "audit_log.jsonl"
        self.queue = ReviewQueue(self.script_log, self.action_log)

    def flag(self, idea=HADITH_IDEA):
        return run_script_pipeline(StubScriptGenerator(), idea, self.script_log).script

    def failing_queue(self, *events):
        return ReviewQueue(self.script_log, self.action_log,
                           audit_log=FailsToWrite(self.audit_path, *events))

    def audit(self):
        return AuditLog(self.audit_path).read()

    def events(self):
        return [(e.event.value, e.script_id, e.actor) for e in self.audit()]

    def flag_line_time(self):
        [line] = [e for e in self.script_log.read() if e["script"]["status"] == "flagged"]
        return line["logged_at"]


class HappyPathTest(WiringTestCase):
    def test_a_flagged_script_gets_one_request_entry_with_the_flags_own_time(self):
        script = self.flag()
        run_script_pipeline(StubScriptGenerator(), CLEAN_IDEA, self.script_log)

        self.queue.items()

        [entry] = self.audit()  # nothing for the unflagged script
        self.assertEqual((entry.event, entry.script_id, entry.actor),
                         (AuditEvent.APPROVAL_REQUESTED, HADITH_ID, "system"))
        self.assertEqual(entry.content_hash, content_hash(script))
        self.assertEqual(entry.at.isoformat(), self.flag_line_time())
        self.assertIn("possible_hadith", entry.details["reasons"])

    def test_approve_and_reject_are_recorded_with_their_details(self):
        self.flag()
        self.flag(VERSE_IDEA)

        self.queue.review(HADITH_ID, Decision.APPROVED, " Aisha ", "checked")
        self.queue.review(VERSE_ID, Decision.REJECTED, "Bilal")

        self.assertEqual(self.events(), [
            ("approval_requested", HADITH_ID, "system"),
            ("approval_requested", VERSE_ID, "system"),
            ("approved", HADITH_ID, "Aisha"),
            ("rejected", VERSE_ID, "Bilal"),
        ])
        approved, action = self.audit()[2], self.action_log.get(HADITH_ID)
        self.assertEqual(
            (approved.content_hash, approved.at, approved.details),
            (action.content_hash, action.decided_at, {"note": "checked"}))

    def test_listing_or_repeating_adds_nothing(self):
        self.flag()
        self.queue.review(HADITH_ID, Decision.APPROVED, "Aisha")
        before = self.audit_path.read_bytes()

        self.queue.items()
        self.assertFalse(self.queue.review(HADITH_ID, Decision.APPROVED, "Aisha", "new note"))
        self.assertEqual(self.queue.sync_audit(), [])

        self.assertEqual(self.audit_path.read_bytes(), before)

    def test_the_audit_log_sits_beside_the_decision_log_unless_given(self):
        self.assertEqual(self.queue.audit_log.path, self.audit_path)
        other = AuditLog(self.folder / "elsewhere.jsonl")
        self.flag()

        ReviewQueue(self.script_log, self.action_log, audit_log=other).items()

        self.assertEqual(len(other.read()), 1)
        self.assertFalse(self.audit_path.exists())


class RequestNotLoggedTest(WiringTestCase):
    def test_a_failed_request_write_raises_and_the_next_run_writes_it_once(self):
        self.flag()

        with self.assertRaises(AuditSyncError) as caught:
            self.failing_queue(AuditEvent.APPROVAL_REQUESTED).items()
        self.assertIn(str(self.audit_path), str(caught.exception))
        self.assertIn("disk full", str(caught.exception))
        self.assertEqual(self.audit(), [])

        self.queue.items()
        self.queue.items()
        [entry] = self.audit()
        self.assertEqual(entry.at.isoformat(), self.flag_line_time())

    def test_a_flag_recovered_after_a_crash_gets_its_request_entry(self):
        with self.assertRaises(ScriptSaveError):
            run_script_pipeline(StubScriptGenerator(), HADITH_IDEA,
                                CrashesBeforeFlagging(self.script_log.path))

        self.queue.items()

        self.assertEqual(self.events(), [("approval_requested", HADITH_ID, "system")])


class AuditEntryMissingTest(WiringTestCase):
    def approve_with_a_failing_audit_log(self):
        self.flag()
        with self.assertRaises(AuditSyncError) as caught:
            self.failing_queue(AuditEvent.APPROVED).review(
                HADITH_ID, Decision.APPROVED, "Aisha", "checked")
        self.assertEqual(self.events(), [("approval_requested", HADITH_ID, "system")])
        return str(caught.exception)

    def test_the_error_says_the_decision_was_saved_and_names_the_file(self):
        message = self.approve_with_a_failing_audit_log()

        self.assertIn("was saved", message)
        self.assertIn(str(self.audit_path), message)
        self.assertIn("disk full", message)

    def test_the_next_listing_fills_exactly_one_entry_from_the_stored_decision(self):
        self.approve_with_a_failing_audit_log()

        self.queue.items()
        self.queue.items()

        [entry] = [e for e in self.audit() if e.event == AuditEvent.APPROVED]
        action = self.action_log.get(HADITH_ID)
        self.assertEqual((entry.actor, entry.details, entry.at),
                         ("Aisha", {"note": "checked"}, action.decided_at))

    def test_repeating_the_decision_fills_the_gap_with_the_first_note(self):
        self.approve_with_a_failing_audit_log()

        self.assertFalse(self.queue.review(HADITH_ID, Decision.APPROVED, "Aisha", "typed later"))

        self.assertEqual(self.audit()[-1].event, AuditEvent.APPROVED)
        self.assertEqual(self.audit()[-1].details, {"note": "checked"})

    def test_a_decision_stored_before_this_wiring_is_filled_in(self):
        self.flag()
        self.queue.review(HADITH_ID, Decision.REJECTED, "Bilal")
        self.audit_path.unlink()  # as if no audit log existed back then

        added = self.queue.sync_audit()

        self.assertEqual([e.event.value for e in added], ["approval_requested", "rejected"])
        self.assertEqual(self.audit(), added)

    def test_only_the_first_stored_decision_for_a_script_is_audited(self):
        self.flag()
        self.queue.review(HADITH_ID, Decision.APPROVED, "Aisha")
        second = replace(self.action_log.get(HADITH_ID),
                         decision=Decision.REJECTED, reviewer="Bilal")
        self.action_log._write({  # only a hand edit or two writers could do this
            "script_id": second.script_id, "decision": second.decision.value,
            "reviewer": second.reviewer, "note": second.note,
            "content_hash": second.content_hash,
            "decided_at": second.decided_at.isoformat()})

        self.queue.items()

        self.assertNotIn("rejected", [e.event.value for e in self.audit()])


class StatusNotUpdatedTest(WiringTestCase):
    def test_a_failed_audit_write_leaves_the_decision_in_force(self):
        self.flag()
        with self.assertRaises(AuditSyncError):
            self.failing_queue(AuditEvent.APPROVED).review(
                HADITH_ID, Decision.APPROVED, "Aisha")

        self.assertEqual(self.action_log.get(HADITH_ID).decision, Decision.APPROVED)
        self.assertEqual(self.queue.items()[0].status, "approved")

    def test_a_failed_decision_save_stays_pending_with_no_decision_audited(self):
        self.flag()
        with mock.patch.object(ActionLog, "_write", side_effect=OSError("disk full")):
            with self.assertRaises(ActionSaveError):
                self.queue.review(HADITH_ID, Decision.APPROVED, "Aisha")

        self.assertEqual(self.queue.items()[0].status, "pending")
        self.assertEqual(self.events(), [("approval_requested", HADITH_ID, "system")])


class DuplicateFlagLineTest(WiringTestCase):
    def flag_lines(self):
        return [e for e in self.script_log.read() if e["script"]["status"] == "flagged"]

    def add_flag_line(self, line, **script_changes):
        """Write a flag line directly, as a second writer would. ScriptLog.append
        would skip it."""
        line = {**line, "script": {**line["script"], **script_changes},
                "reasons": [{"code": "blocked_word", "detail": "added later"}]}
        with open(self.script_log.path, "a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(line, ensure_ascii=False) + "\n")

    def test_same_text_with_different_reasons_keeps_working_with_the_first_lines_entry(self):
        log = OtherProcessRunsMidAppend(self.script_log.path, self.queue.items)
        run_script_pipeline(PreApproved(), HADITH_IDEA, log)
        first, second = self.flag_lines()
        self.assertNotEqual(first["reasons"], second["reasons"])

        self.queue.items()
        self.assertTrue(self.queue.review(HADITH_ID, Decision.APPROVED, "Aisha"))

        [request] = [e for e in self.audit() if e.event == AuditEvent.APPROVAL_REQUESTED]
        self.assertEqual(request.at.isoformat(), first["logged_at"])
        self.assertEqual(
            request.details["reasons"],
            "; ".join(f"{r['code']}: {r['detail']}" for r in first["reasons"]))

    def test_different_text_gets_one_request_entry_each(self):
        self.flag()
        [first] = self.flag_lines()
        self.add_flag_line(first, intro="A different introduction.")
        hashes = [content_hash(self.queue.items()[0].script)]  # the later text

        requests = self.audit()
        self.assertEqual(len(requests), 2)
        self.assertEqual(len({e.content_hash for e in requests}), 2)
        self.assertIn(hashes[0], [e.content_hash for e in requests])

        # Each text logged again, with other reasons: still one entry each.
        self.add_flag_line(first)
        self.add_flag_line(first, intro="A different introduction.")
        self.queue.items()
        self.assertEqual(self.audit(), requests)


class ConflictAndBrokenLogTest(WiringTestCase):
    def test_a_different_reviewer_during_a_gap_is_refused_after_the_gap_is_filled(self):
        self.flag()
        with self.assertRaises(AuditSyncError):
            self.failing_queue(AuditEvent.APPROVED).review(
                HADITH_ID, Decision.APPROVED, "Aisha")

        with self.assertRaises(AlreadyDecidedError):
            self.queue.review(HADITH_ID, Decision.REJECTED, "Bilal")

        self.assertEqual(self.events(), [
            ("approval_requested", HADITH_ID, "system"),
            ("approved", HADITH_ID, "Aisha"),
        ])

    def test_an_audit_entry_that_disagrees_raises_and_names_the_file(self):
        script = self.flag()
        AuditLog(self.audit_path).append(AuditEntry(
            AuditEvent.APPROVAL_REQUESTED, HADITH_ID, "someone", content_hash(script)))

        with self.assertRaises(AuditSyncError) as caught:
            self.queue.items()

        self.assertIn(str(self.audit_path), str(caught.exception))
        self.assertIn("already recorded", str(caught.exception))

    def test_a_corrupt_audit_log_blocks_reviewing_and_says_why(self):
        self.flag()
        self.audit_path.write_bytes(b"not json\n")

        for call in (self.queue.items,
                     lambda: self.queue.review(HADITH_ID, Decision.APPROVED, "Aisha")):
            with self.assertRaises(AuditSyncError) as caught:
                call()
            self.assertIn(str(self.audit_path), str(caught.exception))
            self.assertIn("line 1 is corrupt", str(caught.exception))
        self.assertFalse(self.action_log.path.exists())

    def test_a_read_only_audit_log_stops_a_new_decision_being_saved(self):
        self.flag()
        self.queue.items()
        self.audit_path.chmod(stat.S_IREAD)
        self.addCleanup(self.audit_path.chmod, stat.S_IREAD | stat.S_IWRITE)

        with self.assertRaises(AuditSyncError) as caught:
            self.queue.review(HADITH_ID, Decision.APPROVED, "Aisha")

        self.assertIn(str(self.audit_path), str(caught.exception))
        self.assertFalse(self.action_log.path.exists())

    def test_a_corrupt_audit_log_is_reported_even_with_nothing_to_write(self):
        self.folder.mkdir(parents=True)
        self.audit_path.write_bytes(b"not json\n")

        with self.assertRaises(AuditSyncError):
            self.queue.items()

    def test_the_command_line_reports_a_broken_audit_log_without_a_traceback(self):
        self.flag()
        self.audit_path.mkdir()  # a folder where the file should be

        for args in (["list"], ["approve", HADITH_ID, "--reviewer", "Aisha"]):
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = cli.main(["--data-dir", str(self.folder), *args])

            self.assertEqual(code, 1)
            self.assertTrue(err.getvalue().startswith("Error: The audit log "), err.getvalue())
            self.assertIn(str(self.audit_path), err.getvalue())
            self.assertNotIn("Traceback", err.getvalue())

    def test_an_unreadable_flag_time_is_reported_as_a_script_log_problem(self):
        self.flag()
        text = self.script_log.path.read_text(encoding="utf-8")
        self.script_log.path.write_text(
            text.replace('"logged_at"', '"when"'), encoding="utf-8")

        with self.assertRaisesRegex(QueueReadError, "script log"):
            self.queue.items()


if __name__ == "__main__":
    unittest.main()
