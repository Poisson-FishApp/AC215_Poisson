"""Resolve the names in species_mentions.csv to species, for the classifier and the RAG.

Reads species/species_mentions.csv (from --extract-species) and writes:
- species/species.csv: one row per fish or shellfish species that at least one state regulates, or
  bans as an invasive fish. It is the classifier's class list and the source of the RAG's species tags.
- species/species_names.csv: the species each state's names resolved to, for the RAG's species tags.
- species/species_review.csv: names that need a decision, most important first.

Only names a state regulates or bans as invasive are resolved; names that only appear in record
tables, definitions and the like are left out. Each (state, name) is resolved by the first of:
1. regs_data_input/species_aliases.csv, for that state, then for every state (empty state column)
2. a scientific name printed in the regulations, looked up in ITIS
3. an exact match among ITIS's English common names
ITIS's old names are mapped to the accepted name and subspecies to their species, and only fish
(including sharks and lampreys) and shellfish (decapods and molluscs) are kept.

Review by editing species_aliases.csv, not species.csv: every run rewrites species.csv. An alias is
a reviewed decision, so its species is kept even where it would otherwise be left out (an invasive
mussel), and a scientific_name of "none" drops the name for good. ITIS answers are cached in
outputs/, so reruns after editing the aliases take seconds.

Run from cli.py: `python cli.py --resolve-species`.
"""

import json
import os
import re
import threading
import time
import unicodedata
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

import pandas as pd
import requests

ITIS_URL = "https://www.itis.gov/ITISWebService/jsonservice"
# ITIS takes about a second per call, and a pilot needs over a thousand calls
ITIS_WORKERS = 8
# A taxon is kept if its lineage contains one of these
FISH_TAXA = {"Actinopterygii", "Chondrichthyes", "Cephalaspidomorphi", "Myxini"}
SHELLFISH_TAXA = {"Decapoda", "Bivalvia", "Gastropoda", "Cephalopoda"}
KEPT_KINDS = ("fish", "shellfish")
# "SABLEFISH (BLACK COD)": the regulations giving another name for the same species
ASIDE_RE = re.compile(r"^[^()]+\((?P<aside>[a-z][a-z '\-]{3,})\)$", re.IGNORECASE)
# Asides that are notes, not names
NOT_NAMES = {"combo", "tie"}
# What a single species' common name can contain
COMMON_NAME_RE = re.compile(r"^[a-z][a-z '’\-.]*$")
# ITIS jurisdictions that are in the U.S.; used to choose between same-named species, e.g. the
# American spotted bass over a European one
US_JURISDICTIONS = ("Continental US", "Alaska", "Hawaii", "Puerto Rico", "Virgin Islands", "Guam", "Samoa", "Mariana")

SPECIES_COLUMNS = [
    "class_key",
    "common_name",
    "scientific_name",
    "tsn",
    "rank",
    "kind",
    "states_regulated",
    "states_invasive",
    "common_names",
    "groups",
    "source",
    "n_chunks",
]
# Which species each state's names resolved to, for the RAG's species tags: Alaska's "king" is king salmon
NAMES_COLUMNS = ["state", "name", "class_key"]
REVIEW_COLUMNS = [
    "name",
    "reason",
    "candidates",
    "suggested_scientific_name",
    "states_regulated",
    "states_invasive",
    "n_chunks",
    "names_as_written",
]
# Order of the review file: decisions that add species first, names dropped as not fish last
REVIEW_ORDER = [
    "several species",
    "no ITIS match",
    "alias not found in ITIS",
    "only a genus or family",
    "invasive invertebrate",
    "alias suggested by the regulations",
    "not fish or shellfish",
]


