"""Clean regulation documents and split them into chunks for embedding.

Documents are Markdown (see regs_data_input/*download.py). Each document is:
1. cleaned: page numbers, table-of-contents leader lines, "continued" lines, <br> tags
   and bold/italic markers removed
2. split by Markdown headings into sections, keeping the heading path
3. split within each section: text by size, tables by rows with the header row repeated
4. tidied: chunks that are too short are merged into a neighbour, junk chunks dropped
5. prefixed with "State – Title" and the section path, so the embedding (and the LLM)
   can tell which state and document a chunk comes from
"""
import re

from langchain_text_splitters import RecursiveCharacterTextSplitter

# Sizes are in characters; Gemini averages roughly 4 characters per token,
# so a 1600-character chunk is about 400 tokens
CHUNK_CHARS = 1600
OVERLAP_CHARS = 200
MIN_CHARS = 200        # chunks shorter than this are merged into a neighbour
TABLE_ROWS = 20        # max table rows per chunk (the header row is repeated in each)
SECTION_LEVELS = 2     # how many heading levels to show in each chunk's "Section:" line

HEADING_RE = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
TABLE_SEPARATOR_RE = re.compile(r"^\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$")
PAGE_NUMBER_RE = re.compile(r"^\s*(page\s+)?\d{1,4}(\s+of\s+\d{1,4})?\s*$", re.IGNORECASE)
DOT_LEADER_RE = re.compile(r"(\.\s?){5,}|…{2,}|_{5,}")
CONTINUED_RE = re.compile(r"^.{0,80}\bcontinued\s*(\.{2,}|…)?\s*$", re.IGNORECASE)
BR_RE = re.compile(r"<br\s*/?>", re.IGNORECASE)
# **bold**, __bold__ and _italic_ markers (not underscores inside words)
EMPHASIS_RE = re.compile(r"\*\*|__|(?<!\w)_(?=\S)|(?<=\S)_(?!\w)")

text_splitter = RecursiveCharacterTextSplitter(
    chunk_size=CHUNK_CHARS,
    chunk_overlap=OVERLAP_CHARS,
    separators=["\n\n", "\n", ". ", "; ", " ", ""],
    length_function=len,
)


def clean_text(text):
    """Remove lines that carry no regulation content."""
    lines = []
    for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        stripped = line.strip()
        if PAGE_NUMBER_RE.match(stripped):
            continue
        # Table-of-contents entries ("Definitions .......... 4"), also inside table rows
        if DOT_LEADER_RE.search(stripped):
            continue
        # Running headers such as "General Regulations - Unit 4 continued..."
        if CONTINUED_RE.match(stripped) and not stripped.startswith("|"):
            continue
        # Multi-line table cells come out as "<br>"; formatting markers only add noise
        line = EMPHASIS_RE.sub("", BR_RE.sub(" ", line))
        lines.append(line.rstrip())
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def split_sections(text):
    """Split Markdown into (heading_path, body) pairs, one per heading."""
    sections = []
    path = []          # list of (level, heading)
    body = []

    def flush():
        content = "\n".join(body).strip()
        if content:
            sections.append(([h for _, h in path], content))
        body.clear()

    for line in text.split("\n"):
        match = HEADING_RE.match(line)
        if match:
            flush()
            level = len(match.group(1))
            heading = match.group(2).strip("*_ ").strip()
            path = [(lvl, h) for lvl, h in path if lvl < level]
            if heading:
                path.append((level, heading))
        else:
            body.append(line)
    flush()
    return sections


def split_blocks(body):
    """Split a section body into ("text", str) and ("table", [lines]) blocks, in order."""
    blocks = []
    text_lines, table_lines = [], []

    def flush_text():
        content = "\n".join(text_lines).strip()
        if content:
            blocks.append(("text", content))
        text_lines.clear()

    def flush_table():
        if table_lines:
            blocks.append(("table", list(table_lines)))
        table_lines.clear()

    for line in body.split("\n"):
        if line.lstrip().startswith("|"):
            flush_text()
            table_lines.append(line.strip())
        else:
            flush_table()
            text_lines.append(line)
    flush_text()
    flush_table()
    return blocks


def split_table(lines):
    """Split a Markdown table into chunks of rows, repeating the header row in each."""
    if len(lines) >= 2 and TABLE_SEPARATOR_RE.match(lines[1]):
        header, rows = lines[:2], lines[2:]
    else:
        header, rows = [], lines
    header_len = sum(len(h) + 1 for h in header)

    chunks, current, size = [], [], header_len
    # A row bigger than a whole chunk (e.g. map labels read as one cell) is split as text
    split_rows = []
    for row in rows:
        split_rows.extend(text_splitter.split_text(row) if len(row) > CHUNK_CHARS - header_len else [row])

    for row in split_rows:
        if current and (len(current) >= TABLE_ROWS or size + len(row) + 1 > CHUNK_CHARS):
            chunks.append("\n".join(header + current))
            current, size = [], header_len
        current.append(row)
        size += len(row) + 1
    if current or not chunks:
        chunks.append("\n".join(header + current))
    return chunks


def is_junk(text):
    """True for chunks with almost no words, e.g. only numbers, symbols or table borders."""
    return len(re.findall(r"[A-Za-z]", text)) < 20


def merge_short(pieces):
    """Merge pieces shorter than MIN_CHARS into a neighbour, as long as the result stays a reasonable size."""
    merged = []
    for piece in pieces:
        if merged and (len(piece) < MIN_CHARS or len(merged[-1]) < MIN_CHARS) \
                and len(merged[-1]) + len(piece) <= CHUNK_CHARS * 1.5:
            merged[-1] = merged[-1] + "\n\n" + piece
        else:
            merged.append(piece)
    return merged


def chunk_document(text, state, title):
    """Return a list of {"chunk", "section"} dicts for one document."""
    text = clean_text(text)

    # (heading_path, body) pairs; a section too short to stand alone is folded into
    # the previous one with its heading written inline, so no chunk is just a heading
    sections = []
    for path, body in split_sections(text):
        if sections and len(body) < MIN_CHARS:
            prev_path, prev_body = sections[-1]
            heading = path[-1] if path else ""
            sections[-1] = (prev_path, f"{prev_body}\n\n{heading}\n{body}".strip())
        else:
            sections.append((path, body))

    chunks = []
    for path, body in sections:
        pieces = []
        for kind, block in split_blocks(body):
            if kind == "table":
                pieces.extend(split_table(block))
            else:
                pieces.extend(text_splitter.split_text(block))
        pieces = [p for p in merge_short(pieces) if not is_junk(p)]

        section = " › ".join(path[-SECTION_LEVELS:])
        prefix = f"{state} – {title}" if state else title
        if section:
            prefix += f"\nSection: {section}"
        chunks.extend({"chunk": f"{prefix}\n\n{p}", "section": section} for p in pieces)
    return chunks
