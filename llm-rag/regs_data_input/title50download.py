"""Download every section of eCFR Title 50 as one .txt file per section.

Run from cli.py (`python cli.py --download`), which writes into the GCS-mounted
docs/title50/ folder. Can also be run on its own: `python title50download.py <out_dir>`.
"""
import csv
import re
import sys
from pathlib import Path

import requests
from lxml import etree

BASE = "https://www.ecfr.gov/api/versioner/v1"


def download(out_dir):
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    # Get the latest available date for Title 50
    response = requests.get(f"{BASE}/titles.json", timeout=30)
    response.raise_for_status()

    titles = response.json()["titles"]
    title = next(t for t in titles if t["number"] == 50)
    date = title["up_to_date_as_of"]

    # Download Title 50 XML
    url = f"{BASE}/full/{date}/title-50.xml"
    print(f"Downloading {url}")
    response = requests.get(url, timeout=300)
    response.raise_for_status()

    root = etree.fromstring(response.content)

    sections = root.xpath('.//*[@TYPE="SECTION"]')

    print(f"Found {len(sections)} sections")

    metadata = []

    for section in sections:
        number = section.get("N", "").replace("   ", " ").replace("§", "").strip()
        if not number:
            continue

        # Preserve the section heading and text
        heading = section.find("HEAD")
        heading_text = (
            " ".join(heading.itertext()).strip()
            if heading is not None else ""
        ).replace("   ", " ")

        body = " ".join(" ".join(section.itertext()).split())

        filename = re.sub(r"[^A-Za-z0-9._-]", "_", number)
        (out / f"section-{filename}.txt").write_text(
            body,
            encoding="utf-8"
        )

        metadata.append({"filename": f"section-{filename}.txt", "number": number, "heading": heading_text})

    # Remove sections that no longer exist in the current eCFR
    current = {m["filename"] for m in metadata}
    stale = [p for p in out.glob("section-*.txt") if p.name not in current]
    for p in stale:
        p.unlink()
    if stale:
        print(f"Removed {len(stale)} sections no longer in Title 50")

    with open(out / "title50metadata.csv", "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=["filename", "number", "heading"])
        writer.writeheader()
        writer.writerows(metadata)

    print(f"Saved {len(metadata)} sections and title50metadata.csv to {out}")


if __name__ == "__main__":
    download(sys.argv[1] if len(sys.argv) > 1 else "title50")
