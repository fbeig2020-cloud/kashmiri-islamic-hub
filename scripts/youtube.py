"""Simple commands for the video approval and (practice) upload workflow.

    py -3 scripts/youtube.py show    <video_id> --video V --thumbnail T --subtitle S \
        --title "..." [--description "..."] [--privacy private|unlisted|public]

    py -3 scripts/youtube.py approve <video_id> --video V --thumbnail T --subtitle S \
        --title "..." --reviewer "Name" [--thumbnail-status flagged|needs_redesign] [--note "..."]

    py -3 scripts/youtube.py reject  <video_id> --video V --thumbnail T --subtitle S \
        --title "..." --reviewer "Name" [--note "..."]

    py -3 scripts/youtube.py upload  <video_id> --video V --thumbnail T --subtitle S \
        --title "..." [--thumbnail-status flagged|needs_redesign]

    py -3 scripts/youtube.py status  [--video V]

    py -3 scripts/youtube.py resolve --video V --resolution not_on_youtube|on_youtube \
        --reviewer "Name" [--youtube-video-id ID] [--note "..."]

ONLY A FAKE YOUTUBE EXISTS SO FAR. "upload", "status" and "resolve" all
work against a PRACTICE log (data/youtube_practice/upload_log.jsonl by
default), never the real one (data/youtube_upload_log.jsonl, which
nothing in this script touches). This is on purpose: a real upload later
is blocked forever once its fingerprint succeeds in the real log (see
src.youtube.upload), so a practice run must never be able to write
there, or a real video could find itself permanently "already uploaded"
before it ever really was.

"show" and "approve"/"reject" DO use the real approval log
(data/youtube_approval_log.jsonl) -- an approval is meant to count for
real later, so there is no separate "practice approval".

--data-dir changes where all of these files live (approval log, content
manager list, and the data-dir/youtube_practice/ folder); it defaults to
this repo's data/ folder. Mainly useful for tests.

Exit code 0: the action happened (or had already, identically).
Exit code 1: refused, or something could not be read or saved.
Exit code 2: the command was typed wrongly.
"""

import argparse
import sys
import unicodedata
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPTS_DIR.parent
sys.path.insert(0, str(REPO_ROOT))

from src.scripts.publisher import ManagerListError, load_content_managers  # noqa: E402
from src.thumbnails.model import ThumbnailStatus  # noqa: E402
from src.youtube.approval import (  # noqa: E402
    InvalidReviewerError,
    NotAManagerError,
    Privacy,
    ThumbnailNeedsRedesignError,
    VideoApprovalRequest,
    approve as do_approve,
    is_approved,
    reject as do_reject,
)
from src.youtube.approval_log import (  # noqa: E402
    ApprovalConflictError,
    ApprovalLog,
    ApprovalLogError,
    ApprovalSaveError,
)
from src.youtube.fake_client import FakeYouTubeClient  # noqa: E402
from src.youtube.fingerprint import FingerprintError, hash_file  # noqa: E402
from src.youtube.upload import (  # noqa: E402
    AlreadyUploadedError,
    ManualResolution,
    NoSuchVideoUploadError,
    NotApprovedError,
    UnresolvedUploadError,
    UploadPermanentFailureError,
    UploadUnknownOutcomeError,
    record_manual_resolution,
    upload_subtitles,
    upload_thumbnail,
    upload_video,
)
from src.youtube.upload_log import UploadLog, UploadLogError, UploadSaveError  # noqa: E402

DEFAULT_DATA_DIR = REPO_ROOT / "data"
PRACTICE_SUBPATH = Path("youtube_practice") / "upload_log.jsonl"
THUMBNAIL_STATUS_CHOICES = (ThumbnailStatus.FLAGGED.value, ThumbnailStatus.NEEDS_REDESIGN.value)


def clean(text: str) -> str:
    """Show control characters instead of obeying them, so a title,
    description or note cannot hide or overwrite what you see in the
    terminal."""
    return "".join(
        repr(c)[1:-1] if unicodedata.category(c) == "Cc" and c not in "\n\t" else c
        for c in text
    )


def _exists_tag(path_str: str) -> str:
    return "(OK)" if Path(path_str).exists() else "(MISSING)"


def _approval_log(data_dir: Path) -> ApprovalLog:
    return ApprovalLog(data_dir / "youtube_approval_log.jsonl")


