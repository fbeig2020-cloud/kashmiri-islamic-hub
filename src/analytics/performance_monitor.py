"""Runs the performance checks over a data file and logs every outcome.

run_and_log_monitoring() is the one function that should be used to
monitor a file, so no result - and no failure - can skip the log:
  - On success, every record's CheckedMetrics is logged (needs_review or
    suspect, with reasons), then returned.
  - If the file cannot even be loaded (missing, broken, bad fields), a
    "failure" entry is logged and the original error is re-raised - the
    system failing to monitor is itself logged, not swallowed.
  - If saving to the log fails, that error is raised instead of
    returning a result - a result that was not actually logged is never
    handed back as if all is well.

No AI here yet, and no human review step - just running the plain-code
checks and keeping an honest record of what they found.
"""

from src.analytics.performance_checker import check_record
from src.analytics.performance_loader import PerformanceDataError, load_performance_data
from src.analytics.performance_log import PerformanceLog, PerformanceLogEntry
from src.analytics.performance_model import compute_metrics


def run_and_log_monitoring(data_file, log: PerformanceLog = None) -> tuple:
    """Load data_file, check every record, log every outcome, and return
    the tuple of CheckedMetrics. Raises PerformanceDataError if the file
    cannot be loaded (and logs a failure entry first)."""
    log = log or PerformanceLog()

    try:
        dataset = load_performance_data(data_file)
    except PerformanceDataError as err:
        log.append(PerformanceLogEntry.for_failure(str(err), is_sample=False))
        raise

    checked_rows = []
    for record in dataset.records:
        checked = check_record(record, compute_metrics(record))
        log.append(PerformanceLogEntry.for_checked(record, checked, dataset.is_sample))
        checked_rows.append(checked)

    return tuple(checked_rows)
