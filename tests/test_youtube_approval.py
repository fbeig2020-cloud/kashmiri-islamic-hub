import tempfile
import unittest
from pathlib import Path
from unittest import mock

from src.scripts.publisher import ManagerListError
from src.thumbnails.model import ThumbnailStatus
from src.youtube.approval import (
    Decision,
    InvalidReviewerError,
    NotAManagerError,
    Privacy,
    ThumbnailNeedsRedesignError,
    VideoApprovalRequest,
    approve,
    fingerprint_request,
    is_approved,
    reject,
)
from src.youtube.approval_log import ApprovalConflictError, ApprovalLog
from src.youtube.fingerprint import FingerprintError

MANAGERS = frozenset({"Aisha Manager"})
NOT_A_MANAGER = "Random Person"


class VideoApprovalTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmp.name)
        self.log = ApprovalLog(self.tmp_path / "youtube_approval_log.jsonl")
        self.request = self._make_request()

    def tearDown(self):
        self._tmp.cleanup()

    def _make_request(self, video_id="vid-1", title="Title", description="Desc",
                       privacy=Privacy.PRIVATE):
        video = self.tmp_path / f"{video_id}.mp4"
        thumb = self.tmp_path / f"{video_id}.png"
        srt = self.tmp_path / f"{video_id}.srt"
        video.write_bytes(b"video bytes")
        thumb.write_bytes(b"thumb bytes")
        srt.write_text("1\n00:00:00,000 --> 00:00:01,000\nHello\n")
        return VideoApprovalRequest(
            video_id=video_id, video_path=str(video), thumbnail_path=str(thumb),
            subtitle_path=str(srt), title=title, description=description, privacy=privacy,
        )

    # -- approving --

    def test_approve_by_a_manager_records_it_and_is_approved(self):
        approved = approve(self.request, "Aisha Manager", self.log,
                            thumbnail_status=ThumbnailStatus.FLAGGED, managers=MANAGERS)

        self.assertTrue(approved)
        self.assertTrue(is_approved(self.request, self.log))

    def test_not_approved_before_any_decision(self):
        self.assertFalse(is_approved(self.request, self.log))

    def test_reject_records_and_video_stays_not_approved(self):
        reject(self.request, "Aisha Manager", self.log, managers=MANAGERS)

        self.assertFalse(is_approved(self.request, self.log))

    # -- only a content manager --

    def test_approve_by_a_non_manager_is_refused(self):
        with self.assertRaises(NotAManagerError):
            approve(self.request, NOT_A_MANAGER, self.log,
                    thumbnail_status=ThumbnailStatus.FLAGGED, managers=MANAGERS)
        self.assertFalse(is_approved(self.request, self.log))

    def test_blank_reviewer_is_refused(self):
        with self.assertRaises(InvalidReviewerError):
            approve(self.request, "   ", self.log,
                    thumbnail_status=ThumbnailStatus.FLAGGED, managers=MANAGERS)

    def test_approve_with_explicit_managers_list(self):
        approved = approve(self.request, "Aisha Manager", self.log,
                            thumbnail_status=ThumbnailStatus.FLAGGED, managers=MANAGERS)
        self.assertTrue(approved)

    def test_missing_manager_list_propagates(self):
        # managers=None makes approve() load the real manager list; stand in
        # for "the list is missing" instead of depending on your actual
        # data/content_managers.json not existing.
        with mock.patch(
            "src.youtube.approval.load_content_managers",
            side_effect=ManagerListError("no manager list found"),
        ):
            with self.assertRaises(ManagerListError):
                approve(self.request, "Aisha Manager", self.log,
                        thumbnail_status=ThumbnailStatus.FLAGGED, managers=None)

    # -- thumbnail needs redesign --

    def test_approve_refused_when_thumbnail_needs_redesign(self):
        with self.assertRaises(ThumbnailNeedsRedesignError):
            approve(self.request, "Aisha Manager", self.log,
                    thumbnail_status=ThumbnailStatus.NEEDS_REDESIGN, managers=MANAGERS)
        self.assertFalse(is_approved(self.request, self.log))

    def test_reject_allowed_even_when_thumbnail_needs_redesign(self):
        recorded = reject(self.request, "Aisha Manager", self.log, managers=MANAGERS)
        self.assertTrue(recorded)

    # -- tied to the exact files/text --

    def test_changing_the_title_breaks_the_approval(self):
        approve(self.request, "Aisha Manager", self.log,
                thumbnail_status=ThumbnailStatus.FLAGGED, managers=MANAGERS)

        changed = self._make_request(video_id="vid-1", title="A different title")
        self.assertFalse(is_approved(changed, self.log))

    def test_changing_the_video_bytes_breaks_the_approval(self):
        approve(self.request, "Aisha Manager", self.log,
                thumbnail_status=ThumbnailStatus.FLAGGED, managers=MANAGERS)

        Path(self.request.video_path).write_bytes(b"different video bytes")
        self.assertFalse(is_approved(self.request, self.log))

    def test_changing_privacy_breaks_the_approval(self):
        approve(self.request, "Aisha Manager", self.log,
                thumbnail_status=ThumbnailStatus.FLAGGED, managers=MANAGERS)

        changed = self._make_request(video_id="vid-1", privacy=Privacy.UNLISTED)
        self.assertFalse(is_approved(changed, self.log))

    def test_fingerprint_is_stable_for_the_same_inputs(self):
        self.assertEqual(fingerprint_request(self.request), fingerprint_request(self.request))

    # -- decisions are final --

    def test_repeating_the_identical_decision_is_a_no_op(self):
        first = approve(self.request, "Aisha Manager", self.log,
                         thumbnail_status=ThumbnailStatus.FLAGGED, managers=MANAGERS)
        second = approve(self.request, "Aisha Manager", self.log,
                          thumbnail_status=ThumbnailStatus.FLAGGED, managers=MANAGERS)

        self.assertTrue(first)
        self.assertFalse(second)

    def test_a_different_reviewer_for_the_same_combination_is_refused(self):
        other_managers = frozenset({"Aisha Manager", "Bilal Manager"})
        approve(self.request, "Aisha Manager", self.log,
                thumbnail_status=ThumbnailStatus.FLAGGED, managers=other_managers)

        with self.assertRaises(ApprovalConflictError):
            approve(self.request, "Bilal Manager", self.log,
                    thumbnail_status=ThumbnailStatus.FLAGGED, managers=other_managers)

    def test_approving_then_rejecting_the_same_combination_is_refused(self):
        approve(self.request, "Aisha Manager", self.log,
                thumbnail_status=ThumbnailStatus.FLAGGED, managers=MANAGERS)

        with self.assertRaises(ApprovalConflictError):
            reject(self.request, "Aisha Manager", self.log, managers=MANAGERS)

    # -- missing files --

    def test_missing_video_file_raises_fingerprint_error(self):
        Path(self.request.video_path).unlink()

        with self.assertRaises(FingerprintError):
            approve(self.request, "Aisha Manager", self.log,
                    thumbnail_status=ThumbnailStatus.FLAGGED, managers=MANAGERS)

    def test_is_approved_is_false_when_a_file_later_goes_missing(self):
        approve(self.request, "Aisha Manager", self.log,
                thumbnail_status=ThumbnailStatus.FLAGGED, managers=MANAGERS)

        Path(self.request.subtitle_path).unlink()

        self.assertFalse(is_approved(self.request, self.log))

    # -- fail closed on a broken log --

    def test_is_approved_is_false_when_the_log_is_corrupt(self):
        approve(self.request, "Aisha Manager", self.log,
                thumbnail_status=ThumbnailStatus.FLAGGED, managers=MANAGERS)

        with open(self.log.path, "ab") as f:
            f.write(b"{not valid json\n")

        self.assertFalse(is_approved(self.request, self.log))


if __name__ == "__main__":
    unittest.main()