def _practice_upload_log(data_dir: Path) -> UploadLog:
    return UploadLog(data_dir / PRACTICE_SUBPATH)


def _managers(data_dir: Path):
    return load_content_managers(data_dir / "content_managers.json")


def build_request(args) -> VideoApprovalRequest:
    return VideoApprovalRequest(
        video_id=args.video_id, video_path=args.video, thumbnail_path=args.thumbnail,
        subtitle_path=args.subtitle, title=args.title, description=args.description or "",
        privacy=Privacy(args.privacy),
    )


# -- commands --

def cmd_show(args) -> None:
    request = build_request(args)
    approval_log = _approval_log(args.data_dir)

    print(f"Video id:    {clean(request.video_id)}")
    print(f"Video file:  {clean(request.video_path)} {_exists_tag(request.video_path)}")
    print(f"Thumbnail:   {clean(request.thumbnail_path)} {_exists_tag(request.thumbnail_path)}")
    print(f"Subtitles:   {clean(request.subtitle_path)} {_exists_tag(request.subtitle_path)}")
    print(f"Title:       {clean(request.title)}")
    print(f"Description: {clean(request.description)}")
    print(f"Privacy:     {request.privacy.value}")

    approved = is_approved(request, approval_log)
    print(f"Approved right now, for exactly these files and text: {'YES' if approved else 'no'}")


def cmd_approve(args) -> None:
    request = build_request(args)
    approval_log = _approval_log(args.data_dir)
    managers = _managers(args.data_dir)
    thumbnail_status = ThumbnailStatus(args.thumbnail_status)

    recorded = do_approve(
        request, args.reviewer, approval_log, thumbnail_status=thumbnail_status,
        note=args.note or "", managers=managers)
    print("Approved." if recorded else "Already approved exactly like this; nothing changed.")


def cmd_reject(args) -> None:
    request = build_request(args)
    approval_log = _approval_log(args.data_dir)
    managers = _managers(args.data_dir)

    recorded = do_reject(request, args.reviewer, approval_log, note=args.note or "", managers=managers)
    print("Rejected." if recorded else "Already rejected exactly like this; nothing changed.")


def cmd_upload(args) -> None:
    request = build_request(args)
    approval_log = _approval_log(args.data_dir)
    upload_log = _practice_upload_log(args.data_dir)
    thumbnail_status = ThumbnailStatus(args.thumbnail_status)
    client = FakeYouTubeClient()

    print("PRACTICE - nothing was sent to YouTube.")
    print(f"  Practice log: {upload_log.path}")

    youtube_video_id = upload_video(request, approval_log, thumbnail_status, upload_log, client)
    print(f"Video 'uploaded' (practice). Fake YouTube id: {youtube_video_id}")

    ok = True
    for label, step in (
        ("Thumbnail", lambda: upload_thumbnail(request, upload_log, client)),
        ("Subtitles", lambda: upload_subtitles(request, upload_log, client)),
    ):
        try:
            step()
            print(f"{label} 'attached' (practice).")
        except (UploadUnknownOutcomeError, UploadPermanentFailureError, NoSuchVideoUploadError) as err:
            print(f"{label} failed (practice): {clean(str(err))}", file=sys.stderr)
            ok = False
    if not ok:
        raise SystemExit(1)


def _format_entry(entry) -> str:
    who = f" by {clean(entry.reviewer)}" if entry.reviewer else ""
    yid = f" (youtube id: {clean(entry.youtube_video_id)})" if entry.youtube_video_id else ""
    detail = f" -- {clean(entry.detail)}" if entry.detail else ""
    return (
        f"  [{entry.at.isoformat()}] {entry.video_hash[:12]}... {entry.kind} "
        f"attempt {entry.attempt}: {entry.status.upper()}{yid}{who}{detail}"
    )


def cmd_status(args) -> None:
    upload_log = _practice_upload_log(args.data_dir)
    entries = upload_log.read()
    if args.video:
        video_hash = hash_file(args.video)
        entries = [e for e in entries if e.video_hash == video_hash]

    print("PRACTICE upload log (nothing here was ever sent to real YouTube):")
    print(f"  {upload_log.path}")
    if not entries:
        print("  No practice upload attempts recorded yet.")
        return
    for entry in entries:
        print(_format_entry(entry))


