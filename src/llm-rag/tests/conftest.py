import os

os.environ.setdefault("GCP_PROJECT", "test-project")  # chat.py reads it at import

import chat
import pytest
from helpers import make_response
from regs_data_input import discover_tools


def pytest_collection_modifyitems(config, items):
    # Live website tests are slow and depend on sites being up, so they only run when asked
    if os.environ.get("RUN_NETWORK_TESTS") == "1":
        return
    skip = pytest.mark.skip(reason="talks to live websites; set RUN_NETWORK_TESTS=1 to run")
    for item in items:
        if "network" in item.keywords:
            item.add_marker(skip)


@pytest.fixture(autouse=True)
def fresh_fetch_state(monkeypatch):
    """Start every test with an empty response cache and no delay between requests."""
    discover_tools._cache.clear()
    monkeypatch.setattr(discover_tools, "REQUEST_DELAY", 0)


@pytest.fixture
def fake_web(monkeypatch):
    """Serve responses from a dict instead of the network, and record which URLs were requested."""
    pages, requested = {}, []

    def fake_get(url, timeout=None, headers=None):
        requested.append(url)
        if url not in pages:
            return make_response(url, b"not found", status=404)
        return pages[url]

    monkeypatch.setattr(discover_tools.session, "get", fake_get)
    fake_get.pages, fake_get.requested = pages, requested
    return fake_get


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
