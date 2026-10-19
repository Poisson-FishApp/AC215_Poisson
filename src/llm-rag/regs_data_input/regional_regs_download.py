"""Download the state/regional regulation documents listed in regional_regulations.csv.

Documents are saved as Markdown (headings as "#" lines, tables as Markdown tables)
so the chunker can split them by section and keep table rows together.

Run from cli.py (`python cli.py --download`), which writes into the GCS-mounted
docs/regional_regulations/ folder. Can also be run on its own:
`python regional_regs_download.py <out_dir>`.
"""
import re
import sys
import time
from pathlib import Path
from urllib.parse import urlparse

import pymupdf  # PyMuPDF
import pandas as pd
import requests
import trafilatura
import pymupdf4llm

INPUT = Path(__file__).parent / "regional_regulations.csv"

session = requests.Session()
session.headers.update({
    "User-Agent": "FishingRegulationsResearch/1.0"
})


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
        raise ValueError(
            "Could not extract main webpage content"
        )

    return text


def process_url(url):
    response = session.get(url, timeout=60)
    response.raise_for_status()

    content_type = response.headers.get(
        "Content-Type", ""
    ).lower()

    # Detect PDFs by HTTP headers, URL, or file signature
    is_pdf = (
        "application/pdf" in content_type
        or urlparse(response.url).path.lower().endswith(".pdf")
        or response.content.startswith(b"%PDF-")
    )

    if is_pdf:
        return extract_pdf(response.content), "PDF"

    if "text/html" in content_type or "<html" in response.text[:1000].lower():
        return extract_html(response.content, response.url), "HTML"

    raise ValueError(
        f"Unsupported content type: {content_type}"
    )


def safe_filename(state, title):
    # "/" and ":" appear in some titles (e.g. "And/Or") and are not valid in file names
    name = re.sub(r'[\\/:*?"<>|]+', "-", f"{state} {title}")
    return name.strip().rstrip(".") + ".txt"


def download(out_dir):
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    urls = pd.read_csv(INPUT)
    manifest = []

    for _, row in urls.iterrows():
        state = str(row["state"]).strip()
        title = str(row["title"]).strip()
        url = str(row["link"]).strip()
        filename = safe_filename(state, title)

        try:
            text, source_type = process_url(url)
            text = clean_pdf_text(text) if source_type == "PDF" else clean_text(text)

            if not text:
                raise ValueError("Extracted text is empty")

            output_path = out / filename
            output_path.write_text(text, encoding="utf-8")

            manifest.append({
                "state": state,
                "title": title,
                "url": url,
                "file": filename,
                "source_type": source_type,
                "characters": len(text),
                "status": "success",
                "error": "",
            })

            print(f"Saved: {output_path}")

        except Exception as e:
            # Keep any copy from a previous run; the manifest still maps it to its metadata
            manifest.append({
                "state": state,
                "title": title,
                "url": url,
                "file": filename,
                "source_type": "",
                "characters": 0,
                "status": "failed",
                "error": str(e),
            })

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
    print(f"Failed: {sum(m['status'] == 'failed' for m in manifest)}")


if __name__ == "__main__":
    download(sys.argv[1] if len(sys.argv) > 1 else "regional_regulations")
