"""/chat refuses requests bigger than a real chat (422) and limits each client's questions a minute (429)."""

import httpx
import pytest
from api import limits, main
from fastapi.testclient import TestClient

client = TestClient(main.app)


@pytest.fixture
def rag_answers(monkeypatch):
    calls = []

    async def fake_post(self, url, **kwargs):
        calls.append(kwargs["json"])
        return httpx.Response(200, json={"answer": "Yes [1].", "sources": []})

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    return calls


@pytest.mark.parametrize(
    "body",
    [
        {"message": "x" * (limits.MAX_QUESTION_CHARS + 1)},
        {"message": "Bag limit?", "species": "x" * (limits.MAX_SPECIES_CHARS + 1)},
        {"message": "Bag limit?", "rag_keys": ["k"] * (limits.MAX_RAG_KEYS + 1)},
        {"message": "Bag limit?", "rag_keys": ["k" * (limits.MAX_KEY_CHARS + 1)]},
        {"message": "Bag limit?", "history": [{"role": "user", "text": "hi"}] * (limits.MAX_HISTORY_TURNS + 1)},
        {"message": "Bag limit?", "history": [{"role": "bot", "text": "x" * (limits.MAX_TURN_CHARS + 1)}]},
        {"message": "Bag limit?", "location": {"jurisdiction": "x" * 101, "kind": "state"}},
    ],
)
def test_oversized_requests_never_reach_rag_service(rag_answers, body):
    assert client.post("/chat", json=body).status_code == 422
    assert rag_answers == []


def test_largest_allowed_request_goes_through(rag_answers):
    body = {
        "message": "x" * limits.MAX_QUESTION_CHARS,
        "rag_keys": ["k"] * limits.MAX_RAG_KEYS,
        "history": [{"role": "bot", "text": "x" * limits.MAX_TURN_CHARS}] * limits.MAX_HISTORY_TURNS,
    }
    assert client.post("/chat", json=body).status_code == 200
    assert len(rag_answers) == 1


def test_rate_limit_per_client(rag_answers, monkeypatch):
    monkeypatch.setattr(limits, "CHAT_RATE_LIMIT", 3)
    me, other = {"X-Forwarded-For": "203.0.113.5"}, {"X-Forwarded-For": "198.51.100.7"}
    for _ in range(3):
        assert client.post("/chat", json={"message": "Bag limit?"}, headers=me).status_code == 200
    refused = client.post("/chat", json={"message": "Bag limit?"}, headers=me)
    assert refused.status_code == 429
    assert 1 <= int(refused.headers["Retry-After"]) <= 60
    assert client.post("/chat", json={"message": "Bag limit?"}, headers=other).status_code == 200
    assert len(rag_answers) == 4  # the refused question never reached rag-service


def test_rate_limit_window_slides(rag_answers, monkeypatch):
    monkeypatch.setattr(limits, "CHAT_RATE_LIMIT", 1)
    now = [1000.0]
    monkeypatch.setattr(limits.time, "monotonic", lambda: now[0])
    assert client.post("/chat", json={"message": "Bag limit?"}).status_code == 200
    assert client.post("/chat", json={"message": "Bag limit?"}).status_code == 429
    now[0] += limits.WINDOW + 1
    assert client.post("/chat", json={"message": "Bag limit?"}).status_code == 200


def test_client_ip_is_the_entry_cloud_run_adds():
    # A client can send its own X-Forwarded-For; Cloud Run appends the real address after it
    request = main.Request(
        {"type": "http", "headers": [(b"x-forwarded-for", b"1.2.3.4, 203.0.113.5")], "client": ("10.0.0.1", 1234)}
    )
    assert limits.client_ip(request) == "203.0.113.5"
    request = main.Request({"type": "http", "headers": [], "client": ("172.18.0.4", 1234)})
    assert limits.client_ip(request) == "172.18.0.4"  # docker compose: no proxy in front
