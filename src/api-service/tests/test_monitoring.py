"""One structured log entry per request (api/monitoring.py), as Cloud Logging reads it."""

import json
import logging

import httpx
from api import main, monitoring
from fastapi.testclient import TestClient

client = TestClient(main.app)


def entries(caplog):
    """The request log entries: (level, fields)."""
    return [(r.levelname, r.fields) for r in caplog.records if r.name == "api-service.requests"]


def fake_post(status=200, body=None):
    async def post(self, url, **kwargs):
        return httpx.Response(status, json=body if body is not None else {})

    return post


def test_chat_entry_has_the_call_and_no_question_text(caplog, monkeypatch):
    monkeypatch.setattr(
        httpx.AsyncClient,
        "post",
        fake_post(body={"answer": "Yes [1].", "sources": [{"state": "Virginia", "title": "Regs"}]}),
    )
    caplog.set_level(logging.INFO)
    client.post(
        "/chat",
        json={
            "message": "Can I keep a striped bass?",
            "species": "striped bass",
            "location": {"jurisdiction": "Virginia", "kind": "state"},
        },
    )
    [(level, fields)] = entries(caplog)
    assert level == "INFO"
    assert fields["method"] == "POST" and fields["path"] == "/chat" and fields["status"] == 200
    assert fields["latency_ms"] >= 0
    assert [call["service"] for call in fields["calls"]] == ["rag-service"]
    assert fields["calls"][0]["status"] == 200
    assert fields["jurisdiction"] == "Virginia" and fields["species"] == "striped bass"
    assert fields["question_chars"] == len("Can I keep a striped bass?") and fields["sources"] == 1
    assert "striped bass?" not in json.dumps(fields)  # the question itself is never logged


def test_unreachable_service_is_an_error_entry(caplog, monkeypatch):
    async def down(self, url, **kwargs):
        raise httpx.ConnectError("down")

    monkeypatch.setattr(httpx.AsyncClient, "post", down)
    caplog.set_level(logging.INFO)
    client.post("/chat", json={"message": "Bag limit?"})
    [(level, fields)] = entries(caplog)
    assert level == "ERROR" and fields["status"] == 503
    assert fields["calls"][0] == {
        "service": "rag-service",
        "status": "unreachable",
        "latency_ms": fields["calls"][0]["latency_ms"],
    }


def test_predict_entry_has_the_answer(caplog, monkeypatch):
    monkeypatch.setattr(main, "CLASSIFIER", "zero-shot")
    monkeypatch.setattr(
        httpx.AsyncClient,
        "post",
        fake_post(
            body={
                "species": "black_crappie",
                "confidence": 0.84,
                "confirmed": True,
                "tier": "home",
                "model": "release_1794439034/bioclip-2@2957b32",
            }
        ),
    )
    caplog.set_level(logging.INFO)
    client.post(
        "/predict", files={"file": ("fish.jpg", b"\xff\xd8 fake", "image/jpeg")}, data={"jurisdiction": "Georgia"}
    )
    [(_, fields)] = entries(caplog)
    assert fields["calls"][0]["service"] == "zero-shot-deploy"
    assert (fields["species"], fields["confidence"], fields["confirmed"]) == ("black_crappie", 0.84, True)
    assert fields["jurisdiction"] == "Georgia" and "image_kb" in fields
    assert fields["model"] == "release_1794439034/bioclip-2@2957b32"


def test_cnn_predict_entry_names_the_classifier(caplog, monkeypatch):
    monkeypatch.setattr(main, "CLASSIFIER", "cnn")
    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post(body={"species": "mahi_mahi", "confidence": 0.9}))
    caplog.set_level(logging.INFO)
    client.post("/predict", files={"file": ("fish.jpg", b"\xff\xd8 fake", "image/jpeg")})
    [(_, fields)] = entries(caplog)
    assert fields["model"] == "cnn"


def test_request_id_is_logged_and_returned(caplog):
    caplog.set_level(logging.INFO)
    first = client.get("/missing", headers={"Origin": "http://localhost:8080"})
    second = client.get("/missing")
    ids = [fields["request_id"] for _, fields in entries(caplog)]
    assert ids == [first.headers["X-Request-ID"], second.headers["X-Request-ID"]]
    assert ids[0] != ids[1] and len(ids[0]) == 32
    # The browser app may read it (CORS)
    assert "x-request-id" in first.headers["Access-Control-Expose-Headers"].lower()


def test_health_and_preflights_are_not_logged(caplog):
    caplog.set_level(logging.INFO)
    client.get("/health")
    client.options("/chat", headers={"Origin": "http://localhost:8080", "Access-Control-Request-Method": "POST"})
    assert entries(caplog) == []


def test_unexpected_errors_are_logged_with_their_stack_trace(caplog, monkeypatch):
    async def broken(self, url, **kwargs):
        raise RuntimeError("bug")

    monkeypatch.setattr(httpx.AsyncClient, "post", broken)
    caplog.set_level(logging.INFO)
    response = TestClient(main.app, raise_server_exceptions=False).post("/chat", json={"message": "Bag limit?"})
    assert response.status_code == 500
    [record] = [r for r in caplog.records if r.name == "api-service.requests"]
    assert record.levelname == "ERROR" and record.exc_info and record.fields["status"] == 500


def test_trace_links_the_entry_to_cloud_runs_request_log(caplog, monkeypatch):
    monkeypatch.setattr(monitoring, "PROJECT", "ac215-poisson")
    caplog.set_level(logging.INFO)
    client.get("/missing", headers={"X-Cloud-Trace-Context": "abc123/456;o=1"})
    [(_, fields)] = entries(caplog)
    assert fields["logging.googleapis.com/trace"] == "projects/ac215-poisson/traces/abc123"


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
