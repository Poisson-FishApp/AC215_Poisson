#!/usr/bin/env python
"""FishDatabase.com API client, for building classes from where species live.

Every response is cached in fishdatabase/cache/ (one JSON file per request), so a request is only
ever sent once. --max-calls caps the requests sent in one run (cached answers are free); the run
stops before going over. The key is read from ../secrets/fish-database.txt (or FDB_KEY_FILE) and
never printed.

Usage:
    uv run python fishdatabase.py info                      # plan, limits, usage (1 call)
    uv run python fishdatabase.py species                   # every species, 100 per page
    uv run python fishdatabase.py state LA FL PA            # species present in each state
    uv run python fishdatabase.py photos 512 --per-page 5   # angler photos of a species
    add --max-calls N (default 20)
"""

# -- IMPORTS ----------------------------------------------
import argparse
import hashlib
import json
import os
import time

import requests

# -- CONFIG -----------------------------------------------
HERE = os.path.dirname(os.path.abspath(__file__))
BASE_URL = "https://www.fishdatabase.com/api/v1"
KEY_FILE = os.environ.get("FDB_KEY_FILE", os.path.join(HERE, "..", "..", "..", "secrets", "fish-database.txt"))
CACHE_DIR = os.path.join(HERE, "fishdatabase", "cache")
DEFAULT_MAX_CALLS = 20


# -- CLIENT --------------------------------------------------
class CallLimitReached(Exception):
    pass


class FishDatabase:
    def __init__(self, max_calls):
        self.max_calls = max_calls
        self.calls = 0
        self.session = requests.Session()
        with open(KEY_FILE, encoding="utf-8") as f:
            self.session.headers["Authorization"] = f"Bearer {f.read().strip()}"
        os.makedirs(CACHE_DIR, exist_ok=True)

    def get(self, path, **params):
        """The JSON answer for path, from the cache or else from the API."""
        name = path.strip("/").replace("/", "_") or "root"
        if params:
            name += "_" + hashlib.md5(json.dumps(params, sort_keys=True).encode()).hexdigest()[:10]
        cache_path = os.path.join(CACHE_DIR, f"{name}.json")
        if os.path.exists(cache_path):
            with open(cache_path, encoding="utf-8") as f:
                return json.load(f)["response"]

        for attempt in range(4):
            if self.calls >= self.max_calls:
                raise CallLimitReached(f"--max-calls {self.max_calls} reached before {path} {params}")
            self.calls += 1
            response = self.session.get(BASE_URL + path, params=params, timeout=30)
            # 429s don't count against the API's windows; Retry-After is always set
            if response.status_code == 429:
                wait = int(response.headers.get("Retry-After", 60))
                print(f"  rate limited, waiting {wait}s")
                time.sleep(wait)
                continue
            if response.status_code >= 500 and attempt < 3:
                time.sleep(2**attempt)
                continue
            # Other 4xx count against the limits: never retry them
            if not response.ok:
                raise SystemExit(f"{response.status_code} on {path} {params}: {response.text[:300]}")
            data = response.json()
            with open(cache_path, "w", encoding="utf-8") as f:
                json.dump(
                    {"path": path, "params": params, "fetched": time.strftime("%Y-%m-%d %H:%M:%S"), "response": data},
                    f,
                    indent=1,
                )
            return data
        raise SystemExit(f"Gave up on {path} {params}")


def all_species(api):
    first = api.get("/fish", page=1, per_page=100)
    pages = [first] + [api.get("/fish", page=p, per_page=100) for p in range(2, first["total_pages"] + 1)]
    return [fish for page in pages for fish in page["data"]]


# -- MAIN --------------------------------------------------
def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["info", "species", "state", "photos"])
    parser.add_argument("args", nargs="*", help="state codes, or fish_ids for photos")
    parser.add_argument("--per-page", type=int, default=5, help="photos per species")
    parser.add_argument("--max-calls", type=int, default=DEFAULT_MAX_CALLS)
    args = parser.parse_args()

    api = FishDatabase(args.max_calls)
    try:
        if args.command == "info":
            print(json.dumps(api.get("/"), indent=1))
        elif args.command == "species":
            species = all_species(api)
            print(f"{len(species)} species")
        elif args.command == "state":
            for code in args.args:
                state = api.get(f"/state/{code.upper()}/fish")
                print(f"{code.upper()}: {state['count']} species, {state['count_with_notes']} with notes")
        elif args.command == "photos":
            for fish_id in args.args:
                photos = api.get(f"/fish/{fish_id}/photos", page=1, per_page=args.per_page)
                print(f"{fish_id} {photos.get('common_name')}: {photos['total']} photos")
    finally:
        print(f"API calls this run: {api.calls} (limit {args.max_calls}); cached answers are free")


if __name__ == "__main__":
    main()
