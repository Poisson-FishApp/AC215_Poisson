#!/usr/bin/env python
"""Write classes.csv, the classes BioCLIP 2 chooses between: the RAG's classes (rag_classes.csv, from
build_classes.py) and the species GBIF records near anglers, with the states each is home and
nearby in.

Each state's species pool is the species an angler there might photograph, from the GBIF downloads.
A species is in a state's pool if any rule lets it in:
    A   regulated there (rag_classes.csv states), minus bivalves and snails, which are out of scope
    B   a fish at least MIN_LENGTH_CM long (or with no FishBase length) in a family we regulate
        anywhere with at least MIN_FAMILY_RECORDS records in the state, or common in the state
        (one-off records are often misidentified: a single European eel in Maryland)
    C   a baitfish or sunfish family (gbif_families.csv), any size, common in the state
    C2  FishBase marks it as bait, recorded in the state at any count
    D   a crab, shrimp, lobster, crayfish, squid or octopus family (gbif_families.csv), common in the state
"Common" is at least COMMON_RECORDS records, or the state's 90th percentile if that is lower.
Hybrids (tiger trout, Salmo trutta × Salvelinus fontinalis) are left out of B to D: they aren't
species, and they take answers from both parents. So are open-ocean deep-sea fish (FishBase
"bathypelagic": viperfish, lanternfish, dragonfish), recorded by research trawls and never caught on a
line. Deep bottom fish ("bathydemersal") stay: anglers deep-drop for blackbelly rosefish and catch
spotted ratfish off piers. Neither changed accuracy on the test photos.
B to D are checked against habitat in states with no sea coast (no waters, the Great Lakes states and
Pennsylvania, which is freshwater only): fish must live in fresh water by FishBase (no FishBase entry
passes; striped bass, shad and eels do), shellfish must be in an inland family (crayfish, river
shrimp). Brackish isn't enough: tuna and cobia are listed as brackish too, and Pennsylvania's waters
reach down the Delaware estuary. This also drops museum specimens stored inland (Kansas has 72 blue
crab records).

The federal waters (jurisdictions.py's council regions: FED-GULF, ...) get pools the same way, from
their own GBIF downloads, keeping only salt- or brackish-water fish (FishBase) and no crayfish.

Each state's or federal region's classes then get a tier (regions.py weighs them):
    home      its pool, plus the classes on its federal lists (regions.csv)
    nearby    the pools of its neighbours, through its own habitat check (Nevada doesn't get
              California's rockfish, federal waters don't get Florida's largemouth bass). A state's
              neighbours share a border (Census outlines), are listed as nearby in regions.csv (the
              Gulf states), or are the federal waters off its coast; a federal region's are the coastal
              states and federal regions it touches
    elsewhere the rest
DC is a city inside Maryland and Virginia, so their pools are home there (through the same check)
and their neighbours are nearby.

GBIF's downloads use a newer taxonomy, so some of our classes come back renamed (big skate is
Beringraja binoculata). A GBIF name is merged into our class when GBIF lists our name as its synonym,
or when gbif_synonyms.csv says so (for renames GBIF lists as two species). New species in the
genus of one of our classes and missing from FishBase are listed for review: they may be renames too.

In classes.csv a new species is keyed by its FishBase common name (pinfish), or else by its
scientific name, and described to the model by its scientific name, like ours. It carries the keys
of the RAG groups it belongs to (rag_groups.csv: longspine porgy -> porgies), so the RAG finds the
group's rules; a species in no group has no rag_keys, and the app answers "cannot confirm". A group
kept as a class (tilapia, fiddler crabs) is folded into its new member species, as build_classes.py
does, and they are home wherever it was. Bivalves and snails are left out. non_fish is home
everywhere. The source column says where a class comes from (rag or gbif).

Inputs: rag_classes.csv and rag_groups.csv (build_classes.py), regions.csv, gbif/species_<STATE>.csv
(gbif_species.py), geo/state_waters.json and the Census outlines (coastal_regions.py),
fishbase/species.parquet, gbif_families.csv, gbif_synonyms.csv.

Usage:
    uv run python gbif_pools.py               # -> classes.csv and gbif/pools.json, with a summary per state
"""

# -- IMPORTS ----------------------------------------------
import glob
import json
import os
import re

