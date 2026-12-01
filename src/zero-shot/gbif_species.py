#!/usr/bin/env python
"""Species recorded in each state, with record counts, from GBIF species-list downloads.

One download per state lists every fish and shellfish species recorded there since 2000 (GBIF
taxon keys, names, family and genus, number of records), so no per-species lookups are needed.
A state's area is its GADM boundary or its waters from coastal_regions.py (geo/state_waters.json):
offshore records have no state (Florida: 47 mahi-mahi records inside the boundary, 1,772 just off it).
Inland states use the boundary alone. A federal region (FED-GULF, ...; geo/federal_waters.json from
jurisdictions.py) is its federal waters alone.

Downloads need a GBIF account: ../secrets/gbif.txt holds the username on the first line and the
password on the second (or set GBIF_CREDENTIALS_FILE). Searches need nothing. Every answer is kept
in gbif/, so nothing is requested twice. GBIF limits how many downloads one user runs at once, so
`request` starts at most --max-running and the rest wait for the next `request`.

Usage:
    uv run python gbif_species.py request all                 # show what would be requested
    uv run python gbif_species.py request all --submit        # start up to 3 downloads; repeat for more
    uv run python gbif_species.py status                      # are they ready?
    uv run python gbif_species.py fetch                       # save gbif/species_<STATE>.csv
    uv run python gbif_species.py run                         # all of the above until every state is saved
"""

# -- IMPORTS ----------------------------------------------
import argparse
import hashlib
import io
import json
import os
import time
import zipfile

import requests

# -- CONFIG -----------------------------------------------
HERE = os.path.dirname(os.path.abspath(__file__))
API = "https://api.gbif.org/v1"
CREDENTIALS_FILE = os.environ.get("GBIF_CREDENTIALS_FILE", os.path.join(HERE, "..", "..", "..", "secrets", "gbif.txt"))
OUT_DIR = os.path.join(HERE, "gbif")
TAXA_JSON = os.path.join(OUT_DIR, "taxa.json")
DOWNLOADS_JSON = os.path.join(OUT_DIR, "downloads.json")
HEADERS = {"User-Agent": "Poisson fish-ID class project"}

CHORDATA = 44
# Ray-finned fish have no class in GBIF (their orders sit under Chordata); these fish groups do
FISH_CLASSES = ["Elasmobranchii", "Holocephali", "Petromyzonti", "Myxini"]
# Shellfish groups, found through a well-known species of each (filtered to harvested families later)
SHELLFISH = {"Callinectes sapidus": "order", "Crassostrea virginica": "class", "Octopus vulgaris": "class"}

# Each state's GADM ID and waters (WKT, or null inland), from coastal_regions.py
STATE_WATERS_JSON = os.path.join(HERE, "geo", "state_waters.json")
# Each federal region's waters (no GADM ID), from jurisdictions.py
FEDERAL_WATERS_JSON = os.path.join(HERE, "geo", "federal_waters.json")
# Fossils (ammonites in Colorado, extinct sharks in Florida) and aquarium animals (sharks in Las
# Vegas) are recorded where they are kept, not where they live. Museum specimens stay: state fish
# surveys are mostly preserved specimens (gbif_pools.py drops the few stored far inland)
SKIPPED_RECORDS = ["FOSSIL_SPECIMEN", "LIVING_SPECIMEN"]
FINISHED = {"SUCCEEDED", "FAILED", "KILLED", "CANCELLED", "FILE_ERASED"}
DEFAULT_MAX_RUNNING = 3
DEFAULT_WAIT_MINUTES = 5


# -- HELPERS --------------------------------------------------
def load_json(path, default):
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    return default


def save_json(path, data):
    os.makedirs(OUT_DIR, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1)


def get(path, **params):
    response = requests.get(API + path, params=params, headers=HEADERS, timeout=60)
    response.raise_for_status()  # stop on any error, no retries
    return response.json()


def taxon_keys():
    """The fish orders, fish classes and shellfish groups, looked up once and kept in gbif/taxa.json."""
    taxa = load_json(TAXA_JSON, None)
    if taxa:
        return taxa
    children = get(f"/species/{CHORDATA}/children", limit=1000)["results"]
    taxa = [
        {"key": c["key"], "name": c["canonicalName"], "rank": c["rank"]}
        for c in children
        if (c.get("rank") == "ORDER" and c.get("taxonomicStatus") == "ACCEPTED")
        or (c.get("rank") == "CLASS" and c["canonicalName"] in FISH_CLASSES)
    ]
    for species, rank in SHELLFISH.items():
        match = get("/species/match", name=species)
        if match.get("matchType") != "EXACT":
            raise SystemExit(f"{species}: no exact match in GBIF")
        taxa.append({"key": match[f"{rank}Key"], "name": match[rank], "rank": rank.upper()})
    save_json(TAXA_JSON, taxa)
    print(f"Looked up {len(taxa)} groups ({len(taxa) - 3} fish, 3 shellfish); saved to {TAXA_JSON}")
    return taxa


