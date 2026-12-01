"""Extract the fish species named in the regulation chunks.

The species list feeds the zero-shot classifier's classes (src/zero-shot) and, later, species
tags on the chunks in ChromaDB. For each regional document chunked by `cli.py --chunk`:
1. its chunks are sent to Gemini in batches, numbered so each name can be traced to its chunk
2. Gemini lists every species or species group the chunks name, as written, with a scientific
   name only where the text prints one (names are resolved to species later, against ITIS)
3. the answers are saved per document in species/mentions/ (versioned with DVC, with a fingerprint
   of the chunks they were made from), so reruns skip documents whose chunks haven't changed
Then every document's answers are combined into one CSV, one row per name, for review.

Title 50 is skipped for now, although title50download.py only downloads its fishery Parts (Chapter
VI, Parts 600-699, plus Parts 32, 223, 224 and 300), so species-specific federal rules (e.g. Gulf red
snapper in Part 622) get no species tags: they only come up through the unfiltered half of the
search (SPECIES_FRACTION). Extracting them too is about 8,600 more chunks, much of it commercial
rules (quotas, permits, gear) that tags would then prefer, and new federal species would change
species.csv and with it the classifier's classes.

Run from cli.py: `python cli.py --extract-species --states Georgia Texas`.
"""

import enum
import glob
import hashlib
import json
import os
import re

import pandas as pd
from google.genai import types
from pydantic import BaseModel, Field
from regs_data_input.discover_agent import generate_with_retry

# Chunks per Gemini call. Bag-limit tables name dozens of species per chunk, so larger batches
# risk an answer too long to finish; a batch whose answer can't be parsed is split in half and retried
BATCH_CHUNKS = 20

EXTRACT_PROMPT = """
Below are numbered excerpts from recreational fishing regulations for {state} ("{title}").

List every fish or shellfish species, or group of species, that the excerpts name. One entry per name per excerpt.

- chunk: the number of the excerpt the name appears in.
- name_as_written: the name as the excerpt writes it, e.g. "Dolphin", "black bass", "Speckled Trout".
- scientific_name: only if the excerpt itself prints a scientific name for it. Never add one from your own knowledge; leave it empty otherwise.
- is_group: true for a name that covers several species, e.g. "black bass", "snappers", "all tunas", "other freshwater fish".
- group_members: the species the excerpt lists as belonging to the group, each with its full name; empty otherwise.

Tables often split a name across columns or list several species in one cell, e.g. "Pickerel | Chain, Grass and/or Redfin" or "Striped Bass, White Bass and/or Hybrid". Then write an entry for the group ("Pickerel") and a separate entry for each species with its full name ("Chain Pickerel", "Grass Pickerel", "Redfin Pickerel"), each with the same context. Group members get full names too ("Chain Pickerel", not "Chain").
- context: why the excerpt names it.
  - "regulated": the excerpt sets a rule for catching or keeping it in {state}: a bag, possession or size limit, a season or closure, a gear or method rule, or a requirement to release it.
  - "invasive": the excerpt names it as a banned, invasive, nuisance or prohibited non-native species.
  - "other": anything else, e.g. a definition, a bait list, a record fish, stocking, or an example.

Skip:
- animals that are not fish or shellfish (birds, mammals, reptiles, amphibians, plants)
- "fish" or "gamefish" on its own, without a species or group named
- place names that contain a species name, e.g. "Trout Creek", "Bass Lake"

Return an empty list if the excerpts name no species.

Excerpts:
{excerpts}
""".strip()

# Saved with every document's answers; a document is redone when the model or prompt changes
EXTRACT_CONFIG_VERSION = hashlib.sha256(EXTRACT_PROMPT.encode("utf-8")).hexdigest()[:8]

MENTIONS_COLUMNS = [
    "name",
    "names_as_written",
    "states",
    "states_regulated",
    "states_invasive",
    "n_states",
    "n_docs",
    "n_chunks",
    "scientific_names_given",
    "is_group",
    "group_members",
    "docs",
]


class Context(enum.Enum):
    REGULATED = "regulated"
    INVASIVE = "invasive"
    OTHER = "other"


class SpeciesMention(BaseModel):
    chunk: int = Field(description="Number of the excerpt the name appears in")
    name_as_written: str
    scientific_name: str | None = Field(default=None, description="Only if the excerpt prints one")
    is_group: bool
    group_members: list[str] = Field(default_factory=list)
    context: Context


class ChunkSpecies(BaseModel):
    mentions: list[SpeciesMention]


def is_title50(doc_name):
    """Title 50 documents are saved as section-<number>.txt by title50download.py."""
    return doc_name.startswith("section-")