def match_key(name):
    """Names compared ignoring case, hyphens, apostrophes and accents: "Bartram's" == "bartrams".
    Hawaiian names are written with and without the ʻokina (as ‘ or ʻ) and macrons, so
    "‘ōpelu" == "opelu", and an alias can be written in plain letters."""
    name = "".join(c for c in unicodedata.normalize("NFKD", name.lower()) if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", re.sub(r"['’‘ʻ]", "", name).replace("-", " ")).strip()


def split(value):
    return [v for v in value.split("|") if v]


def clean_scientific_name(name):
    """ "Genus_Micropterus" -> "Micropterus", "Hinnites sp." -> "Hinnites"; None for "C. bairdi"."""
    words = [w for w in name.replace("_", " ").split() if w.lower() not in ("genus", "sp.", "spp.", "sp", "spp")]
    if not words or any(w.endswith(".") for w in words):
        return None
    return " ".join(words)


class Itis:
    """ITIS web service calls, cached on disk."""

    def __init__(self, cache_path):
        self.cache_path = cache_path
        self.cache = {}
        if os.path.exists(cache_path):
            with open(cache_path, encoding="utf-8") as f:
                self.cache = json.load(f)
        self.lock = threading.Lock()
        self.session = requests.Session()
        self.calls = 0

    def get(self, method, **params):
        key = method + "?" + "&".join(f"{k}={v}" for k, v in sorted(params.items()))
        with self.lock:
            if key in self.cache:
                return self.cache[key]
        for attempt in range(4):
            try:
                response = self.session.get(f"{ITIS_URL}/{method}", params=params, timeout=60)
                # ITIS answers 404 for some searches it can't parse; that's no match, not an outage
                if response.status_code == 404:
                    data = {}
                    break
                response.raise_for_status()
                data = response.json()
                break
            except (requests.RequestException, ValueError) as e:
                if attempt == 3:
                    raise
                print(f"ITIS {key}: {type(e).__name__}: {e}. Retrying in {2**attempt} seconds...")
                time.sleep(2**attempt)
        with self.lock:
            self.cache[key] = data
            self.calls += 1
        return data

    def save(self):
        with open(self.cache_path, "w", encoding="utf-8") as f:
            json.dump(self.cache, f)

    def common_name_tsns(self, name):
        """TSNs with exactly this English common name. The search itself matches parts of names."""
        # Lists like "rainbow/steelhead & cutthroat trout" are never one species' name
        if not COMMON_NAME_RE.match(name):
            return set()
        names = self.get("searchByCommonName", srchKey=name).get("commonNames") or []
        return {
            c["tsn"]
            for c in names
            if c and c["language"] == "English" and match_key(c["commonName"]) == match_key(name)
        }

    def scientific_name_tsns(self, name):
        names = self.get("searchByScientificName", srchKey=name).get("scientificNames") or []
        return {s["tsn"] for s in names if s and s["combinedName"].lower() == name.lower()}

    def in_us(self, tsn):
        origins = self.get("getJurisdictionalOriginFromTSN", tsn=tsn).get("jurisdictionalOrigins") or []
        return any(o and any(us in o["jurisdictionValue"] for us in US_JURISDICTIONS) for o in origins)

    def english_name(self, tsn):
        names = self.get("getCommonNamesFromTSN", tsn=tsn).get("commonNames") or []
        return next((c["commonName"].lower() for c in names if c and c["language"] == "English"), "")

    def taxon(self, tsn):
        """{tsn, name, rank, kind} of the accepted name for tsn, a subspecies raised to its species.
        kind is "fish" or "shellfish", or else the class (or kingdom) the taxon is in, e.g. "Aves"."""
        accepted = [a for a in self.get("getAcceptedNamesFromTSN", tsn=tsn).get("acceptedNames") or [] if a]
        if accepted:
            tsn = accepted[0]["acceptedTsn"]
        lineage = []
        # The list goes from the kingdom down to the taxon, then lists the taxon's children
        for level in self.get("getFullHierarchyFromTSN", tsn=tsn).get("hierarchyList") or []:
            if level:
                lineage.append(level)
                if level["tsn"] == tsn:
                    break
        if not lineage:
            return {"tsn": tsn, "name": "", "rank": "", "kind": "unknown"}
        if lineage[-1]["rankName"] == "Subspecies":
            lineage = lineage[:-1]
        names = {level["taxonName"] for level in lineage}
        ranks = {level["rankName"]: level["taxonName"] for level in lineage}
        kind = (
            "fish"
            if names & FISH_TAXA
            else "shellfish"
            if names & SHELLFISH_TAXA
            else ranks.get("Class") or ranks.get("Kingdom", "unknown")
        )
        return {
            "tsn": lineage[-1]["tsn"],
            "name": lineage[-1]["taxonName"],
            "rank": lineage[-1]["rankName"],
            "kind": kind,
        }


def classify(itis, taxa, source, group=False):
    """Turn the ITIS matches for a name into one result: a species, or why there isn't one.

    A group's name ("rockfish", "flounder") only counts as one species if that's its only match and
    ITIS records it in the U.S.: Alaska's "rockfish" are not Maryland's (striped bass), and ITIS's
    only "flounder" is European."""
    taxa = list({t["tsn"]: t for t in taxa}.values())
    kept = [t for t in taxa if t["kind"] in KEPT_KINDS]
    species = [t for t in kept if t["rank"] == "Species"]
    if len(species) == 1 and (not group or itis.in_us(species[0]["tsn"])):
        return {"status": "species", "taxon": species[0], "source": source}
    # Same name, different continents: keep the one ITIS records in the U.S., if only one is
    in_us = [] if group else [t for t in species if itis.in_us(t["tsn"])]
    if len(in_us) == 1:
        return {"status": "species", "taxon": in_us[0], "source": f"{source}+us"}
    if species:
        return {"status": "several species", "candidates": species}
    if kept:
        return {"status": "only a genus or family", "candidates": kept}
    if taxa:
        return {"status": "not fish or shellfish", "candidates": taxa}
    return {"status": "no ITIS match", "candidates": []}


def singulars(name):
    """The name with its last word made singular, both ways for "-ies" ("porgies" -> "porgy",
    "crappies" -> "crappie"). Empty if it doesn't end in a plural ("bass", "octopus")."""
    if name.endswith("ies"):
        return [name[:-3] + "y", name[:-1]]
    if name.endswith("s") and not name.endswith(("ss", "us")):
        return [name[:-1]]
    return []


def with_group_names(name, groups):
    """A one-word group member with its group's name: "rainbow" in "trout" -> "rainbow trout"."""
    if " " in name:
        return []
    names = set()
    for group in groups:
        last = group.split()[-1]
        names.add(f"{name} {last}")
        if last.endswith("s") and not last.endswith("ss"):
            names.add(f"{name} {last[:-1]}")  # "sharks" -> "blacktip shark"
    return sorted(n for n in names if n != name)


def resolve_name(itis, row, groups):
    """A name's ITIS result: from a scientific name the regulations print, else from its common name."""
    for given in split(row["scientific_names_given"]):
        name = clean_scientific_name(given)
        if name:
            result = classify(itis, [itis.taxon(t) for t in itis.scientific_name_tsns(name)], "scientific_name")
            if result["status"] == "species":
                return result
    # Half-names from group members ("rainbow", "channel") match unrelated species on their own:
    # ITIS's "rainbow" is a crayfish. Try them with their group's name first
    found = {}
    for full_name in with_group_names(row["name"], groups):
        result = classify(itis, [itis.taxon(t) for t in itis.common_name_tsns(full_name)], "itis")
        if result["status"] == "species":
            found[result["taxon"]["tsn"]] = {**result, "full_name": full_name}
    if len(found) == 1:
        return next(iter(found.values()))
    if found:
        return {"status": "several species", "candidates": [r["taxon"] for r in found.values()]}
    group = row["is_group"] == "True"
    result = classify(itis, [itis.taxon(t) for t in itis.common_name_tsns(row["name"])], "itis", group=group)
    # ITIS lists names in the singular: "blue crabs" is under "blue crab"
    for name in singulars(row["name"]) if result["status"] == "no ITIS match" else []:
        retry = classify(itis, [itis.taxon(t) for t in itis.common_name_tsns(name)], "itis", group=group)
        if retry["status"] != "no ITIS match":
            return {**retry, "full_name": name} if retry["status"] == "species" else retry
    return result


def resolve_alias(itis, scientific_name):
    """An alias's ITIS result. It may name any rank (a genus, or an order like Teuthida for "squid"),
    and isn't checked for being a fish or shellfish: it was chosen by hand."""
    if scientific_name.lower() == "none":
        return {"status": "dropped"}
    taxa = list({t["tsn"]: t for t in (itis.taxon(t) for t in itis.scientific_name_tsns(scientific_name))}.values())
    if len(taxa) == 1:
        return {"status": "species", "taxon": taxa[0], "source": "alias"}
    return {"status": "alias not found in ITIS", "candidates": taxa}


def load_aliases(path):
    """{(state, name key): scientific_name}; an empty state applies to every state."""
    if not os.path.exists(path):
        return {}
    df = pd.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8-sig")
    return {(r["state"].strip(), match_key(r["name"])): r["scientific_name"].strip() for r in df.to_dict("records")}


def describe(candidates):
    return "|".join(f"{t['name'] or '?'} ({t['tsn']}, {t['kind']})" for t in candidates)


def snake(name):
    return re.sub(r"[^a-z0-9]+", "_", match_key(name)).strip("_")


def resolve(mentions_csv, aliases_csv, cache_path, species_csv, names_csv, review_csv):
    mentions = pd.read_csv(mentions_csv, dtype=str, keep_default_na=False)
    # Groups' members, for each species' groups column: "pickerel" lists "chain pickerel"
    groups_of = {}
    for row in mentions[mentions["is_group"] == "True"].to_dict("records"):
        for member in split(row["group_members"]):
            groups_of.setdefault(match_key(member), set()).add(row["name"])
    rows = mentions[(mentions["states_regulated"] != "") | (mentions["states_invasive"] != "")].to_dict("records")
    print(f"Names to resolve: {len(rows)} of {len(mentions)} (the rest no state regulates or bans)")

    aliases = load_aliases(aliases_csv)
    alias_names = sorted(set(aliases.values()))
    itis = Itis(cache_path)
    try:
        with ThreadPoolExecutor(ITIS_WORKERS) as pool:
            by_name = dict(
                zip(
                    (r["name"] for r in rows),
                    pool.map(lambda r: resolve_name(itis, r, groups_of.get(match_key(r["name"]), set())), rows),
                )
            )
            by_alias = dict(zip(alias_names, pool.map(lambda s: resolve_alias(itis, s), alias_names)))
    finally:
        # Keep what was fetched even if ITIS fails partway, so a rerun picks up where this stopped
        itis.save()
    print(f"ITIS calls: {itis.calls} new, {len(itis.cache) - itis.calls} from the cache")

    species, review, resolved_names, state_names = {}, {}, {}, []
    for row in rows:
        key = match_key(row["name"])
        regulated, invasive = set(split(row["states_regulated"])), set(split(row["states_invasive"]))
        unresolved = None
        for state in sorted(regulated | invasive):
            alias = aliases.get((state, key)) or aliases.get(("", key))
            result = by_alias[alias] if alias else by_name[row["name"]]
            if result["status"] == "dropped":
                continue
            if result["status"] != "species":
                unresolved = result
                continue
            taxon = result["taxon"]
            entry = species.setdefault(
                taxon["tsn"],
                {
                    "taxon": taxon,
                    "regulated": set(),
                    "invasive": set(),
                    "names": Counter(),
                    "full_names": set(),
                    "sources": set(),
                },
            )
            entry["regulated"] |= {state} & regulated
            entry["invasive"] |= {state} & invasive
            entry["names"][row["name"]] = int(row["n_chunks"])
            entry["sources"].add(result["source"])
            if result.get("full_name"):
                entry["full_names"].add(result["full_name"])  # "sandbar shark" for "sandbar"
            resolved_names[row["name"]] = taxon
            state_names.append((state, row["name"], taxon["tsn"]))
        # A group that isn't one species (e.g. "pickerel") needs no decision: its members are rows too
        if unresolved and not (row["is_group"] == "True" and unresolved["status"] != "not fish or shellfish"):
            review[key] = {
                **row,
                "reason": unresolved["status"],
                "candidates": describe(unresolved["candidates"]),
                "suggested_scientific_name": "",
            }

    # Species only some state bans as an invasive invertebrate (zebra mussel) are left to the reviewer
    kept = {}
    for tsn, entry in species.items():
        if entry["regulated"] or entry["taxon"]["kind"] == "fish" or "alias" in entry["sources"]:
            kept[tsn] = entry
            continue
        name = entry["names"].most_common(1)[0][0]
        review[match_key(name)] = {
            "name": name,
            "reason": "invasive invertebrate",
            "candidates": describe([entry["taxon"]]),
            "suggested_scientific_name": entry["taxon"]["name"],
            "states_regulated": "",
            "states_invasive": "|".join(sorted(entry["invasive"])),
            "n_chunks": sum(entry["names"].values()),
            "names_as_written": "|".join(entry["names"]),
        }

    # Asides like "SABLEFISH (BLACK COD)": suggest "black cod" as an alias of whatever "sablefish" became
    for row in rows:
        taxon = resolved_names.get(row["name"])
        if not taxon:
            continue
        for written in split(row["names_as_written"]):
            match = ASIDE_RE.match(written.strip())
            if not match:
                continue
            aside = match_key(match["aside"])
            if (
                aside in NOT_NAMES
                or aside.startswith("except")
                or aside in {match_key(n) for n in resolved_names}
                or any(key == aside for _, key in aliases)
            ):
                continue
            suggestion = review.setdefault(
                aside,
                {
                    "name": aside,
                    "reason": "alias suggested by the regulations",
                    "candidates": "",
                    "states_regulated": row["states_regulated"],
                    "states_invasive": row["states_invasive"],
                    "n_chunks": row["n_chunks"],
                    "names_as_written": written,
                },
            )
            suggestion["suggested_scientific_name"] = taxon["name"]
            suggestion["candidates"] = suggestion["candidates"] or f'from "{written}"'

    # Names that mean different taxa in different states ("rockfish": striped bass in South Carolina,
    # the genus Sebastes in Alaska); a class isn't named after one if it has an unambiguous name
    taxa_of_name = {}
    for _, name, tsn in state_names:
        taxa_of_name.setdefault(name, set()).add(tsn)

    species_rows = []
    used_keys = set()
    for entry in sorted(kept.values(), key=lambda e: -sum(e["names"].values())):
        taxon, names = entry["taxon"], entry["names"]
        unambiguous = [
            name for name, _ in names.most_common() if taxa_of_name.get(name, {taxon["tsn"]}) == {taxon["tsn"]}
        ]
        common_name = unambiguous[0] if unambiguous else names.most_common(1)[0][0]
        # A half-name found with its group's name: "white" in a list of sharks is the white shark.
        # A plural found as its singular: "blue crabs" is the blue crab
        found_singular = next((s for s in singulars(common_name) if s in entry["full_names"]), None)
        if found_singular:
            common_name = found_singular
        elif " " not in common_name and entry["full_names"]:
            common_name = sorted(entry["full_names"])[0]
        # The regulations' most-used name is sometimes the scientific one ("chionoecetes opilio")
        # or, for a species found only through aliases, a misspelling or short form ("redporgy", "hooligan")
        if match_key(common_name) == match_key(taxon["name"]) or (
            "itis" not in entry["sources"] and taxon["rank"] == "Species"
        ):
            itis_name = itis.english_name(taxon["tsn"])
            # ...unless ITIS's name is one the regulations use for another taxon too: ITIS's first
            # English name for striped bass is "rockfish", Alaska's word for the genus Sebastes
            if itis_name and taxa_of_name.get(itis_name, {taxon["tsn"]}) == {taxon["tsn"]}:
                common_name = itis_name
        class_key = snake(common_name)
        if class_key in used_keys:
            class_key = f"{class_key}_{taxon['tsn']}"
        used_keys.add(class_key)
        species_rows.append(
            {
                "class_key": class_key,
                "common_name": common_name,
                "scientific_name": taxon["name"],
                "tsn": taxon["tsn"],
                "rank": taxon["rank"],
                "kind": taxon["kind"],
                "states_regulated": "|".join(sorted(entry["regulated"])),
                "states_invasive": "|".join(sorted(entry["invasive"])),
                "common_names": "|".join(
                    [name for name, _ in names.most_common()] + sorted(entry["full_names"] - set(names))
                ),
                "groups": "|".join(sorted(set().union(*(groups_of.get(match_key(n), set()) for n in names)))),
                "source": "|".join(sorted(entry["sources"])),
                "n_chunks": sum(names.values()),
            }
        )
    itis.save()
    pd.DataFrame(species_rows, columns=SPECIES_COLUMNS).to_csv(species_csv, index=False)
    class_keys = {row["tsn"]: row["class_key"] for row in species_rows}
    names_rows = [
        {"state": state, "name": name, "class_key": class_keys[tsn]}
        for state, name, tsn in sorted(state_names)
        if tsn in class_keys
    ]
    pd.DataFrame(names_rows, columns=NAMES_COLUMNS).to_csv(names_csv, index=False)

    review_df = pd.DataFrame(list(review.values()))
    if review_df.empty:
        review_df = pd.DataFrame(columns=REVIEW_COLUMNS)
    review_df["order"] = review_df["reason"].map(REVIEW_ORDER.index)
    review_df["n_chunks"] = review_df["n_chunks"].astype(int)
    review_df = review_df.sort_values(["order", "n_chunks"], ascending=[True, False])[REVIEW_COLUMNS]
    review_df.to_csv(review_csv, index=False)

    kinds = Counter(r["kind"] for r in species_rows)
    print(f"Wrote {species_csv}: {len(species_rows)} species ({kinds['fish']} fish, {kinds['shellfish']} shellfish)")
    print(f"Wrote {review_csv}: {len(review_df)} names to review")
    for reason, count in review_df["reason"].value_counts().reindex(REVIEW_ORDER).dropna().items():
        print(f"  {reason}: {int(count)}")