def regions():
    """The states (state_waters.json) and the federal regions (federal_waters.json, from jurisdictions.py)."""
    if not os.path.exists(STATE_WATERS_JSON):
        raise SystemExit(f"No {STATE_WATERS_JSON}: run coastal_regions.py first")
    if not os.path.exists(FEDERAL_WATERS_JSON):
        raise SystemExit(f"No {FEDERAL_WATERS_JSON}: run jurisdictions.py first")
    return {**load_json(STATE_WATERS_JSON, {}), **load_json(FEDERAL_WATERS_JSON, {})}


def predicate(region, taxa):
    if region["gadm"]:
        place = {"type": "equals", "key": "GADM_GID", "value": region["gadm"]}
        if region["waters"]:
            place = {"type": "or", "predicates": [place, {"type": "within", "geometry": region["waters"]}]}
    else:  # a federal region: its waters only
        place = {"type": "within", "geometry": region["waters"]}
    return {
        "type": "and",
        "predicates": [
            {"type": "in", "key": "TAXON_KEY", "values": [str(t["key"]) for t in taxa]},
            place,
            {"type": "equals", "key": "HAS_COORDINATE", "value": "true"},
            {"type": "equals", "key": "HAS_GEOSPATIAL_ISSUE", "value": "false"},
            {"type": "greaterThanOrEquals", "key": "YEAR", "value": "2000"},
            {"type": "equals", "key": "OCCURRENCE_STATUS", "value": "PRESENT"},
            {"type": "not", "predicate": {"type": "in", "key": "BASIS_OF_RECORD", "values": SKIPPED_RECORDS}},
        ],
    }


def credentials():
    with open(CREDENTIALS_FILE, encoding="utf-8") as f:
        lines = [line.strip() for line in f if line.strip()]
    if len(lines) != 2:
        raise SystemExit(f"{CREDENTIALS_FILE} should hold two lines: username, then password")
    return lines[0], lines[1]


# -- COMMANDS --------------------------------------------------
def running(downloads):
    """Codes of downloads GBIF is still preparing (their status is checked again)."""
    busy = []
    for code, download in downloads.items():
        if download.get("status") in FINISHED:
            continue
        info = get(f"/occurrence/download/{download['key']}")
        download.update(
            {
                "status": info["status"],
                "doi": info.get("doi"),
                "link": info.get("downloadLink"),
                "records": info.get("totalRecords"),
            }
        )
        if info["status"] not in FINISHED:
            busy.append(code)
    save_json(DOWNLOADS_JSON, downloads)
    return busy


def predicate_md5(query):
    return hashlib.md5(json.dumps(query, sort_keys=True).encode()).hexdigest()