def normalize_name(name):
    """Lowercase, single spaces, no asides in parentheses or surrounding punctuation, and table
    order turned around ("trout, brook" -> "brook trout"). Plurals are left alone ("bass")."""
    # Brackets are dropped, not treated as asides: "broadbill [swordfish]" -> "broadbill swordfish"
    name = re.sub(r"\s+", " ", re.sub(r"[\[\]]", " ", name.replace("’", "'"))).lower()
    # "weakfish (summer trout)" -> "weakfish"; the aside stays in names_as_written. Also cuts
    # a "(" the text never closes, as in "walleye pollock (alaska pollock"
    name = re.sub(r"\s*\(.*?(\)|$)", "", name)
    # A trailing "+" is a footnote mark in the federal shark lists ("Sandbar+")
    name = name.strip(" \t*.,;:+\"'")
    # Tables list species as "trout, brook", "tuna, blackfin" or "sole - dover"
    parts = [part.strip() for part in re.split(r",| - ", name)]
    if len(parts) == 2 and all(1 <= len(part.split()) <= 2 for part in parts):
        name = f"{parts[1]} {parts[0]}"
    return name


def extract_batch(client, model, state, title, batch):
    """Mentions in one batch of (chunk index, chunk text); halves the batch if the answer is unusable."""
    excerpts = "\n\n".join(f"[{number}]\n{text}" for number, (_, text) in enumerate(batch, start=1))
    prompt = EXTRACT_PROMPT.format(state=state, title=title, excerpts=excerpts)
    config = types.GenerateContentConfig(
        temperature=0, response_mime_type="application/json", response_schema=ChunkSpecies
    )
    try:
        parsed = generate_with_retry(client, model, prompt, config).parsed
    except ValueError:
        # The JSON was cut off or malformed; the SDK raises instead of returning None in some versions
        parsed = None
    if parsed is None:
        if len(batch) == 1:
            print(f"  No usable answer for chunk {batch[0][0]}; skipping it")
            return []
        half = len(batch) // 2
        print(f"  Answer for {len(batch)} chunks was unusable; retrying as two batches")
        return extract_batch(client, model, state, title, batch[:half]) + extract_batch(
            client, model, state, title, batch[half:]
        )

    mentions = []
    for mention in parsed.mentions:
        # Gemini numbers excerpts from 1; map back to the chunk's row in chunks-<doc>.jsonl
        if not 1 <= mention.chunk <= len(batch) or not mention.name_as_written.strip():
            continue
        mentions.append(
            {
                "chunk_index": batch[mention.chunk - 1][0],
                "name_as_written": mention.name_as_written.strip(),
                "scientific_name": (mention.scientific_name or "").strip(),
                "is_group": mention.is_group,
                "group_members": [m.strip() for m in mention.group_members if m.strip()],
                "context": mention.context.value,
            }
        )
    return mentions


def chunks_fingerprint(chunk_texts):
    """A fingerprint of a document's chunk texts, in order.

    Mentions point at chunks by position, so they only apply to exactly the chunks they were made
    from. Saved in each mentions file and compared by --extract-species and --load; unlike file
    dates, it survives `dvc pull`, copies between machines and rechunking in any order."""
    digest = hashlib.sha256()
    for text in chunk_texts:
        digest.update(text.encode("utf-8"))
        digest.update(b"\x00")
    return digest.hexdigest()[:16]


def file_fingerprint(chunks_path):
    """chunks_fingerprint() of a chunks-<doc>.jsonl file."""
    return chunks_fingerprint(pd.read_json(chunks_path, lines=True)["chunk"].tolist())


def already_extracted(mentions_path, chunks_path, extract_config):
    """True if this document's answers were made from exactly its current chunks, with the same model and prompt.

    Answers saved before fingerprints existed are checked the old way once (newer than the chunk
    file), and get the fingerprint recorded, so updating them needs no Gemini calls."""
    if not os.path.exists(mentions_path):
        return False
    with open(mentions_path, encoding="utf-8") as f:
        result = json.load(f)
    if result.get("extract_config") != extract_config:
        return False
    fingerprint = file_fingerprint(chunks_path)
    if "chunks_fingerprint" in result:
        return result["chunks_fingerprint"] == fingerprint
    if os.path.getmtime(mentions_path) < os.path.getmtime(chunks_path):
        return False
    result["chunks_fingerprint"] = fingerprint
    with open(mentions_path, "w", encoding="utf-8") as f:
        json.dump(result, f, indent=1, ensure_ascii=False)
    print("Recorded the chunks fingerprint for", os.path.basename(mentions_path))
    return True


def extract_document(client, model, chunks_path, mentions_path, extract_config):
    data_df = pd.read_json(chunks_path, lines=True)
    state, title, doc = data_df["state"].iloc[0], data_df["title"].iloc[0], data_df["doc"].iloc[0]
    chunks = list(enumerate(data_df["chunk"].tolist()))

    mentions = []
    for i in range(0, len(chunks), BATCH_CHUNKS):
        mentions += extract_batch(client, model, state, title, chunks[i : i + BATCH_CHUNKS])
    print(f"{doc}: {len(chunks)} chunks, {len(mentions)} mentions")

    with open(mentions_path, "w", encoding="utf-8") as f:
        json.dump(
            {
                "doc": doc,
                "state": state,
                "title": title,
                "extract_config": extract_config,
                "chunks_fingerprint": chunks_fingerprint(data_df["chunk"].tolist()),
                "mentions": mentions,
            },
            f,
            indent=1,
            ensure_ascii=False,
        )


