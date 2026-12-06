"""The content pipeline: script -> generate -> log draft -> review -> log flag.

Nothing here approves anything. The only statuses this code can produce are
DRAFT (briefly, while logging the draft) and FLAGGED; APPROVED is only ever
set by a human, outside this code. If a generator hands back content already
marked APPROVED, the content is FLAGGED with the reason "pre_approved", and
that reason is logged -- same rule as src/scripts/pipeline.py (STORY-002).

Order matters, and each step only happens if the one before it is certain:
  1. generate the content                      (can raise, nothing is logged)
  2. log it as DRAFT                            (can raise; if it fails, step 3
                                                  never runs and nothing is
                                                  returned)
  3. review it                                  (always ends FLAGGED)
  4. log the FLAGGED line with its reasons      (can raise; the draft line
                                                  from step 2 is already on
                                                  disk, so a human can still
                                                  see it was produced but
                                                  never finished review)

Safe to run twice: the log ignores lines it already has, and the stub
generator gives the same content for the same script.
"""

from dataclasses import replace

from src.content.generator import ContentGenerationError, ContentGenerator, generate_content
from src.content.log import ContentLog
from src.content.model import ContentStatus
from src.content.review import FlagCode, FlagReason, ReviewResult, review_content
from src.ideas.moderation import load_rules
from src.scripts.model import Script

PRE_APPROVED_REASON = FlagReason(
    FlagCode.PRE_APPROVED, "generator returned a pre-approved content item")


class ContentPipelineError(Exception):
    """The content pipeline could not finish. The error message says where it stopped."""


def run_content_pipeline(
    generator: ContentGenerator,
    script: Script,
    log: ContentLog,
    rules=None,
) -> ReviewResult:
    """Write, log and review content for one script.

    Returns a ReviewResult: the content (always FLAGGED) and the reasons it
    was flagged. Raises ContentPipelineError, and returns nothing, when:
      - the generator gives no usable content     (wraps ContentGenerationError)
      - the draft cannot be logged                 (review never runs)
      - the flagged line cannot be logged           (the draft line stays on
                                                      disk either way)
    so a caller never receives content that was not logged, and a draft that
    failed review is never silently lost -- it is visible in the log as a
    draft with no matching flagged line.
    """
    rules = rules if rules is not None else load_rules()

    try:
        content = generate_content(generator, script)
    except ContentGenerationError as err:
        raise ContentPipelineError(f"Could not generate content for script {script.id!r}: {err}") from err
    except Exception as err:  # the generator itself misbehaved (crash, bad API call, ...)
        raise ContentPipelineError(
            f"The content generator failed for script {script.id!r}: {err}") from err

    pre_approved = content.status == ContentStatus.APPROVED
    draft = replace(content, status=ContentStatus.DRAFT)

    # Log the draft BEFORE reviewing it, so a crash can never lose it.
    try:
        log.append(draft)
    except Exception as err:
        raise ContentPipelineError(
            f"Could not log draft content for script {script.id!r}: {err}") from err

    result = review_content(draft, rules)
    if pre_approved:
        reasons = (PRE_APPROVED_REASON, *result.reasons)
        result = ReviewResult(content=result.content, reasons=reasons)

    try:
        log.append(result.content, result.reasons)
    except Exception as err:
        raise ContentPipelineError(
            f"Content for script {script.id!r} was logged as a draft but the flagged "
            f"review could not be saved; it is still on record as an unreviewed draft: {err}"
        ) from err

    return result
