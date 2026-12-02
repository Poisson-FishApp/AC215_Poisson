"""Validation, judging, matching against the curated rows, and applying approved changes."""

import datetime

import pandas as pd
import pytest
from helpers import article_page, make_pdf, make_response, regulation_page
from regs_data_input import discover_review
from regs_data_input.discover_review import (
    Verdict,
    apply,
    edition_key,
    judge,
    read_regional,
    review_state,
    title_key,
    validate,
    write_candidates,
)

TODAY = datetime.date(2026, 10, 28)
NY = ["ny.gov"]


class FakeJudge:
    """Stands in for the Gemini judge: every document gets the same verdict, unless url_verdicts says otherwise."""

    def __init__(self, verdict=None, url_verdicts=None):
        self.verdict = verdict or Verdict(
            is_recreational_fishing_regulation=True,
            applies_to_state=True,
            is_current=True,
            confidence=0.9,
            reason="Current state rules.",
        )
        self.url_verdicts, self.prompts = url_verdicts or {}, []
        self.models = self

    def generate_content(self, model, contents, config):
        self.prompts.append(contents)
        verdict = next((v for url, v in self.url_verdicts.items() if f"URL: {url}\n" in contents), self.verdict)

        class Response:
            parsed = verdict

        return Response()


def page(fake_web, url, content, **kwargs):
    fake_web.pages[url] = make_response(url, content, **kwargs)


def submission(url, title="Regulations", **metadata):
    return {
        "url": url,
        "title": title,
        "doc_type": "complete-guide",
        "water_type": "freshwater",
        "season": "2026",
        "rationale": "Found it.",
        **metadata,
    }


def write_regional(tmp_path, rows):
    path = tmp_path / "regional_regulations.csv"
    pd.DataFrame(rows, columns=["state", "title", "link"]).to_csv(path, index=False, encoding="utf-8-sig")
    return path


# --- validate and judge ---


def test_validate_accepts_current_document(fake_web):
    page(fake_web, "https://dec.ny.gov/regs.pdf", make_pdf("2026 Fishing Regulations"), content_type="application/pdf")
    status, text = validate("https://dec.ny.gov/regs.pdf", NY, TODAY)
    assert status == "ok"
    assert "2026 Fishing Regulations" in text


@pytest.mark.parametrize(
    "content, expected",
    [
        (article_page("Rules", "Trout limit is five fish", repeat=2), "too short"),
        (
            article_page("Rules", "In 2019 the trout limit was five fish and nine inches minimum length"),
            "stale: newest year mentioned is 2019",
        ),
        # Phone numbers and IDs can look like future years; they don't make an old page current
        (
            article_page("Rules", "In 2019 the trout limit was five fish; call 555-2099 or see form 2087"),
            "stale: newest year mentioned is 2019",
        ),
    ],
)
def test_validate_rejects(fake_web, content, expected):
    page(fake_web, "https://dec.ny.gov/page", content)
    status, _ = validate("https://dec.ny.gov/page", NY, TODAY)
    assert status.startswith(expected)


def test_validate_reports_fetch_failures(fake_web):
    status, text = validate("https://dec.ny.gov/missing", NY, TODAY)
    assert status.startswith("fetch failed: HTTPError")
    assert text == ""


def test_judge_needs_all_checks_to_pass():
    outdated = Verdict(
        is_recreational_fishing_regulation=True,
        applies_to_state=True,
        is_current=False,
        confidence=0.95,
        reason="A 2024 edition.",
    )
    assert judge(FakeJudge(outdated), "m", "New York", submission("https://dec.ny.gov/a"), "text", TODAY) == (
        0.0,
        "A 2024 edition.",
    )
    assert judge(FakeJudge(), "m", "New York", submission("https://dec.ny.gov/a"), "text", TODAY) == (
        0.9,
        "Current state rules.",
    )


def test_judge_failures_give_zero_confidence():
    class Broken:
        models = None

    confidence, reason = judge(Broken(), "m", "New York", submission("https://dec.ny.gov/a"), "text", TODAY)
    assert confidence == 0.0
    assert reason.startswith("judge failed: AttributeError")


# --- matching keys ---


