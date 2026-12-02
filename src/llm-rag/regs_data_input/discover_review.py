"""Check the discovery agent's submissions and compare them with regional_regulations.csv.

review_state() validates each submission without the LLM (it must download, have enough
text, not be an old edition and not repeat another submission), has Gemini judge the ones
that pass, and matches them against the hand-curated rows for the state. The result goes
to candidates.csv, one row per change:

  unchanged  same URL as a curated row; applying it only fills in doc_type/water_type/season
  moved      a curated document, same text at a new URL
  replaced   a newer edition of a curated document (same URL apart from years, mostly the
             same text, or the same title apart from years)
  new        not in the curated rows
  missing    a curated row the agent did not find again
  dead       a curated row whose link no longer works

Review candidates.csv, set approve to "yes" on each change to make (valid, confident
changes come pre-approved; missing and dead rows, and documents from a state's
review_only_domains in state_agencies.csv, never do), then run apply().
"""

import datetime
import hashlib
import re
from pathlib import Path
from urllib.parse import urldefrag, urlparse

import pandas as pd
import pymupdf  # PyMuPDF
from google.genai import types
from pydantic import BaseModel, Field

# Imported as regs_data_input.discover_review from cli.py, or run directly from this folder
try:
    from regs_data_input.discover_agent import generate_with_retry
    from regs_data_input.discover_tools import (
        YEAR_RE,
        BlockedByBotProtection,
        extract_html,
        fetch,
        is_allowed,
        is_pdf_response,
        load_agencies,
    )
except ImportError:
    from discover_agent import generate_with_retry
    from discover_tools import (
        YEAR_RE,
        BlockedByBotProtection,
        extract_html,
        fetch,
        is_allowed,
        is_pdf_response,
        load_agencies,
    )

REGIONAL_CSV = Path(__file__).parent / "regional_regulations.csv"
CANDIDATES_CSV = Path(__file__).parent / "candidates.csv"
METADATA_COLUMNS = ["doc_type", "water_type", "season"]
REGIONAL_COLUMNS = ["state", "title", "link"] + METADATA_COLUMNS
CANDIDATE_COLUMNS = (
    ["state", "change", "approve", "match", "title", "link", "replaces"]
    + METADATA_COLUMNS
    + ["validation", "confidence", "judge_reason", "rationale", "characters", "content_hash"]
)
MIN_CHARACTERS = 500
AUTO_APPROVE_CONFIDENCE = 0.8
JUDGE_PREVIEW_CHARS = 6000
# Share of 8-word phrases two documents have in common (Jaccard). Measured on real documents:
# the 2025 and 2026 Georgia guides share 0.54; Alaska's four regional booklets share 0.15-0.27
SHINGLE_WORDS = 8
SIMILAR_TEXT_THRESHOLD = 0.4
# A four-digit year on its own, e.g. "2026" in "2026northern_sfregs.pdf" but not in "13478_20260708.pdf"
STANDALONE_YEAR_RE = re.compile(r"(?<!\d)(?:19|20)\d{2}(?!\d)")

JUDGE_PROMPT = """
A crawler found this document while collecting recreational fishing regulations for {state}. Today is {today}.

Title given by the crawler: {title}
URL: {url}
Opening text:
{text}

Decide:
- is_recreational_fishing_regulation: does it state rules anglers must follow (limits, seasons, gear, special waters)? News, license sales, commercial-only rules and general information are not.
- applies_to_state: do the rules apply in {state}?
- is_current: is it the current edition, not one replaced by a newer one?
- confidence: from 0 to 1, how sure you are that it belongs in the collection.
- reason: one sentence.
""".strip()


class Verdict(BaseModel):
    is_recreational_fishing_regulation: bool
    applies_to_state: bool
    is_current: bool
    confidence: float = Field(description="From 0 to 1")
    reason: str


