import tempfile
import unittest
from dataclasses import dataclass
from pathlib import Path

from src.subtitles.log import (
    NotReadyForApprovalError,
    OverlappingTimesError,
    SubtitleLog,
    UnknownSubtitleLineError,
)
from src.subtitles.model import SubtitleLine, SubtitleLineStatus


@dataclass(frozen=True)
class FakeReason:
    code: str
    detail: str


@dataclass(frozen=True)
class FakeResult:
    line: SubtitleLine
    reasons: tuple


class _Code:
    def __init__(self, value):
        self.value = value


def reason(detail="needs human check"):
    return FakeReason(code=_Code("needs_human_check"), detail=detail)


def line(number=1, text="Line text.", status=SubtitleLineStatus.FLAGGED, video_id="video-1", **changes):
    fields = dict(
        id=f"{video_id}-{number}",
        video_id=video_id,
        number=number,
        text=text,
        start=float(number),
        end=float(number) + 1.0,
        status=status,
    )
    fields.update(changes)
    return SubtitleLine(**fields)


def result(**changes):
    the_line = line(**changes)
    return FakeResult(line=the_line, reasons=(reason(),))


def three_line_set(video_id="video-1"):
    return tuple(result(number=n, text=f"Sentence {n}.", video_id=video_id) for n in (1, 2, 3))


