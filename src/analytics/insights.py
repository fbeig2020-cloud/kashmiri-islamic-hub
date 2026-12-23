"""Runs an AudienceAnalyzer over AudienceRecords and checks the result.

generate_insights() is the only way insights should be produced: it makes
sure there is data to analyze, that the analyzer actually produced
something, and that every insight it hands back really is backed by the
data - anything that is not gets marked suspect, with a reason, rather
than dropped or trusted blindly.
"""

from src.analytics.analyzer import AudienceAnalyzer
from src.analytics.log import AudienceInsightLog, InsightLogEntry
from src.analytics.model import AudienceRecord, Insight, InsightStatus, fingerprint_records


class AnalysisError(Exception):
    """No data to analyze, or the analyzer failed, or it returned nothing."""


def generate_insights(records: tuple, analyzer: AudienceAnalyzer, is_sample: bool = False) -> tuple:
    """Return a tuple of Insight, each checked against records. Raises
    AnalysisError if there is no data, the analyzer raises, or it returns
    no insights at all."""
    if not records:
        raise AnalysisError("no audience data to analyze")

    try:
        raw_insights = analyzer.analyze(tuple(records))
    except Exception as err:
        raise AnalysisError(f"analyzer {analyzer.name!r} failed: {err}") from err

    if not raw_insights:
        raise AnalysisError(f"analyzer {analyzer.name!r} produced no insights")

    known_topics = {record.topic for record in records}
    known_titles = {record.video_title for record in records}

    checked = []
    for insight in raw_insights:
        stamped = Insight(
            statement=insight.statement,
            topic=insight.topic,
            support=insight.support,
            analyzer_name=analyzer.name,
            is_sample=is_sample,
            status=InsightStatus.NEEDS_REVIEW,
        )
        checked.append(_check_against_data(stamped, known_topics, known_titles))

    return tuple(checked)


def _check_against_data(insight: Insight, known_topics: set, known_titles: set) -> Insight:
    reasons = []

    if not insight.topic or insight.topic not in known_topics:
        reasons.append(f"topic {insight.topic!r} is not in the audience data")

    if not insight.support:
        reasons.append("insight has no supporting numbers or video titles")
    elif not any(_supported_by_data(item, known_titles) for item in insight.support):
        reasons.append("none of the support refers to data we were given")

    if reasons:
        return insight.flagged_as_suspect(reasons)
    return insight


def _supported_by_data(item: str, known_titles: set) -> bool:
    text = str(item)
    if text in known_titles:
        return True
    return any(char.isdigit() for char in text)  # a number, e.g. "1200 total views"


def run_and_log_analysis(
    records: tuple,
    analyzer: AudienceAnalyzer,
    is_sample: bool = False,
    log: AudienceInsightLog = None,
) -> tuple:
    """Run generate_insights() and log every outcome - this is the one
    function that should be used to run an analysis, so no result can
    skip the log.

    On success, logs each insight (needs_review or suspect) and returns
    them. On an AnalysisError, logs a failure entry and re-raises it. If
    saving to the log itself fails, raises AudienceInsightSaveError
    instead of returning the insights - a result that was not actually
    logged is never handed back as if all is well."""
    log = log or AudienceInsightLog()
    model = getattr(analyzer, "model", "")
    data_key = fingerprint_records(tuple(records)) if model else ""

    try:
        insights = generate_insights(records, analyzer, is_sample=is_sample)
    except AnalysisError as err:
        log.append(InsightLogEntry.for_failure(
            str(err), analyzer.name, is_sample, model=model, data_key=data_key))
        raise

    for insight in insights:
        log.append(InsightLogEntry.for_insight(
            insight, analyzer.name, is_sample, model=model, data_key=data_key))

    return insights
