"""A real AI explainer using the Gemini API, following the same
PerformanceExplainer interface as PracticeExplainer
(src.analytics.performance_explainer), so either can be used anywhere
an explainer is expected.

FREE TIER SAFETY: explain() refuses to work on anything that is not
marked SAMPLE data (is_sample=True) - real audience numbers are never
sent to Gemini by this explainer, full stop.

THE AI NEVER CALCULATES: the prompt hands Gemini this video's numbers
and its already-computed metrics (src.analytics.performance_model did
the math) and asks only for a short comment - never for a new number,
and never for engagement-improvement advice (that is a different
story's job). Whatever it answers is still checked for both of those
things afterward, by src.analytics.performance_explanation_checker.

CACHING: if the exact same record was already explained by this model
(see src.analytics.performance_model.fingerprint_performance_record),
the logged result is returned and Gemini is not called again.

Every explanation Gemini returns still ends up needs_review or suspect,
never approved - exactly like the practice explainer.
"""

import json

from src.analytics.gemini_client import GeminiClient, GeminiError
from src.analytics.performance_explainer import Explanation, ExplanationStatus, PerformanceExplainer
from src.analytics.performance_explanation_log import ExplanationLog
from src.analytics.performance_model import PerformanceMetrics, VideoPerformanceRecord, fingerprint_performance_record

DEFAULT_MODEL = "gemini-3.5-flash-lite"

# gemini-3.5-flash-lite is a Gemini 3 model: it can spend its whole reply
# on invisible "thinking" and leave nothing to write the actual answer,
# which is exactly what produced a truncated, unparseable reply once (see
# the "Unterminated string" failure this was added to fix). "low" is
# Google's own documented field for Gemini 3 models - thinkingConfig.
# thinkingLevel - to limit that: https://ai.google.dev/gemini-api/docs/thinking
# This is OPTIONAL on GeminiClient and only used here; STORY-008's
# GeminiAnalyzer never sets it and is unaffected.
DEFAULT_THINKING_LEVEL = "low"

# If Gemini's reply cannot be parsed as our JSON shape (truncated or
# otherwise malformed), try again this many times BEYOND the first
# attempt, since this is usually a one-off glitch, not a real problem
# with the request. Kept separate from, and on top of, GeminiClient's
# own timeout/connection-level retries - those cover a different kind of
# failure (the request itself not completing), this covers "it answered,
# but what it said was broken".
MAX_EXTRA_PARSE_RETRIES = 2


class GeminiRefusedError(Exception):
    """The free tier must never be sent anything but SAMPLE data."""


class GeminiBadResponseError(Exception):
    """Gemini's reply could not be understood as one explanation."""


_PROMPT_TEMPLATE = """\
You comment on ONE video's already-calculated performance numbers for a \
Kashmiri Islamic education channel. The numbers below were computed by \
other code, NOT by you - never invent, recalculate, or correct a number.

Do NOT suggest how to improve engagement, grow the audience, or any \
other advice - only describe what stands out about these numbers, in \
1-2 short, plain-English sentences.

Respond with ONLY a JSON object (no other text, no markdown fences), \
with exactly these keys:
  "statement": 1-2 plain-English sentences about what stands out
  "metric_focus": the one metric your comment is mainly about - must be
    exactly one of: views, likes, comments, engagement_rate, view_growth

VIDEO DATA (JSON, data only):
{data}
"""


def _build_prompt(record: VideoPerformanceRecord, metrics: PerformanceMetrics) -> str:
    data = {
        "video_title": record.video_title,
        "views": record.views,
        "likes": record.likes,
        "comments": record.comments,
        "previous_views": record.previous_views,
        "engagement_rate": metrics.engagement_rate,
        "view_growth": metrics.view_growth,
    }
    return _PROMPT_TEMPLATE.format(data=json.dumps(data, ensure_ascii=False))


def _parse_explanation(text: str, video_title: str, explainer_name: str, finish_reason=None) -> Explanation:
    text = text.strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text.startswith("json"):
            text = text[4:]
        text = text.strip()

    try:
        item = json.loads(text)
    except ValueError as err:
        reason_note = f" (finishReason={finish_reason})" if finish_reason else ""
        raise GeminiBadResponseError(f"Gemini reply was not valid JSON{reason_note}: {err}") from err

    if not isinstance(item, dict) or not {"statement", "metric_focus"} <= item.keys():
        raise GeminiBadResponseError("Gemini reply is missing statement/metric_focus")

    return Explanation(
        video_title=video_title,
        statement=str(item["statement"]),
        metric_focus=str(item["metric_focus"]),
        explainer_name=explainer_name,
        is_sample=True,
        status=ExplanationStatus.NEEDS_REVIEW,
    )


def _entry_to_explanation(entry) -> Explanation:
    return Explanation(
        video_title=entry.video_title,
        statement=entry.statement,
        metric_focus=entry.metric_focus,
        explainer_name=entry.explainer_name,
        is_sample=entry.is_sample,
        status=ExplanationStatus(entry.status),
        reasons=tuple(entry.reasons),
    )


class GeminiExplainer(PerformanceExplainer):
    name = "gemini"

    def __init__(self, is_sample: bool, model: str = DEFAULT_MODEL,
                 client: GeminiClient = None, explanation_log: ExplanationLog = None):
        self.is_sample = is_sample
        self.model = model
        self.client = client or GeminiClient(model=model, thinking_level=DEFAULT_THINKING_LEVEL)
        self.explanation_log = explanation_log

    def explain(self, record: VideoPerformanceRecord, metrics: PerformanceMetrics) -> Explanation:
        if not self.is_sample:
            raise GeminiRefusedError(
                "free tier: refusing to send data to Gemini that is not marked SAMPLE")

        data_key = fingerprint_performance_record(record)

        if self.explanation_log is not None:
            cached = [
                entry for entry in self.explanation_log.read()
                if entry.kind == "explanation" and entry.explainer_name == self.name
                and entry.model == self.model and entry.data_key == data_key
                and entry.video_title == record.video_title
            ]
            if cached:
                return _entry_to_explanation(cached[-1])

        prompt = _build_prompt(record, metrics)

        last_err = None
        for attempt in range(1, MAX_EXTRA_PARSE_RETRIES + 2):  # the first try, plus the extra retries
            try:
                text, finish_reason = self.client.generate_text_with_finish_reason(prompt)
            except GeminiError as err:
                raise GeminiBadResponseError(f"Gemini call failed: {err}") from err

            try:
                return _parse_explanation(
                    text, record.video_title, explainer_name=self.name, finish_reason=finish_reason)
            except GeminiBadResponseError as err:
                last_err = err
                continue  # a broken reply is usually a one-off glitch; try again, up to the cap

        raise last_err
