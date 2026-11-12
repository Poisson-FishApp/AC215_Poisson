# Poisson
Fishing species identification and regulations guidance

**Authors:** Emily Weng, Katelyn Power, & Adriana Manjon

Poisson helps anglers decide what to do with a fish they've caught. Take a photo, and the app identifies the species and explains the fishing regulations that apply to it, with sources. Then keep asking questions in a chat ("What's the bag limit in Georgia?").

Currently hosted here: https://frontend-rzyudnmtea-uc.a.run.app/


## Contents

- [Changes since Milestone 2](#changes-since-milestone-2)
- [Current status](#current-status)
- [How it fits together](#how-it-fits-together)
- [Repository structure](#repository-structure)
- [Getting started](#getting-started)
- [Running the app](#running-the-app)
- [Running the data pipelines](#running-the-data-pipelines)
- [End-to-end pipeline](#end-to-end-pipeline)
- [Running on a GCP VM](#running-on-a-gcp-vm)
- [Deploying to Cloud Run](#deploying-to-cloud-run)
- [Using the deployed API](#using-the-deployed-api)
- [Monitoring](#monitoring)
- [Configuration](#configuration)
- [Data and versioning](#data-and-versioning)
- [Components](#components)
- [Testing](#testing)
- [Troubleshooting](#troubleshooting)
- [Project proposal](#project-proposal)

## Changes since Milestone 2

**Deployment (Cloud Run).** The whole app now runs on Cloud Run in `us-central1`, deployed with one script (`deploy.sh`; see [Deploying to Cloud Run](#deploying-to-cloud-run)):
- six services: `frontend` and `api-service` public; `rag-service`, `zero-shot-deploy`, `location-service` and `detector-service` private, called by the API with Google ID tokens (`src/api-service/api/service_auth.py`), each with its own service account and only the roles it needs;
- images built by Cloud Build and stored in Artifact Registry. New images for Cloud Run: a **CPU-only classifier** (`src/zero-shot-deploy/Dockerfile.cpu`, 1.6 GB instead of 18 GB; Cloud Run has no GPU quota here) and a **server-only chat image** (`src/llm-rag/Dockerfile.rag-service`);
- the chat index is **embedded in rag-service**: `cli.py --publish-index` builds it and uploads it to `gs://rag-regulation-docs/chromadb/`, and rag-service downloads the pinned version at startup, so no database server is needed;
- the frontend's API address is set per deployment (`src/frontend/config.js`, written at startup by `serve.sh`).

**Monitoring.** Every API request is logged as a structured Cloud Logging entry (path, status, latency, each downstream call, the model's answer), and unexpected errors go to Error Reporting. See [Monitoring](#monitoring).

**API.**
- `/chat` is connected to the RAG (`rag-service`), with the identified species, its `rag_keys`, the location and the conversation;
- new `/detect` (auto-crop preview) and location endpoints (`/locate`, `/locate/photo`, `/jurisdictions`);
- `/chat` is **size-limited** (questions up to 1,000 characters, at most 20 history turns, ...) and **rate-limited** (10 questions a minute per client), since it spends Gemini calls;
- 42 tests (`src/api-service/tests/`). Example calls in [Using the deployed API](#using-the-deployed-api).

**Fish identification.**
- The classifier is now the **zero-shot BioCLIP 2 classifier** (`src/zero-shot`, `src/zero-shot-deploy`) instead of the CNN: ~1,970 species from the regulations plus the species GBIF records near anglers in each state and federal-waters region, weighed by where the fish was caught. 77.5% on iNaturalist test photos at their real location. Data versioned with DVC (`zero_shot_data_v*`), releases published to `gs://poisson-app/models/zero-shot/`.
- **Location service** (`src/location-service`): the jurisdiction (state, federal waters, outside US waters) and catch date from the photo's GPS, the device or a list.
- **Auto-crop detector** (`src/fish-detection`, `src/detector-service`): a YOLO fish detector, retrained on iNaturalist angler photos pseudo-labelled with YOLO-World, tracked with Weights & Biases; the app asks the angler to confirm the crop.
- Image dataset v3: fishnet, large-scale-fish and iNaturalist, 77 classes and 206,617 crops.

**Regulations chat (RAG).**
- Documents v4 (`rag_docs_v4`): Florida, Texas saltwater, Alabama limits, Georgia 2026–27.
- Agentic document discovery (`cli.py --discover`): Gemini searches agency sites for new regulation documents, for review.
- **Species tags:** Gemini lists the species each chunk names, resolved against ITIS into a species list (DVC tags `species_v0` to `species_v1.2`; v1.2 resolves names that mean different fish in different states, e.g. "rockfish"). Chunks are tagged with the classifier's class keys, so a question about the identified fish prefers its rules.
- All tuning parameters in one file (`src/llm-rag/rag_config.py`); answers use the conversation so far, and cite only the sources they use.

## Current status

| Component | Folder | Status |
|---|---|---|
| Web app | `src/frontend` | Working UI: photo upload or skip → where and when it was caught (from the photo, the device, or a list) → species → chat. Calls the API service. |
| API service | `src/api-service` | Working FastAPI service with `/predict`, `/chat`, `/locate`, `/locate/photo`, `/jurisdictions` and `/health`. `/predict` forwards the photo and its location to `zero-shot-deploy` (or `cnn-deploy` with `CLASSIFIER=cnn`). `/chat` forwards the question, species, location and conversation to `rag-service` and returns its cited answer. |
| Zero-shot classifier pipeline | `src/zero-shot` | Working: BioCLIP 2 choosing between ~1,970 species, built from the regulations' species and the species GBIF records near anglers in each state and federal-waters region, with location tiers. Data versioned with DVC (`zero_shot_data_v*`); publishes releases to `gs://poisson-app/models/zero-shot/`. **77.5% on iNaturalist test photos at their real location** (68.9% without). |
| Fish identifier | `src/zero-shot-deploy` | Working container: serves the newest zero-shot release (`POST /predict` with an optional jurisdiction); the app's default identifier. Uses an NVIDIA GPU on the VM, and the CPU on Cloud Run (`Dockerfile.cpu`). |
| Location service | `src/location-service` | Working container: the regulatory jurisdiction (state, federal waters, or outside US waters) and catch date, from the photo's GPS, the device's GPS or the angler's choice. |
| Regulation RAG pipeline | `src/llm-rag` | Working: downloads regulations, chunks, embeds with Gemini, loads ChromaDB, and answers questions with state and species filtering and citations, from the command line and for the app (`rag-service`, port 8005). |
| Image data pipeline | `src/image-preprocessing` | Working: builds the training dataset (25 classes, 57,627 crops), uploaded to GCS and versioned with DVC (`dataset_v2`). |
| CNN training | `src/cnn-training` | Working container: MobileNetV2 transfer learning (head, then fine-tuning) on the dataset in `gs://poisson-app/combined`, tracked with Weights & Biases. Uploads each run to `gs://poisson-app/models/`. First full run: **60.5% test accuracy**, overfitting; next steps in its README. |
| CNN deployment | `src/cnn-deploy` | Working container, **kept but no longer the default**: loads the newest trained CNN from the bucket and serves `POST /predict` when the app runs with `CLASSIFIER=cnn --profile cnn`. |
| End-to-end pipeline | `pipeline/` | Working: one `docker compose` command rebuilds the RAG index, runs the zero-shot pipeline (or trains a quick CNN, in the CNN version), starts the app and sends a sample photo, its location and a question through it. |
| Cloud deployment | `deploy.sh` | Working: all six services on Cloud Run, with structured request logging (see [Deploying to Cloud Run](#deploying-to-cloud-run) and [Monitoring](#monitoring)). The app also runs on a GCP VM with the compose files (`docker-compose.gcp.yml`, see [Running on a GCP VM](#running-on-a-gcp-vm)). Screenshots in `screenshots/`. |

**Why the switch from the CNN:** the CNN's 25 classes come from its training datasets (Kaggle market fish and Fishnet longline-vessel species) and miss common recreational species such as largemouth bass. The zero-shot model needs no training data, so its classes can follow where anglers fish. **Known gaps:**
- photos of a person holding a fish can mislead it: cropping to the fish helps and is to be tested;
- species no regulation covers get "cannot confirm" answers.

## How it fits together

```
                          ┌────────────────────┐
  browser  ─────────────► │ frontend  :8080    │  static HTML/CSS/JS
                          └─────────┬──────────┘
                                    │ /locate* (photo, GPS or choice)  /predict (photo + location)  /chat
                          ┌─────────▼──────────┐
                          │ api-service :9000  │  FastAPI
                          └─┬──────────┬─────┬─┘
                   /locate* │ /predict │     │ /chat: question, rag_keys, location, date, history
  ┌─────────────────────────▼┐ ┌───────▼─────────────────┐ ┌─▼─────────────────────────────────┐
  │ location-service :8003   │ │ zero-shot-deploy :8002  │ │ rag-service :8005 (llm-rag)       │
  │ jurisdiction + catch date│ │ BioCLIP 2, ~1,970 classes│ │ → ChromaDB :8000 + Gemini         │
  └─────────────▲────────────┘ └───────▲─────────────────┘ └─────────────▲─────────────────────┘
                │                       │                                │ ChromaDB loaded by
                │ jurisdictions.geojson │ classes, text features, weights
                └──── gs://poisson-app/models/zero-shot/<release>/, models/bioclip-2/
                                        │ published by
                          ┌─────────────┴────────────────┐  ┌─────┴──────────────────────────────┐
                          │ zero-shot pipeline           │  │ llm-rag pipeline                   │
                          │ regulations' species + GBIF  │  │ eCFR + state docs → chunks →       │
                          │ records → classes, location  │  │ embeddings (docs in                │
                          │ tiers (DVC: zero_shot_data_v*)│  │ gs://rag-regulation-docs, DVC)     │
                          └──────────────────────────────┘  └────────────────────────────────────┘

  Kept for now (CLASSIFIER=cnn --profile cnn): image-preprocessing → cnn-training → cnn-deploy :8001
```

The data pipelines run on demand. The frontend, API service, fish identifier (`zero-shot-deploy`), location service, regulation chat (`rag-service`) and ChromaDB are the long-running app.

## Repository structure

```
Poisson/
├── docker-compose.yml          # every container, run from the repo root
├── docker-compose.gcp.yml      # overrides for a GCP VM (credentials from the VM, not key files)
├── pipeline/                   # end-to-end pipeline: check.sh, sample_input/, output/, logs/
├── screenshots/                # UI and GCP deployment screenshots
├── README.md
└── src/
    ├── frontend/               # web app: index.html, styles.css, main.js, api.js
    ├── api-service/            # FastAPI backend: api/main.py, tests/
    ├── llm-rag/                # regulation RAG: cli.py, chunking.py, regs_data_input/ (downloaders),
    │                           #   docs.dvc (versioned documents), logs/ (example runs)
    ├── image-preprocessing/    # image dataset pipeline: cli.py, datasets.py,
    │                           #   data/processed/combined.dvc (versioned dataset)
    ├── zero-shot/              # zero-shot classifier pipeline: cli.py, gbif_pools.py, jurisdictions.py,
    │                           #   evaluate.py, release.py; geo/fishbase/gbif .dvc (versioned data)
    ├── zero-shot-deploy/       # fish identifier server (the app's default): zero_shot_deploy.py
    ├── location-service/       # jurisdiction + catch date: location_service.py, locate.py, tests/
    ├── cnn-training/           # training container: cnn_training.py, logs/ (training run logs),
    │                           #   poisson_cnn.ipynb (original notebook)
    └── cnn-deploy/             # CNN prediction server (kept, not the default): cnn_deploy.py
```

Each service folder has its own `Dockerfile`, dependencies (`pyproject.toml` + `uv.lock` for the Python services) and `README.md`. The frontend, API and the two data pipelines also have a `docker-shell.sh` shortcut.

## Getting started

### Prerequisites

- **Docker Desktop** (or Docker Engine) with Compose v2.24 or newer: `docker compose version` should work.
- **Access to the GCP project `ac215-poisson`** and its buckets, for the data pipelines and CNN training. The app needs it too: `cnn-deploy` downloads the trained model from `gs://poisson-app/models/` at startup.
- **On Windows:** run the commands in Git Bash. The `docker-shell.sh` scripts handle Git Bash's path conversion; when typing `docker` commands that contain container paths yourself, put `MSYS_NO_PATHCONV=1` in front.
- **Keep the repo out of iCloud-synced folders** (Desktop/Documents on a Mac): Docker can't read files iCloud has offloaded.

### Service account keys

Keys never go in the repo. Put them in a `secrets/` folder **next to** the repo folder; `docker-compose.yml` mounts it at `/secrets` in the containers that need it:

```
parent-folder/
├── Poisson/                       # this repo
└── secrets/
    ├── llm-service-account.json   # llm-rag: Vertex AI (Gemini) + read/write gs://rag-regulation-docs
    ├── data-service-account.json  # image-preprocessing, cnn-training, cnn-deploy: read/write gs://poisson-app
    └── wandb.txt                  # cnn-training: Weights & Biases API key, on one line
```

Ask a project owner for the keys.

## Running the app

From the repo root:

```bash
docker compose up --build
```

This builds and starts:

| Service | Address | Notes |
|---|---|---|
| `frontend` | http://localhost:8080 | Open this in a browser |
| `api-service` | http://localhost:9000 | Interactive docs at http://localhost:9000/docs, health check at `/health` |
| `zero-shot-deploy` | http://localhost:8002 | The fish identifier `api-service`'s `/predict` forwards to: BioCLIP 2 with the newest zero-shot release. Needs `data-service-account.json` and a published release in `gs://poisson-app/models/zero-shot/` |
| `location-service` | http://localhost:8003 | Where and when the fish was caught, for `/locate*`. Uses the same release's `jurisdictions.geojson` |
| `rag-service` | http://localhost:8005 | The regulation chat `api-service`'s `/chat` forwards to: retrieval from ChromaDB plus a Gemini answer with cited sources (`src/llm-rag/rag_service.py`). Needs `llm-service-account.json` and a ChromaDB index built with `python cli.py --pipeline` |
| `chromadb` | http://localhost:8000 | Vector database (`chromadb/chroma:1.1.0`), data in `src/llm-rag/docker-volumes/chromadb` |

- **Mounted folders:** the frontend and API folders are mounted into their containers, so frontend edits show up on page reload and API code edits restart the server automatically. The model servers aren't mounted: rebuild them (`docker compose up --build`) after changing their code.
- **Startup:** `zero-shot-deploy` downloads the BioCLIP 2 weights (1.7 GB) the first time it starts, into a Docker volume, and loads them on every start. Until `curl localhost:8002/health` answers, photo uploads return "The fish identifier is not available right now" (`503`). On a Mac it runs on CPU (about a second per photo); on the GCP VM it uses the GPU.
- **With the CNN instead** (kept for now): `CLASSIFIER=cnn docker compose --profile cnn up --build` also starts `cnn-deploy` (http://localhost:8001, needs a trained model in `gs://poisson-app/models/`), and `/predict` forwards to it. The CNN ignores the location.

Stop with Ctrl+C, or from another terminal:

```bash
docker compose down
```

Shortcuts: `sh src/frontend/docker-shell.sh` starts the whole app; `sh src/api-service/docker-shell.sh` starts everything except the frontend.

## Running the data pipelines

The pipeline containers are in the `pipelines` compose profile, so `docker compose up` doesn't start them. Start them on demand with `docker compose run`, which builds the image if needed. The two data pipelines open a shell in their container; add `--pipeline` to the shortcut script to run the whole pipeline first.

**Regulation RAG pipeline** (`src/llm-rag`, needs `llm-service-account.json`):

```bash
sh src/llm-rag/docker-shell.sh
```

Same as `docker compose run --rm --build llm-rag-cli bash`. It also starts ChromaDB and mounts `gs://rag-regulation-docs/docs` inside the container with gcsfuse, which is why this container is `privileged`. Inside it:

| Command | Does |
|---|---|
| `python cli.py --download` | Downloads Title 50 (fishing Parts) and the regional documents into the bucket |
| `python cli.py --pipeline` | Chunk → embed → load into ChromaDB |
| `python cli.py --query` / `--chat` | Search the documents / ask a question with cited sources |

**Image pipeline** (`src/image-preprocessing`, needs `data-service-account.json`, ~15 GB free disk for a full run):

```bash
sh src/image-preprocessing/docker-shell.sh --pipeline
```

Same as `docker compose run --rm --build image-preprocessing-cli` running `python cli.py --pipeline`: download → manifest → crop → audit → combine → upload to `gs://poisson-app/combined/`.

**CNN training** (`src/cnn-training`, needs `data-service-account.json` and `wandb.txt`):

```bash
docker compose run --rm cnn-training
```

Unlike the other two, this runs training directly instead of opening a shell: head, then fine-tuning, on the defaults (15 + 10 epochs, about 3.5 hours on CPU). It mounts `gs://poisson-app/combined` with gcsfuse, logs each phase to Weights & Biases, and uploads the models to `gs://poisson-app/models/experiment_<timestamp>/`, where `cnn-deploy` picks up the newest one. Add arguments to override the defaults, e.g. a quick smoke test:

```bash
docker compose run --rm cnn-training python cnn_training.py --head-epochs 1 --ft-epochs 1
```

Local copies of each run's outputs go to `src/cnn-training/experiments/`. See its README for every option and for saving the console log.

The llm-rag and image pipeline containers mount the whole repo at `/poisson`, so DVC inside them can find `.git`. See each folder's README for every step and option.

## End-to-end pipeline

One command runs everything in order: rebuild the RAG index, train a quick 1+1-epoch CNN, start the app with that model, and send a sample photo and a question through it. It needs all three secrets files.

```bash
docker compose --profile pipeline up --build --exit-code-from pipeline-check
```

Outputs go to `pipeline/output/` and logs to `pipeline/logs/`. See [pipeline/README.md](pipeline/README.md).

## Running on a GCP VM

On a Compute Engine VM with an attached service account that can use Vertex AI and read/write both buckets, no key files are needed: stack `docker-compose.gcp.yml` on the base file, which unsets `GOOGLE_APPLICATION_CREDENTIALS` so the Google libraries use the VM's credentials. Only `wandb.txt` still has to be in `../secrets` (for training).

```bash
docker compose -f docker-compose.yml -f docker-compose.gcp.yml up -d --build
```

The frontend calls the API on port 9000 of whatever host the page was opened from, so the API has to allow that origin. Put it in a `.env` file at the repo root (not committed):

```
ALLOWED_ORIGINS=http://<VM external IP>:8080
```

Ports 8080 and 9000 must be open in the VM's firewall. The same `-f ... -f ...` prefix works for `run` (pipelines) and for the end-to-end pipeline.

## Deploying to Cloud Run

`deploy.sh` deploys the services to Cloud Run in `us-central1`, the buckets' region. Images are built by Cloud Build from the uploaded source and stored in Artifact Registry (`us-central1-docker.pkg.dev/ac215-poisson/poisson`). Run it from the repo root with `gcloud` logged in:

```bash
./deploy.sh setup             # once: APIs, the Artifact Registry repository, service accounts and roles
./deploy.sh rag-service       # build and deploy the regulation chat
./deploy.sh location-service  # build and deploy the location lookup
./deploy.sh zero-shot-deploy  # build and deploy the fish identifier (CPU only)
./deploy.sh detector-service  # build and deploy the auto-crop detector
./deploy.sh api-service       # build and deploy the API, pointed at the services already deployed
./deploy.sh frontend          # build and deploy the web app, pointed at the API
```

Deploy the services api-service calls first, then api-service, then the frontend. Rerun api-service after deploying another service it calls: it looks up their URLs at deploy time. The frontend's URL (printed at the end) is the app.

| Service | Image | Settings |
|---------|-------|----------|
| `rag-service` | `src/llm-rag/Dockerfile.rag-service`: only the chat server, without the pipeline image's gcsfuse mount (images from a Dockerfile with another name are built with `cloudbuild.dockerfile.yaml`) | 1 CPU, 1 GiB, private. Runs as the `rag-service` service account (Vertex AI, read-only on `gs://rag-regulation-docs`). At startup it downloads the species lists and the pinned index (`RAG_INDEX`, see [Data and versioning](#data-and-versioning)) into `/tmp`, in about 15–40 s |
| `api-service` | `src/api-service/Dockerfile` | 1 CPU, 512 MiB, public (the browser calls it). Runs as the `api-service` service account, which `deploy.sh` lets invoke each deployed service; every forwarded request carries an ID token for it (`api/service_auth.py`). `ALLOWED_ORIGINS` is the deployed frontend's addresses |
| `location-service` | `src/location-service/Dockerfile` | 1 CPU, 512 MiB, private. Runs as the `location-service` service account (read-only on `gs://poisson-app`). Downloads `jurisdictions.geojson` from the zero-shot release at startup; `deploy.sh` pins the newest release (or `ZERO_SHOT_RELEASE`), so it matches the classifier's |
| `zero-shot-deploy` | `src/zero-shot-deploy/Dockerfile.cpu`: PyTorch's CPU builds instead of the CUDA ones (1.6 GB instead of 18 GB); everything else from `uv.lock` | 4 CPU, 8 GiB, private. Runs as the `zero-shot-deploy` service account (read-only on `gs://poisson-app`). Downloads the pinned release (the same as location-service's) and the BioCLIP 2 weights at startup; about 2 s a photo |
| `detector-service` | `src/detector-service/Dockerfile` | 1 CPU, 1 GiB, private. Runs as the `detector-service` service account (read-only on `gs://poisson-app`). Downloads the ONNX detector (`DETECTOR_MODEL`) at startup |
| `frontend` | `src/frontend/Dockerfile` | 1 CPU, 256 MiB, public. `serve.sh` writes api-service's URL into `config.js` at startup; `deploy.sh frontend` then adds the frontend's addresses to api-service's `ALLOWED_ORIGINS` |

The index is pinned in `deploy.sh`, so publishing a new one with `cli.py --publish-index` changes nothing until it's deployed on purpose (`RAG_INDEX=index_<timestamp> ./deploy.sh rag-service`). The services are private; check one with an identity token:

```bash
curl -H "Authorization: Bearer $(gcloud auth print-identity-token)" <service URL>/health
```

## Using the deployed API

The API is public; the other services are only reachable through it. Get its URL:

```bash
API=$(gcloud run services describe api-service --project ac215-poisson --region us-central1 --format 'value(status.url)')
```

Ask a regulations question (with the species and the location of the catch, as the app sends them):

```bash
curl -s -X POST "$API/chat" -H "Content-Type: application/json" -d '{"message": "What is the size and bag limit?", "species": "striped bass", "rag_keys": ["striped_bass"], "location": {"jurisdiction": "Virginia", "kind": "state"}}'
```

Identify the fish in a photo, caught in Georgia:

```bash
curl -s -X POST "$API/predict" -F "file=@pipeline/sample_input/mahi_mahi.jpg" -F "jurisdiction=Georgia"
```

The choices for the location, and the jurisdiction of a point (latitude, longitude):

```bash
curl -s "$API/jurisdictions"
```

```bash
curl -s -X POST "$API/locate" -H "Content-Type: application/json" -d '{"latitude": 27.98, "longitude": -83.60}'
```

Every endpoint, with its request and response fields and error codes, is in [src/api-service/README.md](src/api-service/README.md); the interactive docs are at `$API/docs`. After a while without requests the services scale to zero, so the first photo takes up to a couple of minutes (zero-shot-deploy downloads and loads BioCLIP 2) and the first question up to a minute.

## Monitoring

All services run on Cloud Run, which sends whatever they print to **Cloud Logging** and records request counts, latencies, instance counts, CPU and memory as **metrics**.

| What | Where it comes from | Fields |
|---|---|---|
| **Every API request** (except `/health`) | `src/api-service/api/monitoring.py`: one JSON line per request, which Cloud Logging stores as a structured entry | `method`, `path`, `status`, `latency_ms`; `calls`: each service the request went to, with its `status` (or `unreachable`) and `latency_ms`; `/predict`: `species`, `confidence`, `confirmed`, `tier`, `jurisdiction`, `image_kb`; `/detect`: `found`, `confidence` (and, in `calls`, whether detector-service was reachable — the crop step degrades to `enabled: false` instead of failing); `/chat`: `species`, `jurisdiction`, `question_chars`, `history_turns`, `sources`. Never the question's text, the photo or the caller's IP |
| Severity | the same entries | `ERROR` for 5xx (a service down or failing), `WARNING` for 429 (rate limit), `INFO` otherwise |
| **Unexpected errors** | the same entries, with the stack trace | Grouped in **Error Reporting** |
| Each chat answer | `rag-service`: one line per question | the states searched, the species, chunks retrieved and cited |
| Startup | every service | the model, release or index it loaded (e.g. `Using embedded index index_...`, `Loaded release_... on cpu`) |
| Every HTTP request, every service | Cloud Run itself | status, latency, size; Cloud Run's request log, which the API's entries are grouped under (by trace ID) |

**In the Cloud Console** (project `ac215-poisson`):
- **Cloud Run** → a service → **Logs**: its recent entries. **Metrics**: request count, latency, instance count (scaling to zero), CPU and memory.
- **Logging → Logs Explorer**: search across services. For example, failed API requests:
  ```
  resource.type="cloud_run_revision"
  resource.labels.service_name="api-service"
  jsonPayload.status>=500
  ```
  Slow answers: `jsonPayload.path="/chat" AND jsonPayload.latency_ms>10000`. Photos the model couldn't confirm: `jsonPayload.path="/predict" AND jsonPayload.confirmed=false`.
- **Error Reporting**: unexpected errors, grouped by stack trace, with how often each happens.

**From the terminal:**

```bash
gcloud run services logs read api-service --project ac215-poisson --region us-central1 --limit 50
```

```bash
gcloud logging read 'resource.type="cloud_run_revision" AND jsonPayload.status>=500' --project ac215-poisson --limit 20
```

Locally, `docker compose logs api-service` shows the same JSON lines.

## Configuration

Settings live in `docker-compose.yml`. The project and bucket names can be overridden from your shell or a `.env` file at the repo root (don't commit it):

| Variable | Default | Used by |
|---|---|---|
| `GCP_PROJECT` | `ac215-poisson` | llm-rag, image-preprocessing, cnn-deploy |
| `RAG_BUCKET_NAME` | `rag-regulation-docs` | llm-rag (mounted with gcsfuse) |
| `IMAGE_BUCKET_NAME` | `poisson-app` | image-preprocessing (upload target), cnn-training (dataset mounted with gcsfuse, models uploaded), cnn-deploy (models downloaded) |
| `ALLOWED_ORIGINS` | `http://localhost:8080,http://127.0.0.1:8080` | api-service, only with `docker-compose.gcp.yml`: browser origins allowed to call the API (CORS) |
| `CLASSIFIER` | `zero-shot` | api-service: the fish identifier `/predict` uses, `zero-shot` or `cnn` (then also `--profile cnn`) |
| `CHROMADB_PATH` | unset | rag-service: set it (e.g. `/tmp/chromadb`) to open the regulation index in-process instead of calling the ChromaDB server; it's downloaded at startup (Cloud Run, Kubernetes). See [Embedded index](src/llm-rag/README.md#embedded-index-cloud-run-kubernetes) |
| `RAG_INDEX` | `latest` | rag-service with `CHROMADB_PATH`: the published index to serve (`index_<timestamp>`, from `cli.py --publish-index`); pin it for anything users see |
| `ZERO_SHOT_RELEASE` | `latest` | zero-shot-deploy and location-service: the zero-shot release to serve (`release_<timestamp>`); pin it for anything users see |

Set directly in `docker-compose.yml`:

| Setting | Value |
|---|---|
| `GOOGLE_APPLICATION_CREDENTIALS` | `/secrets/llm-service-account.json` (llm-rag), `/secrets/data-service-account.json` (image-preprocessing, cnn-training, cnn-deploy, zero-shot, zero-shot-deploy, location-service) |
| `ZERO_SHOT_DEPLOY_URL`, `CNN_DEPLOY_URL` (api-service) | `http://zero-shot-deploy:8002`, `http://cnn-deploy:8001`: where `/predict` forwards the photo, by `CLASSIFIER` |
| `LOCATION_SERVICE_URL` (api-service) | `http://location-service:8003`: where `/locate`, `/locate/photo` and `/jurisdictions` forward |
| `MODEL_EXPERIMENT`, `MODEL_NAME` (cnn-deploy) | Commented out, so the newest `experiment_*` and `MobileNetV2_finetuning` are served. Uncomment to pin a model. |

RAG settings (Gemini models, temperature, system instruction, chunk sizes, embedding size, number of chunks retrieved) are all in `src/llm-rag/rag_config.py`; see [Tuning the RAG](src/llm-rag/README.md#tuning-the-rag). Which Title 50 Parts to download is set in `src/llm-rag/regs_data_input/title50download.py`.

## Data and versioning

| Location | Contents |
|---|---|
| `gs://poisson-app/combined/` | Latest processed image dataset: `images/{train,val,test}/<class>/`, `manifest.csv`, `labels.json` |
| `gs://poisson-app/dvc_store/` | DVC versions of the image dataset |
| `gs://poisson-app/models/experiment_<timestamp>/` | Trained CNNs, one folder per `cnn-training` run: `MobileNetV2_{head_only,finetuning}.keras`, `labels.json`, metrics, training curves, `data_details.json` |
| `gs://rag-regulation-docs/docs/` | Latest regulation documents: `title50/`, `regional_regulations/` (with `manifest.csv`) |
| `gs://rag-regulation-docs/dvc_store/` | DVC versions of the regulation documents |
| `gs://rag-regulation-docs/chromadb/index_<timestamp>/` | Published regulation indexes for rag-service's embedded mode (`cli.py --publish-index`); `chromadb/LATEST` names the newest |

Each dataset version is a Git tag pointing at a commit with the matching `.dvc` file:

| Tag | Data |
|---|---|
| `dataset_v1` | Images: Kaggle augmented + Fishnet, 25 classes, 55,276 crops (superseded) |
| `dataset_v2` | Images: leak-free, rebalanced splits, 25 classes, 57,627 crops (current) |
| `rag_docs_v2` | Regulation documents: all of Title 50 + regional documents |
| `rag_docs_v3.0` | Regulation documents: Title 50 filtered to the fishing-related Parts (1,387 files) (current) |

The regulation documents cover federal rules (eCFR Title 50 Parts 600–699, 32, 300, 223 and 224, plus two federal guides) and 72 state documents from 19 states: Alabama, Alaska, California, Connecticut, Delaware, Georgia, Hawaii, Louisiana, Maine, Massachusetts, Mississippi, New Jersey, New York, North Carolina, Pennsylvania, Rhode Island, South Carolina, Texas and Virginia. The list is in `src/llm-rag/regs_data_input/regional_regulations.csv`.

To get a specific image dataset version without the container (e.g. for training), with GCP credentials that can read the bucket:

```bash
pip install dvc dvc-gs
```

```bash
dvc get https://github.com/Poisson-FishApp/Poisson image-preprocessing/data/processed/combined --rev dataset_v2 -o combined
```

The path is where the `.dvc` file was at that tag. Tags made before the move into `src/` (`dataset_v1`, `dataset_v2`, `rag_docs_v2`) use the old paths without `src/`; later tags use `src/...`. Workflows for creating and retrieving versions are in the `src/image-preprocessing` and `src/llm-rag` READMEs.

The ChromaDB server's index (`src/llm-rag/docker-volumes/`) and the chunk/embedding files (`src/llm-rag/outputs/`) are local only: not in git, GCS or DVC. Rebuild them with `python cli.py --pipeline` in the llm-rag container. For deployments, `python cli.py --publish-index` uploads a copy of the index to `gs://rag-regulation-docs/chromadb/`.

## Components

**`src/frontend`**: [README](src/frontend/README.md). Static HTML/CSS/JS served by `http-server`.
- **Start screen:** **Upload a fish photo** or **Skip, just ask a question**.
- **After a photo:** it settles where and when the fish was caught (the photo's GPS; or the device's location, confirmed; or a list), then identifies it. Below the confidence cutoff it shows the top guesses instead of naming a species.
- **Chat:** answers, with a numbered, linked sources list. All backend calls are in `api.js` (`USE_PLACEHOLDERS = true` lets you click through without the API).

**`src/api-service`**: [README](src/api-service/README.md). FastAPI:

| Endpoint | Request | Response |
|---|---|---|
| `GET /health` | | `{"status": "ok"}` |
| `POST /predict` | form data, field `file`: the photo; optional `jurisdiction` (the confirmed location) | from `zero-shot-deploy`: `species`, `common_name`, `scientific_name`, `confidence`, `confirmed` (false: show `top_k` as guesses), `rag_keys`, `tier`, `top_k`. With `CLASSIFIER=cnn`: `{"species", "confidence"}` from `cnn-deploy`. `400` for an unreadable image or unknown jurisdiction, `503` if the identifier isn't available |
| `POST /chat` | JSON `{"message", "species", "history", "location", "rag_keys"}` (`message: null` = first answer after a photo) | `{"answer", "sources": [{"state", "title", "section", "link"}]}`; `answer` cites sources as `[1]`, `[2]`, ... |
| `POST /locate/photo`, `POST /locate`, `GET /jurisdictions` | the photo; the device's GPS or a chosen jurisdiction; nothing | a `LocationContext` (jurisdiction, nearest state, catch date, ...) from `location-service`; the list of jurisdictions |

`/chat` forwards to `rag-service` (`RAG_SERVICE_URL`, default `http://rag-service:8005`); see [its README section](src/llm-rag/README.md#chat-server-the-apps-chat).

**`src/llm-rag`**: [README](src/llm-rag/README.md). Downloads regulations into the GCS bucket (Markdown, with headings and tables kept), versions them with DVC, and splits them into section- and table-aware chunks, each starting with `State – Title`. It embeds them with `gemini-embedding-001` (256 dimensions, `RETRIEVAL_DOCUMENT` / `RETRIEVAL_QUERY` task types) into ChromaDB. `--chat` searches only the state named in the question plus federal rules, and answers with `gemini-3.1-flash-lite`, citing numbered sources.

**`src/image-preprocessing`**: [README](src/image-preprocessing/README.md). Builds the CNN training set from the Kaggle "A Large-Scale Fish Dataset" and Fishnet Open Images:
- crops each fish (mask or bounding box), up to 512 px
- splits train/val/test by source photo or catch event, so near-duplicates never cross splits, and rebalances rare classes
- audits for leakage
- merges into one folder per class, ready for `ImageFolder`
- uploads to GCS and versions with DVC

**`src/cnn-training`**: [README](src/cnn-training/README.md). `cnn_training.py` trains MobileNetV2 (ImageNet weights) in TensorFlow/Keras on the dataset mounted from `gs://poisson-app/combined`:
- images padded (not stretched) to 224x224 and scaled to [0, 1]; the model rescales to MobileNetV2's [-1, 1] internally
- head only first (frozen base), then fine-tuning of the top 30 base layers at a 100x lower learning rate, with BatchNorm frozen
- each phase evaluated on test and logged to Weights & Biases (curves, confusion matrix, per-class accuracy, model artifact)
- each run uploaded to `gs://poisson-app/models/experiment_<timestamp>/`

The first full run (`experiment_1792467904`, logs in `src/cnn-training/logs/`) reached 59.5% test accuracy after the head phase and 60.5% after fine-tuning. It overfits from the first epoch: training accuracy reached 99.9% while validation stayed around 59%. Kaggle classes score 94-100%, but tunas and rare Fishnet classes score poorly, and `non_fish` is over-predicted. The README explains the training setup and lists next steps (early stopping, augmentation, class weights). `poisson_cnn.ipynb` is the original notebook version.

**`src/zero-shot`**: [README](src/zero-shot/README.md). The zero-shot classifier pipeline (`cli.py`, container `zero-shot-cli`):
- **Classes:** BioCLIP 2 (weights pinned and copied to `gs://poisson-app/models/bioclip-2/`) chooses between the RAG's species and the species GBIF records near anglers, filtered to what anglers photograph.
- **Location tiers:** each class is home or nearby in each of the 51 states and DC and the 7 federal-waters regions, plus `jurisdictions.geojson`.
- **Data:** versioned with DVC (`zero_shot_data_v*`).
- **Evaluation:** on iNaturalist test photos, including at their real locations.
- **Releases:** `--publish` uploads one for `zero-shot-deploy` and `location-service`.

**`src/zero-shot-deploy`**: [README](src/zero-shot-deploy/README.md). FastAPI server on port 8002, the app's fish identifier.
- **At startup** it downloads a release (`classes.csv`, `text_features.pt`, `release.json`) and the BioCLIP 2 weights it names.
- **For each photo** it returns the top species with names, confidence, `confirmed` (at least 0.7 and a fish), the location tier, `rag_keys` and `top_k`. A jurisdiction weighs the classes toward the species found there.

**`src/location-service`**: [README](src/location-service/README.md). FastAPI server on port 8003.
- **Where:** it turns a photo's GPS, the device's GPS or the angler's choice into a jurisdiction (state, federal region, or outside US waters), with the nearest state for federal waters.
- **When:** it picks a catch date (the photo's date, else the device's).
- **Boundaries:** it uses the same release's boundaries as the classifier.

**`src/cnn-deploy`** (kept, not the default; `CLASSIFIER=cnn --profile cnn`): [README](src/cnn-deploy/README.md). FastAPI server on port 8001. At startup it downloads `<MODEL_NAME>.keras` and `labels.json` from the newest `experiment_*` folder in `gs://poisson-app/models/` (or the one pinned with `MODEL_EXPERIMENT`). It preprocesses each photo exactly like training (JPEG, PNG and iPhone HEIC accepted) and returns `{"species", "confidence", "top_k", "model"}`; `api-service` passes on `species` and `confidence`. It also runs as a one-off command-line prediction: `python cnn_deploy.py predict <image>`.

## Testing

API service tests (endpoint shapes, input validation, CORS; `cnn-deploy` is stubbed). From `src/api-service`:

```bash
docker build -t poisson-api-service .
```

```bash
docker run --rm poisson-api-service pytest -q
```

The other services have no automated tests yet. The image pipeline has a built-in leakage audit (`python cli.py --audit`), and the end-to-end pipeline (`pipeline/`) is a smoke test of every container.

## Troubleshooting

- **"port is already allocated"** on 8080, 9000, 8001 or 8000: another container (e.g. one started with an older `docker run` command) is using the port. Find it with `docker ps` and stop it with `docker stop <name>`.
- **"container name ... is already in use"**: a leftover container has the same name. Remove it with `docker rm <name>`; data in `src/llm-rag/docker-volumes` is not affected.
- **The chat says "Sorry, something went wrong"**: the API isn't running, or the page was opened at an address the API doesn't allow (`ALLOWED_ORIGINS`). The browser's developer console shows the exact error.
- **Photo upload says "The fish identifier is not available right now"**: `cnn-deploy` is still loading the model, or it stopped. Check `docker compose logs cnn-deploy`. A missing `data-service-account.json`, or no trained model in `gs://poisson-app/models/`, stops it at startup.
- **`ERROR: could not mount gs://rag-regulation-docs/docs`** in the llm-rag container: the key file is missing from `../secrets`, or it can't access the bucket.
- **`$'\r': command not found`** when running a `.sh` script: the file has Windows line endings. Fix with `sed -i 's/\r$//' <script>`. To stop Git converting line endings on checkout, add `* text=auto eol=lf` to `.git/info/attributes` (local only; `.gitattributes` is gitignored).

## Project proposal

### Scope and Objectives
- An application that combines image detection with location- and date-specific regulation lookup to help anglers rapidly determine whether a caught fish should be released, can legally be kept, or requires further verification.
- Build a fish-identifying model based on a pretrained image-classification model and fine-tune it on the fish-species dataset.
- The project will focus on a pilot set of common marine fish species and a limited number of states or water bodies, to allow us to build and evaluate an end-to-end system without attempting to model every fish species or regulation in the United States.

### Scalability
- Although the initial prototype will cover a limited number of species and locations, the system will be designed so that additional species and jurisdictions can be added without rebuilding the entire application.
- Regulations can be stored separately in a structured database, so regulatory information can be updated independently of the image model.
- User feedback can also be used for further training. The system will be built to accommodate multiple users at once.

### Model input
- Fishing regulations data
    - **Federal:** [U.S. Electronic Code of Federal Regulations, Title 50](https://www.ecfr.gov/reader-aids/ecfr-developer-resources/rest-api-interactive-documentation)
    - **State and regional:** regulation booklets and web pages listed in `src/llm-rag/regs_data_input/regional_regulations.csv`
- Image of a fish to be identified
- Current date and location

### Model output
The app returns one of three outcomes:
1. Release
2. Legal to keep
3. Cannot confirm

The model should report uncertainty honestly.

### Evaluation Strategy
- We will evaluate the application based on whether our model outperforms an online chatbot with the same input.
- The regulation component will be treated separately from the image classifier. Once the species is identified, return size regulations or a release suggestion based on user input for location and time.
