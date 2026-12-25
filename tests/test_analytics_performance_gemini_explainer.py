import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from src.analytics.performance_explainer import ExplanationStatus
from src.analytics.performance_explanation_log import ExplanationLog
from src.analytics.performance_gemini_explainer import (
    DEFAULT_MODEL,
    GeminiBadResponseError,
    GeminiExplainer,
    GeminiRefusedError,
)
from src.analytics.performance_model import VideoPerformanceRecord, compute_metrics


def make_record(views=1000, likes=100, comments=20, previous_views=800):
    return VideoPerformanceRecord(
        video_title="Title A", views=views, likes=likes, comments=comments, previous_views=previous_views)


class FakeGeminiClient:
    """Stands in for GeminiClient - never touches the network."""

    def __init__(self, text=None, texts=None, error=None, finish_reason="STOP"):
        self.model = DEFAULT_MODEL
        self._texts = list(texts) if texts is not None else ([text] if text is not None else [])
        self._error = error
        self._finish_reason = finish_reason
        self.calls = []

    def generate_text(self, prompt):
        self.calls.append(prompt)
        if self._error:
            raise self._error
        return self._texts.pop(0) if len(self._texts) > 1 else self._texts[0]

    def generate_text_with_finish_reason(self, prompt):
        text = self.generate_text(prompt)
        return text, self._finish_reason


def good_reply():
    return json.dumps({"statement": "Views grew by 200 since the last count.", "metric_focus": "view_growth"})


class TestGeminiExplainer(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.explanation_log = ExplanationLog(Path(self._tmp.name) / "explanations.jsonl")

    def test_refuses_non_sample_data(self):
        explainer = GeminiExplainer(is_sample=False, client=FakeGeminiClient(text=good_reply()))
        record = make_record()

        with self.assertRaises(GeminiRefusedError):
            explainer.explain(record, compute_metrics(record))

    def test_refusal_never_calls_gemini(self):
        client = FakeGeminiClient(text=good_reply())
        explainer = GeminiExplainer(is_sample=False, client=client)
        record = make_record()

        with self.assertRaises(GeminiRefusedError):
            explainer.explain(record, compute_metrics(record))
        self.assertEqual(client.calls, [])

    def test_sample_data_is_accepted_and_parsed(self):
        client = FakeGeminiClient(text=good_reply())
        explainer = GeminiExplainer(is_sample=True, client=client)
        record = make_record()

        explanation = explainer.explain(record, compute_metrics(record))

        self.assertEqual(explanation.metric_focus, "view_growth")
        self.assertEqual(explanation.status, ExplanationStatus.NEEDS_REVIEW)

    def test_prompt_tells_ai_not_to_calculate_or_advise(self):
        client = FakeGeminiClient(text=good_reply())
        explainer = GeminiExplainer(is_sample=True, client=client)
        record = make_record()

        explainer.explain(record, compute_metrics(record))

        prompt = client.calls[0]
        self.assertIn("NOT by you", prompt)
        self.assertIn("Do NOT suggest how to improve engagement", prompt)

    def test_bad_json_reply_raises_clear_error(self):
        client = FakeGeminiClient(text="not json at all")
        explainer = GeminiExplainer(is_sample=True, client=client)
        record = make_record()

        with self.assertRaises(GeminiBadResponseError):
            explainer.explain(record, compute_metrics(record))

    def test_reply_missing_required_keys_raises(self):
        client = FakeGeminiClient(text=json.dumps({"statement": "x"}))
        explainer = GeminiExplainer(is_sample=True, client=client)
        record = make_record()

        with self.assertRaises(GeminiBadResponseError):
            explainer.explain(record, compute_metrics(record))

    def test_broken_reply_is_retried_then_succeeds(self):
        client = FakeGeminiClient(texts=["not json", good_reply()])
        explainer = GeminiExplainer(is_sample=True, client=client)
        record = make_record()

        explanation = explainer.explain(record, compute_metrics(record))

        self.assertEqual(explanation.metric_focus, "view_growth")
        self.assertEqual(len(client.calls), 2)  # first try broke, second try worked

    def test_broken_reply_gives_up_after_the_capped_extra_retries(self):
        client = FakeGeminiClient(text="still not json")  # every attempt fails the same way
        explainer = GeminiExplainer(is_sample=True, client=client)
        record = make_record()

        with self.assertRaises(GeminiBadResponseError):
            explainer.explain(record, compute_metrics(record))

        # 1 first try + 2 extra retries = 3 attempts total, never more
        self.assertEqual(len(client.calls), 3)

    def test_broken_reply_error_mentions_finish_reason(self):
        client = FakeGeminiClient(text="not json", finish_reason="MAX_TOKENS")
        explainer = GeminiExplainer(is_sample=True, client=client)
        record = make_record()

        with self.assertRaises(GeminiBadResponseError) as ctx:
            explainer.explain(record, compute_metrics(record))

        self.assertIn("MAX_TOKENS", str(ctx.exception))

    def test_default_client_uses_a_low_thinking_level(self):
        explainer = GeminiExplainer(is_sample=True)
        self.assertEqual(explainer.client.thinking_level, "low")

    def test_same_record_is_not_sent_to_gemini_twice(self):
        client = FakeGeminiClient(text=good_reply())
        record = make_record()

        explainer1 = GeminiExplainer(is_sample=True, client=client, explanation_log=self.explanation_log)
        from src.analytics.performance_explanation_runner import run_and_log_explanations
        run_and_log_explanations((record,), explainer1, is_sample=True, log=self.explanation_log)
        self.assertEqual(len(client.calls), 1)

        explainer2 = GeminiExplainer(is_sample=True, client=client, explanation_log=self.explanation_log)
        run_and_log_explanations((record,), explainer2, is_sample=True, log=self.explanation_log)

        self.assertEqual(len(client.calls), 1)  # still just once -- the cached result was used


if __name__ == "__main__":
    unittest.main()
