"""Loads AudienceRecord objects from a JSON file.

The file holds either:
  - a JSON object: {"is_sample": true|false, "records": [...]} - the
    preferred shape, because the file itself says whether it is sample
    data, so nothing reading it ever has to be told separately and can
    never forget to say so; or
  - a plain JSON array of records (kept for files written before this
    shape existed) - treated as is_sample: false, since it does not say.

Each record is an object with: video_title, topic, views, likes,
comments (a list of comment texts). A missing, empty, or broken file
raises AudienceDataError with a clear message - it never returns a
partial or empty-by-accident result.
"""

import json
from dataclasses import dataclass, field
from pathlib import Path

from src.analytics.model import AudienceRecord

REQUIRED_FIELDS = ("video_title", "topic", "views", "likes", "comments")


class AudienceDataError(Exception):
    """The audience data file is missing, empty, or not in the right shape."""


@dataclass(frozen=True)
class AudienceDataset:
    records: tuple
    is_sample: bool = False  # True when the file itself says it is sample data


def load_audience_data(path) -> AudienceDataset:
    """Read and parse the audience data file at path. Returns an
    AudienceDataset. Raises AudienceDataError on any problem."""
    file_path = Path(path)

    if not file_path.exists():
        raise AudienceDataError(f"Audience data file not found: {file_path}")

    raw = file_path.read_text(encoding="utf-8")
    if not raw.strip():
        raise AudienceDataError(f"Audience data file is empty: {file_path}")

    try:
        data = json.loads(raw)
    except ValueError as err:
        raise AudienceDataError(f"Audience data file is not valid JSON: {file_path}: {err}") from err

    if isinstance(data, list):
        is_sample = False
        raw_records = data
    elif isinstance(data, dict):
        if not isinstance(data.get("is_sample", False), bool):
            raise AudienceDataError(f"Audience data file: 'is_sample' must be true or false: {file_path}")
        is_sample = data.get("is_sample", False)
        raw_records = data.get("records")
        if not isinstance(raw_records, list):
            raise AudienceDataError(
                f"Audience data file: 'records' must be a JSON array: {file_path}")
    else:
        raise AudienceDataError(
            f"Audience data file must contain a JSON array or an object with 'records': {file_path}")

    records = []
    for index, item in enumerate(raw_records):
        if not isinstance(item, dict):
            raise AudienceDataError(f"Audience data file: record {index} is not an object: {file_path}")

        missing = [name for name in REQUIRED_FIELDS if name not in item]
        if missing:
            raise AudienceDataError(
                f"Audience data file: record {index} is missing fields {missing}: {file_path}")

        try:
            records.append(AudienceRecord(
                video_title=str(item["video_title"]),
                topic=str(item["topic"]),
                views=int(item["views"]),
                likes=int(item["likes"]),
                comments=tuple(str(c) for c in item["comments"]),
            ))
        except (TypeError, ValueError) as err:
            raise AudienceDataError(
                f"Audience data file: record {index} has a bad field value: {file_path}: {err}") from err

    return AudienceDataset(records=tuple(records), is_sample=is_sample)
