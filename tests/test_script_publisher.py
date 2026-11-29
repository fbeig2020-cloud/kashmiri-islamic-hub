"""The publish gate."""

import json
import tempfile
import unittest
from pathlib import Path

from src.ideas.generator import make_idea
from src.scripts.action_log import ActionLog
from src.scripts.actions import Decision, content_hash
from src.scripts.audit_log import (
    AuditEntry,
    AuditEvent,
    AuditLog,
    AuditSaveError,
)
from src.scripts.generator import StubScriptGenerator, make_script_id
from src.scripts.log import ScriptLog
from src.scripts.pipeline import run_script_pipeline
from src.scripts.publisher import (
    AlreadyPublishedError,
    AuditMissingError,
    ManagerListError,
    NotAManagerError,
    NotApprovedError,
    PublishError,
    load_content_managers,
    publish,
)
from src.scripts.review_queue import AuditSyncError, ReviewQueue

HADITH_IDEA = make_idea("The story behind a well-known hadith on kindness", "Hadith")
CLEAN_IDEA = make_idea("The patience of Prophet Ayyub", "Prophets")
HADITH_ID = make_script_id(HADITH_IDEA.id)
MANAGERS = frozenset({"Aisha"})  # made-up names


class FailsToWrite(AuditLog):
    """The disk write fails for the given event."""

    def __init__(self, path, event):
        super().__init__(path)
        self.event = event.value

    def _write(self, line):
        if json.loads(line)["event"] == self.event:
            raise OSError("disk full")
        super()._write(line)


class SilentlyDrops(AuditLog):
    """Claims all is well but never writes the given event."""

    def __init__(self, path, event):
        super().__init__(path)
        self.event = event

    def append(self, entry):
        return False if entry.event == self.event else super().append(entry)


class PublisherTestCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name) / "data"  # never the real data/
        self.script_log = ScriptLog(self.folder / "scripts.jsonl")
        self.action_log = ActionLog(self.folder / "review_actions.jsonl")
        self.audit_path = self.folder / "audit_log.jsonl"
        self.queue = ReviewQueue(self.script_log, self.action_log)

    def flag(self):
        return run_script_pipeline(
            StubScriptGenerator(), HADITH_IDEA, self.script_log).script

    def approve(self, reviewer="Aisha"):
        script = self.flag()
        self.queue.review(HADITH_ID, Decision.APPROVED, reviewer, "checked")
        return script

    def queue_with(self, audit_log):
        return ReviewQueue(self.script_log, self.action_log, audit_log=audit_log)

    def published(self):
        return [e for e in AuditLog(self.audit_path).read()
                if e.event == AuditEvent.PUBLISHED]

    def assertRefused(self, error, script_id=HADITH_ID, queue=None, managers=MANAGERS,
                      publisher="Bilal"):
        with self.assertRaises(error) as caught:
            publish(queue or self.queue, script_id, publisher, managers)
        self.assertEqual(self.published(), [])
        return str(caught.exception)


class HappyPathTest(PublisherTestCase):
    def test_an_approved_script_is_published_with_the_approval_details(self):
        script = self.approve()

        self.assertTrue(publish(self.queue, HADITH_ID, " Bilal ", MANAGERS))

        [entry] = self.published()
        action = self.action_log.get(HADITH_ID)
        self.assertEqual((entry.script_id, entry.actor, entry.content_hash),
                         (HADITH_ID, "Bilal", content_hash(script)))
        self.assertEqual(entry.details, {
            "approved_by": "Aisha",
            "approved_at": action.decided_at.isoformat(),
            "note": "checked",
        })

    def test_publishing_twice_adds_one_entry(self):
        self.approve()
        publish(self.queue, HADITH_ID, "Bilal", MANAGERS)
        before = self.audit_path.read_bytes()

        self.assertFalse(publish(self.queue, HADITH_ID, "Bilal", MANAGERS))

        self.assertEqual(self.audit_path.read_bytes(), before)

    def test_a_second_publisher_is_refused(self):
        self.approve()
        publish(self.queue, HADITH_ID, "Bilal", MANAGERS)

        with self.assertRaisesRegex(AlreadyPublishedError, "Bilal"):
            publish(self.queue, HADITH_ID, "Careem", MANAGERS)

        self.assertEqual(len(self.published()), 1)


