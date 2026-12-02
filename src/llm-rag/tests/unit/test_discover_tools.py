"""Offline tests for the discovery agent's tools and seed file; HTTP is faked, so no network is needed."""

import ast
from pathlib import Path

import pandas as pd
import pytest
import requests
from helpers import make_pdf, make_response
from regs_data_input import discover_tools
from regs_data_input.discover_tools import (
    BlockedByBotProtection,
    DisallowedURL,
    fetch,
    inspect,
    is_allowed,
    list_links,
    load_agencies,
    tools_for,
)

LLM_RAG = Path(__file__).parents[2]  # tests/unit/ -> llm-rag/
REGIONAL_CSV = LLM_RAG / "regs_data_input" / "regional_regulations.csv"
NY = ["ny.gov"]


# --- is_allowed ---


@pytest.mark.parametrize(
    "url",
    [
        "https://ny.gov/page",
        "https://dec.ny.gov/things-to-do/fishing",
        "http://DEC.NY.GOV/upper-case-host",
    ],
)
def test_is_allowed_accepts_domain_and_subdomains(url):
    assert is_allowed(url, NY)


@pytest.mark.parametrize(
    "url",
    [
        "https://evilny.gov/",  # ends with the domain but is not a subdomain
        "https://ny.gov.example.com/",  # domain as a prefix of another host
        "https://ny.gov@example.com/",  # userinfo trick; the real host is example.com
        "ftp://dec.ny.gov/file.pdf",  # only http(s)
        "/relative/path",
    ],
)
def test_is_allowed_rejects_other_hosts_and_schemes(url):
    assert not is_allowed(url, NY)


GA = ["gadnr.org", "eregulations.com/georgia", "eregulations.com/assets/docs/guides"]


@pytest.mark.parametrize(
    "url",
    [
        "https://www.eregulations.com/georgia",
        "https://www.eregulations.com/georgia/fishing/freshwater-limits",
        "https://WWW.EREGULATIONS.COM/Georgia/Fishing",  # paths compared without case
        "https://www.eregulations.com/assets/docs/guides/26GAAB-LR3.pdf",
        "https://gadnr.org/anything",  # entries without a path still allow the whole site
    ],
)
def test_is_allowed_accepts_an_allowed_part_of_a_site(url):
    assert is_allowed(url, GA)


@pytest.mark.parametrize(
    "url",
    [
        "https://www.eregulations.com/",  # the publisher's other states and pages
        "https://www.eregulations.com/alabama/fishing",
        "https://www.eregulations.com/georgiaxyz/fishing",  # a prefix of the path, not a folder
        "https://www.eregulations.com/assets/docs/other/file.pdf",
        "https://eregulations.com.example.com/georgia/fishing",
    ],
)
def test_is_allowed_rejects_the_rest_of_a_path_limited_site(url):
    assert not is_allowed(url, GA)


def test_review_only_domains_are_usable_and_listed_apart():
    ohio = load_agencies()["Ohio"]
    assert "eregulations.com/ohio" in ohio["review_domains"]
    assert set(ohio["review_domains"]) <= set(ohio["allowed_domains"])  # the agent may use them
    assert is_allowed("https://www.eregulations.com/ohio/fishing", ohio["allowed_domains"])
    assert load_agencies()["New York"]["review_domains"] == []


def test_publisher_sites_are_limited_to_their_state():
    # eRegulations hosts every state's guide: an agency may only use its own state's section
    for state, agency in load_agencies().items():
        for domain in agency["allowed_domains"]:
            if domain.split("/")[0] == "eregulations.com":
                assert "/" in domain, f"{state}: {domain} must name a path"


# --- seed file ---


def test_seed_rows_are_complete():
    agencies = pd.read_csv(discover_tools.AGENCIES, keep_default_na=False, encoding="utf-8-sig")
    assert agencies["state"].is_unique
    for state, agency in load_agencies().items():
        assert agency["agency"], state
        assert agency["allowed_domains"], state
        if agency["entry_url"]:
            assert is_allowed(agency["entry_url"], agency["allowed_domains"]), state


def test_seed_covers_every_state_cli_knows():
    # Read US_STATES from chat.py without importing it (importing needs GCP credentials)
    tree = ast.parse((LLM_RAG / "chat.py").read_text(encoding="utf-8"))
    us_states = next(
        ast.literal_eval(node.value)
        for node in tree.body
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == "US_STATES"
    )
    assert set(us_states) <= set(load_agencies())


