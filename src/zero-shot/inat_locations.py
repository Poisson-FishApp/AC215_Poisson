#!/usr/bin/env python
"""Where each iNaturalist test photo was taken, so evaluate.py can weigh it by its real state.

image-preprocessing kept each photo's observation (manifest.csv's group_id, "obs<id>") but not its
location. Two steps:

    fetch    ask the iNaturalist API for the coordinates of each test photo's observation (200 per
             request, one request a second: ~100 requests for the 20,365 test observations). No login. Answers are kept in
             <data>/inat_observations.jsonl, so a stopped run picks up where it left off.
    assign   give each observation its jurisdiction (no requests), with locate.py, as the app will: a
             state (land, state waters or its part of the Great Lakes), a federal region (FED waters,
             with the nearest state) or none (outside the US). Writes <data>/observation_locations.csv.

Only coordinates and their accuracy are kept, not observers or place names. Coordinates hidden by the
observer (geoprivacy "private") are missing; "obscured" ones (threatened species, or the observer's
choice) are moved up to ~20 km, which rarely changes the state.

Usage:
    uv run python inat_locations.py fetch [--data data/combined_latest_test]
    uv run python inat_locations.py assign [--data data/combined_latest_test]
"""

# -- IMPORTS ----------------------------------------------
import argparse
import json
import os
import sys
import time

import pandas as pd
import requests

# The jurisdiction lookup lives in location-service (see jurisdictions.py)
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "location-service"))
from locate import Locator  # noqa: E402

# -- CONFIG -----------------------------------------------
HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DATA = os.path.join(HERE, "data", "combined_latest_test")
API = "https://api.inaturalist.org/v1/observations"
HEADERS = {"User-Agent": "Poisson fish-ID class project (test photo locations)"}
PER_REQUEST = 200  # the API's page size limit
REQUEST_INTERVAL = 1.0  # seconds: iNaturalist asks for about one request a second
BUSY_RETRIES = 3  # only 429 (too many requests) and 5xx are retried
BUSY_WAIT = 60
US_PLACE_ID = 1  # iNaturalist's place for the United States
JURISDICTIONS = os.path.join(HERE, "geo", "jurisdictions.geojson")
KEEP = [
    "id",
    "latitude",
    "longitude",
    "obscured",
    "geoprivacy",
    "taxon_geoprivacy",
    "positional_accuracy",
    "observed_on",
    "us_place",
]


# -- HELPERS --------------------------------------------------
def observation_ids(data, split):
    """The split's iNaturalist observations. manifest.csv lists every split of the combined dataset,
    though only one split's images are downloaded."""
    manifest = pd.read_csv(os.path.join(data, "manifest.csv"), dtype=str)
    inat = manifest[
        (manifest.dataset == "inaturalist") & (manifest.split == split) & manifest.group_id.str.match(r"^obs\d+$")
    ]
    return sorted({int(g[3:]) for g in inat.group_id})


def keep(obs):
    """The fields we keep from one API answer."""
    lat = lon = None
    if obs.get("location"):
        lat, lon = (float(v) for v in obs["location"].split(","))
    return {
        "id": obs["id"],
        "latitude": lat,
        "longitude": lon,
        "obscured": obs.get("obscured"),
        "geoprivacy": obs.get("geoprivacy"),
        "taxon_geoprivacy": obs.get("taxon_geoprivacy"),
        "positional_accuracy": obs.get("positional_accuracy"),
        "observed_on": obs.get("observed_on"),
        "us_place": US_PLACE_ID in (obs.get("place_ids") or []),
    }


def get(session, ids):
    for attempt in range(BUSY_RETRIES + 1):
        response = session.get(
            API, params={"id": ",".join(map(str, ids)), "per_page": PER_REQUEST}, headers=HEADERS, timeout=120
        )
        busy = response.status_code == 429 or response.status_code >= 500
        if not busy or attempt == BUSY_RETRIES:
            response.raise_for_status()  # any other error stops the run
            return response.json()["results"]
        wait = int(response.headers.get("Retry-After", BUSY_WAIT))
        print(f"  iNaturalist answered {response.status_code}; waiting {wait} s")
        time.sleep(wait)


