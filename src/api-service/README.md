# Poisson API Service

FastAPI backend that the frontend (`src/frontend`) talks to:
- **`/predict`** forwards the photo and its location to the fish identifier: `src/zero-shot-deploy` (BioCLIP 2), or the CNN server (`src/cnn-deploy`) with `CLASSIFIER=cnn`.
- **The location endpoints** forward to `src/location-service`: where and when the fish was caught.
- **`/chat`** forwards the question, the identified species and its `rag_keys`, the confirmed location and the conversation to `rag-service` (`src/llm-rag/rag_service.py`), which answers from the regulation documents in ChromaDB with Gemini and cites its sources.

## Run it

From this folder:

```bash
sh docker-shell.sh
```

This runs `docker compose up --build api-service` with the root `docker-compose.yml`: it builds the image, mounts this folder into it, and serves the API at http://localhost:9000 with auto-reload, so code edits apply on save. ChromaDB, `zero-shot-deploy` and `location-service` start too (they need `data-service-account.json` in `../secrets` and a published zero-shot release in the bucket; see the root README). Stop it with Ctrl+C.

Interactive API docs (try the endpoints in the browser): http://localhost:9000/docs

To run it together with the frontend, use `sh docker-shell.sh` in `src/frontend` instead (or `docker compose up --build` from the repo root) and open http://localhost:8080.

## Endpoints

