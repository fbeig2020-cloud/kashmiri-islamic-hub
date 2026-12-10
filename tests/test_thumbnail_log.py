import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from src.thumbnails.log import ThumbnailLog, ThumbnailSaveError, UnknownThumbnailError
from src.thumbnails.model import Thumbnail, ThumbnailStatus
from src.thumbnails.safety import FlagCode, FlagReason


def a_thumbnail(**changes):
    fields = dict(
        id="thumb-a",
        content_id="content-a",
        title="Sabr",
        theme="Patience",
        svg_path="data/thumbnails/thumb-a.svg",
    )
    fields.update(changes)
    return Thumbnail(**fields)


class ThumbnailLogTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)
        self.path = self.dir / "data" / "thumbnails.jsonl"  # never the real data/
        self.log = ThumbnailLog(self.path)

    def lines(self):
        return self.path.read_text(encoding="utf-8").splitlines()

    # (a) idempotency

    def test_saving_the_same_thumbnail_id_and_status_twice_writes_one_line(self):
        thumbnail = a_thumbnail()

        self.assertTrue(self.log.append(thumbnail))
        self.assertFalse(self.log.append(thumbnail))

        self.assertEqual(len(self.lines()), 1)

    def test_status_change_is_a_new_line_and_history_is_kept(self):
        thumbnail = a_thumbnail()

        self.log.append(thumbnail)
        self.log.append(replace(thumbnail, status=ThumbnailStatus.FLAGGED))

        statuses = [e["thumbnail"]["status"] for e in self.log.read()]
        self.assertEqual(statuses, ["draft", "flagged"])

    def test_logged_thumbnail_can_be_read_back_in_full(self):
        thumbnail = a_thumbnail()

        self.log.append(thumbnail)
        entry = self.log.read()[0]

        self.assertEqual(entry["thumbnail"]["id"], "thumb-a")
        self.assertEqual(entry["thumbnail"]["content_id"], "content-a")
        self.assertEqual(entry["thumbnail"]["title"], "Sabr")
        self.assertEqual(entry["thumbnail"]["theme"], "Patience")
        self.assertEqual(entry["thumbnail"]["svg_path"], "data/thumbnails/thumb-a.svg")
        self.assertEqual(entry["thumbnail"]["status"], "draft")
        self.assertEqual(entry["reasons"], [])
        self.assertIn("logged_at", entry)

    # (b) a failing save raises and the thumbnail is not treated as saved

    def test_failing_save_raises_an_explicit_error_and_nothing_is_saved(self):
        blocker = self.dir / "data"
        blocker.write_text("not a folder")  # data/ cannot be created: a file is in the way
        thumbnail = a_thumbnail()

        with self.assertRaises(ThumbnailSaveError) as caught:
            self.log.append(thumbnail)

        self.assertIn("thumb-a", str(caught.exception))
        self.assertEqual(self.log.read(), [])

    def test_failing_write_raises_and_a_retry_after_the_fault_still_saves(self):
        thumbnail = a_thumbnail()

        with mock.patch("builtins.open", side_effect=PermissionError("disk is read-only")):
            with self.assertRaises(ThumbnailSaveError):
                self.log.append(thumbnail)
        self.assertEqual(self.log.read(), [])

        self.assertTrue(self.log.append(thumbnail))  # not wrongly remembered as saved
        self.assertEqual(len(self.lines()), 1)

    def test_corrupt_log_makes_the_save_fail_loudly(self):
        self.path.parent.mkdir(parents=True)
        self.path.write_bytes(b'{"key": "x"}\nnot json\n')

        with self.assertRaises(ThumbnailSaveError):
            self.log.append(a_thumbnail())

    def test_half_written_last_line_is_skipped_not_a_crash(self):
        self.log.append(a_thumbnail())
        with open(self.path, "ab") as f:
            f.write(b'{"key": "partial", "thumb')  # no trailing newline

        entries = self.log.read()  # must not raise

        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["thumbnail"]["id"], "thumb-a")

        # the next write cleans up the partial tail and appends cleanly
        self.log.append(replace(a_thumbnail(), status=ThumbnailStatus.FLAGGED))
        self.assertEqual(len(self.log.read()), 2)

    # (c) flag reasons are stored with each flagged entry

    def test_flag_reasons_are_stored_with_a_flagged_entry(self):
        thumbnail = replace(a_thumbnail(), status=ThumbnailStatus.FLAGGED)
        reasons = (FlagReason(FlagCode.PRE_PUBLISH_REVIEW, "needs human review before publishing"),)

        self.log.append(thumbnail, reasons)
        entry = self.log.read()[0]

        self.assertEqual(
            entry["reasons"],
            [{"code": "pre_publish_review", "detail": "needs human review before publishing"}],
        )

    # (d) flag_for_redesign

    def test_flag_for_redesign_adds_a_needs_redesign_line(self):
        self.log.append(a_thumbnail())

        self.assertTrue(self.log.flag_for_redesign("thumb-a", "pattern looks like a face"))

        entries = self.log.read()
        self.assertEqual(len(entries), 2)
        self.assertEqual(entries[1]["thumbnail"]["status"], "needs_redesign")
        self.assertEqual(entries[1]["reasons"][0]["detail"], "pattern looks like a face")

    def test_flag_for_redesign_never_edits_old_lines(self):
        self.log.append(a_thumbnail())
        before = self.lines()[0]

        self.log.flag_for_redesign("thumb-a", "pattern looks like a face")

        self.assertEqual(self.lines()[0], before)

    def test_flag_for_redesign_twice_with_same_reason_adds_nothing(self):
        self.log.append(a_thumbnail())

        self.assertTrue(self.log.flag_for_redesign("thumb-a", "pattern looks like a face"))
        self.assertFalse(self.log.flag_for_redesign("thumb-a", "pattern looks like a face"))

        self.assertEqual(len(self.log.read()), 2)

    def test_flag_for_redesign_with_different_reason_adds_a_new_line(self):
        self.log.append(a_thumbnail())

        self.log.flag_for_redesign("thumb-a", "pattern looks like a face")
        self.log.flag_for_redesign("thumb-a", "colours too bright")

        self.assertEqual(len(self.log.read()), 3)

    def test_flag_for_redesign_for_unknown_id_raises(self):
        with self.assertRaises(UnknownThumbnailError):
            self.log.flag_for_redesign("thumb-never-logged", "some reason")

    def test_flag_for_redesign_with_blank_reason_raises(self):
        self.log.append(a_thumbnail())

        with self.assertRaises(ValueError):
            self.log.flag_for_redesign("thumb-a", "")

        with self.assertRaises(ValueError):
            self.log.flag_for_redesign("thumb-a", "   ")


if __name__ == "__main__":
    unittest.main()