def request(codes, submit, max_running, quiet=False):
    taxa = taxon_keys()
    all_regions = regions()
    downloads = load_json(DOWNLOADS_JSON, {})
    user = credentials()[0] if submit else None
    busy = running(downloads) if submit else []
    waiting = []
    for code in codes:
        region = all_regions[code]
        query = predicate(region, taxa)
        digest = predicate_md5(query)
        if downloads.get(code, {}).get("predicate_md5") == digest:
            if not quiet:
                print(f"{code}: already requested ({downloads[code]['key']}); nothing sent")
            continue
        area = (
            "its federal waters"
            if not region["gadm"]
            else "its boundary or its waters"
            if region["waters"]
            else "its boundary (no waters)"
        )
        print(
            f"{code} ({region['name']}): {len(taxa)} groups, GADM {region['gadm'] or '-'}: {area}, "
            f"records with checked coordinates from 2000 on, no fossils or aquarium animals"
        )
        if not submit:
            continue
        if len(busy) >= max_running:
            waiting.append(code)
            continue
        body = {"creator": user, "sendNotification": False, "format": "SPECIES_LIST", "predicate": query}
        response = requests.post(
            f"{API}/occurrence/download/request", json=body, auth=credentials(), headers=HEADERS, timeout=60
        )
        if not response.ok:
            raise SystemExit(f"{code}: {response.status_code} {response.text[:300]}")
        # A new request replaces the state's earlier one (and, once fetched, its file)
        downloads[code] = {
            "key": response.text.strip(),
            "predicate_md5": digest,
            "requested": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        save_json(DOWNLOADS_JSON, downloads)
        busy.append(code)
        print(f"  requested: download {downloads[code]['key']}")
    if not submit:
        print("\nNothing sent. Add --submit to start these downloads.")
    elif waiting:
        print(
            f"\n{len(busy)} downloads running (limit {max_running}); still to request ({len(waiting)}): "
            f"{' '.join(waiting)}. Run the same command again once some have finished."
        )


def status():
    downloads = load_json(DOWNLOADS_JSON, {})
    running(downloads)
    for code, download in sorted(downloads.items()):
        print(
            f"{code}: {download.get('status')}  species rows {download.get('records')}  doi {download.get('doi')}"
            f"{'  (saved)' if download.get('fetched') else ''}"
        )
    print(
        f"\n{sum(d.get('status') == 'SUCCEEDED' for d in downloads.values())} of {len(downloads)} ready; "
        f"{sum(bool(d.get('fetched')) for d in downloads.values())} saved"
    )


def fetch():
    downloads = load_json(DOWNLOADS_JSON, {})
    for code, download in sorted(downloads.items()):
        out = os.path.join(OUT_DIR, f"species_{code}.csv")
        # Saved already from this same download (a new request clears "fetched")
        if download.get("fetched") == download["key"] and os.path.exists(out):
            continue
        if download.get("status") != "SUCCEEDED":
            print(f"{code}: not ready (run status first)")
            continue
        response = requests.get(download["link"], headers=HEADERS, timeout=300)
        response.raise_for_status()
        with zipfile.ZipFile(io.BytesIO(response.content)) as z:
            name = next(n for n in z.namelist() if n.endswith(".csv"))
            with open(out, "wb") as f:
                f.write(z.read(name))
        download["fetched"] = download["key"]
        save_json(DOWNLOADS_JSON, downloads)
        print(f"{code}: saved {out}")


def run(max_running, wait_minutes):
    """request, fetch and wait, over and over, until every state is saved (for leaving overnight).
    Stops at the first failed download or error: run it again after looking, and it picks up where
    it left off."""
    taxa, all_regions = taxon_keys(), regions()
    while True:
        print(f"\n== {time.strftime('%Y-%m-%d %H:%M:%S')}")
        request(list(all_regions), True, max_running, quiet=True)
        fetch()
        downloads = load_json(DOWNLOADS_JSON, {})
        current = {code: downloads.get(code, {}) for code in all_regions}
        current = {
            code: d
            for code, d in current.items()
            if d.get("predicate_md5") == predicate_md5(predicate(all_regions[code], taxa))
        }
        failed = [code for code, d in current.items() if d.get("status") in FINISHED - {"SUCCEEDED"}]
        if failed:
            raise SystemExit(f"Download failed for {' '.join(failed)}: see `status`. Nothing more requested.")
        left = [
            code
            for code in all_regions
            if current.get(code, {}).get("fetched") != current.get(code, {}).get("key") or code not in current
        ]
        if not left:
            print(f"All {len(all_regions)} states saved.")
            return
        print(f"{len(all_regions) - len(left)} of {len(all_regions)} saved; next check in {wait_minutes} minutes")
        time.sleep(wait_minutes * 60)


# -- MAIN --------------------------------------------------
def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["request", "status", "fetch", "run"])
    parser.add_argument("states", nargs="*", help="state codes for request (AL AK ...), or all")
    parser.add_argument("--submit", action="store_true", help="actually start the downloads")
    parser.add_argument("--max-running", type=int, default=DEFAULT_MAX_RUNNING)
    parser.add_argument("--wait-minutes", type=int, default=DEFAULT_WAIT_MINUTES, help="between checks, for run")
    args = parser.parse_args()
    if args.command == "run":
        run(args.max_running, args.wait_minutes)
        return
    if args.command == "request":
        known = regions()
        codes = list(known) if args.states == ["all"] else args.states
        unknown = [code for code in codes if code not in known]
        if unknown or not codes:
            parser.error(f"state codes from: {' '.join(known)}, or all")
        request(codes, args.submit, args.max_running)
    elif args.command == "status":
        status()
    else:
        fetch()


if __name__ == "__main__":
    main()
