"""The subtitle pipeline: audio + script -> find pauses -> draft -> log ->
review -> log reviewed -> write SRT.

Nothing here approves anything. review_subtitle_lines() always ends every
line flagged or needs_correction; nothing ever leaves this pipeline as a
plain draft or approved.

Order matters, and each step only happens if the one before it is certain:
  1. check video_id is filename-safe             (can raise; nothing is
                                                    logged or written)
  2. find the spoken parts in the audio           (can raise; nothing is
                                                    logged or written)
  3. build draft subtitle lines from the script   (can raise; nothing is
                                                    logged or written)
  4. log the draft set                            (can raise; if it fails,
                                                    review never runs)
  5. review it                                    (always ends flagged or
                                                    needs_correction)
  6. log the reviewed set, with its reasons       (can raise; the draft set
                                                    from step 4 is still on
                                                    disk, but the SRT file
                                                    below is NOT written)
  7. write the SRT file to data/, atomically

Safe to run twice: before touching the log, the pipeline compares the new
draft's content (ids, text and times -- not status or reasons) against the
BASE SET already logged (log.latest_generated_set(), not log.latest()).
If they match and that base set is already fully reviewed, the run is
treated as already done: nothing new is logged, and only the SRT file is
(safely) rewritten. This matters because after one full run the base set
is the REVIEWED one, not the draft, so a naive comparison against "whatever
is latest" would otherwise see the new draft as different and log it again
every time.

If an earlier run logged a draft but crashed before logging the reviewed
set, a rerun's draft is identical to that one, so logging it again is a
safe no-op (the log's own idempotency key handles that); the pipeline then
carries on into review and finishes the interrupted work.

ONCE A HUMAN HAS REVIEWED a video (log.has_human_review() is true -- any
correction, fix or approval is on record), this pipeline becomes
protective: it is compared against the BASE SET the review was done
against. If it still matches, nothing is logged and the SRT is rewritten
from the current, human-reviewed state (so running it again after a review
never erases corrections or approvals). If it no longer matches -- the
audio, script or settings changed -- the pipeline REFUSES, with a clear
error, rather than silently overwriting a human's review.

The audio and script files are only ever opened for reading.
"""

import os
import re
from collections import namedtuple
from pathlib import Path

from src.subtitles.generator import GeneratorError, generate_subtitle_lines, to_srt
from src.subtitles.log import SubtitleLog, SubtitleSaveError
from src.subtitles.model import SubtitleLine, SubtitleLineStatus
from src.subtitles.pauses import PauseDetectionError, find_speech_segments
from src.subtitles.review import review_subtitle_lines
from src.ideas.moderation import load_rules

DEFAULT_SRT_DIR = Path("data")

_VALID_VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]+$")

_LoggedLine = namedtuple("_LoggedLine", "line reasons")


class SubtitlePipelineError(Exception):
    """The subtitle pipeline could not finish. The error message says where
    it stopped. Nothing further down the pipeline happened."""


class InvalidVideoIdError(SubtitlePipelineError):
    pass


PipelineResult = namedtuple("PipelineResult", "lines reasons warning srt_path logged")


def _check_video_id(video_id: str) -> None:
    if not video_id or not _VALID_VIDEO_ID.match(video_id):
        raise InvalidVideoIdError(
            f"video_id {video_id!r} is not safe to use in a file name; only letters, "
            "numbers, dashes and underscores are allowed"
        )


def _srt_path(video_id: str, srt_dir: Path) -> Path:
    return Path(srt_dir) / f"{video_id}.DRAFT.srt"


def _write_srt_atomically(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(path.name + ".tmp")
    try:
        with open(tmp_path, "w", encoding="utf-8", newline="") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, path)
    except OSError as err:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise SubtitlePipelineError(f"Could not write SRT file {path}: {err}") from err


def _core(number, line_id, text, start, end) -> tuple:
    return (number, line_id, text, start, end)


def _draft_core(lines: tuple) -> tuple:
    return tuple(_core(l.number, l.id, l.text, l.start, l.end) for l in lines)


def _latest_core(latest: list) -> tuple:
    return tuple(_core(d["number"], d["id"], d["text"], d["start"], d["end"]) for d in latest)


def _already_fully_reviewed(base_set: list, draft_lines: tuple) -> bool:
    if not base_set:
        return False
    if _latest_core(base_set) != _draft_core(draft_lines):
        return False
    return all(d["status"] != SubtitleLineStatus.DRAFT.value for d in base_set)


