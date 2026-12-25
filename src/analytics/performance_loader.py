"""Loads VideoPerformanceRecord objects from a JSON file.

Same file shape as src.analytics.loader: either
  - {"is_sample": true|false, "records": [...]} - preferred, the file
    says for itself whether it is sample data; or
  - a plain JSON array of records - treated as is_sample: false.

Each record is an object with: video_title, views, likes, comments, and
an optional previous_views. A record with an impossible number (like
negative likes) is still LOADED, not rejected - the file must still be
well-formed JSON with the right fields and the right types, but whether
a value makes sense is judged later, by the checker, not here. Rejecting
it at load time would throw the bad row away instead of flagging it.

A missing, empty, or broken file raises PerformanceDataError - it never
returns a partial or empty-by-accident result.
"""

import json
from dataclasses import dataclass
from pathlib import Path

from src.analytics.performance_model import VideoPerformanceRecord

REQUIRED_FIELDS = ("video_title", "views", "likes", "comments")


class PerformanceDataError(Exception):
    """The performance data file is missing, empty, or not in the right shape."""


@dataclass(frozen=True)
class PerformanceDataset:
    records: tuple
    is_sample: bool = False  # True when the file itself says it is sample data


def load_performance_data(path) -> PerformanceDataset:
    """Read and parse the performance data file at path. Returns a
    PerformanceDataset. Raises PerformanceDataError on any problem."""
    file_path = Path(path)

    if not file_path.exists():
        raise PerformanceDataError(f"Performance data file not found: {file_path}")

    raw = file_path.read_text(encoding="utf-8")
    if not raw.strip():
        raise PerformanceDataError(f"Performance data file is empty: {file_path}")

    try:
        data = json.loads(raw)
    except ValueError as err:
        raise PerformanceDataError(f"Performance data file is not valid JSON: {file_path}: {err}") from err

    if isinstance(data, list):
        is_sample = False
        raw_records = data
    elif isinstance(data, dict):
        if not isinstance(data.get("is_sample", False), bool):
            raise PerformanceDataError(f"Performance data file: 'is_sample' must be true or false: {file_path}")
        is_sample = data.get("is_sample", False)
        raw_records = data.get("records")
        if not isinstance(raw_records, list):
            raise PerformanceDataError(
                f"Performance data file: 'records' must be a JSON array: {file_path}")
    else:
        raise PerformanceDataError(
            f"Performance data file must contain a JSON array or an object with 'records': {file_path}")

    records = []
    for index, item in enumerate(raw_records):
        if not isinstance(item, dict):
            raise PerformanceDataError(f"Performance data file: record {index} is not an object: {file_path}")

        missing = [name for name in REQUIRED_FIELDS if name not in item]
        if missing:
            raise PerformanceDataError(
                f"Performance data file: record {index} is missing fields {missing}: {file_path}")

        try:
            previous_views = item.get("previous_views")
            records.append(VideoPerformanceRecord(
                video_title=str(item["video_title"]),
                views=int(item["views"]),
                likes=int(item["likes"]),
                comments=int(item["comments"]),
                previous_views=int(previous_views) if previous_views is not None else None,
            ))
        except (TypeError, ValueError) as err:
            raise PerformanceDataError(
                f"Performance data file: record {index} has a bad field value: {file_path}: {err}") from err

    return PerformanceDataset(records=tuple(records), is_sample=is_sample)
