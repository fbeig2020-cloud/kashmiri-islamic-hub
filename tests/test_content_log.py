import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from src.content.log import ContentLog, ContentSaveError, UnknownContentError
from src.content.model import Content, ContentStatus
from src.content.review import FlagCode, FlagReason


def a_content(**changes):
    fields = dict(
        id="content-a",
        script_id="script-a",
        title="The patience of Prophet Ayyub",
        theme="Prophets",
        body=("Who Ayyub was.", "How he stayed patient."),
    )
    fields.update(changes)
    return Content(**fields)


class ContentLogTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)
        self.path = self.dir / "data" / "content.jsonl"  # never the real data/
        self.log = ContentLog(self.path)

    def lines(self):
        return self.path.read_text(encoding="utf-8").splitlines()

    # (a) idempotency

    def test_saving_the_same_content_id_and_status_twice_writes_one_line(self):
        content = a_content()

        self.assertTrue(self.log.append(content))
        self.assertFalse(self.log.append(content))

        self.assertEqual(len(self.lines()), 1)

    def test_status_change_is_a_new_line_and_history_is_kept(self):
        content = a_content()

        self.log.append(content)
        self.log.append(replace(content, status=ContentStatus.FLAGGED))

        statuses = [e["content"]["status"] for e in self.log.read()]
        self.assertEqual(statuses, ["draft", "flagged"])

    def test_logged_content_can_be_read_back_in_full(self):
        content = a_content()

        self.log.append(content)
        entry = self.log.read()[0]

        self.assertEqual(entry["content"]["id"], "content-a")
        self.assertEqual(entry["content"]["script_id"], "script-a")
        self.assertEqual(entry["content"]["body"], ["Who Ayyub was.", "How he stayed patient."])
        self.assertEqual(entry["content"]["status"], "draft")
        self.assertEqual(entry["reasons"], [])
        self.assertIn("logged_at", entry)

    # (b) a failing save raises and the content is not treated as saved

    def test_failing_save_raises_an_explicit_error_and_nothing_is_saved(self):
        blocker = self.dir / "data"
        blocker.write_text("not a folder")  # data/ cannot be created: a file is in the way
        content = a_content()

        with self.assertRaises(ContentSaveError) as caught:
            self.log.append(content)

        self.assertIn("content-a", str(caught.exception))
        self.assertEqual(self.log.read(), [])

    def test_failing_write_raises_and_a_retry_after_the_fault_still_saves(self):
        content = a_content()

        with mock.patch("builtins.open", side_effect=PermissionError("disk is read-only")):
            with self.assertRaises(ContentSaveError):
                self.log.append(content)
        self.assertEqual(self.log.read(), [])

        self.assertTrue(self.log.append(content))  # not wrongly remembered as saved
        self.assertEqual(len(self.lines()), 1)

    def test_corrupt_log_makes_the_save_fail_loudly(self):
        self.path.parent.mkdir(parents=True)
        self.path.write_bytes(b'{"key": "x"}\nnot json\n')

        with self.assertRaises(ContentSaveError):
            self.log.append(a_content())

    # (c) flag reasons are stored with each flagged entry

    def test_flag_reasons_are_stored_with_a_flagged_entry(self):
        reasons = (
            FlagReason(FlagCode.POSSIBLE_QURAN, "possible Quran verse: 'surah'"),
            FlagReason(FlagCode.NEEDS_ACCURACY_CHECK, "needs religious accuracy check by a human"),
        )
        flagged = a_content(status=ContentStatus.FLAGGED)

        self.log.append(flagged, reasons)
        entry = self.log.read()[0]

        self.assertEqual(entry["content"]["status"], "flagged")
        self.assertEqual(entry["reasons"], [
            {"code": "possible_quran", "detail": "possible Quran verse: 'surah'"},
            {"code": "needs_accuracy_check", "detail": "needs religious accuracy check by a human"},
        ])

    # crash safety, as in the script log

    def test_truncated_last_line_is_skipped_and_cleaned_up_on_next_save(self):
        self.log.append(a_content())
        with open(self.path, "ab") as f:  # simulate a crash mid-write
            f.write(b'{"key": "content-b:draft", "logged_at": "2026-')

        self.assertEqual([e["content"]["id"] for e in self.log.read()], ["content-a"])

        self.assertTrue(self.log.append(a_content(id="content-c")))
        self.assertEqual([e["content"]["id"] for e in self.log.read()], ["content-a", "content-c"])

    # never approved

    def test_log_never_contains_status_approved(self):
        for status in (ContentStatus.DRAFT, ContentStatus.FLAGGED, ContentStatus.NEEDS_CORRECTION):
            self.log.append(a_content(id=f"content-{status.value}", status=status))

        statuses = [e["content"]["status"] for e in self.log.read()]
        self.assertNotIn("approved", statuses)


class FlagForCorrectionTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = Path(self._tmp.name) / "data" / "content.jsonl"
        self.log = ContentLog(self.path)

    def test_flag_for_correction_appends_a_needs_correction_line(self):
        self.log.append(a_content())

        self.assertTrue(self.log.flag_for_correction("content-a", "verse citation was wrong"))

        entries = self.log.read()
        self.assertEqual(len(entries), 2)
        self.assertEqual(entries[1]["content"]["status"], "needs_correction")
        self.assertEqual(entries[1]["reasons"], [
            {"code": "needs_correction", "detail": "verse citation was wrong"},
        ])

    def test_flag_for_correction_is_idempotent(self):
        self.log.append(a_content())

        self.assertTrue(self.log.flag_for_correction("content-a", "verse citation was wrong"))
        self.assertFalse(self.log.flag_for_correction("content-a", "verse citation was wrong"))

        self.assertEqual(len(self.log.read()), 2)

    def test_flag_for_correction_with_a_different_reason_is_a_new_line(self):
        self.log.append(a_content())

        self.log.flag_for_correction("content-a", "verse citation was wrong")
        self.log.flag_for_correction("content-a", "translation was unclear")

        self.assertEqual(len(self.log.read()), 3)

    def test_flag_for_correction_never_edits_or_deletes_old_lines(self):
        self.log.append(a_content())
        before = self.log.read()[0]

        self.log.flag_for_correction("content-a", "verse citation was wrong")

        after = self.log.read()[0]
        self.assertEqual(before, after)

    def test_flag_for_correction_on_unknown_id_raises(self):
        with self.assertRaises(UnknownContentError):
            self.log.flag_for_correction("content-never-logged", "some reason")

        self.assertEqual(self.log.read(), [])


class DataFolderIsIgnoredTest(unittest.TestCase):
    def test_gitignore_keeps_data_out_of_git(self):
        root = Path(__file__).resolve().parent.parent
        ignored = (root / ".gitignore").read_text(encoding="utf-8").splitlines()

        self.assertIn("data/", [line.strip() for line in ignored])


if __name__ == "__main__":
    unittest.main()
