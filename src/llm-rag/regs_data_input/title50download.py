"""Download the fishing-related Parts of eCFR Title 50, one .txt file per section.

Only the Parts in TITLE50_CHAPTERS / TITLE50_PARTS are downloaded; the rest of
Title 50 (endangered species lists, migratory birds, marine mammals, ...) is
off-topic for a recreational fishing chatbot.

Each file is Markdown: the section heading as a "#" heading, then one line per
paragraph, with tables as Markdown tables. title50metadata.csv records each
section's number, heading and the Part it belongs to.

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

# Every Part in these chapters is downloaded (looked up from the eCFR structure,
# so Parts added later are picked up automatically)
TITLE50_CHAPTERS = {
    "VI": "Fishery Conservation and Management (Parts 600-699): federal fishery rules by region",
}
# Individual Parts from other chapters
TITLE50_PARTS = {
    "32": "Hunting and fishing on national wildlife refuges",
    "300": "International fisheries regulations, incl. Pacific halibut sport fishing",
    "223": "Threatened marine and anadromous species (e.g. why some salmon or sturgeon must be released)",
    "224": "Endangered marine and anadromous species",
}

# Source citations and authority notes, not regulation text
SKIP_TAGS = {"CITA", "SECAUTH", "EDNOTE", "EFFDNOT", "HEAD"}
# Elements that hold other blocks (paragraphs, tables) rather than running text
CONTAINER_TAGS = {"DIV", "EXTRACT", "NOTE", "NOTES", "APPENDIX", "GPOTABLE"}


def normalize(text):
    return " ".join(text.split())


def heading_text(el):
    head = el.find("HEAD")
    return normalize(" ".join(head.itertext())) if head is not None else ""


def cell_text(cell):
    # <br/> inside cells separates words; "|" would break the Markdown table
    return normalize(" ".join(cell.itertext())).replace("|", "/")


def table_to_markdown(table):
    lines = []
    caption = table.find(".//CAPTION")
    if caption is not None:
        lines.append(normalize(" ".join(caption.itertext())))

    header_rows = [[cell_text(c) for c in tr.findall("TH")] for tr in table.findall("./THEAD/TR")]
    body_rows = [[cell_text(c) for c in tr.findall("TD")] for tr in table.iter("TR")
                 if tr.getparent().tag != "THEAD" and tr.findall("TD")]
    if not body_rows and not header_rows:
        return "\n".join(lines)

    # Multi-row headers: keep the last row, which names the actual columns
    header = header_rows[-1] if header_rows else body_rows.pop(0)
    width = max([len(header)] + [len(r) for r in body_rows])
    header += [""] * (width - len(header))

    lines.append("| " + " | ".join(header) + " |")
    lines.append("|" + "---|" * width)
    for row in body_rows:
        row += [""] * (width - len(row))
        lines.append("| " + " | ".join(row) + " |")
    return "\n".join(lines)


def section_blocks(el):
    """Yield the section's paragraphs and tables, in order, as Markdown blocks."""
    for child in el:
        if not isinstance(child.tag, str) or child.tag in SKIP_TAGS:
            continue
        if child.tag == "TABLE":
            yield table_to_markdown(child)
        elif child.tag in CONTAINER_TAGS or child.find(".//TABLE") is not None:
            yield from section_blocks(child)
        else:
            text = normalize(" ".join(child.itertext()))
            if text:
                yield text


def selected_parts(date):
    """Part numbers to download: every non-reserved Part in TITLE50_CHAPTERS, plus TITLE50_PARTS."""
    response = requests.get(f"{BASE}/structure/{date}/title-50.json", timeout=120)
    response.raise_for_status()

    def parts(node):
        if node.get("type") == "part":
            yield node
        for child in node.get("children", []):
            yield from parts(child)

    selected = []
    for chapter in response.json()["children"]:
        if chapter.get("type") == "chapter" and chapter.get("identifier") in TITLE50_CHAPTERS:
            selected += [p["identifier"] for p in parts(chapter) if not p.get("reserved")]
    selected += [p for p in TITLE50_PARTS if p not in selected]
    return selected


def part_number(section):
    part = section.xpath('ancestor-or-self::*[@TYPE="PART"][1]')
    return part[0].get("N") if part else ""


def download(out_dir):
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    # Get the latest available date for Title 50
    response = requests.get(f"{BASE}/titles.json", timeout=30)
    response.raise_for_status()

    titles = response.json()["titles"]
    title = next(t for t in titles if t["number"] == 50)
    date = title["up_to_date_as_of"]

    # Download only the selected Parts (the full endpoint accepts ?part=, but ignores ?chapter=)
    url = f"{BASE}/full/{date}/title-50.xml"
    sections = []
    for part in selected_parts(date):
        print(f"Downloading Part {part}: {url}?part={part}")
        response = requests.get(url, params={"part": part}, timeout=300)
        response.raise_for_status()
        part_sections = etree.fromstring(response.content).xpath('.//*[@TYPE="SECTION"]')
        # Guard against the filter being ignored, which would silently return all of Title 50
        if any(part_number(s) != part for s in part_sections):
            raise RuntimeError(f"eCFR returned sections outside Part {part}; the part filter may have changed")
        sections.extend(part_sections)

    print(f"Found {len(sections)} sections")

    metadata = []

    for section in sections:
        number = section.get("N", "").replace("   ", " ").replace("§", "").strip()
        if not number:
            continue

        heading = heading_text(section)
        part = section.xpath('ancestor::*[@TYPE="PART"][1]')
        part_heading = heading_text(part[0]) if part else ""

        blocks = list(section_blocks(section))
        body = "\n\n".join([f"# {heading}"] + blocks) if heading else "\n\n".join(blocks)

        filename = re.sub(r"[^A-Za-z0-9._-]", "_", number)
        (out / f"section-{filename}.txt").write_text(
            body,
            encoding="utf-8"
        )

        metadata.append({"filename": f"section-{filename}.txt", "number": number,
                         "heading": heading, "part": part_heading})

    # Remove sections that are no longer in the eCFR or no longer in a selected Part
    current = {m["filename"] for m in metadata}
    stale = [p for p in out.glob("section-*.txt") if p.name not in current]
    for p in stale:
        p.unlink()
    if stale:
        print(f"Removed {len(stale)} sections that are not in the selected Parts")

    with open(out / "title50metadata.csv", "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=["filename", "number", "heading", "part"])
        writer.writeheader()
        writer.writerows(metadata)

    print(f"Saved {len(metadata)} sections and title50metadata.csv to {out}")


if __name__ == "__main__":
    download(sys.argv[1] if len(sys.argv) > 1 else "title50")