def combine(mentions_folder):
    """One row per normalized name across every document's answers, most widespread first."""
    rows = []
    for path in glob.glob(os.path.join(mentions_folder, "mentions-*.json")):
        with open(path, encoding="utf-8") as f:
            result = json.load(f)
        for mention in result["mentions"]:
            rows.append(
                {
                    **mention,
                    "doc": result["doc"],
                    "state": result["state"],
                    "name": normalize_name(mention["name_as_written"]),
                }
            )
            # Members share the group's rule: "Pickerel | Chain, Grass and/or Redfin | 15" regulates
            # chain pickerel too. Gemini doesn't reliably list them on their own, so add them here
            for member in mention["group_members"]:
                rows.append(
                    {
                        **mention,
                        "name_as_written": member,
                        "scientific_name": "",
                        "is_group": False,
                        "group_members": [],
                        "doc": result["doc"],
                        "state": result["state"],
                        "name": normalize_name(member),
                    }
                )
    if not rows:
        return pd.DataFrame(columns=MENTIONS_COLUMNS)

    df = pd.DataFrame(rows)
    df = df[df["name"] != ""]
    if "context" not in df.columns:
        df["context"] = ""

    def joined(values):
        return "|".join(sorted({v for v in values if v}))

    def states_where(context):
        """States whose documents name the species in this context, e.g. only as a banned invasive."""
        return lambda s: joined(s[df.loc[s.index, "context"] == context])

    combined = (
        df.groupby("name")
        .agg(
            names_as_written=("name_as_written", joined),
            states=("state", joined),
            states_regulated=("state", states_where("regulated")),
            states_invasive=("state", states_where("invasive")),
            n_states=("state", "nunique"),
            n_docs=("doc", "nunique"),
            n_chunks=("chunk_index", lambda s: len(set(zip(df.loc[s.index, "doc"], s)))),
            scientific_names_given=("scientific_name", joined),
            is_group=("is_group", "any"),
            group_members=("group_members", lambda s: joined(normalize_name(m) for members in s for m in members)),
            docs=("doc", joined),
        )
        .reset_index()
    )
    return combined.sort_values(["n_states", "n_chunks", "name"], ascending=[False, False, True])[MENTIONS_COLUMNS]


def extract(client, model, output_folder, mentions_folder, mentions_csv, states=None):
    os.makedirs(mentions_folder, exist_ok=True)
    os.makedirs(os.path.dirname(mentions_csv), exist_ok=True)
    extract_config = f"{model}|{EXTRACT_CONFIG_VERSION}"

    chunk_files = {}
    for path in glob.glob(os.path.join(output_folder, "chunks-*.jsonl")):
        doc_name = os.path.basename(path)[len("chunks-") : -len(".jsonl")]
        if not is_title50(doc_name):  # Title 50 is skipped for now (see the module docstring)
            chunk_files[doc_name] = path
    if not chunk_files:
        raise SystemExit(f"No regional chunk files in {output_folder}/; run --chunk first")

    # Answers for documents that are gone (renamed, deleted or now empty), as in chunk()
    for path in glob.glob(os.path.join(mentions_folder, "mentions-*.json")):
        if os.path.basename(path)[len("mentions-") : -len(".json")] not in chunk_files:
            os.remove(path)

    selected = sorted(chunk_files.items())
    if states:
        doc_states = {doc: pd.read_json(path, lines=True, nrows=1)["state"].iloc[0] for doc, path in selected}
        unknown = sorted(set(states) - set(doc_states.values()))
        if unknown:
            raise SystemExit(
                f"No chunked documents for: {', '.join(unknown)}. "
                f"Options: {', '.join(sorted(set(doc_states.values())))}"
            )
        selected = [(doc, path) for doc, path in selected if doc_states[doc] in states]
    print(f"Documents to check: {len(selected)}")

    for doc_name, chunks_path in selected:
        mentions_path = os.path.join(mentions_folder, f"mentions-{doc_name}.json")
        if already_extracted(mentions_path, chunks_path, extract_config):
            print("Already extracted, skipping:", doc_name)
            continue
        extract_document(client, model, chunks_path, mentions_path, extract_config)

    # Every document extracted so far, not only this run's states
    combined = combine(mentions_folder)
    combined.to_csv(mentions_csv, index=False)
    print(
        f"Wrote {mentions_csv}: {len(combined)} names from "
        f"{len(glob.glob(os.path.join(mentions_folder, 'mentions-*.json')))} documents"
    )
