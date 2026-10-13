
import requests
from lxml import etree
from pathlib import Path
import re
import csv

BASE = "https://www.ecfr.gov/api/versioner/v1"
OUT = Path("/title50")
OUT.mkdir(parents=True, exist_ok=True)

# Get the latest available date for Title 50
response = requests.get(f"{BASE}/titles.json", timeout=30)
response.raise_for_status()

titles = response.json()["titles"]
title = next(t for t in titles if t["number"] == 50)
date = title["up_to_date_as_of"]

# Download Title 50 XML
url = f"{BASE}/full/{date}/title-50.xml"
response = requests.get(url, timeout=120)
response.raise_for_status()

root = etree.fromstring(response.content)

sections = root.xpath('.//*[@TYPE="SECTION"]')

print(f"Found {len(sections)} sections")

metadata = []

for section in sections:
    number = section.get("N", "").replace("   ", " ").replace("\u00A7", "").strip()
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
    (OUT / f"section-{filename}.txt").write_text(
        body,
        encoding="utf-8"
    )

    metadata.append({"filename": f"section-{filename}.txt", "number": number, "heading": heading_text})

with open(OUT / "title50metadata.csv", "w", newline="", encoding="utf-8-sig") as f:
    writer = csv.DictWriter(f, fieldnames=["filename", "number", "heading"])
    writer.writeheader()
    writer.writerows(metadata)

print(f"Saved {len(list(OUT.glob('section-*.txt')))} files and title50metadata.csv")