import geopandas as gpd
import numpy as np
import pandas as pd
from regions import load_regions, split

# -- CONFIG -----------------------------------------------
HERE = os.path.dirname(os.path.abspath(__file__))
RAG_CLASSES_CSV = os.path.join(HERE, "rag_classes.csv")
RAG_GROUPS_CSV = os.path.join(HERE, "rag_groups.csv")
CLASSES_CSV = os.path.join(HERE, "classes.csv")
FAMILIES_CSV = os.path.join(HERE, "gbif_families.csv")
SYNONYMS_CSV = os.path.join(HERE, "gbif_synonyms.csv")
STATE_WATERS_JSON = os.path.join(HERE, "geo", "state_waters.json")
FEDERAL_WATERS_JSON = os.path.join(HERE, "geo", "federal_waters.json")
FISHBASE = os.path.join(HERE, "fishbase", "species.parquet")
GBIF_DIR = os.path.join(HERE, "gbif")
POOLS_JSON = os.path.join(GBIF_DIR, "pools.json")

MIN_LENGTH_CM = 20
MIN_FAMILY_RECORDS = 5
# FishBase depth zones (DemersPelag) left out of B to D
DROPPED_ZONES = {"bathypelagic"}
# Shellfish families that never live in salt water (kept out of federal waters' pools and tiers)
FRESHWATER_ONLY_SHELLFISH = {"Cambaridae"}
COMMON_RECORDS = 50
COMMON_PERCENTILE = 90
FISH = {"Teleostei", "Elasmobranchii", "Holocephali", "Petromyzonti", "Myxini", "Holostei", "Chondrostei", "Cladistii"}
SHELLFISH = {"Malacostraca", "Cephalopoda"}
# Our groups GBIF's taxonomy has no rank for (octopuses have families but no order): their class,
# and the families their members are in
KNOWN_GROUPS = {"Octopoda": {"class": "Cephalopoda", "families": ["Octopodidae"]}}
# States whose neighbours' pools count as home: DC is a city inside Maryland and Virginia
HOME_WITH = {"DC": ["MD", "VA"]}
# States closer than this count as bordering (generalised outlines don't always meet; Four Corners)
BORDER_SLACK_M = 1000
# States with waters but no sea coast; states with no waters at all count too
NO_SEA = {"IL", "IN", "MI", "MN", "OH", "WI", "PA"}


# -- HELPERS --------------------------------------------------
def binomial(name):
    return " ".join(name.split()[:2])


def read_csv(path, **kwargs):
    return pd.read_csv(path, dtype=str, keep_default_na=False, **kwargs)


def load_downloads(codes):
    """Each state's species rows, with families filled in from the genus where GBIF left them blank."""
    lists = {}
    for code in codes:
        path = os.path.join(GBIF_DIR, f"species_{code}.csv")
        if not os.path.exists(path):
            raise SystemExit(f"No {path}: run gbif_species.py fetch first")
        df = read_csv(path, sep="\t")
        df["n"] = df.numberOfOccurrences.astype(int)
        lists[code] = df
    rows = pd.concat(lists.values())
    family_of = rows[rows.family != ""].groupby("genus").family.first().to_dict()
    for df in lists.values():
        df["family"] = [f or family_of.get(g, "") for f, g in zip(df.family, df.genus)]
    return lists, rows


def our_names(classes, rows):
    """GBIF name -> our class_key: our own names, GBIF's renames of them, and gbif_synonyms.csv."""
    ours = {r.scientific_name: r.class_key for r in classes.itertuples() if r.rank == "Species"}
    names = dict(ours)
    syn = rows[(rows.taxonRank == "SPECIES") & rows.taxonomicStatus.str.contains("SYNONYM") & (rows.species != "")]
    renamed = {}
    for old, new in zip(syn.scientificName.map(binomial), syn.species):
        if old in ours and new != old and new not in ours:
            renamed[new] = ours[old]
    names.update(renamed)
    manual = read_csv(SYNONYMS_CSV)
    unknown = set(manual.class_key) - set(classes.class_key)
    if unknown:
        raise SystemExit(f"{SYNONYMS_CSV}: no such class_key {', '.join(sorted(unknown))}")
    names.update(dict(zip(manual.gbif_name, manual.class_key)))
    return names, renamed, manual


