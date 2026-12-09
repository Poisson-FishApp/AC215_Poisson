# Location Service: Where and When a Fish Was Caught

Turns "where was this fish caught?" into a **regulatory jurisdiction** (a state, federal waters, or outside US waters) and a **catch date**. Two other services need them:

- [`zero-shot-deploy`](../zero-shot-deploy/README.md) favours the species found in that jurisdiction;
- `llm-rag` can pick which state's or federal rules apply, and for which season (bag limits and closed seasons change through the year).

It doesn't classify fish or answer regulation questions; `api-service` forwards the frontend's requests to it (`/locate/photo`, `/locate`, `/jurisdictions`, `/species`) and passes its answer on.

```
photo ─▶ /locate/photo ─┐                    ┌─▶ zero-shot-deploy  (jurisdiction)
device GPS ─▶ /locate ──┼─▶ LocationContext ─┤
manual pick ─▶ /locate ─┘   (via api-service) └─▶ llm-rag          (jurisdiction, nearest state, catch date)
```

## 0. What It Does

1. **Loads the jurisdictions** at startup: `jurisdictions.geojson` from the same zero-shot release that `zero-shot-deploy` serves (`gs://poisson-app/models/zero-shot/<release>/`), the newest one or `MODEL_RELEASE`. Using the same file means any jurisdiction found here is one the classifier's tiers know. The file holds:
   - **the 50 states and DC:** land, legal state waters (3 nautical miles; 9 off Texas and Gulf Florida) and their Great Lakes waters;
   - **7 federal regions,** the fishery management council areas out to 200 nautical miles: `Federal - New England`, `- Mid-Atlantic`, `- South Atlantic`, `- Gulf`, `- Pacific`, `- North Pacific`, `- Western Pacific`.

   Everywhere else, including US territories, is `none` (outside US waters). See zero-shot's README, [Jurisdictions](../zero-shot/README.md#jurisdictions-which-state-or-federal-waters-a-point-is-in).
2. **Locates the catch** from one of three sources, in this order:

   | Source | Endpoint | Confirmation |
   |---|---|---|
   | The **photo's own GPS** (EXIF; JPEG, PNG, iPhone HEIC) | `POST /locate/photo` | **None**: classify right away |
   | The **device's GPS** (the browser asks permission) | `POST /locate` with `latitude`, `longitude`, `accuracy_m` | **Needed**: the phone may not be where the fish was caught |
   | The angler's **manual choice** (state, federal region, or outside US waters) | `POST /locate` with `jurisdiction` | None: it is the angler's answer |

3. **Picks the catch date**, in this order:
   1. a date the angler set (`catch_date`);
   2. the photo's EXIF "date taken" (local time, with its UTC offset if the phone recorded one);
   3. the device's local date (`client_date`, sent by the frontend);
   4. the server's date, if nothing else was given.

   Only the day matters for seasons. Whenever the date doesn't come from the photo, confirm it together with the location: a fish caught yesterday and uploaded today could cross a season boundary.
4. **Returns a `LocationContext`** (below).

## 1. The `LocationContext` (the contract for `api-service` and `llm-rag`)

Every endpoint that locates returns this shape, defined in `location_service.py`:

```json
{
  "found": true,
  "jurisdiction": "Federal - Gulf",
  "kind": "federal",
  "nearest_state": "Florida",
  "label": "Federal waters (Gulf), off Florida",
  "latitude": 27.98,
  "longitude": -83.6,
  "accuracy_m": 15.0,
  "alternatives": [],
  "catch_date": "2026-11-08",
  "date_source": "photo",
  "photo_taken_at": "2026-11-08T07:15:00-05:00",
  "photo_age_days": 1,
  "source": "photo",
  "needs_confirmation": false,
  "release": "release_1794239344"
}
```

