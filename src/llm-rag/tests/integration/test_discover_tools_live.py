"""Live checks against agency websites: run with RUN_NETWORK_TESTS=1 to find seed entry URLs that broke.

Sites that block automated clients are skipped rather than failed, since that is not
something the seed file can fix.
"""

import pytest
from regs_data_input.discover_tools import BlockedByBotProtection, list_links, load_agencies, tools_for

AGENCIES = load_agencies()
WITH_ENTRY_URL = [state for state, agency in AGENCIES.items() if agency["entry_url"]]


@pytest.mark.network
@pytest.mark.parametrize("state", WITH_ENTRY_URL)
def test_entry_url_lists_links(state):
    agency = AGENCIES[state]
    try:
        result = list_links(agency["entry_url"], agency["allowed_domains"])
    except BlockedByBotProtection as e:
        pytest.skip(str(e))
    assert result["links"], f"{agency['entry_url']} has no links on {agency['allowed_domains']}"


@pytest.mark.network
def test_browse_to_and_inspect_a_booklet():
    # Illinois links its fishing digest PDF straight from the entry page
    list_page_links, inspect_document = tools_for("Illinois")
    pdfs = [
        link
        for link in list_page_links(AGENCIES["Illinois"]["entry_url"], "regulation")["links"]
        if link["looks_like_pdf"]
    ]
    assert pdfs, "no regulation PDF linked from the Illinois entry page"

    result = inspect_document(pdfs[0]["url"])
    assert "error" not in result, result
    assert result["source_type"] == "PDF"
    assert result["page_count"] > 10
    assert result["years_mentioned"]