def test_seed_allows_every_hand_curated_link():
    # The agent must be able to rediscover everything in the current CSV
    agencies = load_agencies()
    regional = pd.read_csv(REGIONAL_CSV, encoding="utf-8-sig")
    for _, row in regional.iterrows():
        assert row["state"] in agencies, row["state"]
        assert is_allowed(row["link"], agencies[row["state"]]["allowed_domains"]), row["link"]


# --- fetch ---


def test_fetch_refuses_disallowed_url_without_requesting_it(fake_web):
    with pytest.raises(DisallowedURL):
        fetch("https://example.com/", NY)
    assert fake_web.requested == []


def test_fetch_refuses_redirect_off_allowed_domains(fake_web):
    url = "https://dec.ny.gov/moved"
    fake_web.pages[url] = make_response(url, b"<html></html>", final_url="https://example.com/landing")
    with pytest.raises(DisallowedURL, match="redirected"):
        fetch(url, NY)


def test_fetch_reports_403_as_blocked(fake_web):
    url = "https://dec.ny.gov/blocked"
    fake_web.pages[url] = make_response(url, b"Forbidden", status=403)
    with pytest.raises(BlockedByBotProtection):
        fetch(url, NY)


def test_fetch_reports_challenge_page_as_blocked(fake_web):
    url = "https://dec.ny.gov/challenge"
    fake_web.pages[url] = make_response(url, b'<html><script src="/_Incapsula_Resource?x=1"></script></html>')
    with pytest.raises(BlockedByBotProtection):
        fetch(url, NY)


def test_fetch_does_not_flag_large_page_mentioning_marker(fake_web):
    url = "https://dec.ny.gov/article"
    body = b"<html><p>About _Incapsula_Resource</p>" + b"x" * discover_tools.BOT_CHALLENGE_MAX_BYTES + b"</html>"
    fake_web.pages[url] = make_response(url, body)
    assert fetch(url, NY).status_code == 200


def test_fetch_raises_other_http_errors(fake_web):
    with pytest.raises(requests.HTTPError):
        fetch("https://dec.ny.gov/missing", NY)


def test_fetch_caches_and_ignores_fragments(fake_web):
    url = "https://dec.ny.gov/page"
    fake_web.pages[url] = make_response(url, b"<html></html>")
    fetch(url, NY)
    fetch(url + "#section", NY)
    assert fake_web.requested == [url]


# --- list_links ---

LINKS_PAGE = b"""<html><body>
  <a href="/regs/booklet.pdf">2026 Fishing  Regulations
     Booklet</a>
  <a href="region-1">Region 1 Special Regulations</a>
  <a href="https://dec.ny.gov/regs/booklet.pdf">Duplicate of the booklet</a>
  <a href="https://dec.ny.gov/fishing#top">Link to this page</a>
  <a href="https://www.takemefishing.org/">Off-site guide</a>
  <a href="mailto:fish@dec.ny.gov">Email us</a>
  <a href="javascript:void(0)">Menu</a>
  <a href="#main">Skip to content</a>
  <a href="https://dec.ny.gov/licenses" title="Licenses"><img src="icon.png"></a>
</body></html>"""


@pytest.fixture
def links_page(fake_web):
    url = "https://dec.ny.gov/fishing"
    fake_web.pages[url] = make_response(url, LINKS_PAGE)
    return url


def test_list_links_resolves_dedupes_and_filters(links_page):
    result = list_links(links_page, NY)
    assert result["page"] == links_page
    assert result["links"] == [
        {
            "text": "2026 Fishing Regulations Booklet",
            "url": "https://dec.ny.gov/regs/booklet.pdf",
            "looks_like_pdf": True,
            "in_menu": False,
        },
        {
            "text": "Region 1 Special Regulations",
            "url": "https://dec.ny.gov/region-1",
            "looks_like_pdf": False,
            "in_menu": False,
        },
        {"text": "Licenses", "url": "https://dec.ny.gov/licenses", "looks_like_pdf": False, "in_menu": False},
    ]
    assert result["off_domain_links_skipped"] == 1
    assert result["truncated"] is False


