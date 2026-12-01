"""The agent loop with Gemini replaced by a script of model turns; HTTP is faked too."""

import pytest
from google.genai import types
from helpers import function_call_turn, make_pdf, make_response, search_response, text_turn
from regs_data_input import discover_agent
from regs_data_input.discover_agent import discover_state, make_web_search

ENTRY = "https://dec.ny.gov/things-to-do/freshwater-fishing/regulations"
GUIDE = "https://dec.ny.gov/regs/guide.pdf"


class FakeClient:
    """Answers agent turns from a script, and search calls (string prompts) from a second script."""

    def __init__(self, turns=(), searches=()):
        self.turns, self.searches, self.calls = list(turns), list(searches), []
        self.models = self

    def generate_content(self, model, contents, config):
        self.calls.append(
            {"model": model, "contents": list(contents) if isinstance(contents, list) else contents, "config": config}
        )
        if isinstance(contents, str):
            return self.searches.pop(0)
        return self.turns.pop(0)


@pytest.fixture
def ny_site(fake_web):
    fake_web.pages[ENTRY] = make_response(ENTRY, b'<html><a href="/regs/guide.pdf">2026 Fishing Guide</a></html>')
    fake_web.pages[GUIDE] = make_response(
        GUIDE, make_pdf("2026 Freshwater Fishing Regulations Guide"), content_type="application/pdf"
    )
    return fake_web


def submit_args(url, doc_type="complete-guide"):
    return {
        "url": url,
        "title": "2026 Freshwater Fishing Guide",
        "doc_type": doc_type,
        "water_type": "freshwater",
        "season": "2026",
        "rationale": "The current statewide booklet.",
    }


def function_responses(contents):
    """{tool name: response} from the last tool-results turn sent to the model."""
    return {
        part.function_response.name: part.function_response.response
        for part in contents[-1].parts
        if part.function_response
    }


def test_agent_browses_inspects_and_submits(ny_site):
    client = FakeClient(
        turns=[
            function_call_turn(("list_page_links", {"url": ENTRY, "contains": "guide"})),
            # Submitting before inspecting is refused; the inspection in the same turn then allows it
            function_call_turn(("submit_document", submit_args(GUIDE)), ("inspect_document", {"url": GUIDE})),
            function_call_turn(
                ("submit_document", submit_args(GUIDE, doc_type="booklet")), ("submit_document", submit_args(GUIDE))
            ),
            text_turn("Submitted the 2026 guide."),
        ]
    )
    result = discover_state("New York", client, "test-model")

    assert result["summary"] == "Submitted the 2026 guide."
    assert result["steps"] == 4
    [submission] = result["submissions"]
    assert submission["url"] == GUIDE
    assert submission["season"] == "2026"
    assert submission["inspection"]["source_type"] == "PDF"

    errors = [(t["tool"], t["result"].get("error", "")) for t in result["trace"] if "error" in t["result"]]
    assert errors == [
        ("submit_document", "Inspect this URL with inspect_document before submitting it."),
        (
            "submit_document",
            "doc_type must be one of complete-guide, regional, special-waters, species, admin-code, other.",
        ),
    ]
    # The model saw the link it browsed to and the result of its accepted submission
    assert function_responses(client.calls[1]["contents"])["list_page_links"]["links"][0]["url"] == GUIDE
    assert function_responses(client.calls[3]["contents"])["submit_document"] == {"submitted": 1}


def test_agent_prompt_and_config(ny_site):
    client = FakeClient(turns=[text_turn("Nothing found.")])
    discover_state("New York", client, "test-model")

    call = client.calls[0]
    prompt = call["contents"][0].parts[0].text
    assert "State: New York" in prompt
    assert f"Starting page: {ENTRY}" in prompt
    assert call["config"].automatic_function_calling.disable is True
    assert [tool.__name__ for tool in call["config"].tools] == [
        "web_search",
        "list_page_links",
        "inspect_document",
        "submit_document",
    ]


