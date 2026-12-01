"""chat.py (retrieval and answers) and rag_service.py (the /chat server), with ChromaDB, the
embedding model and Gemini stood in for, so no GCP credentials or running services are needed."""

import os

os.environ.setdefault("GCP_PROJECT", "test-project")  # chat.py reads it at import

import chat
import pytest
import rag_service
from fastapi.testclient import TestClient

CHUNKS = [
    {
        "id": "fl-1",
        "text": "Florida – Saltwater Regulations\nSection: Dolphin\n\nDolphin: 5 per person.",
        "state": "Florida",
        "title": "Saltwater Regulations",
        "section": "Dolphin",
        "link": "https://fl.example/regs",
        "sp_dolphin": True,
    },
    {
        "id": "fed-1",
        "text": "Federal – 50 CFR PART 622\nSection: § 622.37 Size limits.\n\nDolphin, 20 inches.",
        "state": "Federal",
        "title": "50 CFR PART 622",
        "section": "§ 622.37 Size limits.",
        "link": "https://www.ecfr.gov/current/title-50/section-622.37",
    },
    {
        "id": "ga-1",
        "text": "Georgia – Fishing Regulations\nSection: Licenses\n\nA license is required.",
        "state": "Georgia",
        "title": "Fishing Regulations",
        "section": "Licenses",
        "link": "",
    },
]


def matches(meta, where):
    """Enough of ChromaDB's where filters for chat.retrieve(): $in, equality, $and, $or."""
    if not where:
        return True
    if "$and" in where:
        return all(matches(meta, w) for w in where["$and"])
    if "$or" in where:
        return any(matches(meta, w) for w in where["$or"])
    ((key, condition),) = where.items()
    if isinstance(condition, dict):
        return meta.get(key) in condition["$in"]
    return meta.get(key) == condition


class FakeCollection:
    def __init__(self, chunks=CHUNKS):
        self.chunks, self.queries = chunks, []

    def get(self, where=None, limit=None):
        return {"ids": [c["id"] for c in self.chunks if matches(c, where)][:limit]}

    def query(self, query_embeddings, n_results, where=None):
        self.queries.append(where)
        found = [c for c in self.chunks if matches(c, where)][:n_results]
        metas = [{k: v for k, v in c.items() if k not in ("id", "text")} for c in found]
        return {
            "ids": [[c["id"] for c in found]],
            "documents": [[c["text"] for c in found]],
            "metadatas": [metas],
            "distances": [[0.1 * i for i in range(len(found))]],
        }

    def count(self):
        return len(self.chunks)


@pytest.fixture
def fake_llm(monkeypatch):
    """No Vertex AI: a constant embedding, and an answer that cites excerpts [2] and [1]."""
    prompts = []

    def fake_generate(prompt):
        prompts.append(prompt)
        return fake_generate.reply

    fake_generate.reply = "The size limit is 20 inches [2]. The bag limit is 5 per person [1][2]."
    fake_generate.prompts = prompts
    monkeypatch.setattr(chat, "generate_query_embedding", lambda text: [0.0] * 4)
    monkeypatch.setattr(chat, "generate", fake_generate)
    monkeypatch.setattr(chat, "federal_states", lambda: ["Federal"])
    return fake_generate


# --- helpers ---


def test_cited_numbers_in_order_of_first_citation():
    assert chat.cited_numbers("A [3]. B [1][3]. C [2, 5]. D [9].", n_sources=5) == [3, 1, 2, 5]


def test_renumber_citations():
    text = "A [3]. B [1][3]. C [3, 1]. D [9]."
    assert chat.renumber_citations(text, {3: 1, 1: 2}) == "A [1]. B [2][1]. C [1][2]. D ."


def test_describe_location():
    assert chat.describe_location({"jurisdiction": "Texas", "kind": "state"}) == ("Texas (state waters)", ["Texas"])
    place, states = chat.describe_location(
        {"jurisdiction": "Federal - Gulf", "kind": "federal", "nearest_state": "Florida"}
    )
    assert place == "federal waters (Gulf region), landing in Florida" and states == ["Florida"]
    assert chat.describe_location({"jurisdiction": "none", "kind": "none"}) == ("outside US waters", [])


def test_detect_states():
    assert chat.detect_states("Bag limit in new york or Georgia? And Georgia again") == ["New York", "Georgia"]