def test_list_links_contains_matches_text_or_url(links_page):
    assert [link["url"] for link in list_links(links_page, NY, contains="REGION")["links"]] == [
        "https://dec.ny.gov/region-1"
    ]
    assert [link["url"] for link in list_links(links_page, NY, contains=".pdf")["links"]] == [
        "https://dec.ny.gov/regs/booklet.pdf"
    ]


def test_list_links_truncates(links_page):
    result = list_links(links_page, NY, max_links=2)
    assert len(result["links"]) == 2
    assert result["truncated"] is True


def test_list_links_puts_menu_links_last(fake_web):
    url = "https://www.adfg.alaska.gov/regs"
    menu = "".join(f'<li><a href="/menu-{i}">Menu {i}</a></li>' for i in range(5))
    fake_web.pages[url] = make_response(
        url,
        f"""<html><body>
        <header><a href="/home">Home</a></header>
        <nav><ul>{menu}</ul></nav>
        <div role="navigation"><a href="/sitemap">Site map</a></div>
        <main><a href="/sport">Sport Fishing Regulations</a><a href="/northern.pdf">Northern Booklet</a></main>
        <footer><a href="/contact">Contact</a></footer>
    </body></html>""".encode(),
    )

    result = list_links(url, ["alaska.gov"], max_links=3)
    assert [(link["text"], link["in_menu"]) for link in result["links"]] == [
        ("Sport Fishing Regulations", False),
        ("Northern Booklet", False),
        ("Home", True),
    ]
    assert result["truncated"] is True


def test_list_links_rejects_pdf(fake_web):
    url = "https://dec.ny.gov/regs/booklet.pdf"
    fake_web.pages[url] = make_response(url, make_pdf("Regulations"), content_type="application/pdf")
    with pytest.raises(ValueError, match="use inspect"):
        list_links(url, NY)


# --- inspect ---


def test_inspect_pdf(fake_web):
    url = "https://dec.ny.gov/regs/booklet.pdf"
    # Served as octet-stream: the PDF should be recognized by its URL and signature
    fake_web.pages[url] = make_response(
        url,
        make_pdf("2026 Fishing Regulations, effective April 1, 2026 to March 31, 2027"),
        content_type="application/octet-stream",
    )
    fake_web.pages[url].headers["Last-Modified"] = "Tue, 16 Jun 2026 16:08:14 GMT"

    result = inspect(url, NY)
    assert result["source_type"] == "PDF"
    assert result["page_count"] == 2
    assert "2026 Fishing Regulations" in result["preview"]
    assert result["years_mentioned"] == {"2026": 2, "2027": 1}
    assert result["last_modified"] == "Tue, 16 Jun 2026 16:08:14 GMT"
    assert result["bytes"] == len(fake_web.pages[url].content)


def test_inspect_html_truncates_preview(fake_web):
    url = "https://dec.ny.gov/regs/general"
    paragraphs = "".join(
        f"<p>Rule {i}: the 2026 daily limit for trout is five fish in all waters.</p>" for i in range(100)
    )
    fake_web.pages[url] = make_response(
        url, f"<html><body><article><h1>General Regulations</h1>{paragraphs}</article></body></html>".encode()
    )

    result = inspect(url, NY, preview_chars=200)
    assert result["source_type"] == "HTML"
    assert len(result["preview"]) == 200
    assert result["characters"] > 200
    assert result["years_mentioned"]["2026"] >= 50


# --- tools_for ---


def test_tools_for_returns_errors_instead_of_raising(fake_web):
    list_page_links, inspect_document = tools_for("New York")
    assert list_page_links.__name__ == "list_page_links"
    assert inspect_document.__name__ == "inspect_document"
    assert list_page_links.__doc__ and inspect_document.__doc__

    result = inspect_document("https://www.takemefishing.org/")
    assert result["error"].startswith("DisallowedURL")
    assert fake_web.requested == []


def test_tools_for_uses_the_states_domains(fake_web):
    url = "https://www.adfg.alaska.gov/regs"
    fake_web.pages[url] = make_response(url, b'<html><a href="/a.pdf">Booklet</a></html>')
    alaska_links, _ = tools_for("Alaska")
    ny_links, _ = tools_for("New York")
    assert alaska_links(url)["links"][0]["url"] == "https://www.adfg.alaska.gov/a.pdf"
    assert "error" in ny_links(url)
