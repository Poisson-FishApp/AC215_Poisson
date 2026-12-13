# Poisson API Service

The FastAPI backend the web app (`src/frontend`) calls. It forwards each request to the service that answers it: photos to the fish identifier (`src/zero-shot-deploy`, or `src/cnn-deploy` with `CLASSIFIER=cnn`) and the detector (`src/detector-service`), locations to `src/location-service`, and questions to `rag-service` (`src/llm-rag`).

## Run it

From this folder:

```bash
sh docker-shell.sh
```

This runs `docker compose up --build api-service` from the root `docker-compose.yml`, with the services it calls, and serves the API at http://localhost:9000 (interactive docs at `/docs`). This folder is mounted with auto-reload, so code edits apply on save. For the whole app, run `docker compose up --build` from the repo root and open http://localhost:8080.

## Endpoints

| Method | Path | Request | Response |
|---|---|---|---|
| `GET` | `/health` | | `{"status": "ok"}` |
| `GET` | `/me` | | the signed-in angler: `{"signed_in": true, "id", "email", "name", "picture"}` (`id`: Google's stable account ID), or `{"signed_in": false}` with sign-in off |
| `GET` | `/log` | | the signed-in angler's catch log, newest first: `{"entries": [...]}` |
| `PUT` | `/log/{id}` | JSON: an entry (`id`, `savedAt`, `species`, `date`, optional `scientificName`, `confidence`, `corrected`, `ragKeys`, `jurisdiction`, `placeLabel`, `place`, `photo` as a JPEG data URL ≤ 350 KB, `note` ≤ 500) | the entry. Adds it, or replaces one with the same id (the app makes the id, so a retried save isn't added twice). `409` when the log has 300 catches |
| `PATCH` | `/log/{id}` | JSON: the fields to change | the whole entry. `404` not in your log; `422` a change that would leave it incomplete |
| `DELETE` | `/log/{id}`, `/log` | | `{"deleted": n}`: one catch, or the whole log |
| `POST` | `/log/import` | JSON `{"entries": [...]}` (≤ 300) | `{"imported": n}`: adds the catches kept in the browser before signing in; ids already there are skipped, so importing twice adds nothing |
| `POST` | `/predict` | form data: `file` (the photo), optional `jurisdiction` (a state or `Federal - <region>`; leave it out or send `none` when unknown or outside US waters); query `crop=false` makes the CNN skip its own crop | `{"species", "confidence", "common_name", "scientific_name", "confirmed", "rag_keys", "tier", "top_k", "model"}`; CNN: `{"species", "confidence"}` |
| `POST` | `/detect` | form data: `file` | `{"enabled", "found", "width", "height", "box", "confidence", "boxes": [{"box", "confidence"}]}` (every fish found, most confident first; `box` is the first); `enabled: false` when the detector is off or down |
| `POST` | `/feedback` | form data: `file` (the photo as classified), `correct` (the angler's name for the species, ≤ 100 characters); optional `predicted` (the class key), `confidence`, `jurisdiction`, `model`, `note` (≤ 500) | `{"stored": bool, "id": "<date>/<time>-<random>"}`. Rate-limited like `/chat`. The photo and a JSON record go under `FEEDBACK_DIR` and, if set, `gs://FEEDBACK_BUCKET/FEEDBACK_PREFIX/`; the correction is also in the request log |
| `POST` | `/chat` | JSON `{"message": str or null, "species": str or null, "rag_keys": [str], "history": [{"role": "user" or "bot", "text": str}], "location": {"jurisdiction", "kind", "nearest_state", "catch_date"} or null}` | `{"answer": str, "sources": [{"state", "title", "section", "link"}]}` |
| `POST` | `/locate/photo` | form data: `file` (the original photo), optional `client_date` (`YYYY-MM-DD`) | a `LocationContext` |
| `POST` | `/locate` | JSON: `{"latitude", "longitude", "accuracy_m"}` (device GPS) or `{"jurisdiction", "nearest_state"}` (the angler's choice); optional `catch_date`, `photo_taken_at`, `client_date` | a `LocationContext` |
| `GET` | `/jurisdictions` | | `{"states": [...], "federal": [...], "outside": "Outside US waters"}` |
| `GET` | `/species` | query `jurisdiction`: a state, `Federal - <region>` or `none` | `{jurisdiction, label, home: [...], nearby: [...]}`, each `{species, common_name, scientific_name, kind, rag_keys, regulated}`, regulated first; from location-service. Responses over 2 KB are gzip-compressed |

The request and response models are in `api/main.py`.

**`/predict`:**
- With the zero-shot identifier, `jurisdiction` is sent along so the species found there are favoured. `species` is the class key (e.g. `dolphin`); `confirmed: false` (below the 0.7 cutoff, or no fish) means the app shows `top_k` as guesses; `rag_keys` are the species tags `rag-service` prefers, empty for species no regulation covers.
- The CNN (`CLASSIFIER=cnn`, kept for now) ignores the location and returns only `species` and `confidence`.
- Errors: `400` if the upload isn't a non-empty image, or the identifier can't decode it or doesn't know the jurisdiction (with its message); `503` "The fish identifier is not available right now" if it isn't reachable, or doesn't answer within `PREDICT_TIMEOUT` (180 s: on Cloud Run the first photo after idling waits for a new instance to load BioCLIP 2); `502` for any other error.

**`/chat`:**
- `message: null` asks for the first answer after a photo (the species' regulations) and needs a `species`. The rest is forwarded to `rag-service` as is (`message` as `question`); how it uses each field is in [its README](../llm-rag/README.md#chat-server-the-apps-chat).
- `answer` cites sources as `[1]`, `[2]`, ... in the order of `sources`; only cited sources are returned. Answers take a few seconds; the API waits up to `RAG_TIMEOUT` (90 s).
- Errors: `400` without a message or species; `422` and `429` from the [limits](#limits); `503` if `rag-service` or its documents aren't available; `502` if Gemini fails.

**Location:** forwarded to `location-service`, and its answers and `400`/`422` errors pass through unchanged. The `LocationContext` (jurisdiction, nearest state, catch date, alternatives, ...) is described in [its README](../location-service/README.md). If it isn't reachable: `503`, and the app carries on without a location.

## Example calls

Locally `API=http://localhost:9000`; on Cloud Run:

```bash
API=$(gcloud run services describe api-service --project ac215-poisson --region us-central1 --format 'value(status.url)')
```

```bash
curl -s -X POST "$API/chat" -H "Content-Type: application/json" -d '{"message": "What is the size and bag limit?", "species": "striped bass", "rag_keys": ["striped_bass"], "location": {"jurisdiction": "Virginia", "kind": "state"}}'
```

Returns e.g. `{"answer": "... the minimum size is 28 inches [1] ...", "sources": [{"state": "Virginia", "title": "Virginia's Recreational Fishing Regulations For Marine Waters", "section": "", "link": "..."}]}`.

```bash
curl -s -X POST "$API/predict" -F "file=@../../pipeline/sample_input/black_crappie.jpg" -F "jurisdiction=Georgia"
```

```bash
curl -s -X POST "$API/locate" -H "Content-Type: application/json" -d '{"jurisdiction": "Florida"}'
```

## Limits

`/chat` spends Gemini calls and the API is public, so (`api/limits.py`):
- **Sizes:** a question up to 1,000 characters, a species name up to 100, up to 20 `rag_keys` and 20 history turns of up to 8,000 characters. Anything bigger gets `422` before reaching `rag-service` (which has the same limits). The web app caps its chat box and sends only the last 20 messages.
- **Rate:** each client (IP address) gets `CHAT_RATE_LIMIT` questions a minute (default 10; `0` turns it off), then `429` with `Retry-After`. Counted in memory, per instance.

## Logging

Every request except `/health` is logged as one JSON line (`api/monitoring.py`): a `request_id` (also returned as the `X-Request-ID` header, readable by the web app), `method`, `path`, `status`, `latency_ms`, each call to another service (`calls`), and what the endpoint noted (e.g. `/predict`'s `species`, `confidence` and `model`, the identifier's release and version, or `cnn`; `/chat`'s `jurisdiction` and number of `sources`). Never the question's text, the photo or the caller's IP. On Cloud Run each line is a structured Cloud Logging entry (`ERROR` for 5xx, `WARNING` for 429), and unexpected errors carry their stack trace to Error Reporting; how to search them is in the root README's [Monitoring](../../README.md#monitoring). Locally: `docker compose logs api-service`.

## Configuration

| Variable | Default | |
|---|---|---|
| `CLASSIFIER` | `zero-shot` | `/predict`'s identifier: `zero-shot` or `cnn` |
| `ZERO_SHOT_DEPLOY_URL`, `CNN_DEPLOY_URL`, `DETECTOR_URL`, `LOCATION_SERVICE_URL`, `RAG_SERVICE_URL` | `http://<service>:<port>` (docker compose) | The services it calls. On Cloud Run, `deploy.sh` sets them to the services' `https://` URLs |
| `ALLOWED_ORIGINS` | `http://localhost:8080,http://127.0.0.1:8080` | Browser origins allowed to call the API (CORS). On a VM, set it in the root `.env`; on Cloud Run, `deploy.sh frontend` sets it to the frontend's addresses |
| `CHAT_RATE_LIMIT` | `10` | Questions per client per minute |
| `PREDICT_TIMEOUT` | `180` | Seconds `/predict` waits for the identifier (a cold start on Cloud Run can take over a minute); Cloud Run's request timeout is 300 s. `/detect` waits 30 s, then skips the crop step |
| `RAG_TIMEOUT` | `90` | Seconds to wait for `rag-service` |
| `GOOGLE_CLIENT_ID` | empty | Turns on "Sign in with Google" (`api/user_auth.py`): every endpoint but `/health` then needs the angler's Google ID token as `Authorization: Bearer …` (`401` without a valid one). The OAuth 2.0 web client ID from APIs & Services › Credentials; the frontend gets the same ID in `config.js`. Empty: sign-in off, as in docker compose and CI |
| `SIGN_IN_REQUIRED` | `false` | With `GOOGLE_CLIENT_ID` set: `false`, signing in is optional (a request without a token is let through as an anonymous angler; only `/log` needs one); `true`, every endpoint but `/health` needs a signed-in angler. A token that's sent must be valid either way (`401`) |
| `ALLOWED_DOMAINS`, `ALLOWED_EMAILS` | empty | Who may sign in, comma-separated (`g.harvard.edu`, `tutor@gmail.com`); `403` for anyone else. Both empty: any Google account with a verified email |
| `CATCH_LOG` | `firestore` | Where `/log` keeps each angler's catches: the project's (default) Firestore database, as `users/<account id>/catches/<entry id>`, with the service's own credentials (on GKE, api-service's Google service account, which needs `roles/datastore.user`). `memory`: in this process, for trying it locally |
| `FEEDBACK_DIR` | `/tmp/poisson-feedback` | Where `/feedback` keeps the photo and record (on Cloud Run, `/tmp` is in memory and gone with the instance) |
| `FEEDBACK_BUCKET`, `FEEDBACK_PREFIX` | empty, `feedback` | Also upload each correction to `gs://<bucket>/<prefix>/<date>/<id>.{jpg,json}`, with the service account's token. The account needs `roles/storage.objectCreator` on the bucket; a failed upload is logged, not an error |
| `GCP_PROJECT` | | On Cloud Run: groups each log entry with Cloud Run's log of the request |

**On Cloud Run** the API is public and the services it calls are private: every request to an `https://` service carries a Google ID token for it, fetched as the API's service account and reused for 50 minutes (`api/service_auth.py`). The image listens on `PORT` (Cloud Run's 8080), or 9000.

## Tests

From this folder (unit and integration; the system tests skip unless the app is running):

```bash
uv run pytest                                   # or, as CI does:
docker build --target test -t poisson-api-service:test . && docker run --rm poisson-api-service:test
uv run pytest tests/unit tests/integration --cov --cov-report=term-missing   # with coverage
```

The services it calls are stubbed, so no other server is needed.

| File | Checks |
|---|---|
| `tests/unit/test_limits.py` | Which IP address counts; the rate limiter's per-client counts, `Retry-After`, off switch and memory cleanup |
| `tests/unit/test_service_auth.py` | ID tokens for `https://` services only, reused, refreshed when expired |
| `tests/unit/test_monitoring.py` | The Cloud Logging JSON format; log severity by status |
| `tests/unit/test_models.py` | What the request and response models accept and refuse |
| `tests/unit/test_feedback_store.py` | Feedback ids under a date folder; the local photo and record; the bucket upload's two objects and token; a refused upload raising |
| `tests/integration/test_api.py` | Each endpoint's response shape; what `/chat` and `/predict` forward (the jurisdiction only when known); error mapping (`400`, `502`, `503` when a service is down); input validation; CORS |
| `tests/integration/test_chat_limits.py` | Each size limit (`422`, and the largest allowed request still goes through); the per-client rate limit through `/chat` (`429`, the one-minute window) |
| `tests/integration/test_chat_auth.py` | `/chat` sends an ID token to a Cloud Run rag-service; `503` without one |
| `tests/integration/test_feedback_api.py` | `/feedback` stores the photo and record, with and without a bucket; a failed upload still succeeds; nothing storable is reported; bad input refused; rate-limited |
| `tests/integration/test_request_logging.py` | One log entry per request with its calls and fields (never the question's text), the model version, and a request ID matching the `X-Request-ID` header; `ERROR` for an unreachable service; the stack trace for unexpected errors; the trace ID; nothing for `/health` |
| `tests/system/test_user_flows.py` | The app's user flows across the running containers ([tests/system/README.md](tests/system/README.md)) |

The testing strategy, every way to run the tests and the CI pipeline: [docs/testing.md](../../docs/testing.md).

## Sign-in

With `GOOGLE_CLIENT_ID` set, anglers can sign in with Google, from a **Sign in** button in the top bar; it's optional unless `SIGN_IN_REQUIRED=true`, which brings back a sign-in screen before anything else. The frontend sends Google's ID token with every call; `api/user_auth.py` checks it on every endpoint but `/health`: signed by Google, for this client, not expired, a verified email, and allowed by `ALLOWED_DOMAINS` / `ALLOWED_EMAILS`. A checked token is remembered until it expires, so its signature is verified once. Nothing is stored about the angler: the token is the session, so any instance can check it. The request log gets the account's domain, never the address.

`401` means no token, or an invalid or expired one (the app shows the sign-in screen again); `403` means a valid Google account that isn't allowed. The private services are unaffected: the API still calls them with its own service account's token.

To turn it on:

1. Create an OAuth client: Google Auth Platform › Clients › Create client › Web application, with **Authorized JavaScript origins** `https://poisson.lol` (and `http://localhost:8080` to try it locally). The consent screen's audience is External, published ("In production"); Poisson only asks for the name, email and photo, which need no review.
2. Put the client ID in `src/deployment/k8s/base/config.yaml` (`GOOGLE_CLIENT_ID`, done for the "Poisson web" client). Every deploy to the cluster, by hand or by the Deploy app workflow, then turns sign-in on: the value goes into the `poisson-config` ConfigMap, which api-service reads and the frontend's `serve.sh` writes into `config.js`. `ALLOWED_DOMAINS` / `ALLOWED_EMAILS` there limit who may sign in; empty, anyone with a Google account.

On Cloud Run, `deploy.sh api-service` and `deploy.sh frontend` take the same variables.

## The catch log

Signed in, an angler's catch log is kept in their account rather than their browser (`api/catch_log.py`), so it
follows them to any device. Every `/log` endpoint needs a signed-in angler (`400` with sign-in off), and the account
is always the verified token's `sub`, never anything in the request, so nobody can reach someone else's log. Each
catch is one Firestore document, `users/<account id>/catches/<entry id>`, with its ~20–40 KB photo inline (a
document holds 1 MB); at most 300 per angler. An unreachable Firestore is a `503`, and the app undoes the change
it had shown.

One-time setup (done for `ac215-poisson`):

```bash
gcloud firestore databases create --location=us-central1 --project ac215-poisson
gcloud projects add-iam-policy-binding ac215-poisson \
  --member serviceAccount:api-service@ac215-poisson.iam.gserviceaccount.com --role roles/datastore.user
```