def _lines_from_latest(latest: list, video_id: str) -> tuple:
    return tuple(
        SubtitleLine(
            id=d["id"], video_id=video_id, number=d["number"], text=d["text"],
            start=d["start"], end=d["end"], status=SubtitleLineStatus(d["status"]),
        )
        for d in latest
    )


def _reasons_from_latest(latest: list) -> dict:
    return {d["id"]: tuple(d["reasons"]) for d in latest}


def rewrite_srt(video_id: str, log: SubtitleLog, srt_dir=DEFAULT_SRT_DIR):
    """Safely (re)write the DRAFT SRT file for a video from its current
    logged lines (log.latest()). Returns the path, or None if nothing has
    been logged for this video yet. Raises SubtitlePipelineError if the
    write fails; running this again afterwards repairs the file."""
    latest = log.latest(video_id)
    if not latest:
        return None
    lines = _lines_from_latest(latest, video_id)
    path = _srt_path(video_id, srt_dir)
    _write_srt_atomically(path, to_srt(lines))
    return path


def run_subtitle_pipeline(
    audio_path,
    script_path,
    video_id: str,
    log: SubtitleLog,
    rules=None,
    find_pauses=find_speech_segments,
    srt_dir=DEFAULT_SRT_DIR,
) -> PipelineResult:
    """Build, log, review and publish a draft SRT for one video.

    find_pauses defaults to src.subtitles.pauses.find_speech_segments, but
    tests can pass in a fake one that returns canned (start, end) segments
    without touching real audio.

    Raises SubtitlePipelineError (InvalidVideoIdError for a bad video_id) and
    leaves nothing logged or written when it fails. See the module notes for
    exactly which step stops things.
    """
    _check_video_id(video_id)
    rules = rules if rules is not None else load_rules()

    try:
        segments = find_pauses(audio_path)
    except PauseDetectionError as err:
        raise SubtitlePipelineError(
            f"Could not find the spoken parts in {audio_path!r}: {err}") from err

    try:
        draft_lines, warning = generate_subtitle_lines(script_path, segments, video_id)
    except GeneratorError as err:
        raise SubtitlePipelineError(
            f"Could not build subtitle lines for {video_id!r}: {err}") from err

    base_set = log.latest_generated_set(video_id)
    same_as_base = bool(base_set) and _latest_core(base_set) == _draft_core(draft_lines)
    human_touched = log.has_human_review(video_id)

    if human_touched:
        if not same_as_base:
            raise SubtitlePipelineError(
                f"Subtitles for {video_id!r} already have a human correction, fix or "
                "approval on record, but the audio, script or settings now produce a "
                "different result. Refusing to overwrite your review; redo the review "
                "for this video first if that is really what you want."
            )
        current = log.latest(video_id)
        lines = _lines_from_latest(current, video_id)
        reasons = _reasons_from_latest(current)
        path = _srt_path(video_id, srt_dir)
        _write_srt_atomically(path, to_srt(lines))
        return PipelineResult(lines=lines, reasons=reasons, warning=warning, srt_path=path, logged=False)

    if _already_fully_reviewed(base_set, draft_lines):
        existing_latest = log.latest(video_id)
        lines = _lines_from_latest(existing_latest, video_id)
        reasons = _reasons_from_latest(existing_latest)
        path = _srt_path(video_id, srt_dir)
        _write_srt_atomically(path, to_srt(lines))
        return PipelineResult(lines=lines, reasons=reasons, warning=warning, srt_path=path, logged=False)

    draft_results = tuple(_LoggedLine(line=l, reasons=()) for l in draft_lines)
    try:
        log.append_set(video_id, draft_results)
    except SubtitleSaveError as err:
        raise SubtitlePipelineError(
            f"Could not log draft subtitles for {video_id!r}: {err}") from err

    results = review_subtitle_lines(draft_lines, rules)

    try:
        log.append_set(video_id, results)
    except SubtitleSaveError as err:
        raise SubtitlePipelineError(
            f"Subtitles for {video_id!r} were logged as a draft but the reviewed set "
            f"could not be saved; the draft remains on record: {err}"
        ) from err

    lines = tuple(result.line for result in results)
    reasons = {result.line.id: result.reasons for result in results}
    path = _srt_path(video_id, srt_dir)
    _write_srt_atomically(path, to_srt(lines))

    return PipelineResult(lines=lines, reasons=reasons, warning=warning, srt_path=path, logged=True)
