"""chat.py (retrieval and answers) and rag_service.py (the /chat server), with ChromaDB, the
embedding model and Gemini stood in for, so no GCP credentials or running services are needed."""

import chat
import pytest
from chat_fakes import CHUNKS, FakeCollection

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