def test_edition_key_ignores_standalone_years_only():
    assert edition_key("https://adfg.alaska.gov/PDFs/2026northern_sfregs.pdf") == edition_key(
        "https://adfg.alaska.gov/PDFs/2027northern_sfregs.pdf"
    )
    assert edition_key("https://dep.nj.gov/fish-code-2026-2030.pdf") == edition_key(
        "https://dep.nj.gov/fish-code-2031-2035.pdf"
    )
    # Timestamps and rule numbers are not years
    assert edition_key("https://s3.amazonaws.com/REG_13478_20260708094037457.pdf") != edition_key(
        "https://s3.amazonaws.com/REG_13478_20270708094037457.pdf"
    )
    assert edition_key("https://regulations.delaware.gov/3500/3519.pdf") != edition_key(
        "https://regulations.delaware.gov/3500/3520.pdf"
    )


def test_title_key():
    assert title_key("2026 Complete Northern Regulation Booklet") == title_key(
        "Complete Northern Regulation Booklet, 2027"
    )


# --- review_state ---


@pytest.fixture
def ny_review(fake_web, tmp_path):
    """Curated rows covering every kind of change, and submissions that match some of them."""
    page(fake_web, "https://dec.ny.gov/general", regulation_page("general"))
    page(fake_web, "https://dec.ny.gov/2026/guide.pdf", make_pdf("2026 Guide"), content_type="application/pdf")
    page(fake_web, "https://dec.ny.gov/trout-old", regulation_page("trout"))
    page(fake_web, "https://dec.ny.gov/trout-new", regulation_page("trout"))
    # Like the Georgia guides: a new file name, a new title and lightly edited text
    page(fake_web, "https://dec.ny.gov/25GUIDE_LR7.pdf", regulation_page("statewide", "Statewide Guide"))
    page(
        fake_web,
        "https://dec.ny.gov/26GUIDE-LR2_final.pdf",
        regulation_page("statewide", "Hunting and Fishing Guide", edit=" New for 2026: the walleye limit is three."),
    )
    page(fake_web, "https://dec.ny.gov/region-9", regulation_page("region-9"))
    page(fake_web, "https://dec.ny.gov/blocked", b"Forbidden", status=403)
    page(fake_web, "https://dec.ny.gov/marine", regulation_page("marine"))
    page(fake_web, "https://dec.ny.gov/marine-copy", regulation_page("marine"))
    page(fake_web, "https://dec.ny.gov/tiny", b"<html><body><p>Fishing</p></body></html>")
    page(fake_web, "https://dec.ny.gov/hudson", regulation_page("hudson"))
    page(fake_web, "https://dec.ny.gov/hudson-new", regulation_page("hudson rewritten"))

    regional = write_regional(
        tmp_path,
        [
            ("New York", "General Regulations", "https://dec.ny.gov/general"),
            ("New York", "2025 Guide", "https://dec.ny.gov/2025/guide.pdf"),  # 404; newer edition submitted
            ("New York", "Trout Streams", "https://dec.ny.gov/trout-old"),
            ("New York", "Statewide Guide", "https://dec.ny.gov/25GUIDE_LR7.pdf"),
            ("New York", "Region 9", "https://dec.ny.gov/region-9"),
            ("New York", "Blocked page", "https://dec.ny.gov/blocked"),
            ("New York", "Gone", "https://dec.ny.gov/gone"),
            ("New York", "Hudson River Special Regulations", "https://dec.ny.gov/hudson"),
            ("Georgia", "Georgia Regulations", "https://georgiawildlife.com/regs"),
        ],
    )
    submissions = [
        submission("https://dec.ny.gov/general#definitions", "General", season=""),
        submission("https://dec.ny.gov/2026/guide.pdf", "2026 Guide"),
        submission("https://dec.ny.gov/trout-new", "Trout"),
        submission("https://dec.ny.gov/26GUIDE-LR2_final.pdf", "2026-2027 Hunting and Fishing Guide"),
        submission("https://dec.ny.gov/marine", "Marine Regulations", water_type="saltwater"),
        submission("https://dec.ny.gov/marine-copy", "Marine Regulations copy", water_type="saltwater"),
        submission("https://dec.ny.gov/tiny", "Tiny"),
        submission("https://dec.ny.gov/hudson-new", "Hudson River Special Regulations 2026"),
    ]
    judge_client = FakeJudge(
        url_verdicts={
            "https://dec.ny.gov/marine": Verdict(
                is_recreational_fishing_regulation=True,
                applies_to_state=True,
                is_current=True,
                confidence=0.6,
                reason="Probably current.",
            )
        }
    )
    rows = review_state("New York", submissions, judge_client, "m", regional_csv=regional, today=TODAY)
    return {row["link"]: row for row in rows}, judge_client


