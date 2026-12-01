"""rag-service refuses requests bigger than a real chat (422) before looking anything up."""

import pytest
import rag_config
import rag_service
from fastapi.testclient import TestClient

# Without `with`, TestClient skips the startup (species lists, index download)
client = TestClient(rag_service.app)


@pytest.fixture
def no_lookups(monkeypatch):
    monkeypatch.setattr(rag_service, "collection", lambda: pytest.fail("looked up the collection"))


@pytest.mark.parametrize(
    "body",
    [
        {"question": "x" * (rag_config.MAX_QUESTION_CHARS + 1)},
        {"question": "Bag limit?", "rag_keys": ["k"] * (rag_config.MAX_RAG_KEYS + 1)},
        {"question": "Bag limit?", "history": [{"role": "user", "text": "hi"}] * (rag_config.MAX_HISTORY_TURNS + 1)},
        {"question": "Bag limit?", "history": [{"role": "bot", "text": "x" * (rag_config.MAX_TURN_CHARS + 1)}]},
    ],
)
def test_oversized_requests_are_refused(no_lookups, body):
    assert client.post("/chat", json=body).status_code == 422