class NotApprovedTest(PublisherTestCase):
    def test_not_approved_yet_is_refused(self):
        self.flag()

        self.assertIn("not been approved", self.assertRefused(NotApprovedError))

    def test_rejected_is_refused(self):
        self.flag()
        self.queue.review(HADITH_ID, Decision.REJECTED, "Aisha")

        self.assertIn("rejected", self.assertRefused(NotApprovedError))

    def test_an_unflagged_or_unknown_script_is_refused(self):
        run_script_pipeline(StubScriptGenerator(), CLEAN_IDEA, self.script_log)

        for script_id in (make_script_id(CLEAN_IDEA.id), "script-nope"):
            with self.subTest(script_id=script_id):
                self.assertRefused(NotApprovedError, script_id=script_id)

    def test_text_changed_after_approval_is_refused(self):
        self.approve()
        line = self.script_log.read()[-1]
        line["script"]["intro"] = "A different introduction."
        with open(self.script_log.path, "a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(line) + "\n")

        self.assertIn("changed", self.assertRefused(NotApprovedError))

    def test_an_approver_who_is_not_a_content_manager_is_refused(self):
        self.approve(reviewer="Careem")

        self.assertIn("Careem", self.assertRefused(NotAManagerError))


class AuditTrailTest(PublisherTestCase):
    def approve_with_the_audit_entry_missing(self):
        self.flag()
        with self.assertRaises(AuditSyncError):
            self.queue_with(FailsToWrite(self.audit_path, AuditEvent.APPROVED)).review(
                HADITH_ID, Decision.APPROVED, "Aisha")

    def test_a_missing_entry_is_filled_by_the_sync_then_published(self):
        self.approve_with_the_audit_entry_missing()

        self.assertTrue(publish(self.queue, HADITH_ID, "Bilal", MANAGERS))

        self.assertEqual(
            [e.event.value for e in AuditLog(self.audit_path).read()],
            ["approval_requested", "approved", "published"])

    def test_a_missing_entry_the_sync_cannot_fill_is_refused(self):
        self.approve_with_the_audit_entry_missing()
        queue = self.queue_with(FailsToWrite(self.audit_path, AuditEvent.APPROVED))

        message = self.assertRefused(AuditSyncError, queue=queue)

        self.assertIn(str(self.audit_path), message)

    def test_an_entry_still_missing_after_a_sync_that_reported_success_is_refused(self):
        for event in (AuditEvent.APPROVAL_REQUESTED, AuditEvent.APPROVED):
            with self.subTest(missing=event.value):
                self.setUp()
                queue = self.queue_with(SilentlyDrops(self.audit_path, event))
                self.flag()
                queue.review(HADITH_ID, Decision.APPROVED, "Aisha")

                message = self.assertRefused(AuditMissingError, queue=queue)

                self.assertIn(event.value.replace("approved", "approved entry"), message)

    def test_an_approved_entry_that_disagrees_with_the_decision_is_refused(self):
        queue = self.queue_with(SilentlyDrops(self.audit_path, AuditEvent.APPROVED))
        script = self.flag()
        queue.review(HADITH_ID, Decision.APPROVED, "Aisha")
        AuditLog(self.audit_path).append(AuditEntry(
            AuditEvent.APPROVED, HADITH_ID, "Careem", content_hash(script),
            details={"note": ""}))

        self.assertRefused(AuditMissingError, queue=queue)

    def test_a_failed_publish_write_raises_and_a_retry_writes_one_entry(self):
        self.approve()
        queue = self.queue_with(FailsToWrite(self.audit_path, AuditEvent.PUBLISHED))

        message = self.assertRefused(AuditSaveError, queue=queue)
        self.assertIn(str(self.audit_path), message)
        self.assertIn("disk full", message)

        self.assertTrue(publish(self.queue, HADITH_ID, "Bilal", MANAGERS))
        self.assertEqual(len(self.published()), 1)


class NamesTest(PublisherTestCase):
    def test_a_blank_publisher_is_refused(self):
        self.approve()

        for publisher in ("  ", None):
            with self.subTest(publisher=publisher):
                self.assertRefused(PublishError, publisher=publisher)

    def test_no_managers_means_nothing_is_published(self):
        self.approve()

        for managers in (frozenset(), None, "Aisha Bilal"):  # a string is not a list
            with self.subTest(managers=managers):
                self.assertRefused(ManagerListError, managers=managers)


class ManagerListTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "content_managers.json"

    def assertUnusable(self):
        with self.assertRaises(ManagerListError) as caught:
            load_content_managers(self.path)
        self.assertIn(str(self.path), str(caught.exception))

    def test_names_are_read_trimmed_even_with_a_byte_order_mark(self):
        self.path.write_text(
            '{"content_managers": [" Aisha ", "Bilal"]}', encoding="utf-8-sig")

        self.assertEqual(load_content_managers(self.path), {"Aisha", "Bilal"})

    def test_a_missing_file_raises(self):
        self.assertUnusable()

    def test_an_unreadable_file_raises(self):
        self.path.mkdir()  # a folder where the file should be
        self.assertUnusable()

    def test_bad_or_empty_content_raises(self):
        for content in ("", "not json", "[]", '["Aisha"]', "{}",
                        '{"content_managers": []}', '{"content_managers": "Aisha"}',
                        '{"content_managers": ["Aisha", " "]}',
                        '{"content_managers": [1]}'):
            with self.subTest(content=content):
                self.path.write_text(content, encoding="utf-8")
                self.assertUnusable()


if __name__ == "__main__":
    unittest.main()
