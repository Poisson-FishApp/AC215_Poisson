"""monitoring.JsonFormatter: request log entries as Cloud Logging's structured JSON."""

import json
import logging

import pytest
from api import monitoring


def test_formatter_writes_cloud_logging_json():
    record = logging.LogRecord("api-service.requests", logging.WARNING, __file__, 1, "POST /chat 429 3 ms", None, None)
    record.fields = {"path": "/chat", "status": 429}
    entry = json.loads(monitoring.JsonFormatter().format(record))
    assert entry == {
        "severity": "WARNING",
        "message": "POST /chat 429 3 ms",
        "logger": "api-service.requests",
        "path": "/chat",
        "status": 429,
    }
    try:
        raise ValueError("boom")
    except ValueError:
        import sys

        record.exc_info = sys.exc_info()
    entry = json.loads(monitoring.JsonFormatter().format(record))
    assert "ValueError: boom" in entry["stack_trace"]
    assert entry["@type"].endswith("ReportedErrorEvent")


@pytest.mark.parametrize(
    "status,level",
    [(200, logging.INFO), (404, logging.INFO), (429, logging.WARNING), (502, logging.ERROR), (503, logging.ERROR)],
)
def test_severity(status, level):
    assert monitoring.severity(status) == level


def test_note_and_call_outside_a_request_are_ignored():
    monitoring.note(species="dolphin")  # no request in progress: nothing to add to, and no error
    monitoring.call("rag-service", 200, 0.0)
