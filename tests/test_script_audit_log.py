import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from src.scripts.audit_log import (
    AuditConflictError,
    AuditEntry,
    AuditEvent,
    AuditLog,
    AuditSaveError,
)

WHEN = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)


def entry(**changes):
    values = {
        "event": AuditEvent.APPROVED,
        "script_id": "script-1",
        "actor": "Aisha",
        "content_hash": "hash-1",
        "at": WHEN,
        "details": {"note": "Checked. جزاك الله"},
    }
    values.update(changes)
    return AuditEntry(**values)


class AuditLogTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.log = AuditLog(self.dir / "data" / "audit_log.jsonl")

    def test_an_entry_is_saved_and_read_back(self):
        self.assertEqual(self.log.read(), [])
        self.assertTrue(self.log.append(entry()))
        self.assertEqual(AuditLog(self.log.path).read(), [entry()])

    def test_repeating_an_entry_adds_nothing_even_at_a_later_time(self):
        self.log.append(entry())
        before = self.log.path.read_bytes()
        self.assertFalse(self.log.append(entry(at=WHEN + timedelta(days=1), actor=" Aisha ")))
        self.assertEqual(self.log.path.read_bytes(), before)

    def test_a_different_event_or_text_is_a_new_entry(self):
        self.log.append(entry())
        self.assertTrue(self.log.append(entry(event=AuditEvent.PUBLISHED)))
        self.assertTrue(self.log.append(entry(content_hash="hash-2")))
        self.assertTrue(self.log.append(entry(script_id="script-2")))
        self.assertEqual(len(self.log.read()), 4)

    def test_a_conflicting_entry_is_refused_not_dropped(self):
        self.log.append(entry())
        before = self.log.path.read_bytes()
        for change in ({"actor": "Bilal"}, {"details": {"note": "other"}}):
            with self.assertRaises(AuditConflictError):
                self.log.append(entry(**change))
        self.assertEqual(self.log.path.read_bytes(), before)

    def test_a_path_that_cannot_be_written_raises(self):
        blocker = self.dir / "blocker"
        blocker.write_text("a file, not a folder")
        with self.assertRaises(AuditSaveError):
            AuditLog(blocker / "audit_log.jsonl").append(entry())

    def test_a_failed_disk_sync_raises(self):
        with mock.patch("src.scripts.audit_log.os.fsync", side_effect=OSError("disk full")):
            with self.assertRaises(AuditSaveError):
                self.log.append(entry())

    def test_a_half_written_line_is_skipped_then_cut_off(self):
        self.log.append(entry())
        with open(self.log.path, "ab") as f:
            f.write(b'{"event": "publ')
        self.assertEqual(self.log.read(), [entry()])
        self.assertTrue(self.log.append(entry(event=AuditEvent.PUBLISHED)))
        self.assertEqual(self.log.read(), [entry(), entry(event=AuditEvent.PUBLISHED)])

    def test_a_corrupt_complete_line_raises_and_blocks_saving(self):
        self.log.path.parent.mkdir(parents=True)
        self.log.path.write_bytes(b"not json\n")
        with self.assertRaises(ValueError):
            self.log.read()
        with self.assertRaises(AuditSaveError):
            self.log.append(entry())
        self.assertEqual(self.log.path.read_bytes(), b"not json\n")

    def test_incomplete_entries_cannot_be_built(self):
        for change in ({"actor": "  "}, {"script_id": ""}, {"content_hash": ""},
                       {"event": "deleted"}, {"details": {"count": 1}}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                entry(**change)


if __name__ == "__main__":
    unittest.main()
