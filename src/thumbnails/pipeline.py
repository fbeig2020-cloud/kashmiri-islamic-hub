"""The thumbnail pipeline: content -> generate -> save SVG -> log draft ->
review -> log flag.

Nothing here approves anything. The only statuses this code can produce are
DRAFT (briefly, while saving and logging the draft) and FLAGGED;
NEEDS_REDESIGN is only ever set by a human, outside this code (see
src/thumbnails/log.py's flag_for_redesign). If a generator hands back a
thumbnail already marked FLAGGED or (hypothetically) approved, the
thumbnail is forced to FLAGGED with the reason "pre_approved" -- same rule
as src/content/pipeline.py (STORY-004).

Order matters, and each step only happens if the one before it is certain:
  1. generate the SVG                           (can raise, nothing is
                                                   saved or logged)
  2. save the SVG file                           (can raise; if it fails,
                                                   nothing is logged)
  3. log it as DRAFT                             (can raise; if it fails,
                                                   step 4 never runs)
  4. run the safety review                       (always ends FLAGGED)
  5. log the FLAGGED line with its reasons       (can raise; the draft
                                                   line from step 3 is
                                                   already on disk, so a
                                                   human can still see it
                                                   was produced but never
                                                   finished review)

Safe to run twice: the log ignores lines it already has, the stub
generator gives the same SVG for the same content, and the saved file is
written to a path keyed by the thumbnail id, so a second run overwrites
the same file with byte-identical content rather than creating a
duplicate.
"""

from dataclasses import replace
from pathlib import Path

from src.content.model import Content
from src.thumbnails.generator import ThumbnailGenerationError, ThumbnailGenerator, generate_thumbnail
from src.thumbnails.log import ThumbnailLog
from src.thumbnails.model import Thumbnail, ThumbnailStatus
from src.thumbnails.safety import FlagCode, FlagReason, SafetyReviewResult, review_thumbnail_safety

DEFAULT_OUTPUT_DIR = Path("data") / "thumbnails"

PRE_APPROVED_REASON = FlagReason(
    FlagCode.PRE_PUBLISH_REVIEW, "generator returned a pre-approved or pre-flagged thumbnail")


class ThumbnailPipelineError(Exception):
    """The thumbnail pipeline could not finish. The error message says where it stopped."""


def _svg_path(output_dir: Path, thumbnail_id: str) -> Path:
    return Path(output_dir) / f"{thumbnail_id}.svg"


def run_thumbnail_pipeline(
    generator: ThumbnailGenerator,
    content: Content,
    log: ThumbnailLog,
    output_dir=DEFAULT_OUTPUT_DIR,
    rules=None,
) -> SafetyReviewResult:
    """Generate, save, log and review a thumbnail for one content item.

    Returns a SafetyReviewResult: the reasons the thumbnail (always
    FLAGGED) was flagged. Raises ThumbnailPipelineError, and saves/logs
    nothing further, when:
      - the generator gives no usable thumbnail   (wraps ThumbnailGenerationError)
      - the SVG file cannot be saved                (nothing is logged)
      - the draft cannot be logged                   (review never runs)
      - the flagged line cannot be logged            (the draft line and
                                                       the SVG file stay on
                                                       disk either way)
    so a caller never receives a thumbnail that was not logged, and a
    thumbnail whose file failed to save is never silently treated as
    produced.
    """
    output_dir = Path(output_dir)

    try:
        thumbnail, svg = generate_thumbnail(generator, content)
    except ThumbnailGenerationError as err:
        raise ThumbnailPipelineError(
            f"Could not generate a thumbnail for content {content.id!r}: {err}") from err
    except Exception as err:  # the generator itself misbehaved (crash, bad API call, ...)
        raise ThumbnailPipelineError(
            f"The thumbnail generator failed for content {content.id!r}: {err}") from err

    pre_flagged = thumbnail.status != ThumbnailStatus.DRAFT
    svg_path = _svg_path(output_dir, thumbnail.id)

    try:
        output_dir.mkdir(parents=True, exist_ok=True)
        svg_path.write_text(svg, encoding="utf-8")
    except OSError as err:
        raise ThumbnailPipelineError(
            f"Could not save the thumbnail SVG for content {content.id!r} to {svg_path}: {err}"
        ) from err

    draft = replace(thumbnail, svg_path=str(svg_path), status=ThumbnailStatus.DRAFT)

    # Log the draft BEFORE reviewing it, so a crash can never lose it.
    try:
        log.append(draft)
    except Exception as err:
        raise ThumbnailPipelineError(
            f"Could not log draft thumbnail for content {content.id!r}: {err}") from err

    result = review_thumbnail_safety(
        draft.title, draft.theme, svg,
        content_title=content.title, content_theme=content.theme,
        rules=rules,
    )
    if pre_flagged:
        result = SafetyReviewResult(reasons=(PRE_APPROVED_REASON, *result.reasons))

    flagged = replace(draft, status=ThumbnailStatus.FLAGGED)
    try:
        log.append(flagged, result.reasons)
    except Exception as err:
        raise ThumbnailPipelineError(
            f"Thumbnail for content {content.id!r} was logged as a draft but the flagged "
            f"review could not be saved; it is still on record as an unreviewed draft: {err}"
        ) from err

    return result
