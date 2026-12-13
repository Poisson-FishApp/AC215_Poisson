# Testing and continuous integration

How Poisson is tested, what each kind of test covers, how to run every check on your own machine, and what
the CI pipeline on GitHub Actions does with them.

- [Strategy](#strategy)
- [Tools](#tools)
- [Where the tests are](#where-the-tests-are)
- [What the tests cover](#what-the-tests-cover)
- [Running the tests yourself](#running-the-tests-yourself)
- [Coverage](#coverage)
- [Linting and formatting](#linting-and-formatting)
- [The CI pipeline](#the-ci-pipeline)
- [What isn't tested in CI, and why](#what-isnt-tested-in-ci-and-why)
- [Adding a test](#adding-a-test)

## Strategy

The tests follow the usual pyramid: many small, fast tests of single functions; fewer tests of a whole
service through its HTTP interface; and a few tests of the running app as a user drives it.

| Level | What it tests | What's real | What's faked | Where |
|---|---|---|---|---|
| **Unit** | One function or class on its own: the rate limiter, the log formatter, the detector's letterbox math, a point → jurisdiction lookup, citation renumbering | The code under test | Anything it calls outside itself (the ONNX session, GCS, Gemini, ChromaDB, websites) | `src/<service>/tests/unit/` |
| **Integration** | One service through its FastAPI app (`TestClient`): routing, validation, status codes, response shapes, what it forwards to other services; the RAG index with a real ChromaDB | The service's whole app and its own modules working together | The *other* services and cloud APIs it calls | `src/<service>/tests/integration/` |
| **System** | The user flows across the running containers, over real HTTP: photo → location → crop → species → chat; no GPS → choose a place → ask | The frontend (production build), api-service and location-service, each in its own container | The model services (detector, fish identifier, regulation chat), by one stand-in server | `src/api-service/tests/system/` |

Three principles hold throughout:

1. **No credentials, no network.** Every test in CI runs without GCP keys or internet access to our services,
   so it runs the same on a laptop, on a fork and in CI, and never costs money. Cloud calls (GCS, Vertex AI,
   Gemini) are replaced by in-memory stand-ins; location-service uses a small copy of the boundaries file
   (`src/location-service/tests/fixtures/jurisdictions_small.geojson`, 384 KB instead of 10 MB).
2. **Tests run in the image that ships.** Each deployed Python service's Dockerfile (for zero-shot-deploy,
   `Dockerfile.cpu`, the image Cloud Run serves; for rag-service, `Dockerfile.rag-service`) has a `test` stage: the served
   image plus pytest and `tests/`. CI builds it and runs the tests inside, so a missing dependency or a file
   left out of the image fails CI rather than production.
3. **Stand-ins answer in the real shapes.** The system test's stand-in model server
   (`src/api-service/tests/system/stub_services.py`) returns responses with the same fields as the real
   services, and echoes back what it was sent, so the test checks that the API passed the jurisdiction,
   species and conversation along.

## Tools

| Tool | Used for |
|---|---|
| [pytest](https://docs.pytest.org/) | All Python tests (unit, integration, system) |
| [pytest-cov](https://pytest-cov.readthedocs.io/) (coverage.py) | Python coverage reports (terminal, XML, HTML) and the 70% minimum |
| FastAPI's `TestClient` (httpx) | Integration tests: calls a service's app in-process, without starting a server |
| [httpx](https://www.python-httpx.org/) | System tests: real HTTP requests to the running containers |
| [Vitest](https://vitest.dev/) + [Testing Library](https://testing-library.com/) + jsdom | Frontend tests: components and helpers |
| `@vitest/coverage-v8` | Frontend coverage |
| [Ruff](https://docs.astral.sh/ruff/) | Python linting (Flake8's rules, import order, likely bugs) and formatting (Black style) |
| [ESLint](https://eslint.org/) | Frontend linting (JavaScript best practices, React's rules of hooks) |
| [pre-commit](https://pre-commit.com/) | Runs the linters and formatters on each `git commit` |
| Docker and Docker Compose | The test images, and the running app for system tests (`docker-compose.ci.yml`) |
| GitHub Actions | CI: runs all of the above on every push and pull request |

## Where the tests are

```
src/api-service/tests/
├── conftest.py              # resets the rate limiter between tests
├── unit/                    # limits, service_auth, monitoring, feedback, catch-log store, request models
├── integration/             # every endpoint through the app; other services stubbed with monkeypatch
└── system/
    ├── test_user_flows.py   # the user flows against the running app
    ├── stub_services.py     # stand-in detector, fish identifier and regulation chat
    └── fixtures/            # two small photos: GPS off Tampa in the EXIF, and none
src/location-service/tests/
├── conftest.py              # the LocationService and TestClient fixtures
├── helpers.py               # builds phone-like photos with GPS and dates in their EXIF
├── fixtures/                # jurisdictions_small.geojson and the script that makes it
├── unit/                    # points, photos, device GPS, manual choices, dates
└── integration/             # the HTTP endpoints
src/detector-service/tests/
├── helpers.py               # a stand-in ONNX session
├── unit/                    # letterbox math, cutoff, margin, decoding, model download
└── integration/             # the HTTP endpoints
src/zero-shot-deploy/tests/
├── conftest.py              # runs the service on the CPU (a Mac would pick its GPU)
├── helpers.py               # a stand-in BioCLIP that always sees one class, and a small classes list
├── unit/                    # state tiers and weights, the confidence cutoff, the answer, decoding, release download
└── integration/             # the HTTP endpoints
src/llm-rag/tests/
├── conftest.py              # a fake web and a fake Gemini; skips live-website tests unless asked
├── helpers.py, chat_fakes.py
├── unit/                    # chat logic, species tags, the regulation-discovery agent and its tools
└── integration/             # rag_service over HTTP, the index with a real ChromaDB, live websites (opt-in)
src/frontend/src/
├── App.test.jsx             # the app's screens and flow, with the API mocked
├── SignIn.test.jsx          # sign-in optional, required and off: Google's button and the API mocked
├── hooks/*.test.js          # sign-in state, the catch log (browser and account), routing
├── components/*.test.jsx    # one component on its own: catch panel, box editor, crop cards, explore, maps, log
└── lib/*.test.js            # formatting and rich-text helpers, the phone's location, photo re-encoding
```

## What the tests cover

Counts as of this writing; CI's run page shows the current ones.

| Suite | Unit | Integration | System | Line coverage |
|---|---:|---:|---:|---:|
| api-service | 42 | 100 | 5 | 97% |
| location-service | 52 | 8 | — | 88% |
| detector-service | 15 | 7 | — | 83% |
| zero-shot-deploy | 26 | 8 | — | 85% |
| llm-rag (rag-service, refresh job) | 108 | 26 (+61 live, opt-in) | — | 77% |
| frontend | 207 (Vitest) | | | 94% |

- **api-service.**
  - *Unit:* the rate limiter (client IP, window, per-client counts, cleanup); ID tokens for private services (only for `https://`, reused and refreshed); the Cloud Logging JSON format and severities; the request models; feedback storage (local files and bucket upload).
  - *Integration:* every endpoint's response shape and what it forwards; error mapping (`400`, `502`, `503`); size limits (`422`) and rate limits (`429`, `Retry-After`); CORS; one structured log entry per request, never with the question's text; `/feedback` with and without a bucket.
  - *Sign-in:* off (all open), optional (anonymous requests allowed, a bad or expired token still refused) and required (`401` without a valid token, `403` for an unverified or disallowed account); verified tokens cached, refused ones never.
  - *Catch log (`/log`):* each account sees and changes only its own catches, the account taken from the token, never the request; add, list, edit, delete one or all, import, the 300-catch cap, bad input, Firestore unavailable; a catch's spot (kept to ~10 m, moved, removed; half a spot or an unknown source refused); the Firestore store against a fake Firestore.
- **location-service.** *Unit:* 23 known points (state vs. federal waters at the 3 and 9 nm lines, council boundaries, the Great Lakes, Canada, the Bahamas); EXIF GPS and dates (JPEG and HEIC, edge cases such as no GPS or a blank fix); which date wins; manual choices. *Integration:* each endpoint's status codes and shapes.
- **detector-service.** *Unit:* mapping boxes back through the letterbox, clipping, the confidence cutoff and margin, several fish sorted with duplicates merged (NMS), loading or downloading the model. *Integration:* the endpoints, several boxes, the off switch, bad uploads.
- **zero-shot-deploy.** *Unit:* each class's location tier and weight, the confidence cutoff and `confirmed`, `top_k`, how a state changes the answer, image decoding, finding and downloading a release and its weights, refusing a release whose features don't match its classes. *Integration:* `/health` and `/predict` with `state` and `top_k`, bad requests.
- **llm-rag.** *Unit:* citation renumbering and merging, the first answer's format, state detection in questions, history trimming, species-tag fingerprints, the discovery agent and its tools, the refresh job (its gate, bucket sync, report, GitHub calls, and whole runs with stand-ins). *Integration:* rag-service's `/chat` and `/health` with a fake index and Gemini; publishing and fetching the index with a real in-process ChromaDB. *Live (opt-in):* every state agency's entry URL.
- **System (the running app).** The page is served and knows where the API is; CORS; **Flow 1:** a photo with GPS → Florida → crop box → species with the jurisdiction passed on → first answer → follow-up with history; **Flow 2:** a photo without GPS → the list of places → a federal choice → a question; bad input refused before it reaches a model.
- **frontend.** Two levels, like the backend:
  - *Flows* (`App.test.jsx`): the whole app with the API mocked: photo and skip paths, location and crop steps (including the phone's location for a photo just taken: used, confirmed near a boundary, offered before it's allowed, not used for an old photo), the library and camera buttons, chat with linked sources, retry, several fish in one photo or conversation, correcting the species, logging a catch from the chat or Explore, tabs, addresses and Back (including the log's map at `#/log/map`). These prove the screens chain together.
  - *Components* (`components/*.test.jsx`): one component with fake props, so a failure names the component and state: the catch panel, box editor, crop cards, explore screen and maps (Leaflet faked: the tap-to-pin map, and the catch map's pins, placing, moving by tap or drag, removing), log screen (the log form's location from a photo, the phone or **Pick on map**; the List | Map switch; saving a moved pin with the waters it's in).
  - *Sign-in* (`SignIn.test.jsx`, `hooks/useAuth.test.js`): optional (the default: the app opens directly, signing in moves the log to the account, an ended session carries on signed out), required (the sign-in screen first, refused or expired accounts turned away, sign-out) and off. Google's script is faked.
  - *Hooks and helpers* (`hooks/*.test.js`, `lib/*.test.js`): the catch log in the browser and in the account (with spots), formatting and rich-text helpers, the CSV export, the phone's location (permission, "just taken", when to confirm), and the metadata-free photo copy sent with a correction.

## Running the tests yourself

All commands run from the repo root unless a `cd` says otherwise.

### Fastest: with uv, on your machine

Needs [uv](https://docs.astral.sh/uv/) (`pip install uv`). Each service has its own environment:

```bash
cd src/api-service && uv run pytest                 # unit + integration (system tests skip: app not running)
uv run pytest tests/unit -v                         # one level
uv run pytest tests/integration/test_api.py -v      # one file
uv run pytest -k rate_limit -v                      # tests whose name matches
```

The same works in `src/location-service`, `src/detector-service`, `src/zero-shot-deploy` and `src/llm-rag`. The live-website tests in
llm-rag are skipped unless you ask for them: `RUN_NETWORK_TESTS=1 uv run pytest -rs`.

### Exactly as CI does: in the service's Docker image

```bash
docker build --target test -t poisson-api-service:test src/api-service
docker run --rm poisson-api-service:test                                  # all its tests
docker run --rm poisson-api-service:test pytest tests/unit -v             # one level
```

| Service | Build the test image |
|---|---|
| api-service | `docker build --target test -t poisson-api-service:test src/api-service` |
| location-service | `docker build --target test -t poisson-location-service:test src/location-service` |
| detector-service | `docker build --target test -t poisson-detector-service:test src/detector-service` |
| rag-service | `docker build -f src/llm-rag/Dockerfile.rag-service --target test -t poisson-rag-service:test src/llm-rag` |
| zero-shot-deploy | `docker build -f src/zero-shot-deploy/Dockerfile.cpu --target test -t poisson-zero-shot-deploy:test src/zero-shot-deploy` |

### System tests: the running app

```bash
docker compose -f docker-compose.ci.yml up -d --build --wait     # frontend, API, location-service, stand-ins
mkdir -p test-results
docker compose -f docker-compose.ci.yml run --rm system-tests    # the user flows (writes test-results/system.xml)
docker compose -f docker-compose.ci.yml down
```

While it's up, the app is at **http://localhost:8080** and the API at **http://localhost:9000** (docs at
`/docs`), so you can also click through it in a browser. The species is always "dolphin" and the chat answers
are canned, since the models are stand-ins. It uses the same ports as the full app: stop that first
(`docker compose down`).

The system tests check the stand-ins' canned answers, so they're meant for `docker-compose.ci.yml`, not the
full app. To check the full app with the real models (needs the keys in `../secrets`), use the end-to-end
pipeline's check instead: `pipeline/README.md`.

### Frontend

```bash
cd src/frontend
npm ci
npm test                 # Vitest, once
npm run test:coverage    # with coverage: terminal table, and coverage/index.html
npm run lint             # ESLint
npm run build            # production build
```

## Coverage

```bash
cd src/api-service && uv run pytest tests/unit tests/integration --cov --cov-report=term-missing --cov-report=html
open htmlcov/index.html   # line-by-line: what ran and what didn't
```

In Docker, as CI does it: `docker run --rm poisson-api-service:test pytest tests/unit tests/integration --cov --cov-fail-under=70`.

**The minimum is 70% line coverage for each backend service**, the course's requirement for API and backend
code (api-service, location-service,
detector-service, zero-shot-deploy, rag-service), measured over its unit and integration tests together; CI fails below it
(`--cov-fail-under=70`). What's measured is set in each service's `pyproject.toml` under
`[tool.coverage.run]`:

- api-service: the `api/` package.
- location-service, detector-service, zero-shot-deploy: the service modules (not the tests).
- llm-rag: everything rag-service runs, plus the regulation-discovery tools. The pipeline entry points
  `cli.py` and `chunking.py` are left out: they call Vertex AI and GCS end to end and are exercised by the
  end-to-end pipeline (`pipeline/`), not unit tests.

The frontend's coverage is reported but has no minimum (not required for the frontend).

## Linting and formatting

| Check | Run it | Fix it |
|---|---|---|
| Python lint (Ruff, `ruff.toml`) | `uvx ruff check .` | `uvx ruff check . --fix` |
| Python format (Ruff) | `uvx ruff format --check .` | `uvx ruff format .` |
| Frontend lint (ESLint, `src/frontend/eslint.config.js`) | `cd src/frontend && npm run lint` | `npm run lint -- --fix` |
| Everything, as on commit | `pre-commit run --all-files` | the same command fixes what it can |

To have the checks run on every commit: `pip install pre-commit && pre-commit install` (once, from the repo
root). A commit with a problem is stopped; the hooks fix what they can (formatting, whitespace), so `git add`
the changes and commit again.

## The CI pipeline

`.github/workflows/ci.yml` runs on every push to any branch, on pull requests into `main`, and by hand
(**Actions → CI → Run workflow**).

```
lint ──────────────────┐
frontend ──────────────┤
build ─┬─ unit-tests ──┤
       ├─ integration ─┼─ test-summary
       ├─ coverage ────┤
       └─ system-tests ┘
```

| Job | What it does |
|---|---|
| **lint** | `ruff check` and `ruff format --check` on all Python code |
| **frontend** | `npm ci`, ESLint (no warnings allowed), Vitest with coverage, `npm run build` |
| **build** | Builds each Python service's `test` image once (api-service, location-service, detector-service, rag-service, zero-shot-deploy), with layer caching, and shares it with the next jobs |
| **unit-tests** | `pytest tests/unit` in each service's image |
| **integration-tests** | `pytest tests/integration` in each service's image |
| **coverage** | `pytest tests/unit tests/integration --cov --cov-fail-under=70` in each image; HTML report saved |
| **deployment** | `./docker-shell.sh ./scripts/check.sh` in `src/deployment`: shellcheck on the deployment scripts, Ruff on the Pulumi programs, and a render of the Kubernetes YAML (`kubectl kustomize k8s/gke`); no Google Cloud key |
| **system-tests** | Starts `docker-compose.ci.yml`, checks http://localhost:8080 and http://localhost:9000 answer, runs `tests/system`, prints every container's log, stops the app |
| **test-summary** | A table of every job's result; fails the run if any job failed |

**Where to see results.** On GitHub: **Actions** → the run. The run's summary page has a table for each
job (tests passed, failed, skipped; coverage %), and **Artifacts** at the bottom has the JUnit XML reports
and the HTML coverage reports (`coverage-<service>`, `reports-frontend`) to download. Each commit and pull
request shows ✅ or ❌, and the README's badge shows `main`'s latest result.

**Reproducing a CI failure.** Each job's commands are the ones in [Running the tests yourself](#running-the-tests-yourself):
the same images, the same pytest arguments. Run the failing job's commands locally.

## What isn't tested in CI, and why

| Not in CI | Why | How it's checked instead |
|---|---|---|
| The real models: BioCLIP 2 in zero-shot-deploy (its tests stub the model), cnn-deploy, and the real rag-service answering with Gemini | Need GCP credentials, a 1.7 GB model and a ChromaDB index | `pipeline/check.py`: the end-to-end pipeline runs the whole app and sends a photo and questions through it, locally or against Cloud Run after a deploy (`pipeline/README.md`) |
| The data and training pipelines (image-preprocessing, zero-shot, fish-detection, cnn-training) | Need the datasets, GPUs and cloud storage | Linted in CI. Checked by their own steps: the leakage audit (`python cli.py --audit`), evaluation reports, W&B metrics |
| The live agency websites (llm-rag) | Slow, and fail when a site is down | Opt-in: `RUN_NETWORK_TESTS=1 pytest -rs` |
| Notebooks | Exploration, not app code | Excluded from linting (`ruff.toml`) |

## Adding a test

- **Which folder.** Does it call one function or class directly? `unit/`. Does it go through a service's
  FastAPI app (`TestClient`) or use a real database? `integration/`. Does it need the running app? `system/`.
- **Names.** pytest finds `test_*.py` files and `test_*` functions. File names must be unique within a
  service, even across `unit/` and `integration/`.
- **Shared fakes.** Put shared fixtures in the service's `tests/conftest.py` and shared helpers in
  `tests/helpers.py` (importable from any test, since `tests/` is on pytest's path).
- **No real cloud calls.** Replace them with `monkeypatch` (see the existing tests for GCS, Gemini and
  ChromaDB stand-ins). In llm-rag, a test that needs the internet is marked `@pytest.mark.network`, which
  skips it unless `RUN_NETWORK_TESTS=1`.
- **Before pushing:** `uv run pytest` in the service, and `pre-commit run --all-files`.