def cmd_resolve(args) -> None:
    video_hash = hash_file(args.video)
    managers = _managers(args.data_dir)
    upload_log = _practice_upload_log(args.data_dir)

    record_manual_resolution(
        upload_log, video_hash, ManualResolution(args.resolution), args.reviewer,
        youtube_video_id=args.youtube_video_id or "", note=args.note or "", managers=managers)
    print("PRACTICE - this only updates the practice log, not a real YouTube record.")
    print(f"Resolution recorded: {args.resolution}")


# -- argument parsing --

def _add_request_args(parser) -> None:
    parser.add_argument("video_id")
    parser.add_argument("--video", required=True, help="path to the video file (.mp4)")
    parser.add_argument("--thumbnail", required=True, help="path to the thumbnail PNG/JPG, not the SVG")
    parser.add_argument("--subtitle", required=True, help="path to the subtitle .srt file")
    parser.add_argument("--title", required=True)
    parser.add_argument("--description", default="")
    parser.add_argument("--privacy", choices=[p.value for p in Privacy], default=Privacy.PRIVATE.value)


def parse_args(argv):
    parser = argparse.ArgumentParser(description="Video approval and practice-upload commands.")
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    sub = parser.add_subparsers(dest="command", required=True)

    show = sub.add_parser("show", help="print the video's details so you can check them before approving")
    _add_request_args(show)

    approve = sub.add_parser("approve")
    _add_request_args(approve)
    approve.add_argument("--reviewer", required=True, help="a content manager's name")
    approve.add_argument("--thumbnail-status", choices=THUMBNAIL_STATUS_CHOICES,
                          default=ThumbnailStatus.FLAGGED.value)
    approve.add_argument("--note", default="")

    reject = sub.add_parser("reject")
    _add_request_args(reject)
    reject.add_argument("--reviewer", required=True, help="a content manager's name")
    reject.add_argument("--note", default="")

    upload = sub.add_parser("upload", help="PRACTICE upload only -- no real YouTube exists yet")
    _add_request_args(upload)
    upload.add_argument("--thumbnail-status", choices=THUMBNAIL_STATUS_CHOICES,
                         default=ThumbnailStatus.FLAGGED.value)

    status = sub.add_parser("status", help="show the practice upload log in plain words")
    status.add_argument("--video", default=None, help="only show entries for this video file")

    resolve = sub.add_parser("resolve", help="after checking YouTube Studio by hand")
    resolve.add_argument("--video", required=True, help="path to the video file (.mp4)")
    resolve.add_argument("--resolution", required=True,
                          choices=[r.value for r in ManualResolution])
    resolve.add_argument("--reviewer", required=True, help="a content manager's name")
    resolve.add_argument("--youtube-video-id", default="",
                          help="required if --resolution on_youtube")
    resolve.add_argument("--note", default="")

    return parser.parse_args(argv)


def run(args) -> None:
    {
        "show": cmd_show,
        "approve": cmd_approve,
        "reject": cmd_reject,
        "upload": cmd_upload,
        "status": cmd_status,
        "resolve": cmd_resolve,
    }[args.command](args)


# Known errors that mean "refused" or "could not read/save", shown as a
# plain one-line message -- never a traceback.
_REFUSED_ERRORS = (
    NotApprovedError, ThumbnailNeedsRedesignError, AlreadyUploadedError,
    UnresolvedUploadError, UploadUnknownOutcomeError, UploadPermanentFailureError,
    NoSuchVideoUploadError, InvalidReviewerError, NotAManagerError,
    ApprovalConflictError, ValueError,
)
_IO_ERRORS = (
    ManagerListError, ApprovalLogError, ApprovalSaveError,
    UploadLogError, UploadSaveError, FingerprintError,
)


def main(argv=None) -> int:
    # Windows terminals often default to an encoding that cannot print
    # Arabic or Kashmiri text; this makes sure it can.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")

    args = parse_args(argv)
    try:
        run(args)
    except SystemExit as err:
        return err.code
    except _REFUSED_ERRORS as err:
        print(f"Refused: {clean(str(err))}", file=sys.stderr)
        return 1
    except _IO_ERRORS as err:
        print(f"Error: {clean(str(err))}", file=sys.stderr)
        return 1
    except Exception as err:  # last resort: no traceback, and no unknown text
        print(f"Error: unexpected {type(err).__name__}. Check your files before trying again.",
              file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