| Field | Meaning | Used by |
|---|---|---|
| `found` | `false` when a photo had no usable GPS: ask for the device's GPS or a manual choice (the photo's date is still returned) | api-service, frontend |
| `jurisdiction` | A state name, `Federal - <region>`, or `none` | zero-shot-deploy (`state`, left out for `none`), llm-rag |
| `kind` | `state`, `federal` or `none` | llm-rag, frontend |
| `nearest_state` | The state the angler likely lands in. In federal waters its rules usually apply too. `null` for a manual federal choice unless the frontend sends one | llm-rag |
| `label` | For the "Is this where you caught it?" question | frontend |
| `latitude`, `longitude` | **Rounded to 2 decimals (~1 km)**, for a map pin | frontend |
| `accuracy_m` | GPS uncertainty (the photo's stated error, else 50 m; the browser's accuracy) | frontend |
| `alternatives` | Other jurisdictions within the GPS uncertainty (up to 10 km), e.g. `["Federal - Gulf"]` just inside Florida's 9 nm line. Offer them in the confirmation | frontend |
| `catch_date` | `YYYY-MM-DD`: the day the fish was caught | llm-rag (seasons, bag limits) |
| `date_source` | `photo`, `client`, `manual` or `server` | frontend (confirm unless `photo`) |
| `photo_taken_at`, `photo_age_days` | The photo's own date, and how long ago that was. Old photos may predate today's rules: the app can say "rules shown are the current ones" | frontend, llm-rag |
| `source` | Where the location came from: `photo`, `device` or `manual` | api-service |
| `needs_confirmation` | `false` for a photo's GPS or a manual choice (classify right away); `true` for the device's GPS (classify after the angler confirms) | api-service |
| `release` | The zero-shot release the boundaries came from (`local file` with `JURISDICTIONS_FILE`) | debugging |

**Not included yet:** which regulation documents apply (`regulation_lists`). The RAG names federal rules by list ("Federal - Atlantic", "Federal - Northeast and Mid-Atlantic"), not by council region. The mapping between the two is in zero-shot's `regions.csv` if the RAG needs it. It's left to `llm-rag` for now and may be added here later.

## 2. The Flow in the App (`src/frontend/src/hooks/useConversation.js`, through `api-service`)

1. The angler uploads a photo; the frontend sends it to `POST /locate/photo` with the device's `client_date`.
2. **`found` is true** (the photo has GPS): classify right away with `jurisdiction`. Show the `label` and date so the angler can still correct them; if they do, locate again (manual) and reclassify.
3. **`found` is false:** the frontend asks permission and sends the device's GPS to `POST /locate`, together with the `photo_taken_at` it got in step 1 and `client_date`. The angler confirms the `label`, any `alternatives`, and the date. Then classify.
4. **Permission denied, or the location is wrong:** the angler picks from `GET /jurisdictions` and sets the date if needed; `POST /locate` with `jurisdiction` (and `catch_date`). Then classify.
5. `api-service` sends `jurisdiction` to zero-shot-deploy (as `state`; left out for `none`), and `jurisdiction`, `nearest_state` and `catch_date` to `llm-rag`.

**Make sure the photo's GPS reaches the service.** The frontend uploads the original file (no resizing, which would drop EXIF). But some phones and browsers remove the location when a photo is chosen or captured: check on an iPhone and an Android phone. Photos sent through messaging apps usually lose it too.

## 3. Endpoints

| Endpoint | Input | Output |
|---|---|---|
| `GET /health` | | `{"status": "ok", "release": ..., "jurisdictions": 58}` |
| `GET /jurisdictions` | | `{"states": [51 names], "federal": [7 names], "outside": "Outside US waters"}`, for the manual picker |
| `GET /species?jurisdiction=` | a name from `/jurisdictions`, or `none` | The species that may be around, for the app's explore map: `home` (recorded in that state or waters) and `nearby` (in a neighbour), each `{species, common_name, scientific_name, kind, rag_keys, regulated}`, regulated first, then by name; `non_fish` left out. From the release's `classes.csv`, the same tiers zero-shot-deploy weighs the classifier by. `400` unknown jurisdiction; `503` when the release has no `classes.csv` |
| `POST /locate/photo` | form data: `file` (the photo), optional `client_date` | A `LocationContext`. `400` if the file is empty or not an image |
| `POST /locate` | JSON: `latitude`, `longitude` (and `accuracy_m`), **or** `jurisdiction` (a name from `/jurisdictions`, `Outside US waters` or `none`; optionally `nearest_state` for a federal choice). Optional: `catch_date`, `photo_taken_at`, `client_date` | A `LocationContext`. `422` for impossible coordinates or neither/both kinds of location; `400` for an unknown jurisdiction or a malformed date |

Interactive API docs are at http://localhost:8003/docs while the server runs.

## 4. Running It

### With Docker Compose

From the repo root (`Poisson/`), with `data-service-account.json` in the `secrets` folder next to the repo (the same key as `zero-shot-deploy`):

```bash
docker compose up --build                       # the whole app, this service included
```

```bash
docker compose up --build location-service      # or just this service
```

