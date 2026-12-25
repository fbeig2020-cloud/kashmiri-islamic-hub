"""Runs an explainer over every row and logs every outcome.

run_and_log_explanations() is the one function that should be used to
explain a dataset, so no result - and no failure - can skip the log.
Unlike monitoring, one row's explainer failing (e.g. Gemini timed out)
does NOT stop the rest: that row's numbers are already safe in the
performance log (src.analytics.performance_log), untouched by this
module, so a failure here only means "no explanation for this one
video" - logged honestly, not silently dropped, and not allowed to
lose the other rows' explanations.
"""

from src.analytics.performance_explainer import PerformanceExplainer
from src.analytics.performance_explanation_checker import check_explanation
from src.analytics.performance_explanation_log import ExplanationLog, ExplanationLogEntry
from src.analytics.performance_model import compute_metrics, fingerprint_performance_record


def run_and_log_explanations(records: tuple, explainer: PerformanceExplainer,
                              is_sample: bool = False, log: ExplanationLog = None) -> tuple:
    """Explain every record in records with explainer, logging every
    outcome (success or per-row failure). Returns a tuple of
    (video_title, Explanation-or-None, error-or-None) so a caller can
    tell which rows succeeded and which did not, without losing either."""
    log = log or ExplanationLog()
    model = getattr(explainer, "model", "")

    results = []
    for record in records:
        metrics = compute_metrics(record)
        data_key = fingerprint_performance_record(record) if model else ""
        try:
            raw = explainer.explain(record, metrics)
        except Exception as err:
            log.append(ExplanationLogEntry.for_failure(
                record.video_title, str(err), explainer.name, is_sample, model=model, data_key=data_key))
            results.append((record.video_title, None, str(err)))
            continue

        stamped = type(raw)(
            video_title=raw.video_title,
            statement=raw.statement,
            metric_focus=raw.metric_focus,
            explainer_name=explainer.name,
            is_sample=is_sample,
            status=raw.status,
        )
        checked = check_explanation(stamped, record, metrics)
        log.append(ExplanationLogEntry.for_explanation(checked, model=model, data_key=data_key))
        results.append((record.video_title, checked, None))

    return tuple(results)
