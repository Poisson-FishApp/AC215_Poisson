#!/usr/bin/env python
"""Build rag_classes.csv, the classes the RAG knows about, from llm-rag's species list.

gbif_pools.py then adds the species GBIF records near anglers and writes classes.csv, the classes
BioCLIP 2 chooses between, so run it after this.

The species list is the one the RAG tags its chunks with, pinned to a DVC tag so that rebuilding the
RAG doesn't change the classifier. From the repo root:
    dvc get . src/llm-rag/species/species.csv --rev species_v1.2 -o src/zero-shot/species/species_v1.2.csv

Every species is a class. A group (a genus, family or order some state regulates as one, like
porgies) is a class only if no species in the list belongs to it; otherwise its species would
compete with it for the same photos. A class's rag_keys are its own class_key plus every group it
belongs to, so a scup photo also finds Alabama's "porgies" rule:
    python cli.py --chat --species scup porgies

A class's states are where it or one of its groups is regulated (or listed as invasive), so scup
counts as regulated in Alabama. gbif_pools.py makes each class home in those states.

rag_groups.csv lists every group, kept as a class or not, so gbif_pools.py can give a new species
the keys of the groups it belongs to (longspine porgy -> porgies).

Usage:
    uv run python build_classes.py [species/species_v1.2.csv]
"""

# -- IMPORTS ----------------------------------------------
import argparse
import hashlib
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor

import pandas as pd
import requests
from regions import split

# -- CONFIG -----------------------------------------------
HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_SPECIES_CSV = os.path.join(HERE, "species", "species_v1.2.csv")
RAG_CLASSES_CSV = os.path.join(HERE, "rag_classes.csv")
RAG_GROUPS_CSV = os.path.join(HERE, "rag_groups.csv")
# ITIS lineages, cached so rebuilds make no calls
LINEAGE_CACHE = os.path.join(HERE, "species", "itis_lineage.json")
ITIS_URL = "https://www.itis.gov/ITISWebService/jsonservice"
ITIS_WORKERS = 8
COLUMNS = ["class_key", "common_name", "scientific_name", "rank", "kind", "description", "rag_keys", "states"]
# A photo with no fish still needs an answer
NON_FISH = {
    "class_key": "non_fish",
    "common_name": "no fish",
    "scientific_name": "",
    "rank": "",
    "kind": "",
    "description": "a scene with no fish",
    "rag_keys": "",
    "states": "",
}


# -- HELPERS --------------------------------------------------
def lineage(tsn):
    """TSNs from the kingdom down to tsn, from ITIS."""
    for attempt in range(4):
        try:
            response = requests.get(f"{ITIS_URL}/getFullHierarchyFromTSN", params={"tsn": tsn}, timeout=60)
            response.raise_for_status()
            break
        except requests.RequestException as e:
            if attempt == 3:
                raise
            print(f"ITIS tsn {tsn}: {e}. Retrying in {2**attempt} seconds...")
            time.sleep(2**attempt)
    tsns = []
    # The list goes from the kingdom down to the taxon, then lists the taxon's children
    for level in response.json().get("hierarchyList") or []:
        if level:
            tsns.append(level["tsn"])
            if level["tsn"] == tsn:
                break
    return tsns


def lineages(tsns):
    cache = {}
    if os.path.exists(LINEAGE_CACHE):
        with open(LINEAGE_CACHE, encoding="utf-8") as f:
            cache = json.load(f)
    missing = [tsn for tsn in tsns if tsn not in cache]
    if missing:
        print(f"Looking up {len(missing)} lineages in ITIS...")
        with ThreadPoolExecutor(ITIS_WORKERS) as pool:
            cache.update(zip(missing, pool.map(lineage, missing)))
        with open(LINEAGE_CACHE, "w", encoding="utf-8") as f:
            json.dump(cache, f)
    return cache


# -- MAIN --------------------------------------------------
def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("species_csv", nargs="?", default=DEFAULT_SPECIES_CSV)
    args = parser.parse_args()

    with open(args.species_csv, "rb") as f:
        md5 = hashlib.md5(f.read()).hexdigest()
    species = pd.read_csv(args.species_csv, dtype=str, keep_default_na=False)
    print(f"{args.species_csv} (md5 {md5}): {len(species)} rows")

    lineage_of = lineages(species["tsn"].tolist())
    no_lineage = species[[tsn not in lineage_of[tsn] for tsn in species["tsn"]]]
    if not no_lineage.empty:
        print(f"No ITIS lineage for {len(no_lineage)}; they get no groups: {', '.join(no_lineage['class_key'])}")

    groups = species[species["rank"] != "Species"]
    group_key = dict(zip(groups["tsn"], groups["class_key"]))
    # The groups each row belongs to (not counting itself): scup -> porgies
    member_of = {
        row["tsn"]: [group_key[t] for t in lineage_of[row["tsn"]] if t in group_key and t != row["tsn"]]
        for row in species.to_dict("records")
    }
    has_species = {
        key for row in species[species["rank"] == "Species"].to_dict("records") for key in member_of[row["tsn"]]
    }

    states_of = {
        row["class_key"]: set(split(row["states_regulated"])) | set(split(row["states_invasive"]))
        for row in species.to_dict("records")
    }

    rows = []
    for row in species.to_dict("records"):
        if row["rank"] != "Species" and row["class_key"] in has_species:
            continue
        rag_keys = [row["class_key"]] + member_of[row["tsn"]]
        rows.append(
            {
                "class_key": row["class_key"],
                "common_name": row["common_name"],
                "scientific_name": row["scientific_name"],
                "rank": row["rank"],
                "kind": row["kind"],
                # The scientific name alone scored best on iNaturalist photos (74.4% vs 70.1% with the
                # common name): the regulations' names can mislead ("rockfish" for striped bass)
                "description": row["scientific_name"],
                "rag_keys": "|".join(rag_keys),
                "states": "|".join(sorted(set().union(*(states_of[key] for key in rag_keys)))),
            }
        )
    rows.append(NON_FISH)
    classes = pd.DataFrame(rows, columns=COLUMNS)
    classes.to_csv(RAG_CLASSES_CSV, index=False)
    group_rows = pd.DataFrame(
        {
            "class_key": groups["class_key"],
            "scientific_name": groups["scientific_name"],
            "rank": groups["rank"],
            "states": ["|".join(sorted(states_of[key])) for key in groups["class_key"]],
            "is_class": ["no" if key in has_species else "yes" for key in groups["class_key"]],
        }
    )
    group_rows.to_csv(RAG_GROUPS_CSV, index=False)

    folded = sorted(set(groups["class_key"]) & has_species)
    kept = sorted(set(groups["class_key"]) - has_species)
    print(f"Wrote {RAG_CLASSES_CSV}: {len(classes)} classes, and {RAG_GROUPS_CSV}: {len(group_rows)} groups")
    print(f"  groups folded into their species ({len(folded)}): {', '.join(folded)}")
    print(f"  groups kept as classes, no member species ({len(kept)}): {', '.join(kept)}")
    print(f"  species that carry group keys: {sum('|' in k for k in classes['rag_keys'])}")
    no_states = classes[(classes["states"] == "") & (classes["class_key"] != NON_FISH["class_key"])]
    if not no_states.empty:
        print(f"  classes regulated nowhere (home only where GBIF records them): {', '.join(no_states['class_key'])}")
    print("\nNext: uv run python gbif_pools.py (writes classes.csv)")


if __name__ == "__main__":
    main()