class SubtitleLogTest(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.log = SubtitleLog(path=Path(self._dir.name) / "subtitles.jsonl")

    def test_append_then_latest_returns_the_set_in_order(self):
        added = self.log.append_set("video-1", three_line_set())

        self.assertTrue(added)
        latest = self.log.latest("video-1")
        self.assertEqual([l["number"] for l in latest], [1, 2, 3])
        self.assertEqual([l["text"] for l in latest], ["Sentence 1.", "Sentence 2.", "Sentence 3."])

    def test_identical_set_logged_twice_adds_nothing(self):
        self.log.append_set("video-1", three_line_set())
        added_again = self.log.append_set("video-1", three_line_set())

        self.assertFalse(added_again)
        self.assertEqual(len(self.log.read()), 1)

    def test_unknown_video_id_has_no_latest(self):
        self.assertEqual(self.log.latest("no-such-video"), [])

    def test_changing_one_line_keeps_all_lines_in_latest(self):
        self.log.append_set("video-1", three_line_set())
        changed = tuple(
            result(number=n, text=("Sentence TWO changed." if n == 2 else f"Sentence {n}."))
            for n in (1, 2, 3)
        )

        added = self.log.append_set("video-1", changed)

        self.assertTrue(added)
        latest = self.log.latest("video-1")
        self.assertEqual(len(latest), 3)
        self.assertEqual(latest[1]["text"], "Sentence TWO changed.")
        self.assertEqual(latest[0]["text"], "Sentence 1.")
        self.assertEqual(latest[2]["text"], "Sentence 3.")

    def test_version_a_then_b_then_a_again_latest_shows_a(self):
        set_a = three_line_set()
        set_b = tuple(result(number=n, text=f"B sentence {n}.") for n in (1, 2))

        self.log.append_set("video-1", set_a)
        self.log.append_set("video-1", set_b)
        added_a_again = self.log.append_set("video-1", set_a)

        self.assertTrue(added_a_again)
        self.assertEqual(len(self.log.read()), 3)
        latest = self.log.latest("video-1")
        self.assertEqual([l["text"] for l in latest], ["Sentence 1.", "Sentence 2.", "Sentence 3."])

    def test_correction_is_applied_in_latest(self):
        self.log.append_set("video-1", three_line_set())
        a_line = three_line_set()[1].line

        added = self.log.flag_for_correction(
            "video-1", a_line.id, a_line.text, a_line.start, a_line.end, "wrong translation")

        self.assertTrue(added)
        latest = self.log.latest("video-1")
        corrected = next(l for l in latest if l["id"] == a_line.id)
        self.assertEqual(corrected["status"], SubtitleLineStatus.NEEDS_CORRECTION.value)
        self.assertEqual(corrected["reasons"][0]["detail"], "wrong translation")

    def test_correction_for_unknown_line_raises(self):
        self.log.append_set("video-1", three_line_set())

        with self.assertRaises(UnknownSubtitleLineError):
            self.log.flag_for_correction("video-1", "video-1-99", "No such line.", 0.0, 1.0, "bad")

    def test_correction_for_wrong_text_on_a_real_id_raises(self):
        self.log.append_set("video-1", three_line_set())
        a_line = three_line_set()[0].line

        with self.assertRaises(UnknownSubtitleLineError):
            self.log.flag_for_correction(
                "video-1", a_line.id, "This is not the logged text.", a_line.start, a_line.end, "bad")

    def test_same_input_logged_again_after_a_correction_adds_nothing_and_keeps_correction(self):
        self.log.append_set("video-1", three_line_set())
        a_line = three_line_set()[0].line
        self.log.flag_for_correction(
            "video-1", a_line.id, a_line.text, a_line.start, a_line.end, "wrong translation")

        added_again = self.log.append_set("video-1", three_line_set())

        self.assertFalse(added_again)
        latest = self.log.latest("video-1")
        corrected = next(l for l in latest if l["id"] == a_line.id)
        self.assertEqual(corrected["status"], SubtitleLineStatus.NEEDS_CORRECTION.value)

    def test_correcting_the_exact_same_thing_twice_adds_only_one_correction_record(self):
        self.log.append_set("video-1", three_line_set())
        a_line = three_line_set()[0].line

        first = self.log.flag_for_correction(
            "video-1", a_line.id, a_line.text, a_line.start, a_line.end, "wrong translation")
        second = self.log.flag_for_correction(
            "video-1", a_line.id, a_line.text, a_line.start, a_line.end, "wrong translation")

        self.assertTrue(first)
        self.assertFalse(second)

    def test_half_written_set_is_skipped_and_the_earlier_complete_set_is_used(self):
        self.log.append_set("video-1", three_line_set())
        with open(self.log.path, "ab") as f:
            f.write(b'{"kind": "set", "video_id": "video-1", "lines": [{"number": 1')  # no newline

        latest = self.log.latest("video-1")

        self.assertEqual(len(latest), 3)
        self.assertEqual(latest[0]["text"], "Sentence 1.")

    def test_a_save_after_a_half_written_tail_still_works(self):
        self.log.append_set("video-1", three_line_set())
        with open(self.log.path, "ab") as f:
            f.write(b'{"kind": "set", "broken')  # no newline

        set_b = tuple(result(number=n, text=f"B sentence {n}.") for n in (1, 2))
        added = self.log.append_set("video-1", set_b)

        self.assertTrue(added)
        self.assertEqual([l["text"] for l in self.log.latest("video-1")], ["B sentence 1.", "B sentence 2."])

    def test_latest_generated_set_ignores_human_actions(self):
        self.log.append_set("video-1", three_line_set())
        a_line = three_line_set()[0].line
        self.log.flag_for_correction(
            "video-1", a_line.id, a_line.text, a_line.start, a_line.end, "bad translation")

        base = self.log.latest_generated_set("video-1")

        self.assertEqual(len(base), 3)
        self.assertTrue(all(l["status"] == SubtitleLineStatus.FLAGGED.value for l in base))

    def test_has_human_review_is_false_until_a_human_acts(self):
        self.log.append_set("video-1", three_line_set())

        self.assertFalse(self.log.has_human_review("video-1"))

        a_line = three_line_set()[0].line
        self.log.flag_for_correction(
            "video-1", a_line.id, a_line.text, a_line.start, a_line.end, "bad translation")

        self.assertTrue(self.log.has_human_review("video-1"))

    def test_flag_then_fix_then_approve_whole_path(self):
        self.log.append_set("video-1", three_line_set())
        a_line = three_line_set()[1].line

        self.log.flag_for_correction("video-1", a_line.id, a_line.text, a_line.start, a_line.end, "wrong text")
        mid_latest = self.log.latest("video-1")
        flagged = next(l for l in mid_latest if l["id"] == a_line.id)
        self.assertEqual(flagged["status"], SubtitleLineStatus.NEEDS_CORRECTION.value)

        self.log.correct_line(
            "video-1", a_line.id, a_line.text, a_line.start, a_line.end,
            "Fixed sentence 2.", a_line.start, a_line.end, "Aisha", "typo fixed",
            reasons=(reason("needs human check"),),
        )
        after_fix = self.log.latest("video-1")
        fixed = next(l for l in after_fix if l["id"] == a_line.id)
        self.assertEqual(fixed["status"], SubtitleLineStatus.FLAGGED.value)
        self.assertEqual(fixed["text"], "Fixed sentence 2.")

        approved = self.log.approve_line(
            "video-1", a_line.id, "Fixed sentence 2.", a_line.start, a_line.end, "Aisha")
        self.assertTrue(approved)
        after_approval = self.log.latest("video-1")
        final = next(l for l in after_approval if l["id"] == a_line.id)
        self.assertEqual(final["status"], SubtitleLineStatus.APPROVED.value)

    def test_approving_a_needs_correction_line_is_refused(self):
        self.log.append_set("video-1", three_line_set())
        a_line = three_line_set()[0].line
        self.log.flag_for_correction("video-1", a_line.id, a_line.text, a_line.start, a_line.end, "bad")

        with self.assertRaises(NotReadyForApprovalError):
            self.log.approve_line("video-1", a_line.id, a_line.text, a_line.start, a_line.end, "Aisha")

    def test_fix_with_overlapping_times_is_refused(self):
        self.log.append_set("video-1", three_line_set())
        a_line = three_line_set()[0].line
        other_line = three_line_set()[1].line  # starts at 2.0, ends at 3.0

        with self.assertRaises(OverlappingTimesError):
            self.log.correct_line(
                "video-1", a_line.id, a_line.text, a_line.start, a_line.end,
                a_line.text, 1.5, 2.5, "Aisha", "retiming",
            )

    def test_regenerating_the_same_set_after_a_correction_keeps_the_correction(self):
        self.log.append_set("video-1", three_line_set())
        a_line = three_line_set()[0].line
        self.log.flag_for_correction("video-1", a_line.id, a_line.text, a_line.start, a_line.end, "bad")

        self.log.append_set("video-1", three_line_set())  # identical regeneration

        latest = self.log.latest("video-1")
        corrected = next(l for l in latest if l["id"] == a_line.id)
        self.assertEqual(corrected["status"], SubtitleLineStatus.NEEDS_CORRECTION.value)

    def test_doing_the_same_fix_twice_adds_nothing(self):
        self.log.append_set("video-1", three_line_set())
        a_line = three_line_set()[0].line

        first = self.log.correct_line(
            "video-1", a_line.id, a_line.text, a_line.start, a_line.end,
            "New text.", a_line.start, a_line.end, "Aisha", "typo",
        )
        second = self.log.correct_line(
            "video-1", a_line.id, a_line.text, a_line.start, a_line.end,
            "New text.", a_line.start, a_line.end, "Aisha", "typo",
        )

        self.assertTrue(first)
        self.assertFalse(second)

    def test_doing_the_same_approval_twice_adds_nothing(self):
        self.log.append_set("video-1", three_line_set())
        a_line = three_line_set()[0].line

        first = self.log.approve_line("video-1", a_line.id, a_line.text, a_line.start, a_line.end, "Aisha")
        second = self.log.approve_line("video-1", a_line.id, a_line.text, a_line.start, a_line.end, "Aisha")

        self.assertTrue(first)
        self.assertFalse(second)

    def test_fix_for_unknown_line_identity_raises(self):
        self.log.append_set("video-1", three_line_set())
        a_line = three_line_set()[0].line

        with self.assertRaises(UnknownSubtitleLineError):
            self.log.correct_line(
                "video-1", a_line.id, "This is not the current text.", a_line.start, a_line.end,
                "New text.", a_line.start, a_line.end, "Aisha", "typo",
            )

    def test_two_videos_do_not_mix_in_latest(self):
        self.log.append_set("video-1", three_line_set(video_id="video-1"))
        self.log.append_set("video-2", three_line_set(video_id="video-2"))

        latest_1 = self.log.latest("video-1")
        latest_2 = self.log.latest("video-2")

        self.assertTrue(all(l["video_id"] == "video-1" for l in latest_1))
        self.assertTrue(all(l["video_id"] == "video-2" for l in latest_2))


if __name__ == "__main__":
    unittest.main()