def test_build_prompt_keeps_recent_history_only(monkeypatch):
    monkeypatch.setattr(chat, "HISTORY_TURNS", 2)
    history = [{"role": "user", "text": "first"}, {"role": "bot", "text": "second"}, {"role": "user", "text": "third"}]
    prompt = chat.build_prompt("Q?", CHUNKS[:1], catch_date="2026-11-08", history=history)
    assert "first" not in prompt and "Assistant: second" in prompt and "Angler: third" in prompt
    assert "Catch date: 2026-11-08" in prompt and "[1] Florida – Saltwater Regulations" in prompt


# --- answer() ---


def test_answer_renumbers_and_returns_only_cited_sources(fake_llm):
    result = chat.answer(
        "What is the bag limit for dolphin in Florida?", rag_keys=["dolphin"], collection=FakeCollection()
    )
    # [2] is cited first, so it becomes [1]
    assert result["answer"] == "The size limit is 20 inches [1]. The bag limit is 5 per person [2][1]."
    assert [s["id"] for s in result["sources"]] == [result["retrieved"][1]["id"], result["retrieved"][0]["id"]]
    assert result["states"] == ["Florida"]
    # Georgia's chunk is filtered out by state
    assert all(s["state"] in ("Florida", "Federal") for s in result["retrieved"])


def test_answer_after_photo_uses_location_and_species(fake_llm):
    location = {
        "jurisdiction": "Federal - Gulf",
        "kind": "federal",
        "nearest_state": "Florida",
        "catch_date": "2026-11-08",
    }
    db = FakeCollection()
    result = chat.answer(None, species="dolphin", rag_keys=["dolphin"], location=location, collection=db)
    prompt = fake_llm.prompts[-1]
    assert "Can I keep it?" in prompt and "Fish identified in the angler's photo: dolphin" in prompt
    assert "landing in Florida" in prompt and "Catch date: 2026-11-08" in prompt
    # The first search prefers chunks tagged with the species, within Florida and federal documents
    assert db.queries[0] == {"$and": [{"state": {"$in": ["Florida", "Federal"]}}, {"sp_dolphin": True}]}
    assert result["states"] == ["Florida"]


def test_question_state_wins_over_location(fake_llm):
    result = chat.answer(
        "Do I need a license in Georgia?",
        location={"jurisdiction": "Florida", "kind": "state"},
        collection=FakeCollection(),
    )
    assert result["states"] == ["Georgia"]


def test_answer_notes_a_state_with_no_documents(fake_llm):
    result = chat.answer("Bag limit in Ohio?", collection=FakeCollection())
    assert "no regulations for Ohio" in result["note"] and "Note:" in fake_llm.prompts[-1]


def test_answer_outside_us_waters_skips_the_llm(fake_llm):
    result = chat.answer(
        None, species="cod", location={"jurisdiction": "none", "kind": "none"}, collection=FakeCollection()
    )
    assert result["answer"] == chat.OUTSIDE_US_ANSWER and result["sources"] == []
    assert fake_llm.prompts == []


def test_answer_with_no_text_falls_back(fake_llm):
    fake_llm.reply = ""
    result = chat.answer("Bag limit in Florida?", collection=FakeCollection())
    assert result["answer"] == chat.NO_ANSWER and result["sources"] == []


def test_answer_needs_question_or_species(fake_llm):
    with pytest.raises(ValueError):
        chat.answer(None, collection=FakeCollection())


# --- rag_service.py ---


@pytest.fixture
def client(monkeypatch, fake_llm):
    monkeypatch.setattr(rag_service, "download_species_files", lambda: None)
    monkeypatch.setattr(chat, "get_collection", lambda: FakeCollection())
    with TestClient(rag_service.app) as test_client:
        yield test_client


def test_service_chat(client):
    response = client.post(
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


def test_service_needs_question_or_species(client):
    assert client.post("/chat", json={"question": None}).status_code == 400


def test_service_503_without_chromadb(client, monkeypatch):
    def down():
        raise ConnectionError("ChromaDB is down")

    monkeypatch.setattr(chat, "get_collection", down)
    assert client.post("/chat", json={"question": "Bag limit in Florida?"}).status_code == 503
    assert client.get("/health").json() == {"status": "ok", "chromadb": False, "chunks": None}


def test_service_502_when_answering_fails(client, monkeypatch):
    def broken(prompt):
        raise RuntimeError("Gemini error")

    monkeypatch.setattr(chat, "generate", broken)
    assert client.post("/chat", json={"question": "Bag limit in Florida?"}).status_code == 502


def test_service_health(client):
    assert client.get("/health").json() == {"status": "ok", "chromadb": True, "chunks": len(CHUNKS)}