def test_agent_stops_at_step_budget(ny_site):
    client = FakeClient(turns=[function_call_turn(("list_page_links", {"url": ENTRY}))] * 3)
    result = discover_state("New York", client, "test-model", max_steps=3)

    assert result["steps"] == 3
    assert result["summary"] == "(stopped after 3 turns)"
    # The model is warned before its last turn
    last_results = client.calls[2]["contents"][-1]
    assert last_results.parts[-1].text.startswith("One turn left")


def test_agent_reports_unknown_tools_and_bad_arguments(ny_site):
    client = FakeClient(
        turns=[
            function_call_turn(("delete_everything", {}), ("list_page_links", {"page": ENTRY})),
            text_turn("Done."),
        ]
    )
    result = discover_state("New York", client, "test-model")
    assert result["trace"][0]["result"] == {"error": "Unknown tool delete_everything"}
    assert result["trace"][1]["result"]["error"].startswith("TypeError")


def test_agent_handles_empty_response(ny_site):
    client = FakeClient(turns=[types.GenerateContentResponse(candidates=[])])
    result = discover_state("New York", client, "test-model")
    assert result["summary"] == "(the model returned no content)"
    assert result["submissions"] == []


def test_web_search_keeps_allowed_results_and_resolves_redirects(monkeypatch):
    redirect = f"https://{discover_agent.GROUNDING_REDIRECT_HOST}/grounding-api-redirect/abc"
    monkeypatch.setattr(
        discover_agent.session,
        "head",
        lambda url, allow_redirects, timeout: make_response(
            url, status=302, headers={"Location": "https://dec.ny.gov/marine"}
        ),
    )
    client = FakeClient(
        searches=[
            search_response(
                ("dec.ny.gov", "https://dec.ny.gov/regs"),
                ("example.com", "https://www.example.com/ny-fishing"),
                ("dec.ny.gov", redirect),
                ("dec.ny.gov", "https://dec.ny.gov/regs"),  # duplicate
            )
        ]
    )

    result = make_web_search(client, "test-model", ["ny.gov"])("saltwater regulations")
    assert result == {
        "results": [
            {"title": "dec.ny.gov", "url": "https://dec.ny.gov/regs"},
            {"title": "dec.ny.gov", "url": "https://dec.ny.gov/marine"},
        ],
        "off_domain_results_skipped": 1,
        "unresolved_results": 0,
    }
    prompt = client.calls[0]["contents"]
    assert "saltwater regulations" in prompt and "site:ny.gov" in prompt
    assert client.calls[0]["config"].tools[0].google_search is not None


def test_web_search_survives_failed_redirects_and_reads_urls_from_text(monkeypatch):
    def flaky_head(url, allow_redirects, timeout):
        if url.endswith("/broken"):
            raise ConnectionError("Connection refused")
        return make_response(url, status=302, headers={"Location": "https://dec.ny.gov/guide.pdf"})

    monkeypatch.setattr(discover_agent.session, "head", flaky_head)
    redirect = f"https://{discover_agent.GROUNDING_REDIRECT_HOST}/grounding-api-redirect"
    response = search_response(("dec.ny.gov", f"{redirect}/broken"), ("dec.ny.gov", f"{redirect}/ok"))
    response.candidates[0].content.parts[0].text = (
        "The guide is at https://dec.ny.gov/guide.pdf. Marine rules: https://dec.ny.gov/marine, "
        "and see https://www.example.com/blog."
    )
    client = FakeClient(searches=[response])

    result = make_web_search(client, "test-model", ["ny.gov"])("fishing guide")
    assert result == {
        "results": [
            {"title": "dec.ny.gov", "url": "https://dec.ny.gov/guide.pdf"},
            {"title": "", "url": "https://dec.ny.gov/marine"},
        ],
        "off_domain_results_skipped": 1,
        "unresolved_results": 1,
    }


def test_web_search_returns_errors(monkeypatch):
    client = FakeClient(searches=[])  # popping from an empty script raises IndexError
    result = make_web_search(client, "test-model", ["ny.gov"])("anything")
    assert result["error"].startswith("IndexError")
