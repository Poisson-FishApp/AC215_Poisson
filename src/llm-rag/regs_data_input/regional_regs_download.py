"""Download the state/regional regulation documents listed in regional_regulations.csv.

Documents are saved as Markdown (headings as "#" lines, tables as Markdown tables)
so the chunker can split them by section and keep table rows together.

Run from cli.py (`python cli.py --download`), which writes into the GCS-mounted
docs/regional_regulations/ folder. Can also be run on its own:
`python regional_regs_download.py <out_dir>`.

Reruns only rewrite documents whose text changed. Each URL is requested with the ETag and
Last-Modified date from the previous manifest, so servers that support it answer
"not modified" without sending the document again.
"""

import hashlib
import re
import sys
import time
from pathlib import Path
from urllib.parse import urlparse

import pandas as pd
import pymupdf  # PyMuPDF
import pymupdf4llm
import requests
import trafilatura

INPUT = Path(__file__).parent / "regional_regulations.csv"
# Optional columns of regional_regulations.csv, passed through the manifest to every chunk
METADATA_COLUMNS = ["doc_type", "water_type", "season"]

session = requests.Session()
session.headers.update({"User-Agent": "FishingRegulationsResearch/1.0"})


def clean_text(text):
    # Normalize line endings and remove unwanted control characters
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", text)

    # Remove trailing whitespace but preserve paragraph breaks and Markdown indentation
    lines = [line.rstrip() for line in text.splitlines()]
    text = "\n".join(lines)

    # Collapse excessive blank lines
    text = re.sub(r"\n{3,}", "\n\n", text)

    return text.strip()


def clean_pdf_text(text):
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+\n", "\n", text)  # Trailing whitespace
    text = re.sub(r"\n{3,}", "\n\n", text)  # Excess blank lines
    return text.strip()


def extract_pdf(content):
    with pymupdf.open(stream=content, filetype="pdf") as pdf:
        # Markdown keeps headings and tables; header/footer=False drops running
        # page headers, footers and page numbers
        text = pymupdf4llm.to_markdown(pdf, header=False, footer=False)

    return text


def extract_html(content, url):
    html = content.decode("utf-8", errors="replace")

    # Extract main article content, including tables when possible
    text = trafilatura.extract(
        html,
        url=url,
        output_format="markdown",
        include_tables=True,
        include_comments=False,
        include_links=False,
        favor_precision=False,
    )

    if not text:
        raise ValueError("Could not extract main webpage content")

    return text


def process_url(url, headers=None):
    """(text, source type, response); text is None when the server answers 304 Not Modified."""
    response = session.get(url, timeout=60, headers=headers)
    if response.status_code == 304:
        return None, "", response
    response.raise_for_status()

    content_type = response.headers.get("Content-Type", "").lower()

    # Detect PDFs by HTTP headers, URL, or file signature
    is_pdf = (
        "application/pdf" in content_type
        or urlparse(response.url).path.lower().endswith(".pdf")
        or response.content.startswith(b"%PDF-")
    )

    if is_pdf:
        return extract_pdf(response.content), "PDF", response

    if "text/html" in content_type or "<html" in response.text[:1000].lower():
        return extract_html(response.content, response.url), "HTML", response

    raise ValueError(f"Unsupported content type: {content_type}")


def safe_filename(state, title):
    # "/" and ":" appear in some titles (e.g. "And/Or") and are not valid in file names
    name = re.sub(r'[\\/:*?"<>|]+', "-", f"{state} {title}")
    return name.strip().rstrip(".") + ".txt"


def load_previous_manifest(out):
    """The last run's manifest rows by file name, for conditional requests and change detection."""
    path = out / "manifest.csv"
    if not path.exists():
        return {}
    previous = pd.read_csv(path, keep_default_na=False, dtype=str)
    return {row["file"]: row for row in previous.to_dict("records")}


def download(out_dir):
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    urls = pd.read_csv(INPUT, keep_default_na=False, dtype=str)
    previous = load_previous_manifest(out)
    manifest = []

    for _, row in urls.iterrows():
        state = str(row["state"]).strip()
        title = str(row["title"]).strip()
        url = str(row["link"]).strip()
        filename = safe_filename(state, title)
        output_path = out / filename
        metadata = {column: str(row.get(column, "")).strip() for column in METADATA_COLUMNS}
        prev = previous.get(filename, {})

        # Ask only for a newer version than the copy we have, if the server supports it
        headers = {}
        if output_path.exists() and prev.get("status") == "success" and prev.get("url") == url:
            if prev.get("etag"):
                headers["If-None-Match"] = prev["etag"]
            if prev.get("last_modified"):
                headers["If-Modified-Since"] = prev["last_modified"]

        try:
            text, source_type, response = process_url(url, headers)

            if text is None:
                change = "not modified"
                source_type, characters, digest = prev["source_type"], prev["characters"], prev.get("content_hash", "")
            else:
                text = clean_pdf_text(text) if source_type == "PDF" else clean_text(text)
                if not text:
                    raise ValueError("Extracted text is empty")
                characters, digest = len(text), hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]

                if not output_path.exists():
                    change = "new"
                elif output_path.read_text(encoding="utf-8") == text:
                    change = "unchanged"
                else:
                    change = "updated"
                # Leave unchanged files alone, so their modification times stay meaningful
                if change != "unchanged":
                    output_path.write_text(text, encoding="utf-8")

            manifest.append(
                {
                    "state": state,
                    "title": title,
                    "url": url,
                    "file": filename,
                    **metadata,
                    "source_type": source_type,
                    "characters": characters,
                    "content_hash": digest,
                    # 304 responses may leave these out; keep the ones the document was saved with
                    "etag": response.headers.get("ETag", prev.get("etag", "") if text is None else ""),
                    "last_modified": response.headers.get(
                        "Last-Modified", prev.get("last_modified", "") if text is None else ""
                    ),
                    "change": change,
                    "status": "success",
                    "error": "",
                }
            )

            print(f"{change.capitalize()}: {output_path}")

        except Exception as e:
            # Keep any copy from a previous run; the manifest still maps it to its metadata
            manifest.append(
                {
                    "state": state,
                    "title": title,
                    "url": url,
                    "file": filename,
                    **metadata,
                    "source_type": "",
                    "characters": 0,
                    "content_hash": prev.get("content_hash", ""),
                    "etag": "",
                    "last_modified": "",
                    "change": "",
                    "status": "failed",
                    "error": str(e),
                }
            )

            print(f"Failed: {url} — {e}")

        # Avoid sending requests too rapidly
        time.sleep(0.5)

    # Remove documents whose row was dropped from regional_regulations.csv
    expected = {m["file"] for m in manifest}
    stale = [p for p in out.glob("*.txt") if p.name not in expected]
    for p in stale:
        p.unlink()
        print(f"Removed: {p}")

    pd.DataFrame(manifest).to_csv(
        out / "manifest.csv",
        index=False,
        lineterminator="\n",
    )

    print(f"\nProcessed {len(manifest)} URLs")
    print(f"Successful: {sum(m['status'] == 'success' for m in manifest)}")
    for change in ("new", "updated", "unchanged", "not modified"):
        print(f"  {change}: {sum(m['change'] == change for m in manifest)}")
    print(f"Failed: {sum(m['status'] == 'failed' for m in manifest)}")


if __name__ == "__main__":
    download(sys.argv[1] if len(sys.argv) > 1 else "regional_regulations")