def document_text(url, allowed_domains):
    """The document's full text with whitespace collapsed, so its hash ignores layout."""
    response = fetch(url, allowed_domains)
    if is_pdf_response(response):
        # Plain text is enough here and much faster than the Markdown conversion
        with pymupdf.open(stream=response.content, filetype="pdf") as pdf:
            text = "\n".join(page.get_text() for page in pdf)
    else:
        text = extract_html(response.content, response.url)
    return " ".join(text.split())


def content_hash(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def shingles(text):
    words = text.lower().split()
    return {hash(" ".join(words[i : i + SHINGLE_WORDS])) for i in range(len(words) - SHINGLE_WORDS + 1)}


def similarity(a, b):
    return len(a & b) / len(a | b) if a and b else 0.0


def validate(url, allowed_domains, today):
    """(status, text); status is "ok" or why the document was rejected."""
    try:
        text = document_text(url, allowed_domains)
    except Exception as e:
        return f"fetch failed: {type(e).__name__}: {e}", ""
    if len(text) < MIN_CHARACTERS:
        return f"too short: {len(text)} characters", text
    # Future years show up in phone numbers and IDs; ignore anything past next season
    years = [int(y) for y in YEAR_RE.findall(text) if int(y) <= today.year + 1]
    if years and max(years) < today.year - 1:
        return f"stale: newest year mentioned is {max(years)}", text
    return "ok", text


def judge(client, model, state, submission, text, today):
    """(confidence, reason) from Gemini; confidence is 0 unless all three checks pass."""
    prompt = JUDGE_PROMPT.format(
        state=state,
        today=today.isoformat(),
        title=submission["title"],
        url=submission["url"],
        text=text[:JUDGE_PREVIEW_CHARS],
    )
    try:
        response = generate_with_retry(
            client,
            model,
            prompt,
            types.GenerateContentConfig(temperature=0, response_mime_type="application/json", response_schema=Verdict),
        )
        verdict = response.parsed
    except Exception as e:
        return 0.0, f"judge failed: {type(e).__name__}: {e}"
    if not verdict:
        return 0.0, "judge gave no verdict"
    passed = verdict.is_recreational_fishing_regulation and verdict.applies_to_state and verdict.is_current
    return (round(min(max(verdict.confidence, 0.0), 1.0), 2) if passed else 0.0), verdict.reason


def strip_years(text):
    return STANDALONE_YEAR_RE.sub("", text.lower())


def edition_key(url):
    """The URL with standalone years removed, so successive editions of a booklet match."""
    parsed = urlparse(url)
    return parsed.hostname or "", strip_years(parsed.path), strip_years(parsed.query)


def title_key(title):
    return " ".join(re.findall(r"[a-z]+", strip_years(title)))


# How a submission can match a curated row, strongest first: (match name, change, test).
# review_state() runs the similar-text pass between "edition" and "title".
MATCHERS = [
    ("url", "unchanged", lambda cand, row, row_hash: cand["link"] == row["link"]),
    ("url", "unchanged", lambda cand, row, row_hash: urldefrag(cand["link"]).url == urldefrag(row["link"]).url),
    ("same text", "moved", lambda cand, row, row_hash: bool(row_hash) and cand["content_hash"] == row_hash),
    ("edition", "replaced", lambda cand, row, row_hash: edition_key(cand["link"]) == edition_key(row["link"])),
]
TITLE_MATCHER = ("title", "replaced", lambda cand, row, row_hash: title_key(cand["title"]) == title_key(row["title"]))


def read_regional(path=None):
    regional = pd.read_csv(path or REGIONAL_CSV, keep_default_na=False, dtype=str, encoding="utf-8-sig")
    for column in METADATA_COLUMNS:
        if column not in regional.columns:
            regional[column] = ""
    return regional[REGIONAL_COLUMNS]


def review_state(state, submissions, client, model, agencies=None, regional_csv=None, today=None):
    """Candidate rows for one state: the agent's submissions plus curated rows it did not find."""
    agencies = agencies or load_agencies()
    allowed = agencies[state]["allowed_domains"]
    # Sources without a stated tie to the agency: usable, but a person approves what comes from them
    review_only = agencies[state].get("review_domains", [])
    today = today or datetime.date.today()
    regional = read_regional(regional_csv)
    curated = regional[regional["state"] == state].to_dict("records")

    # Validate and judge the submissions
    candidates, candidate_shingles, hashes = [], [], set()
    for submission in submissions:
        status, text = validate(submission["url"], allowed, today)
        digest = content_hash(text) if text else ""
        candidate_shingles.append(shingles(text))
        if status == "ok" and digest in hashes:
            status = "duplicate of another submission"
        hashes.add(digest)
        confidence, reason = judge(client, model, state, submission, text, today) if status == "ok" else (0.0, "")
        needs_person = bool(review_only) and is_allowed(submission["url"], review_only)
        if needs_person:
            reason = f"{reason} [Review-only source: never pre-approved.]".strip()
        candidates.append(
            {
                "state": state,
                "title": submission["title"],
                "link": submission["url"],
                "replaces": "",
                **{column: submission.get(column, "") for column in METADATA_COLUMNS},
                "validation": status,
                "confidence": confidence,
                "judge_reason": reason,
                "rationale": submission.get("rationale", ""),
                "characters": len(text),
                "content_hash": digest,
                "needs_person": needs_person,
            }
        )

    # Download the curated documents too, to match moved documents by their text and find dead links
    curated_hashes, curated_shingles, curated_status = [], [], []
    for row in curated:
        try:
            text = document_text(row["link"], allowed)
            curated_hashes.append(content_hash(text))
            curated_shingles.append(shingles(text))
            curated_status.append("link works")
        except BlockedByBotProtection as e:
            curated_hashes.append("")
            curated_shingles.append(set())
            curated_status.append(f"blocked: {e}")
        except Exception as e:
            curated_hashes.append("")
            curated_shingles.append(set())
            curated_status.append(f"dead: {type(e).__name__}: {e}")

    # Match in passes, strongest test first, so a weak match can't take a row a strong one needs
    matches, free = {}, list(range(len(curated)))

    def match_pass(match, change, same):
        for ci, candidate in enumerate(candidates):
            if ci in matches:
                continue
            for ri in free:
                if same(candidate, curated[ri], curated_hashes[ri]):
                    matches[ci] = (ri, match, change)
                    free.remove(ri)
                    break

    for matcher in MATCHERS:
        match_pass(*matcher)

    # Successive editions share most of their wording; pair the most similar documents first
    pairs = sorted(
        (
            (similarity(candidate_shingles[ci], curated_shingles[ri]), ci, ri)
            for ci in range(len(candidates))
            if ci not in matches
            for ri in free
        ),
        reverse=True,
    )
    for score, ci, ri in pairs:
        if score < SIMILAR_TEXT_THRESHOLD:
            break
        if ci not in matches and ri in free:
            matches[ci] = (ri, f"similar text ({score:.2f})", "replaced")
            free.remove(ri)

    match_pass(*TITLE_MATCHER)

    rows = []
    for ci, candidate in enumerate(candidates):
        valid = candidate["validation"] == "ok"
        confident = valid and candidate["confidence"] >= AUTO_APPROVE_CONFIDENCE and not candidate["needs_person"]
        if ci not in matches:
            rows.append({**candidate, "change": "new", "match": "", "approve": "yes" if confident else ""})
            continue
        ri, match, change = matches[ci]
        row = curated[ri]
        if change == "unchanged":
            # Keep the curated title and link; only the metadata is new
            rows.append(
                {
                    **candidate,
                    "change": change,
                    "match": match,
                    "title": row["title"],
                    "link": row["link"],
                    "approve": "yes" if valid else "",
                }
            )
        else:
            title = row["title"] if change == "moved" else candidate["title"]
            # A title match is a guess, so it is never pre-approved
            approve = "yes" if confident and match != "title" else ""
            rows.append(
                {
                    **candidate,
                    "change": change,
                    "match": match,
                    "title": title,
                    "replaces": row["link"],
                    "approve": approve,
                }
            )

    for ri in free:
        row = curated[ri]
        status = curated_status[ri]
        rows.append(
            {
                "state": state,
                "change": "dead" if status.startswith("dead") else "missing",
                "approve": "",
                "match": "",
                "title": row["title"],
                "link": row["link"],
                "replaces": "",
                **{column: row[column] for column in METADATA_COLUMNS},
                "validation": status,
                "confidence": "",
                "judge_reason": "",
                "rationale": "",
                "characters": "",
                "content_hash": curated_hashes[ri],
            }
        )
    return rows


def write_candidates(rows, states, path=None):
    """Replace the rows of the reviewed states in candidates.csv, keeping other states' rows."""
    path = Path(path or CANDIDATES_CSV)
    new = pd.DataFrame(rows, columns=CANDIDATE_COLUMNS)
    if path.exists():
        existing = pd.read_csv(path, keep_default_na=False, dtype=str, encoding="utf-8-sig")
        kept = existing[~existing["state"].isin(states)]
        if len(kept):
            new = pd.concat([kept, new], ignore_index=True)
    new[CANDIDATE_COLUMNS].to_csv(path, index=False, encoding="utf-8-sig", lineterminator="\n")
    return path


def print_summary(rows):
    by_state = {}
    for row in rows:
        by_state.setdefault(row["state"], []).append(row["change"])
    for state, changes in by_state.items():
        count = {
            change: changes.count(change) for change in ("unchanged", "moved", "replaced", "new", "missing", "dead")
        }
        curated = count["unchanged"] + count["moved"] + count["replaced"] + count["missing"] + count["dead"]
        found = count["unchanged"] + count["moved"] + count["replaced"]
        print(
            f"{state}: found {found} of {curated} curated documents "
            f"({count['unchanged']} unchanged, {count['moved']} moved, {count['replaced']} replaced); "
            f"{count['new']} new, {count['missing']} missing, {count['dead']} dead"
        )


def apply(candidates_csv=None, regional_csv=None):
    """Make the approved changes in regional_regulations.csv and drop them from candidates.csv."""
    candidates_csv, regional_csv = Path(candidates_csv or CANDIDATES_CSV), Path(regional_csv or REGIONAL_CSV)
    if not candidates_csv.exists():
        print(f"No {candidates_csv.name}; run --discover first")
        return {}
    candidates = pd.read_csv(candidates_csv, keep_default_na=False, dtype=str, encoding="utf-8-sig")
    regional = read_regional(regional_csv)
    approved = candidates["approve"].str.strip().str.lower() == "yes"

    applied = {}
    for _, row in candidates[approved].iterrows():
        change, metadata = row["change"], {column: row[column] for column in METADATA_COLUMNS}
        if change == "new":
            if row["link"] not in set(regional["link"]):
                new_row = {"state": row["state"], "title": row["title"], "link": row["link"], **metadata}
                regional = pd.concat([regional, pd.DataFrame([new_row])], ignore_index=True)
        elif change in ("moved", "replaced"):
            target = regional["link"] == row["replaces"]
            regional.loc[target, ["title", "link"] + METADATA_COLUMNS] = [row["title"], row["link"], *metadata.values()]
        elif change == "unchanged":
            regional.loc[regional["link"] == row["link"], METADATA_COLUMNS] = list(metadata.values())
        elif change in ("missing", "dead"):
            regional = regional[regional["link"] != row["link"]]
        else:
            print(f"Skipping row with unknown change {change!r}: {row['link']}")
            continue
        applied[change] = applied.get(change, 0) + 1

    regional[REGIONAL_COLUMNS].to_csv(regional_csv, index=False, encoding="utf-8-sig", lineterminator="\n")
    candidates[~approved].to_csv(candidates_csv, index=False, encoding="utf-8-sig", lineterminator="\n")
    print(
        f"Applied {sum(applied.values())} changes to {regional_csv.name}: "
        + (", ".join(f"{n} {change}" for change, n in applied.items()) or "none")
    )
    return applied