```bash
curl localhost:8003/health
```

```bash
curl -F "file=@pipeline/sample_input/black_crappie.jpg" -F "client_date=2026-11-09" localhost:8003/locate/photo
```

```bash
curl -H "Content-Type: application/json" -d '{"latitude": 27.98, "longitude": -83.6, "accuracy_m": 30}' localhost:8003/locate
```

Compose sets `MODEL_RELEASE` for both this service and `zero-shot-deploy` from `ZERO_SHOT_RELEASE` (default `latest`), so they always use the same release. The boundaries are cached in the `location-cache` volume.

On the GCP VM, stack `docker-compose.gcp.yml` (it uses the VM's service account instead of the key file):

```bash
docker compose -f docker-compose.yml -f docker-compose.gcp.yml up -d --build
```

### Without Docker

From `src/location-service`:

```bash
export GOOGLE_APPLICATION_CREDENTIALS=../../../secrets/data-service-account.json
```

```bash
uv run python location_service.py point 27.98 -83.60 --accuracy-m 30
```

```bash
uv run python location_service.py photo path/to/fish.jpg
```

```bash
uv run python location_service.py serve       # --port to change it
```

`JURISDICTIONS_FILE=../zero-shot/geo/jurisdictions.geojson` uses a local file instead of the bucket (no credentials needed); add `SPECIES_FILE=../zero-shot/classes.csv` for the species list.

### Tests

```bash
uv run pytest                     # or, as CI does:
docker build --target test -t poisson-location-service:test . && docker run --rm poisson-location-service:test
```

They use `tests/fixtures/jurisdictions_small.geojson`, a 384 KB copy of the release's boundaries (simplified
to ~1 km; rebuild it with `tests/fixtures/make_small_jurisdictions.py` after the boundaries change), so they
need no credentials. `JURISDICTIONS_FILE=../zero-shot/geo/jurisdictions.geojson uv run pytest` runs them on
the full file. `tests/unit/` covers:
- 23 known points (state vs federal waters at the 3 and 9 nm lines, council boundaries, the Great Lakes, Canada, the Bahamas, Puerto Rico);
- photos generated with GPS and dates in their EXIF: JPEG and HEIC, east of 180° (the Aleutians), the southern hemisphere, no GPS, a blank (0, 0) fix, a stated GPS error near the 9 nm line;
- the date order;
- manual choices and bad requests.

`tests/integration/` covers the HTTP endpoints. More in [docs/testing.md](../../docs/testing.md).

### Settings

| Variable | Default | Meaning |
|---|---|---|
| `MODEL_RELEASE` | `latest` | The zero-shot release whose `jurisdictions.geojson` to use. **Keep it the same as zero-shot-deploy's** |
| `JURISDICTIONS_FILE` | | A local `jurisdictions.geojson` instead of the bucket |
| `GCS_BUCKET` | `poisson-app` | |
| `RELEASE_PREFIX` | `models/zero-shot` | |
| `GCP_PROJECT` | `ac215-poisson` | |
| `MODEL_DIR` | `/tmp/poisson-location` (the system temp folder outside Docker) | Download cache |
| `PORT` | `8003` | Server port (also `--port`); Cloud Run sets it to 8080 |

### Cloud Run

`./deploy.sh location-service` builds the `Dockerfile` and deploys it to Cloud Run (us-central1) with 1 CPU and 512 MiB, private: only `api-service` calls it, with an ID token. It runs as its own `location-service` service account, with read-only access to `gs://poisson-app`. `MODEL_RELEASE` is pinned to the newest release at deploy time, the same one `zero-shot-deploy` gets. See the root README's [Deploying to Cloud Run](../../README.md#deploying-to-cloud-run).

## 5. Notes

- **Privacy.** Coordinates show where (and, with the date, when) someone fishes. The service never logs or stores them, and returns them rounded to ~1 km. It makes no outside calls except downloading the boundaries from the bucket.
- **`locate.py` is the only copy of the lookup.** `src/zero-shot`'s pipeline imports it from here (to check the boundaries it builds and to place its test photos), so a change here changes both; rerun `src/zero-shot/jurisdictions.py`'s checks after editing it.
- **Boundaries are approximate.** MarineCadastre calls them "for visual purposes" (2018, from the 2013 limits). That's fine for a jurisdiction the angler confirms, and `alternatives` covers GPS uncertainty near a line.
- **Releases from before federal waters** have no `jurisdictions.geojson`; the service stops with a message to publish a newer one.