def bordering(codes):
    """State code -> codes of the states sharing a border with it, from the Census outlines."""
    paths = sorted(glob.glob(os.path.join(HERE, "geo", "cb_*_us_state_500k.zip")))
    if not paths:
        raise SystemExit("No Census outlines in geo/: see coastal_regions.py")
    states = gpd.read_file(f"zip://{paths[-1]}").set_index("STUSPS")
    states = states[states.index.isin(codes)].to_crs(5070)  # US equal-area, in metres
    grown = states.geometry.buffer(BORDER_SLACK_M)
    return {
        code: {other for other in states.index if other != code and grown[code].intersects(states.geometry[other])}
        for code in states.index
    }


def out_of_scope(classes, rows):
    """Our shellfish classes that aren't crustaceans or cephalopods (bivalves, snails, abalone)."""
    group_of = {name: group["class"] for name, group in KNOWN_GROUPS.items()}
    for column in ("order", "family", "genus", "species"):
        group_of.update(rows[rows[column] != ""].groupby(column)["class"].first().to_dict())
    dropped = set()
    for r in classes[classes.kind == "shellfish"].itertuples():
        name = r.scientific_name
        found = group_of.get(name) or group_of.get(name.split()[0])
        if found not in SHELLFISH:
            dropped.add(r.class_key)
    return dropped


def class_table(rag, groups, dropped, new, tiers, regions, lineage, common_names):
    """classes.csv: our classes (minus the out-of-scope ones) and the new species (GBIF name -> pool
    entry), with the states each is home and nearby in."""
    state_name = {code: region["name"] for code, region in regions.items()}
    home, nearby = {}, {}
    for code, tier in tiers.items():
        for key in tier["home"]:
            home.setdefault(key, set()).add(state_name[code])
        for key in tier["nearby"]:
            nearby.setdefault(key, set()).add(state_name[code])

    # The RAG groups each new species belongs to
    member_of = {}
    for group in groups.itertuples():
        families = KNOWN_GROUPS.get(group.scientific_name, {}).get("families", [])
        for name in new:
            taxa = lineage.get(name, {})
            if taxa.get(group.rank.lower()) == group.scientific_name or taxa.get("family") in families:
                member_of.setdefault(name, []).append(group)
    folded = {g.class_key for members in member_of.values() for g in members if g.is_class == "yes"}

    used = set(rag.class_key)

    def new_key(name, common):
        for text in (common, name):
            # Apostrophes dropped, as the RAG's species keys do: "Poey's anchovy" -> poeys_anchovy
            key = re.sub(r"[^a-z0-9]+", "_", re.sub(r"['’‘]", "", text.lower())).strip("_")
            if key and key not in used:
                used.add(key)
                return key
        raise SystemExit(f"No free class_key for {name}")

    def joined(values):
        return "|".join(sorted(values))

    rows = []
    for r in rag[~rag.class_key.isin(dropped | folded | {"non_fish"})].to_dict("records"):
        mine = home.get(r["class_key"], set())
        rows.append(
            {
                **r,
                "source": "rag",
                "home_states": joined(mine),
                "nearby_states": joined(nearby.get(r["class_key"], set()) - mine),
            }
        )
    for name in sorted(new):
        mine = member_of.get(name, [])
        inherited = [g.class_key for g in mine if g.class_key in folded]
        here = home.get(name, set()).union(*(home.get(k, set()) for k in inherited))
        near = nearby.get(name, set()).union(*(nearby.get(k, set()) for k in inherited)) - here
        common = common_names.get(name) or ""
        rows.append(
            {
                "class_key": new_key(name, common),
                "common_name": common.lower(),
                "scientific_name": name,
                "rank": "Species",
                "kind": new[name]["kind"],
                "description": name,
                "rag_keys": "|".join(g.class_key for g in mine),
                "states": joined(set().union(*(split(g.states) for g in mine))),
                "source": "gbif",
                "home_states": joined(here),
                "nearby_states": joined(near),
            }
        )
    non_fish = rag[rag.class_key == "non_fish"].iloc[0].to_dict()
    rows.append({**non_fish, "source": "", "home_states": joined(state_name.values()), "nearby_states": ""})
    table = pd.DataFrame(rows, columns=list(rag.columns) + ["source", "home_states", "nearby_states"])
    return table, folded