def test_review_matches_curated_rows(ny_review):
    rows, _ = ny_review
    similar = rows["https://dec.ny.gov/26GUIDE-LR2_final.pdf"]["match"]
    assert similar.startswith("similar text (") and float(similar[14:18]) > discover_review.SIMILAR_TEXT_THRESHOLD
    assert {link: (row["change"], row["match"], row["approve"]) for link, row in rows.items()} == {
        # URL without the fragment: the curated link and title are kept
        "https://dec.ny.gov/general": ("unchanged", "url", "yes"),
        "https://dec.ny.gov/2026/guide.pdf": ("replaced", "edition", "yes"),
        "https://dec.ny.gov/trout-new": ("moved", "same text", "yes"),
        "https://dec.ny.gov/26GUIDE-LR2_final.pdf": ("replaced", similar, "yes"),
        # Below the auto-approve confidence
        "https://dec.ny.gov/marine": ("new", "", ""),
        "https://dec.ny.gov/marine-copy": ("new", "", ""),
        "https://dec.ny.gov/tiny": ("new", "", ""),
        # Matched by title only, so never pre-approved
        "https://dec.ny.gov/hudson-new": ("replaced", "title", ""),
        "https://dec.ny.gov/region-9": ("missing", "", ""),
        "https://dec.ny.gov/blocked": ("missing", "", ""),
        "https://dec.ny.gov/gone": ("dead", "", ""),
    }


def test_review_row_details(ny_review):
    rows, judge_client = ny_review
    assert rows["https://dec.ny.gov/general"]["title"] == "General Regulations"
    assert rows["https://dec.ny.gov/2026/guide.pdf"]["replaces"] == "https://dec.ny.gov/2025/guide.pdf"
    assert rows["https://dec.ny.gov/2026/guide.pdf"]["title"] == "2026 Guide"
    assert rows["https://dec.ny.gov/trout-new"]["title"] == "Trout Streams"  # moved keeps the curated title
    assert rows["https://dec.ny.gov/26GUIDE-LR2_final.pdf"]["replaces"] == "https://dec.ny.gov/25GUIDE_LR7.pdf"
    assert rows["https://dec.ny.gov/marine"]["water_type"] == "saltwater"
    assert rows["https://dec.ny.gov/marine"]["confidence"] == 0.6
    assert rows["https://dec.ny.gov/marine-copy"]["validation"] == "duplicate of another submission"
    assert rows["https://dec.ny.gov/tiny"]["validation"].startswith("too short")
    assert rows["https://dec.ny.gov/blocked"]["validation"].startswith("blocked:")
    assert rows["https://dec.ny.gov/gone"]["validation"].startswith("dead: HTTPError")
    assert rows["https://dec.ny.gov/region-9"]["validation"] == "link works"
    # Only documents that passed validation are judged
    assert len(judge_client.prompts) == 6
    # Other states' curated rows are left out
    assert all(row["state"] == "New York" for row in rows.values())


def test_documents_from_review_only_sources_are_never_pre_approved(fake_web, tmp_path):
    publisher = "https://www.eregulations.com/ohio/fishing/limits"
    agency = "https://ohiodnr.gov/fishing-regulations"
    page(fake_web, publisher, regulation_page("ohio limits"))
    page(fake_web, agency, regulation_page("ohio agency rules"))
    agencies = {
        "Ohio": {
            "agency": "Ohio DNR",
            "allowed_domains": ["ohiodnr.gov", "eregulations.com/ohio"],
            "review_domains": ["eregulations.com/ohio"],
            "entry_url": "",
        }
    }
    regional = write_regional(tmp_path, [])
    rows = review_state(
        "Ohio",
        [submission(publisher, "Ohio Fishing Limits"), submission(agency, "Ohio Fishing Regulations")],
        FakeJudge(),  # confident about both
        "m",
        agencies=agencies,
        regional_csv=regional,
        today=TODAY,
    )
    by_link = {row["link"]: row for row in rows}
    assert by_link[agency]["approve"] == "yes"
    assert by_link[publisher]["approve"] == ""
    assert by_link[publisher]["confidence"] == 0.9  # the judge's view is kept for the person deciding
    assert by_link[publisher]["judge_reason"].endswith("[Review-only source: never pre-approved.]")


# --- candidates file and apply ---