| Method | Path | Request | Response |
|---|---|---|---|
| `GET` | `/health` | | `{"status": "ok"}` |
| `POST` | `/predict` | form data, field `file`: the fish photo; optional `jurisdiction` | `{"species", "confidence", "common_name", "scientific_name", "confirmed", "rag_keys", "tier", "top_k", "model"}` (CNN: `{"species", "confidence"}`) |
| `POST` | `/chat` | JSON `{"message": str or null, "species": str or null, "history": [{"role": "user" or "bot", "text": str}], "location": {"jurisdiction", "kind", "nearest_state", "catch_date"} or null}` | `{"answer": str, "sources": [{"state", "title", "section", "link"}]}` |
| `POST` | `/locate/photo` | form data: `file` (the original photo), optional `client_date` (`YYYY-MM-DD`, the device's date) | location-service's `LocationContext` (below) |
| `POST` | `/locate` | JSON: `{"latitude", "longitude", "accuracy_m"}` (device GPS) or `{"jurisdiction", "nearest_state"}` (the angler's choice); optional `catch_date`, `photo_taken_at`, `client_date` | `LocationContext` |
| `GET` | `/jurisdictions` | | `{"states": [...], "federal": [...], "outside": "Outside US waters"}` |

**Location** (`/locate/photo`, `/locate`, `/jurisdictions`):
- They forward to `location-service` at `LOCATION_SERVICE_URL` (default `http://location-service:8003`, set in the root `docker-compose.yml`). Its answers pass through unchanged.
- **The `LocationContext`** (`jurisdiction`, `kind`, `nearest_state`, `label`, rounded `latitude`/`longitude`, `alternatives`, `catch_date`, `date_source`, `photo_taken_at`, `photo_age_days`, `source`, `needs_confirmation`, ...) is described in [`src/location-service/README.md`](../location-service/README.md).
- **Errors:** its `400`/`422` errors (an unknown jurisdiction, impossible coordinates, an unreadable photo) are passed on with its message. If it isn't reachable the API returns `503` "The location service is not available right now", and the app carries on without a location.
- **`/chat`'s `location`** is the confirmed location (`kind` is `state`, `federal` or `none`). `rag-service` searches that state's documents (in federal waters: the federal ones and the state the angler lands in), and gives the LLM the catch date for seasons.

`/predict`:

| Situation | Status |
|---|---|
| Prediction succeeded | `200` (fields below) |
| The upload isn't an image (by content type) or is empty | `400` |
| The identifier couldn't decode the image, or doesn't know the `jurisdiction` | `400`, with its message |
| The identifier isn't reachable (still loading the model, or down) | `503` "The fish identifier is not available right now" |
| The identifier returned any other error | `502` |

**Which identifier:** `CLASSIFIER`, set in the root `docker-compose.yml` (default `zero-shot`):

- **`zero-shot`:** forwards to `zero-shot-deploy` (`ZERO_SHOT_DEPLOY_URL`, default `http://zero-shot-deploy:8002`), BioCLIP 2 choosing between ~1,970 species.
  - **Location:** the optional form field `jurisdiction` (the confirmed location: a state or `Federal - <region>`; left out or `none` when unknown or outside US waters) is sent along as `state`, so species found there are favoured.
  - **Response:** `species` (the class key, e.g. `dolphin`), `confidence`, `common_name`, `scientific_name`, `confirmed`, `rag_keys`, `tier` and `top_k` (`species`, `common_name`, `scientific_name`, `confidence`, `tier` for each guess), and `model`.
  - **`confirmed: false`** (below the 0.7 cutoff, or no fish): the frontend shows `top_k` as guesses instead of naming a species.
  - **`rag_keys`** are the species tags `rag-service` prefers when searching; they're empty for species no regulation covers.
- **`cnn`** (kept for now; start the app with `--profile cnn`): forwards to `cnn-deploy` (`CNN_DEPLOY_URL`, default `http://cnn-deploy:8001`). It returns only `species` (a class name from the model's `labels.json`, e.g. `mahi_mahi`, `non_fish`) and `confidence`, and ignores `jurisdiction`.

`/chat`:

- `message: null` is the first answer after a photo: species plus its regulations. It needs a `species` (`400` otherwise).
- It forwards to `rag-service` at `RAG_SERVICE_URL` (default `http://rag-service:8005`, set in the root `docker-compose.yml`), sending `message` as `question`, with `species`, `rag_keys`, `location` and `history`. How `rag-service` uses each one is in [`src/llm-rag/README.md`](../llm-rag/README.md#chat-server-the-apps-chat).
- `answer` cites sources as `[1]`, `[2]`, ... in the order of `sources`; only the cited sources are returned.

| Situation | Status |
|---|---|
| Answered | `200` |
| Neither a `message` nor a `species` | `400` |
| `rag-service` isn't reachable | `503` "The regulations assistant is not available right now" |
| ChromaDB isn't reachable (`rag-service` answers 503) | `503` "The regulation documents are not available right now" |
| Gemini failed, or any other error | `502` |

Answers take a few seconds (an embedding call, ChromaDB, then Gemini); the API waits up to `RAG_TIMEOUT` seconds (default 90).

The request and response models are in `api/main.py`.

## CORS

Browsers only let the frontend call a different port if the API allows it. Allowed origins come from `ALLOWED_ORIGINS` (comma-separated), set in the root `docker-compose.yml` to `http://localhost:8080,http://127.0.0.1:8080`. When the app runs somewhere else (e.g. a GCP VM), set `ALLOWED_ORIGINS` to the address the page is opened from; `docker-compose.gcp.yml` reads it from a `.env` file at the repo root.

## Tests

`tests/test_api.py` checks that each endpoint:
- returns the shapes the frontend expects;
- forwards `/chat`'s question, species, `rag_keys`, location and history to `rag-service`, and maps its errors (`400`, `503`, `502`);
- rejects bad input;
- passes `location-service` errors on;
- sends the jurisdiction to the zero-shot identifier (and nothing for an unknown location or outside US waters), and keeps the CNN's response to `species` and `confidence` with `CLASSIFIER=cnn`;
- returns `503` when the identifier (zero-shot or CNN), `location-service` or `rag-service` is down (the calls to them are stubbed, so no other server is needed);
- allows CORS from the frontend. From this folder:

```bash
docker build -t poisson-api-service .
```

```bash
docker run --rm poisson-api-service pytest -q
```