# -- MAIN --------------------------------------------------
def main():
    if not os.path.exists(RAG_CLASSES_CSV):
        raise SystemExit(f"No {RAG_CLASSES_CSV}: run build_classes.py first")
    rag = read_csv(RAG_CLASSES_CSV)
    groups = read_csv(RAG_GROUPS_CSV)
    classes = rag[rag.class_key != "non_fish"]
    with open(STATE_WATERS_JSON, encoding="utf-8") as f:
        regions = json.load(f)
    if not os.path.exists(FEDERAL_WATERS_JSON):
        raise SystemExit(f"No {FEDERAL_WATERS_JSON}: run jurisdictions.py first")
    with open(FEDERAL_WATERS_JSON, encoding="utf-8") as f:
        federal_regions = json.load(f)
    regions = {**regions, **federal_regions}
    families = read_csv(FAMILIES_CSV)
    bait_families = set(families.family[families.rule.isin(["bait", "any_size"])])
    shellfish = families[families.rule == "shellfish"].set_index("family")
    genera_only = {f: set(g.split("|")) for f, g in shellfish.genera.items() if g}
    inland_shellfish = set(shellfish.index[shellfish.inland == "yes"])

    fb = pd.read_parquet(
        FISHBASE,
        columns=["Genus", "Species", "FBname", "Length", "UsedasBait", "Fresh", "Brack", "Saltwater", "DemersPelag"],
    )
    fb["name"] = fb.Genus + " " + fb.Species
    deep_sea = set(fb.name[fb.DemersPelag.isin(DROPPED_ZONES)])
    common_names = {name: common for name, common in zip(fb.name, fb.FBname) if isinstance(common, str)}
    length = dict(zip(fb.name, fb.Length))
    bait = set(fb.name[fb.UsedasBait.isin(["usually", "occasionally"])])
    inland_fish = set(fb.name[fb.Fresh == 1])
    marine_fish = set(fb.name[(fb.Saltwater == 1) | (fb.Brack == 1)])
    in_fishbase = set(fb.name)

    lists, rows = load_downloads(regions)
    names, renamed, manual = our_names(classes, rows)
    sci_name = dict(zip(classes.class_key, classes.scientific_name))
    dropped = out_of_scope(classes, rows)
    our_families = set(rows.family[rows.species.map(names).notna() & (rows.family != "")])
    print(f"{len(classes)} classes; {len(dropped)} out of scope (bivalves, snails): {', '.join(sorted(dropped))}")
    print(
        f"{len(renamed)} GBIF renames merged into our classes: "
        + "; ".join(f"{new} -> {key}" for new, key in sorted(renamed.items()))
    )
    print(
        f"{len(manual)} merges from {os.path.basename(SYNONYMS_CSV)}: "
        + "; ".join(f"{n} -> {k}" for n, k in zip(manual.gbif_name, manual.class_key))
    )
    print(f"{len(our_families)} families with a class of ours\n")

    aliases = {}
    for name, class_key in names.items():
        aliases.setdefault(class_key, set()).add(name)

    def lookup(table, name):
        """FishBase value for a name, trying every name its class goes by (FishBase may use the old
        name or the new one: Limanda ferruginea is Myzopsetta ferruginea there)."""
        for candidate in [name, *sorted(aliases.get(names.get(name), set()) - {name})]:
            value = table.get(candidate) if isinstance(table, dict) else candidate in table
            if value not in (None, False):
                return value
        return None if isinstance(table, dict) else False

    def habitat_ok(name, kind, family, code):
        """The habitat check: fresh water only in states with no sea coast, salt or brackish water only
        in federal waters, anything in coastal states. No FishBase entry passes."""
        if code in federal_regions:
            if kind == "fish":
                return bool(lookup(marine_fish, name)) or not lookup(in_fishbase, name)
            return family not in FRESHWATER_ONLY_SHELLFISH
        if seas[code]:
            return True
        if kind == "fish":
            return bool(lookup(inland_fish, name)) or not lookup(in_fishbase, name)
        return family in inland_shellfish

    def fits(entry, code):
        """Whether a species from another pool can live in this jurisdiction (the habitat check)."""
        return habitat_ok(entry["name"], entry["kind"], entry["family"], code)

    family_of_species = rows[rows.species != ""].groupby("species").family.first().to_dict()
    family_of_genus = rows[rows.genus != ""].groupby("genus").family.first().to_dict()
    pools, seas, summary = {}, {}, []
    for code, region in regions.items():
        df = lists[code]
        sp = (
            df[df.species != ""]
            .groupby("species")
            .agg(n=("n", "sum"), family=("family", "first"), cls=("class", "first"), genus=("genus", "first"))
        )
        cutoff = min(COMMON_RECORDS, int(np.percentile(sp.n, COMMON_PERCENTILE)))
        common = sp.n >= cutoff
        fish = sp.cls.isin(FISH)
        lengths = pd.Series([lookup(length, s) for s in sp.index], index=sp.index, dtype=float)
        big = lengths.isna() | (lengths >= MIN_LENGTH_CM)
        shell = sp.cls.isin(SHELLFISH) & sp.family.isin(shellfish.index)
        shell &= np.array([g in genera_only.get(f, {g}) for f, g in zip(sp.family, sp.genus)])
        rules = {
            "B": fish & big & ((sp.family.isin(our_families) & (sp.n >= MIN_FAMILY_RECORDS)) | common),
            "C": fish & sp.family.isin(bait_families) & common,
            "C2": fish & np.array([bool(lookup(bait, s)) for s in sp.index]),
            "D": shell & common,
        }
        hybrid = sp.index.str.contains("×")
        deep = np.array([bool(lookup(deep_sea, s)) for s in sp.index])
        rules = {rule: passed & ~hybrid & ~deep for rule, passed in rules.items()}
        sea = seas[code] = bool(region["waters"]) and code not in NO_SEA
        if not sea or code in federal_regions:
            habitat = pd.Series(
                [habitat_ok(s, "fish" if fish[s] else "shellfish", sp.family[s], code) for s in sp.index],
                index=sp.index,
                dtype=bool,
            )
            passed = np.logical_or.reduce([v.to_numpy() for v in rules.values()])
            strays = sorted(sp.index[passed & ~habitat.to_numpy()], key=lambda s: -sp.n[s])
            rules = {k: v & habitat for k, v in rules.items()}
        else:
            strays = []

        pool = {}
        for r in classes.itertuples():
            if r.class_key not in dropped and region["name"] in r.states.split("|"):
                family = family_of_species.get(r.scientific_name) or family_of_genus.get(
                    r.scientific_name.split()[0], ""
                )
                pool[r.class_key] = {
                    "name": r.scientific_name,
                    "class_key": r.class_key,
                    "kind": r.kind,
                    "family": family,
                    "rules": ["A"],
                    "records": 0,
                }
        for rule, passed in rules.items():
            for s in sp.index[passed]:
                key = names.get(s)
                if key in dropped:
                    continue
                entry = pool.setdefault(
                    key or s,
                    {
                        "name": s,
                        "class_key": key or "",
                        "kind": "fish" if fish[s] else "shellfish",
                        "family": sp.family[s],
                        "rules": [],
                        "records": 0,
                    },
                )
                entry["rules"].append(rule)
        for entry in pool.values():
            gbif_names = [s for s in sp.index if s == entry["name"] or names.get(s) == entry["class_key"] != ""]
            entry["records"] = int(sp.n[gbif_names].sum())
        pools[code] = sorted(pool.values(), key=lambda e: -e["records"])
        counts = {rule: sum(rule in e["rules"] for e in pool.values()) for rule in ["A", "B", "C", "C2", "D"]}
        summary.append(
            {
                "state": code,
                "sea": "yes" if sea else "no",
                "common at": cutoff,
                **counts,
                "pool": len(pool),
                "ours": sum(bool(e["class_key"]) for e in pool.values()),
                "new": sum(not e["class_key"] for e in pool.values()),
                "strays dropped": len(strays),
            }
        )
        if strays:
            print(
                f"{code} strays dropped ({len(strays)}): {', '.join(strays[:12])}{' ...' if len(strays) > 12 else ''}"
            )

    # Tiers. A class is known by its class_key, a new species by its GBIF name
    def key(entry):
        return entry["class_key"] or entry["name"]

    listed = load_regions()
    code_of = {region["name"]: code for code, region in regions.items()}
    borders = bordering(regions)
    tiers = {}
    for code, region, row in zip(regions, regions.values(), summary):
        mine = listed.get(region["name"], {"home": [region["name"]], "nearby": []})
        federal = set(mine["home"][1:])
        neighbours = borders.get(code, set()) | {code_of[name] for name in mine["nearby"]}
        if code in federal_regions:
            # The coastal states and the federal regions it touches (jurisdictions.py)
            neighbours = set(region["states"]) | set(region["federal_neighbours"])
        else:
            # The federal waters off its coast
            neighbours |= {fed for fed, r in federal_regions.items() if code in r["states"]}
        if code in HOME_WITH:
            # Its neighbours are home, so nearby is their neighbours (DC: Delaware, Pennsylvania ...)
            neighbours = set().union(*(borders[other] for other in HOME_WITH[code])) - {code, *HOME_WITH[code]}
        neighbours = sorted(neighbours)
        home = {key(e) for e in pools[code]}
        home |= {
            r.class_key for r in classes.itertuples() if r.class_key not in dropped and set(split(r.states)) & federal
        }
        for other in HOME_WITH.get(code, []):
            home |= {key(e) for e in pools[other] if fits(e, code)}
        nearby = {key(e) for other in neighbours for e in pools[other] if fits(e, code)} - home
        tiers[code] = {"neighbours": neighbours, "home": sorted(home), "nearby": sorted(nearby)}
        row.update({"home": len(home), "nearby": len(nearby), "neighbours": " ".join(neighbours)})

    print("\n" + pd.DataFrame(summary).to_string(index=False))
    new = {e["name"]: e["kind"] for pool in pools.values() for e in pool if not e["class_key"]}
    our_genera = {sci_name[k].split()[0] for k in classes.class_key if k not in dropped}
    # Shellfish aren't in FishBase at all, so only fish can be flagged this way
    review = sorted(
        s for s, kind in new.items() if kind == "fish" and s.split()[0] in our_genera and not lookup(in_fishbase, s)
    )
    print(f"\n{len(new)} new species across all states, plus {len(classes) - len(dropped)} classes of ours")
    print(
        f"New fish in one of our genera with no FishBase entry ({len(review)}); a rename belongs in "
        f"{os.path.basename(SYNONYMS_CSV)}:\n  " + ", ".join(review)
    )

    with open(POOLS_JSON, "w", encoding="utf-8") as f:
        json.dump({"out_of_scope": sorted(dropped), "pools": pools, "tiers": tiers}, f, indent=1)
    print(f"\nWrote {POOLS_JSON}")

    first = rows[rows.species != ""].groupby("species")[["genus", "family", "order"]].first()
    lineage = {
        s: {"genus": g, "family": f or family_of_genus.get(g, ""), "order": o} for s, g, f, o in first.itertuples()
    }
    new_entries = {}
    for pool in pools.values():
        for e in pool:
            if not e["class_key"]:
                new_entries.setdefault(e["name"], e)
    table, folded = class_table(rag, groups, dropped, new_entries, tiers, regions, lineage, common_names)
    table.to_csv(CLASSES_CSV, index=False)
    gbif = table[table.source == "gbif"]
    print(
        f"Wrote {CLASSES_CSV}: {len(table)} classes ({(table.source == 'rag').sum()} from the RAG, "
        f"{len(gbif)} from GBIF, non_fish)"
    )
    print(f"  group classes folded into their new species: {', '.join(sorted(folded)) or 'none'}")
    print(
        f"  new species with a FishBase common name: {(gbif.common_name != '').sum()}; "
        f"with RAG keys (in a regulated group): {(gbif.rag_keys != '').sum()}"
    )
    no_home = table[(table.home_states == "") & (table.class_key != "non_fish")]
    if not no_home.empty:
        print(
            f"  classes home nowhere ({len(no_home)}, always nearby or elsewhere): "
            f"{', '.join(no_home.class_key[:30])}{' ...' if len(no_home) > 30 else ''}"
        )


if __name__ == "__main__":
    main()
