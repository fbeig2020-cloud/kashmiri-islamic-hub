import tempfile
import unittest
from pathlib import Path
from unittest import mock

from src.scripts.publisher import ManagerListError
from src.thumbnails.model import ThumbnailStatus
from src.youtube.approval import (
    InvalidReviewerError,
    NotAManagerError,
    Privacy,
    VideoApprovalRequest,
    approve,
)
from src.youtube.approval_log import ApprovalLog
from src.youtube.client import KnownRejectionError, UnknownOutcomeError
from src.youtube.fake_client import FAKE_VIDEO_ID, FakeYouTubeClient
from src.youtube.fingerprint import hash_file
from src.youtube.upload import (
    AlreadyUploadedError,
    ManualResolution,
    NoSuchVideoUploadError,
    NotApprovedError,
    ThumbnailNeedsRedesignError,
    UnresolvedUploadError,
    UploadPermanentFailureError,
    UploadUnknownOutcomeError,
    record_manual_resolution,
    upload_subtitles,
    upload_thumbnail,
    upload_video,
)
from src.youtube.upload_log import (
    FAILED,
    STARTED,
    SUCCEEDED,
    UNKNOWN,
    UploadLog,
    UploadLogEntry,
    UploadSaveError,
)

MANAGERS = frozenset({"Aisha Manager"})


class VideoUploadTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmp.name)
        self.approval_log = ApprovalLog(self.tmp_path / "approval.jsonl")
        self.upload_log = UploadLog(self.tmp_path / "upload.jsonl")
        self.request = self._make_request()

    def tearDown(self):
        self._tmp.cleanup()

    def _make_request(self, video_id="vid-1"):
        video = self.tmp_path / f"{video_id}.mp4"
        thumb = self.tmp_path / f"{video_id}.png"
        srt = self.tmp_path / f"{video_id}.srt"
        video.write_bytes(b"video bytes")
        thumb.write_bytes(b"thumb bytes")
        srt.write_text("1\n00:00:00,000 --> 00:00:01,000\nHello\n")
        return VideoApprovalRequest(
            video_id=video_id, video_path=str(video), thumbnail_path=str(thumb),
            subtitle_path=str(srt), title="Title", description="Desc",
            privacy=Privacy.PRIVATE,
        )

    def _approve(self, request=None):
        approve(request or self.request, "Aisha Manager", self.approval_log,
                thumbnail_status=ThumbnailStatus.FLAGGED, managers=MANAGERS)

    # -- the happy path --

    def test_approved_video_uploads_and_returns_youtube_id(self):
        self._approve()
        client = FakeYouTubeClient()

        youtube_video_id = upload_video(
            self.request, self.approval_log, ThumbnailStatus.FLAGGED, self.upload_log, client)

        self.assertEqual(youtube_video_id, FAKE_VIDEO_ID)
        statuses = [e.status for e in self.upload_log.read()]
        self.assertEqual(statuses, [STARTED, SUCCEEDED])

    def test_thumbnail_and_subtitles_upload_after_video(self):
        self._approve()
        client = FakeYouTubeClient()
        upload_video(self.request, self.approval_log, ThumbnailStatus.FLAGGED, self.upload_log, client)

        upload_thumbnail(self.request, self.upload_log, client)
        upload_subtitles(self.request, self.upload_log, client)

        kinds_called = [name for name, _ in client.calls]
        self.assertEqual(kinds_called, ["upload_video", "set_thumbnail", "upload_captions"])

    def test_privacy_is_sent_as_private(self):
        self._approve()
        client = FakeYouTubeClient()

        upload_video(self.request, self.approval_log, ThumbnailStatus.FLAGGED, self.upload_log, client)

        _, kwargs = client.calls[0]
        self.assertEqual(kwargs["privacy"], "private")

    # -- refusals before any upload happens --

    def test_refuses_when_not_approved(self):
        client = FakeYouTubeClient()

        with self.assertRaises(NotApprovedError):
            upload_video(self.request, self.approval_log, ThumbnailStatus.FLAGGED, self.upload_log, client)
        self.assertEqual(client.calls, [])

    def test_refuses_when_approved_but_file_changed_since(self):
        self._approve()
        Path(self.request.video_path).write_bytes(b"different bytes now")
        client = FakeYouTubeClient()

        with self.assertRaises(NotApprovedError):
            upload_video(self.request, self.approval_log, ThumbnailStatus.FLAGGED, self.upload_log, client)
        self.assertEqual(client.calls, [])

    def test_refuses_when_thumbnail_needs_redesign_right_now(self):
        self._approve()
        client = FakeYouTubeClient()

        with self.assertRaises(ThumbnailNeedsRedesignError):
            upload_video(self.request, self.approval_log, ThumbnailStatus.NEEDS_REDESIGN,
                         self.upload_log, client)
        self.assertEqual(client.calls, [])

    def test_never_uploads_the_same_video_fingerprint_twice_once_succeeded(self):
        self._approve()
        client = FakeYouTubeClient()
        upload_video(self.request, self.approval_log, ThumbnailStatus.FLAGGED, self.upload_log, client)

        with self.assertRaises(AlreadyUploadedError):
            upload_video(self.request, self.approval_log, ThumbnailStatus.FLAGGED, self.upload_log, client)
        # only the first call's single attempt reached the client
        self.assertEqual(len(client.calls), 1)

    def test_succeeded_blocks_retry_even_after_reapproval_with_new_title(self):
        self._approve()
        client = FakeYouTubeClient()
        upload_video(self.request, self.approval_log, ThumbnailStatus.FLAGGED, self.upload_log, client)

        reworded = VideoApprovalRequest(
            video_id=self.request.video_id, video_path=self.request.video_path,
            thumbnail_path=self.request.thumbnail_path, subtitle_path=self.request.subtitle_path,
            title="A brand new title", description=self.request.description,
            privacy=self.request.privacy,
        )
        self._approve(reworded)

        with self.assertRaises(AlreadyUploadedError):
            upload_video(reworded, self.approval_log, ThumbnailStatus.FLAGGED, self.upload_log, client)

    def test_started_log_failure_prevents_calling_the_client(self):
        self._approve()
        client = FakeYouTubeClient()

        class BrokenLog(UploadLog):
            def append(self, entry):
                raise UploadSaveError("disk is full")

        with self.assertRaises(UploadSaveError):
            upload_video(self.request, self.approval_log, ThumbnailStatus.FLAGGED,
                         BrokenLog(self.tmp_path / "broken.jsonl"), client)
        self.assertEqual(client.calls, [])

    # -- known rejection: safe to retry, limited times --

    def test_known_rejection_is_retried_and_can_still_succeed(self):
        self._approve()
        client = FakeYouTubeClient(video_outcomes=[KnownRejectionError("quota"), "succeeded"])

        youtube_video_id = upload_video(
            self.request, self.approval_log, ThumbnailStatus.FLAGGED, self.upload_log, client)

        self.assertEqual(youtube_video_id, FAKE_VIDEO_ID)
        self.assertEqual(len(client.calls), 2)
        statuses = [e.status for e in self.upload_log.read()]
        self.assertEqual(statuses, [STARTED, FAILED, STARTED, SUCCEEDED])

    def test_known_rejection_exhausting_retries_raises_permanent_failure(self):
        self._approve()
        client = FakeYouTubeClient(video_outcomes=[KnownRejectionError("quota")])

        with self.assertRaises(UploadPermanentFailureError):
            upload_video(self.request, self.approval_log, ThumbnailStatus.FLAGGED,
                         self.upload_log, client, max_attempts=3)

        self.assertEqual(len(client.calls), 3)
        statuses = [e.status for e in self.upload_log.read()]
        self.assertEqual(statuses, [STARTED, FAILED] * 3)

    def test_last_result_failed_allows_a_later_retry_which_can_succeed(self):
        self._approve()
        client = FakeYouTubeClient(video_outcomes=[KnownRejectionError("quota")])
        with self.assertRaises(UploadPermanentFailureError):
            upload_video(self.request, self.approval_log, ThumbnailStatus.FLAGGED,
                         self.upload_log, client, max_attempts=1)

        # last result is "failed" -- a fresh call is allowed, and approval
        # is checked again (it still holds here)
        client2 = FakeYouTubeClient()
        youtube_video_id = upload_video(
            self.request, self.approval_log, ThumbnailStatus.FLAGGED, self.upload_log, client2)
        self.assertEqual(youtube_video_id, FAKE_VIDEO_ID)

    def test_retry_after_failed_still_checks_approval_again(self):
        self._approve()
        client = FakeYouTubeClient(video_outcomes=[KnownRejectionError("quota")])
        with self.assertRaises(UploadPermanentFailureError):
            upload_video(self.request, self.approval_log, ThumbnailStatus.FLAGGED,
                         self.upload_log, client, max_attempts=1)

        # the file changes after the failed attempt, so approval no longer matches
        Path(self.request.video_path).write_bytes(b"changed after the failed attempt")
        with self.assertRaises(NotApprovedError):
            upload_video(self.request, self.approval_log, ThumbnailStatus.FLAGGED,
                         self.upload_log, client)

    # -- unknown outcome: never retried automatically --

    def test_timeout_is_logged_unknown_and_not_retried(self):
        self._approve()
        client = FakeYouTubeClient(video_outcomes=[UnknownOutcomeError("timed out")])

        with self.assertRaises(UploadUnknownOutcomeError):
            upload_video(self.request, self.approval_log, ThumbnailStatus.FLAGGED,
                         self.upload_log, client, max_attempts=3)

        self.assertEqual(len(client.calls), 1)  # never retried
        statuses = [e.status for e in self.upload_log.read()]
        self.assertEqual(statuses, [STARTED, UNKNOWN])

    def test_an_unexpected_crash_is_also_treated_as_unknown(self):
        self._approve()
        client = FakeYouTubeClient(video_outcomes=[RuntimeError("the client crashed")])

        with self.assertRaises(UploadUnknownOutcomeError):
            upload_video(self.request, self.approval_log, ThumbnailStatus.FLAGGED,
                         self.upload_log, client)

        self.assertEqual(len(client.calls), 1)
        statuses = [e.status for e in self.upload_log.read()]
        self.assertEqual(statuses, [STARTED, UNKNOWN])

    def test_unknown_outcome_blocks_future_attempts_until_resolved(self):
        self._approve()
        client = FakeYouTubeClient(video_outcomes=[UnknownOutcomeError("timed out")])
        with self.assertRaises(UploadUnknownOutcomeError):
            upload_video(self.request, self.approval_log, ThumbnailStatus.FLAGGED, self.upload_log, client)

        with self.assertRaises(UnresolvedUploadError):
            upload_video(self.request, self.approval_log, ThumbnailStatus.FLAGGED, self.upload_log, client)

    def test_started_with_no_result_blocks_future_attempts_until_resolved(self):
        self._approve()
        video_hash = hash_file(self.request.video_path)
        # simulate a crash: "started" was logged but nothing followed it
        self.upload_log.append(
            UploadLogEntry(video_hash=video_hash, kind="video", attempt=1, status=STARTED))
        client = FakeYouTubeClient()

        with self.assertRaises(UnresolvedUploadError):
            upload_video(self.request, self.approval_log, ThumbnailStatus.FLAGGED, self.upload_log, client)
        self.assertEqual(client.calls, [])

    # -- manual resolution, after a human checks YouTube Studio --

    def test_resolution_not_on_youtube_allows_a_fresh_upload(self):
        self._approve()
        client = FakeYouTubeClient(video_outcomes=[UnknownOutcomeError("timed out")])
        with self.assertRaises(UploadUnknownOutcomeError):
            upload_video(self.request, self.approval_log, ThumbnailStatus.FLAGGED, self.upload_log, client)

        video_hash = hash_file(self.request.video_path)
        record_manual_resolution(
            self.upload_log, video_hash, ManualResolution.NOT_ON_YOUTUBE, "Aisha Manager",
            managers=MANAGERS)

        client2 = FakeYouTubeClient()  # a clean client whose next call succeeds
        youtube_video_id = upload_video(
            self.request, self.approval_log, ThumbnailStatus.FLAGGED, self.upload_log, client2)
        self.assertEqual(youtube_video_id, FAKE_VIDEO_ID)

        resolution_entry = [e for e in self.upload_log.read() if e.reviewer][0]
        self.assertEqual(resolution_entry.status, FAILED)
        self.assertEqual(resolution_entry.reviewer, "Aisha Manager")

    def test_resolution_on_youtube_blocks_upload_forever_and_saves_id(self):
        self._approve()
        client = FakeYouTubeClient(video_outcomes=[UnknownOutcomeError("timed out")])
        with self.assertRaises(UploadUnknownOutcomeError):
            upload_video(self.request, self.approval_log, ThumbnailStatus.FLAGGED, self.upload_log, client)

        video_hash = hash_file(self.request.video_path)
        record_manual_resolution(
            self.upload_log, video_hash, ManualResolution.ON_YOUTUBE, "Aisha Manager",
            youtube_video_id="yt-found-by-hand", managers=MANAGERS)

        with self.assertRaises(AlreadyUploadedError):
            upload_video(self.request, self.approval_log, ThumbnailStatus.FLAGGED, self.upload_log, client)

        resolution_entry = [e for e in self.upload_log.read() if e.reviewer][0]
        self.assertEqual(resolution_entry.status, SUCCEEDED)
        self.assertEqual(resolution_entry.youtube_video_id, "yt-found-by-hand")

    def test_resolution_on_youtube_lets_thumbnail_and_subtitles_attach(self):
        self._approve()
        client = FakeYouTubeClient(video_outcomes=[UnknownOutcomeError("timed out")])
        with self.assertRaises(UploadUnknownOutcomeError):
            upload_video(self.request, self.approval_log, ThumbnailStatus.FLAGGED, self.upload_log, client)

        video_hash = hash_file(self.request.video_path)
        record_manual_resolution(
            self.upload_log, video_hash, ManualResolution.ON_YOUTUBE, "Aisha Manager",
            youtube_video_id="yt-found-by-hand", managers=MANAGERS)

        upload_thumbnail(self.request, self.upload_log, client)

        set_thumbnail_calls = [c for c in client.calls if c[0] == "set_thumbnail"]
        self.assertEqual(set_thumbnail_calls[0][1]["youtube_video_id"], "yt-found-by-hand")

    def test_manual_resolution_requires_a_reviewer_name(self):
        video_hash = "whatever-hash"
        with self.assertRaises(InvalidReviewerError):
            record_manual_resolution(
                self.upload_log, video_hash, ManualResolution.NOT_ON_YOUTUBE, "   ",
                managers=MANAGERS)

    def test_manual_resolution_on_youtube_requires_a_video_id(self):
        video_hash = "whatever-hash"
        with self.assertRaises(ValueError):
            record_manual_resolution(
                self.upload_log, video_hash, ManualResolution.ON_YOUTUBE, "Aisha Manager",
                managers=MANAGERS)

    def test_manual_resolution_refuses_a_name_not_on_the_manager_list(self):
        video_hash = "whatever-hash"
        with self.assertRaises(NotAManagerError):
            record_manual_resolution(
                self.upload_log, video_hash, ManualResolution.NOT_ON_YOUTUBE,
                "Random Person", managers=MANAGERS)
        # nothing was recorded
        self.assertEqual(self.upload_log.read(), [])

    def test_manual_resolution_propagates_missing_manager_list(self):
        # managers=None makes record_manual_resolution() load the real
        # manager list; stand in for "the list is missing" instead of
        # depending on your actual data/content_managers.json not existing.
        video_hash = "whatever-hash"
        with mock.patch(
            "src.youtube.upload.load_content_managers",
            side_effect=ManagerListError("no manager list found"),
        ):
            with self.assertRaises(ManagerListError):
                record_manual_resolution(
                    self.upload_log, video_hash, ManualResolution.NOT_ON_YOUTUBE,
                    "Aisha Manager", managers=None)

    # -- thumbnail/subtitles retried independently --

    def test_thumbnail_failure_is_retried_without_touching_video_or_subtitles(self):
        self._approve()
        client = FakeYouTubeClient(
            thumbnail_outcomes=[KnownRejectionError("bad image"), "succeeded"])
        upload_video(self.request, self.approval_log, ThumbnailStatus.FLAGGED, self.upload_log, client)

        upload_thumbnail(self.request, self.upload_log, client)

        kinds_called = [name for name, _ in client.calls]
        self.assertEqual(kinds_called, ["upload_video", "set_thumbnail", "set_thumbnail"])
        video_hash = next(e.video_hash for e in self.upload_log.read() if e.kind == "video")
        video_entries = [e for e in self.upload_log.read() if e.kind == "video"]
        self.assertEqual(len(video_entries), 2)  # unchanged: started + succeeded, no retry
        self.assertEqual([e.status for e in video_entries], [STARTED, SUCCEEDED])

    def test_subtitles_failure_is_retried_without_touching_video_or_thumbnail(self):
        self._approve()
        client = FakeYouTubeClient(
            caption_outcomes=[KnownRejectionError("bad file"), "succeeded"])
        upload_video(self.request, self.approval_log, ThumbnailStatus.FLAGGED, self.upload_log, client)
        upload_thumbnail(self.request, self.upload_log, client)

        upload_subtitles(self.request, self.upload_log, client)

        kinds_called = [name for name, _ in client.calls]
        self.assertEqual(
            kinds_called,
            ["upload_video", "set_thumbnail", "upload_captions", "upload_captions"])

    def test_thumbnail_cannot_be_attached_before_video_succeeds(self):
        client = FakeYouTubeClient()

        with self.assertRaises(NoSuchVideoUploadError):
            upload_thumbnail(self.request, self.upload_log, client)
        self.assertEqual(client.calls, [])

    def test_subtitles_cannot_be_attached_before_video_succeeds(self):
        client = FakeYouTubeClient()

        with self.assertRaises(NoSuchVideoUploadError):
            upload_subtitles(self.request, self.upload_log, client)
        self.assertEqual(client.calls, [])

    def test_thumbnail_unknown_outcome_is_not_retried_automatically(self):
        self._approve()
        client = FakeYouTubeClient(thumbnail_outcomes=[UnknownOutcomeError("dropped")])
        upload_video(self.request, self.approval_log, ThumbnailStatus.FLAGGED, self.upload_log, client)

        with self.assertRaises(UploadUnknownOutcomeError):
            upload_thumbnail(self.request, self.upload_log, client)
        self.assertEqual(len([c for c in client.calls if c[0] == "set_thumbnail"]), 1)


if __name__ == "__main__":
    unittest.main()