# -- COMMANDS --------------------------------------------------
def fetch(data, split):
    out = os.path.join(data, "inat_observations.jsonl")
    done = set()
    if os.path.exists(out):
        with open(out, encoding="utf-8") as f:
            done = {json.loads(line)["id"] for line in f}
    ids = observation_ids(data, split)
    done &= set(ids)
    todo = [i for i in ids if i not in done]
    print(
        f"{len(ids)} observations; {len(done)} already fetched; {len(todo)} to fetch "
        f"({-(-len(todo) // PER_REQUEST)} requests)"
    )
    session = requests.Session()
    with open(out, "a", encoding="utf-8") as f:
        for start in range(0, len(todo), PER_REQUEST):
            batch = todo[start : start + PER_REQUEST]
            results = get(session, batch)
            found = {obs["id"] for obs in results}
            for obs in results:
                f.write(json.dumps(keep(obs)) + "\n")
            # Deleted observations come back as nothing: record them so they aren't asked for again
            for missing in set(batch) - found:
                f.write(json.dumps({"id": missing, "deleted": True}) + "\n")
            f.flush()
            print(f"  {start + len(batch)}/{len(todo)}")
            time.sleep(REQUEST_INTERVAL)
    print(f"Saved {out}")


def assign(data, split):
    path = os.path.join(data, "inat_observations.jsonl")
    if not os.path.exists(path):
        raise SystemExit(f"No {path}: run fetch first")
    with open(path, encoding="utf-8") as f:
        obs = pd.DataFrame([json.loads(line) for line in f]).drop_duplicates("id", keep="last")
    wanted = set(observation_ids(data, split))
    missing = len(wanted - set(obs.id))
    if missing:
        print(f"Warning: {missing} {split} observations not fetched yet (run fetch again)")
    obs = obs[obs.id.isin(wanted)]
    obs = obs[obs.get("deleted", pd.Series(False, index=obs.index)).fillna(False).ne(True)]

    if not os.path.exists(JURISDICTIONS):
        raise SystemExit(f"No {JURISDICTIONS}: run jurisdictions.py first")
    locator = Locator(JURISDICTIONS)
    found = {
        i: locator.locate(lat, lon)
        for i, lat, lon in zip(obs.id, obs.latitude, obs.longitude)
        if pd.notna(lat) and pd.notna(lon)
    }
    # "state" is the jurisdiction the photo is weighed by: a state, a federal region, or none
    obs["state"] = [found[i]["jurisdiction"] if i in found and found[i]["kind"] != "none" else "" for i in obs.id]
    obs["matched_by"] = [found[i]["kind"] if i in found else "no coordinates" for i in obs.id]
    obs["nearest_state"] = [(found[i]["nearest_state"] or "") if i in found else "" for i in obs.id]
    out = os.path.join(data, "observation_locations.csv")
    obs.rename(columns={"id": "obs_id"}).reindex(
        columns=["obs_id", *KEEP[1:], "state", "matched_by", "nearest_state"]
    ).to_csv(out, index=False)

    print(f"{len(obs)} observations: " + ", ".join(f"{k} {v}" for k, v in obs.matched_by.value_counts().items()))
    print(f"obscured coordinates: {int(obs.obscured.fillna(False).astype(bool).sum())}")
    print(
        "Most photographed: "
        + ", ".join(f"{k} {v}" for k, v in obs[obs.state != ""].state.value_counts().head(12).items())
    )
    print(
        "Federal waters: "
        + ", ".join(f"{k} {v}" for k, v in obs[obs.matched_by == "federal"].state.value_counts().items())
    )
    print(f"Wrote {out}")


# -- MAIN --------------------------------------------------
def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["fetch", "assign"])
    parser.add_argument("--data", default=DEFAULT_DATA, help="test split folder with manifest.csv")
    parser.add_argument("--split", default="test", help="whose observations to fetch (default test)")
    args = parser.parse_args()
    fetch(args.data, args.split) if args.command == "fetch" else assign(args.data, args.split)


if __name__ == "__main__":
    main()
