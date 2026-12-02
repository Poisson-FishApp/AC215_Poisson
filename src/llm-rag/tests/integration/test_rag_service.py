"""rag_service.py over HTTP: /chat and /health with ChromaDB, the embedding model and Gemini stood in for
(tests/chat_fakes.py, the fake_llm fixture in tests/conftest.py), and the size limits (422) it checks first."""

import chat
import pytest
import rag_config
import rag_service
from chat_fakes import CHUNKS, FakeCollection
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


# --- /chat and /health, started like the real server ---


@pytest.fixture
def service_client(monkeypatch, fake_llm):
    monkeypatch.setattr(rag_service, "download_species_files", lambda index_folder=None: None)
    monkeypatch.setattr(chat, "get_collection", lambda: FakeCollection())
    with TestClient(rag_service.app) as test_client:
        yield test_client


def test_service_chat(service_client):
    response = service_client.post(
        "/chat",
        json={
            "question": None,
            "species": "dolphin",
            "rag_keys": ["dolphin"],
            "history": [],
            "location": {"jurisdiction": "Federal - Gulf", "kind": "federal", "nearest_state": "Florida"},
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["answer"].startswith("The size limit is 20 inches [1]")
    assert body["sources"][0] == {
        "state": "Federal",
        "title": "50 CFR PART 622",
        "section": "§ 622.37 Size limits.",
        "link": "https://www.ecfr.gov/current/title-50/section-622.37",
    }


def test_service_needs_question_or_species(service_client):
    assert service_client.post("/chat", json={"question": None}).status_code == 400


def test_service_503_without_chromadb(service_client, monkeypatch):
    def down():
        raise ConnectionError("ChromaDB is down")

    monkeypatch.setattr(chat, "get_collection", down)
    assert service_client.post("/chat", json={"question": "Bag limit in Florida?"}).status_code == 503
    assert service_client.get("/health").json() == {"status": "ok", "chromadb": False, "chunks": None}


def test_service_502_when_answering_fails(service_client, monkeypatch):
    def broken(prompt):
        raise RuntimeError("Gemini error")

    monkeypatch.setattr(chat, "generate", broken)
    assert service_client.post("/chat", json={"question": "Bag limit in Florida?"}).status_code == 502


def test_service_health(service_client):
    assert service_client.get("/health").json() == {"status": "ok", "chromadb": True, "chunks": len(CHUNKS)}
