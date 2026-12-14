"""Simple commands for the video approval and (practice) upload workflow.

    py -3 scripts/youtube.py show    <video_id> --video V --thumbnail T --subtitle S \
        --title "..." [--description "..."] [--privacy private|unlisted|public]

    py -3 scripts/youtube.py approve <video_id> --video V --thumbnail T --subtitle S \
        --title "..." --reviewer "Name" [--thumbnail-status flagged|needs_redesign] [--note "..."]

    py -3 scripts/youtube.py reject  <video_id> --video V --thumbnail T --subtitle S \
        --title "..." --reviewer "Name" [--note "..."]

    py -3 scripts/youtube.py upload  <video_id> --video V --thumbnail T --subtitle S \
        --title "..." [--thumbnail-status flagged|needs_redesign] [--real]

    py -3 scripts/youtube.py status  [--video V] [--real]

    py -3 scripts/youtube.py resolve --video V --resolution not_on_youtube|on_youtube \
        --reviewer "Name" [--youtube-video-id ID] [--note "..."] [--real]

    py -3 scripts/youtube.py login

PRACTICE IS THE DEFAULT. "upload", "status" and "resolve" all work
against a PRACTICE log (data/youtube_practice/upload_log.jsonl by
default) unless --real is given, and PRACTICE always prints
"PRACTICE - nothing was sent to YouTube." A practice run never touches
the real log (data/youtube_upload_log.jsonl): a real upload is blocked
forever once its fingerprint succeeds there (see src.youtube.upload), so
practice must never be able to write there, or a real video could find
itself permanently "already uploaded" before it ever really was.

A "--real" upload additionally requires, in order:
  1. --privacy private (refused otherwise, before anything else happens)
  2. a saved login (run "login" first) -- src.youtube.auth.load_credentials()
  3. the connected channel to be exactly "KIH Test" -- the SAFETY LOCK,
     checked again here even if "login" already showed the right channel
  4. is_approved() for this exact combination, which only a content
     manager can have granted via "approve" -- checked the same way a
     practice upload is checked
Fail any of those and nothing is sent to YouTube.

"login" runs the one-time browser sign-in, saves the token outside the
repo (~/.kih-secrets/token.json), and prints the connected channel's
name so you can see it is "KIH Test" before ever trying --real.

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
from src.youtube import auth, video_settings  # noqa: E402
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
from src.youtube.real_client import RealYouTubeClient  # noqa: E402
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
REAL_SUBPATH = Path("youtube_upload_log.jsonl")
THUMBNAIL_STATUS_CHOICES = (ThumbnailStatus.FLAGGED.value, ThumbnailStatus.NEEDS_REDESIGN.value)
DEFAULT_TIMEOUT_SECONDS = 30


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


def _real_upload_log(data_dir: Path) -> UploadLog:
    return UploadLog(data_dir / REAL_SUBPATH)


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
    print(f"Made for kids: {'yes' if video_settings.MADE_FOR_KIDS else 'no'}")
    print(f"Category:      {video_settings.CATEGORY_NAME} ({video_settings.CATEGORY_ID})")
    print(f"Audio language (your voice): {video_settings.AUDIO_LANGUAGE or '(not set)'}")
    print(f"Metadata language (title/description): {video_settings.METADATA_LANGUAGE}")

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
    thumbnail_status = ThumbnailStatus(args.thumbnail_status)

    if args.real:
        if request.privacy != Privacy.PRIVATE:
            raise ValueError("A real upload must use --privacy private. Refusing.")
        upload_log = _real_upload_log(args.data_dir)
        creds = auth.load_credentials()
        channel = auth.require_allowed_channel(creds, timeout=DEFAULT_TIMEOUT_SECONDS)
        client = RealYouTubeClient(creds)
        print(f"REAL UPLOAD. Connected channel checked and allowed: {clean(channel)}")
        print(f"  Real log: {upload_log.path}")
        label_suffix = "(REAL)"
    else:
        upload_log = _practice_upload_log(args.data_dir)
        client = FakeYouTubeClient()
        print("PRACTICE - nothing was sent to YouTube.")
        print(f"  Practice log: {upload_log.path}")
        label_suffix = "(practice)"

    youtube_video_id = upload_video(request, approval_log, thumbnail_status, upload_log, client)
    print(f"Video uploaded {label_suffix}. YouTube id: {youtube_video_id}")

    ok = True
    for label, step in (
        ("Thumbnail", lambda: upload_thumbnail(request, upload_log, client)),
        ("Subtitles", lambda: upload_subtitles(
            request, upload_log, client, language=video_settings.METADATA_LANGUAGE)),
    ):
        try:
            step()
            print(f"{label} attached {label_suffix}.")
        except (UploadUnknownOutcomeError, UploadPermanentFailureError, NoSuchVideoUploadError) as err:
            print(f"{label} failed {label_suffix}: {clean(str(err))}", file=sys.stderr)
            ok = False
    if not ok:
        raise SystemExit(1)


def cmd_login(args) -> None:
    channel = auth.login()
    print(f"Connected channel: {clean(channel)}")
    if channel != auth.ALLOWED_CHANNEL_TITLE:
        print(
            f"NOTE: only {auth.ALLOWED_CHANNEL_TITLE!r} is allowed for a real upload; "
            f"this channel is not it, so '--real' will be refused.", file=sys.stderr)


def _format_entry(entry) -> str:
    who = f" by {clean(entry.reviewer)}" if entry.reviewer else ""
    yid = f" (youtube id: {clean(entry.youtube_video_id)})" if entry.youtube_video_id else ""
    detail = f" -- {clean(entry.detail)}" if entry.detail else ""
    return (
        f"  [{entry.at.isoformat()}] {entry.video_hash[:12]}... {entry.kind} "
        f"attempt {entry.attempt}: {entry.status.upper()}{yid}{who}{detail}"
    )


def cmd_status(args) -> None:
    upload_log = _real_upload_log(args.data_dir) if args.real else _practice_upload_log(args.data_dir)
    entries = upload_log.read()
    if args.video:
        video_hash = hash_file(args.video)
        entries = [e for e in entries if e.video_hash == video_hash]

    if args.real:
        print("REAL upload log:")
    else:
        print("PRACTICE upload log (nothing here was ever sent to real YouTube):")
    print(f"  {upload_log.path}")
    if not entries:
        print("  No upload attempts recorded yet.")
        return
    for entry in entries:
        print(_format_entry(entry))


def cmd_resolve(args) -> None:
    video_hash = hash_file(args.video)
    managers = _managers(args.data_dir)
    upload_log = _real_upload_log(args.data_dir) if args.real else _practice_upload_log(args.data_dir)

    record_manual_resolution(
        upload_log, video_hash, ManualResolution(args.resolution), args.reviewer,
        youtube_video_id=args.youtube_video_id or "", note=args.note or "", managers=managers)
    if args.real:
        print("REAL - this updates the real upload log.")
    else:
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

    upload = sub.add_parser("upload", help="PRACTICE by default; --real sends to real YouTube")
    _add_request_args(upload)
    upload.add_argument("--thumbnail-status", choices=THUMBNAIL_STATUS_CHOICES,
                         default=ThumbnailStatus.FLAGGED.value)
    upload.add_argument("--real", action="store_true",
                         help="send to real YouTube instead of practice; requires login, the "
                              "allowed channel, approval and --privacy private")

    status = sub.add_parser("status", help="show the upload log in plain words")
    status.add_argument("--video", default=None, help="only show entries for this video file")
    status.add_argument("--real", action="store_true", help="show the real log instead of practice")

    resolve = sub.add_parser("resolve", help="after checking YouTube Studio by hand")
    resolve.add_argument("--video", required=True, help="path to the video file (.mp4)")
    resolve.add_argument("--resolution", required=True,
                          choices=[r.value for r in ManualResolution])
    resolve.add_argument("--reviewer", required=True, help="a content manager's name")
    resolve.add_argument("--youtube-video-id", default="",
                          help="required if --resolution on_youtube")
    resolve.add_argument("--note", default="")
    resolve.add_argument("--real", action="store_true", help="resolve in the real log instead of practice")

    sub.add_parser("login", help="log into the real YouTube channel and show its name")

    return parser.parse_args(argv)


def run(args) -> None:
    {
        "show": cmd_show,
        "approve": cmd_approve,
        "reject": cmd_reject,
        "upload": cmd_upload,
        "status": cmd_status,
        "resolve": cmd_resolve,
        "login": cmd_login,
    }[args.command](args)


# Known errors that mean "refused" or "could not read/save", shown as a
# plain one-line message -- never a traceback.
_REFUSED_ERRORS = (
    NotApprovedError, ThumbnailNeedsRedesignError, AlreadyUploadedError,
    UnresolvedUploadError, UploadUnknownOutcomeError, UploadPermanentFailureError,
    NoSuchVideoUploadError, InvalidReviewerError, NotAManagerError,
    ApprovalConflictError, ValueError, auth.WrongChannelError,
)
_IO_ERRORS = (
    ManagerListError, ApprovalLogError, ApprovalSaveError,
    UploadLogError, UploadSaveError, FingerprintError, auth.AuthError,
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