def candidate(state, change, link, approve="yes", replaces="", title="Title", **metadata):
    return {
        "state": state,
        "change": change,
        "approve": approve,
        "match": "",
        "title": title,
        "link": link,
        "replaces": replaces,
        "doc_type": "",
        "water_type": "",
        "season": "",
        **metadata,
    }


def test_write_candidates_replaces_only_reviewed_states(tmp_path):
    path = tmp_path / "candidates.csv"
    write_candidates(
        [candidate("Georgia", "new", "https://ga/1"), candidate("Alaska", "new", "https://ak/1")],
        ["Georgia", "Alaska"],
        path,
    )
    write_candidates([candidate("Georgia", "new", "https://ga/2")], ["Georgia"], path)

    written = pd.read_csv(path, keep_default_na=False, encoding="utf-8-sig")
    assert sorted(written["link"]) == ["https://ak/1", "https://ga/2"]
    assert list(written.columns) == discover_review.CANDIDATE_COLUMNS


def test_apply_makes_approved_changes_only(tmp_path, capsys):
    regional = write_regional(
        tmp_path,
        [
            ("New York", "General", "https://dec.ny.gov/general"),
            ("New York", "2025 Guide", "https://dec.ny.gov/2025/guide.pdf"),
            ("New York", "Gone", "https://dec.ny.gov/gone"),
            ("New York", "Region 9", "https://dec.ny.gov/region-9"),
        ],
    )
    candidates = tmp_path / "candidates.csv"
    write_candidates(
        [
            candidate("New York", "unchanged", "https://dec.ny.gov/general", doc_type="complete-guide", season="2026"),
            candidate(
                "New York",
                "replaced",
                "https://dec.ny.gov/2026/guide.pdf",
                title="2026 Guide",
                replaces="https://dec.ny.gov/2025/guide.pdf",
                water_type="freshwater",
            ),
            candidate("New York", "new", "https://dec.ny.gov/marine", title="Marine", water_type="saltwater"),
            candidate("New York", "dead", "https://dec.ny.gov/gone"),
            candidate("New York", "missing", "https://dec.ny.gov/region-9", approve=""),
            candidate("New York", "new", "https://dec.ny.gov/tiny", approve="no"),
        ],
        ["New York"],
        candidates,
    )

    assert apply(candidates, regional) == {"unchanged": 1, "replaced": 1, "new": 1, "dead": 1}

    result = read_regional(regional)
    assert result.to_dict("records") == [
        {
            "state": "New York",
            "title": "General",
            "link": "https://dec.ny.gov/general",
            "doc_type": "complete-guide",
            "water_type": "",
            "season": "2026",
        },
        {
            "state": "New York",
            "title": "2026 Guide",
            "link": "https://dec.ny.gov/2026/guide.pdf",
            "doc_type": "",
            "water_type": "freshwater",
            "season": "",
        },
        {
            "state": "New York",
            "title": "Region 9",
            "link": "https://dec.ny.gov/region-9",
            "doc_type": "",
            "water_type": "",
            "season": "",
        },
        {
            "state": "New York",
            "title": "Marine",
            "link": "https://dec.ny.gov/marine",
            "doc_type": "",
            "water_type": "saltwater",
            "season": "",
        },
    ]
    assert regional.read_bytes().startswith(b"\xef\xbb\xbfstate,title,link,doc_type")
    # Applied rows leave candidates.csv; the rest wait for review
    remaining = pd.read_csv(candidates, keep_default_na=False, encoding="utf-8-sig")
    assert sorted(remaining["link"]) == ["https://dec.ny.gov/region-9", "https://dec.ny.gov/tiny"]
    assert "Applied 4 changes" in capsys.readouterr().out


def test_apply_without_candidates_file(tmp_path, capsys):
    assert apply(tmp_path / "candidates.csv", tmp_path / "regional.csv") == {}
    assert "run --discover first" in capsys.readouterr().out


def test_print_summary(capsys):
    discover_review.print_summary(
        [
            candidate("Georgia", "unchanged", "a"),
            candidate("Georgia", "replaced", "b"),
            candidate("Georgia", "new", "c"),
            candidate("Georgia", "missing", "d"),
        ]
    )
    assert capsys.readouterr().out.strip() == (
        "Georgia: found 2 of 3 curated documents (1 unchanged, 0 moved, 1 replaced); 1 new, 1 missing, 0 dead"
    )
