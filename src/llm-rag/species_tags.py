"""Species tags on the chunks in ChromaDB, so a question about one species can be filtered to its rules.

Joins each document's answers from --extract-species (the names each chunk mentions) with
species/species_names.csv from --resolve-species (the species each state's names resolved to).
A chunk gets one boolean metadata key per species, e.g. sp_largemouth_bass: True, because ChromaDB
metadata values can't be lists; the keys are species.csv's class_key, the classifier's class names.

Run from cli.py: `python cli.py --load`.
"""

import glob
import json
import os
import re
from functools import lru_cache

import pandas as pd
from species_extract import file_fingerprint, normalize_name
from species_resolve import match_key

TAG_PREFIX = "sp_"


def tag(class_key):
    return f"{TAG_PREFIX}{class_key}"


def read_species_csv(path):
    """A species list, read once and kept in memory until the file changes on disk.

    The chat server looks species up on every question; this saves rereading the CSVs each time.
    Don't modify the returned table: later calls share it."""
    return _read_csv(path, os.path.getmtime(path))


@lru_cache(maxsize=8)
def _read_csv(path, mtime):
    return pd.read_csv(path, dtype=str, keep_default_na=False)


def chunk_species(mentions_folder, names_csv, output_folder):
    """{doc: {chunk index: sorted class_keys}}; empty, with a warning, if --resolve-species hasn't run."""
    if not os.path.exists(names_csv):
        print(f"No {names_csv}; loading without species tags (run --resolve-species, or `dvc pull species`)")
        return {}
    lookup = {}
    for row in pd.read_csv(names_csv, dtype=str, keep_default_na=False).to_dict("records"):
        lookup.setdefault((row["state"], match_key(row["name"])), set()).add(row["class_key"])

    tags, changed, unverified = {}, [], []
    for path in glob.glob(os.path.join(mentions_folder, "mentions-*.json")):
        with open(path, encoding="utf-8") as f:
            result = json.load(f)
        doc, state = result["doc"], result["state"]
        chunks_path = os.path.join(output_folder, f"chunks-{doc}.jsonl")
        if not os.path.exists(chunks_path):
            continue
        # Mentions point at chunks by position, so they're used only for exactly the chunks they
        # were made from (a fingerprint of the chunk texts, not file dates, which `dvc pull` resets)
        if "chunks_fingerprint" not in result:
            unverified.append(doc)
            continue
        if result["chunks_fingerprint"] != file_fingerprint(chunks_path):
            changed.append(doc)
            continue
        by_chunk = tags.setdefault(doc, {})
        for mention in result["mentions"]:
            # The same names combine() lists: the name and, for a group, each of its members
            for name in [mention["name_as_written"], *mention["group_members"]]:
                keys = lookup.get((state, match_key(normalize_name(name))))
                if keys:
                    by_chunk.setdefault(mention["chunk_index"], set()).update(keys)

    if changed:
        print(
            f"No species tags for {len(changed)} documents whose chunks changed since --extract-species "
            f"(rerun it): {', '.join(sorted(changed)[:5])}{' ...' if len(changed) > 5 else ''}"
        )
    if unverified:
        print(
            f"No species tags for {len(unverified)} documents whose mentions predate chunk fingerprints; "
            f"run --extract-species to record them (no Gemini calls for documents that are up to date)"
        )
    print(f"Species tags for {sum(len(c) for c in tags.values())} chunks in {len(tags)} documents")
    return {doc: {i: sorted(keys) for i, keys in by_chunk.items()} for doc, by_chunk in tags.items()}


def words(text):
    """Lowercase words only, so names match whatever punctuation surrounds them."""
    return " ".join(re.sub(r"[^a-z0-9 ]+", " ", match_key(text)).split())


def species_by_key(species_csv, class_keys):
    """{class_key: common name} for class keys given by hand (or, later, by the classifier)."""
    if not os.path.exists(species_csv):
        raise SystemExit(f"No {species_csv}; run --resolve-species, or `dvc pull species`")
    species = read_species_csv(species_csv)
    common = dict(zip(species["class_key"], species["common_name"]))
    unknown = [key for key in class_keys if key not in common]
    if unknown:
        raise SystemExit(f"Not in {species_csv}: {', '.join(unknown)} (use its class_key column)")
    return {key: common[key] for key in class_keys}


def question_species(question, states, species_csv, names_csv):
    """{class_key: common name} for the species a question names; empty without species.csv.

    A species' common name always counts, and so do the other names the regulations use for it if
    they're longer than one word. One-word names like "king" only count for the states that use
    them, so "king" is king salmon only in a question about Alaska."""
    if not os.path.exists(species_csv):
        return {}
    species = read_species_csv(species_csv)
    common = dict(zip(species["class_key"], species["common_name"]))
    names = {}
    for row in species.to_dict("records"):
        for name in [row["common_name"], *row["common_names"].split("|")]:
            if name == row["common_name"] or " " in name.strip():
                names.setdefault(words(name), set()).add(row["class_key"])
    if os.path.exists(names_csv):
        for row in read_species_csv(names_csv).to_dict("records"):
            if row["state"] in states and row["class_key"] in common:
                names.setdefault(words(row["name"]), set()).add(row["class_key"])

    text = f" {words(question)} "
    found = {}
    # Longest first, and each match blanked out, so "largemouth bass" isn't also read as "bass"
    for name in sorted((n for n in names if n), key=len, reverse=True):
        if f" {name} " in text:
            found.update({key: common[key] for key in sorted(names[name])})
            text = text.replace(f" {name} ", " | ")
    return found
