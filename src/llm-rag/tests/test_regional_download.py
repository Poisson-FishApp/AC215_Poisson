"""Change detection and metadata pass-through in regional_regs_download.download()."""

import pandas as pd
import pytest
from helpers import article_page, make_response
from regs_data_input import regional_regs_download

URL = "https://dec.ny.gov/regs"
FILE = "New York Regulations.txt"


@pytest.fixture
def site(monkeypatch, tmp_path):
    """One regional document served by a fake server that supports ETags."""
    csv = tmp_path / "regional_regulations.csv"
    pd.DataFrame(
        [
            {
                "state": "New York",
                "title": "Regulations",
                "link": URL,
                "doc_type": "complete-guide",
                "water_type": "freshwater",
                "season": "2026",
            }
        ]
    ).to_csv(csv, index=False, encoding="utf-8-sig")
    monkeypatch.setattr(regional_regs_download, "INPUT", csv)
    monkeypatch.setattr(regional_regs_download.time, "sleep", lambda seconds: None)

    server = {
        "content": article_page("Regulations", "The trout limit is five fish"),
        "etag": '"v1"',
        "status": 200,
        "requests": [],
    }

    def fake_get(url, timeout=None, headers=None):
        server["requests"].append(headers or {})
        if server["status"] != 200:
            return make_response(url, b"error", status=server["status"])
        if (headers or {}).get("If-None-Match") == server["etag"]:
            return make_response(url, b"", status=304, headers={"ETag": server["etag"]})
        return make_response(
            url, server["content"], headers={"ETag": server["etag"], "Last-Modified": "Tue, 16 Jun 2026 16:08:14 GMT"}
        )

    monkeypatch.setattr(regional_regs_download.session, "get", fake_get)
    return server


def run(out):
    regional_regs_download.download(out)
    return pd.read_csv(out / "manifest.csv", keep_default_na=False, dtype=str).iloc[0]


def test_download_detects_changes(site, tmp_path):
    out = tmp_path / "docs"

    first = run(out)
    assert (first["change"], first["status"]) == ("new", "success")
    assert (first["doc_type"], first["water_type"], first["season"]) == ("complete-guide", "freshwater", "2026")
    assert first["etag"] == '"v1"'
    assert len(first["content_hash"]) == 16
    assert site["requests"][0] == {}  # nothing to compare with yet

    second = run(out)
    assert site["requests"][1] == {"If-None-Match": '"v1"', "If-Modified-Since": "Tue, 16 Jun 2026 16:08:14 GMT"}
    assert second["change"] == "not modified"
    assert (second["content_hash"], second["characters"], second["source_type"]) == (
        first["content_hash"],
        first["characters"],
        "HTML",
    )
    assert second["last_modified"] == first["last_modified"]

    # Same text under a new ETag: downloaded again, but the file is left alone
    site["etag"] = '"v2"'
    mtime = (out / FILE).stat().st_mtime_ns
    assert run(out)["change"] == "unchanged"
    assert (out / FILE).stat().st_mtime_ns == mtime

    site["etag"], site["content"] = '"v3"', article_page("Regulations", "The trout limit is now three fish")
    updated = run(out)
    assert updated["change"] == "updated"
    assert updated["content_hash"] != first["content_hash"]
    assert "three fish" in (out / FILE).read_text(encoding="utf-8")


def test_failed_download_keeps_file_and_forgets_etag(site, tmp_path):
    out = tmp_path / "docs"
    run(out)
    site["status"] = 500
    failed = run(out)
    assert failed["status"] == "failed"
    assert (failed["etag"], failed["change"]) == ("", "")
    assert len(failed["content_hash"]) == 16
    assert (out / FILE).exists()

    # Without an ETag the next run asks for the whole document again
    site["status"] = 200
    assert run(out)["change"] == "unchanged"
    assert site["requests"][-1] == {}
