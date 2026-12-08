"""Structured log fields reach the JSON line Cloud Logging parses."""

import json
import logging

from app.utils.logging import CloudJsonFormatter


def test_json_fields_extra_is_merged_into_the_log_entry() -> None:
    record = logging.LogRecord(
        "x", logging.INFO, __file__, 1, "ingestion_quality", None, None
    )
    record.json_fields = {"event": "ingestion_quality", "quality_empty_body": 2}
    entry = json.loads(CloudJsonFormatter().format(record))
    assert entry["message"] == "ingestion_quality"
    assert entry["event"] == "ingestion_quality"
    assert entry["quality_empty_body"] == 2


def test_json_fields_cannot_overwrite_core_keys() -> None:
    record = logging.LogRecord("x", logging.WARNING, __file__, 1, "m", None, None)
    record.json_fields = {"severity": "DEBUG"}
    entry = json.loads(CloudJsonFormatter().format(record))
    assert entry["severity"] == "WARNING"
