# Poisson
Fishing species identification and regulations guidance

[![CI](https://github.com/Poisson-FishApp/AC215_Poisson/actions/workflows/ci.yml/badge.svg)](https://github.com/Poisson-FishApp/AC215_Poisson/actions/workflows/ci.yml)

**Authors:** Emily Weng, Katelyn Power, & Adriana Manjon

Poisson helps anglers decide what to do with a fish they've caught. Take a photo, and the app identifies the species and explains the fishing regulations that apply where it was caught, with sources. Then keep asking questions in a chat ("What's the bag limit in Georgia?").

**Design:** the application's UI, architecture, data flow, sequence diagrams, API contract and code organization are in [docs/design.md](docs/design.md).

## Contents

- [Changes since Milestone 3](#changes-since-milestone-3)
- [Changes since Milestone 2](#changes-since-milestone-2)
- [Components](#components)
- [How it fits together](#how-it-fits-together)
- [Repository structure](#repository-structure)
- [Getting started](#getting-started)
- [Running the app](#running-the-app)
- [Running the pipelines](#running-the-pipelines)
- [Running on a GCP VM](#running-on-a-gcp-vm)
- [Deploying to Kubernetes (GKE)](#deploying-to-kubernetes-gke)
- [Deploying to Cloud Run](#deploying-to-cloud-run)
- [Using the deployed API](#using-the-deployed-api)
- [Monitoring](#monitoring)
- [Configuration](#configuration)
- [Data and versioning](#data-and-versioning)
- [Testing and CI](#testing-and-ci)
- [Troubleshooting](#troubleshooting)
- [Project proposal](#project-proposal)

## Changes since Milestone 3

**Application design document.** [docs/design.md](docs/design.md): the user interface (mockups from MS2 and MS3, the current screens, the primary flows), the solution and technical architecture, the data flow, sequence diagrams, the API contract and the code organization.

**Continuous integration.** Every push and pull request runs [the CI pipeline](.github/workflows/ci.yml) on GitHub Actions: Ruff and ESLint, each service's image built, then unit, integration and system tests with coverage, at least 70% per backend service ([Testing and CI](#testing-and-ci)). Linting and formatting also run as pre-commit hooks.

**Automated tests** ([docs/testing.md](docs/testing.md)): unit and integration tests for every backend service (api-service 97%, zero-shot-deploy 85%, location-service 83%, detector-service 83%, rag-service 76% line coverage), system tests of the user flows against the running app with stand-in models (`docker-compose.ci.yml`, no GCP credentials needed), and frontend tests at two levels: the app's flows with the API mocked, and components on their own.

**Frontend.** A refined UI (logo, spacing, a disclaimer) and three features around the fish detector:
- **Adjustable crop:** the detector's box is drawn on the photo and can be dragged before confirming, instead of a fixed crop preview.
- **Several fish in one photo:** the detector returns every fish it finds (duplicates merged); the app offers to identify the next one, as another catch, without asking the detector again.
- **Wrong species?** The angler names the fish; the photo as classified, the prediction and the correction are stored by the API's new `/feedback` endpoint as labelled examples (`FEEDBACK_DIR`, optionally a bucket), and the questions switch to the corrected species. Scoring a release against these corrections is the next step.

**Explore and the catch log.** An **Explore** tab with an OpenStreetMap map: tap a spot, use your location or pick a state, and see the species recorded there (from the classifier's own per-state tiers, via a new `GET /species`), regulated ones first, each one a tap from its rules in the chat. A **My log** tab keeps the catches you save, identified or entered by hand, with photo, place, date and notes, in the browser, editable and downloadable as CSV; each view has its own address, so Back moves between them ([src/frontend](src/frontend/README.md#what-it-does)).

**Catch log in your account.** Signed in, the catch log is kept in your account (Firestore, through new `/log` endpoints) instead of the browser, so it follows you to any device; catches logged before signing in can be added to it, and the whole log can be deleted. A catch can be logged straight from the identify chat, as identified or as one of the guesses.

**Sign-in.** "Sign in with Google" from the top bar, optional: the app works signed out, and signing in keeps your catch log in your account. `SIGN_IN_REQUIRED=true` puts a sign-in screen before everything instead. The API checks the Google ID token whenever one is sent and keeps no session ([src/api-service](src/api-service/README.md#sign-in)).

**API.** `/detect` returns `boxes` (every fish, most confident first); new `POST /feedback`, rate-limited like `/chat` ([src/api-service](src/api-service/README.md)).

**Regulation refresh job.** A Cloud Run Job, run monthly by Cloud Scheduler, keeps the regulation documents current and extends them to more states ([Regulation refresh](#regulation-refresh-cloud-run-job)):
- the discovery agent searches every state's official sites, plus eRegulations where an agency publishes through it;
- confident changes are applied; the documents are downloaded and versioned with DVC;
- a new index is built and checked by a gate (no lost states, chunks or species tags) before it's published;
- a pull request carries the new `.dvc` files and a report for review.

Users only see the new index once it's merged and deployed.

## Changes since Milestone 2

**Evidence of the running system:** [ms3_screenshots.md](ms3_screenshots.md) shows the Vertex AI pipeline run, the training runs tracked in W&B, the deployed app in the browser and a `curl` call to the deployed API. The end-to-end check's latest run against the deployed app is in [pipeline/](pipeline/README.md#the-check).

**Deployment.** The whole app runs on Cloud Run in `us-central1`, deployed with `deploy.sh` ([Deploying to Cloud Run](#deploying-to-cloud-run)):
- six services: `frontend` and `api-service` public; `rag-service`, `zero-shot-deploy`, `location-service` and `detector-service` private, called by the API with Google ID tokens, each with its own service account and only the roles it needs;
- new images for Cloud Run: a **CPU-only classifier** (`src/zero-shot-deploy/Dockerfile.cpu`, 1.6 GB instead of 18 GB; there's no GPU quota) and a **server-only chat image** (`src/llm-rag/Dockerfile.rag-service`);
- the regulation index is **embedded in rag-service**: `cli.py --publish-index` uploads it to `gs://rag-regulation-docs/chromadb/`, and rag-service downloads the pinned version at startup, so no database server runs in production.

**Training and ML workflow.** Detector training runs as a **Vertex AI pipeline** (`src/fish-detection/vertex_pipeline.py`): FishNet prep → iNaturalist pseudo-labeling → training → evaluation, each step a container on Vertex AI Pipelines, logged to Weights & Biases ([src/fish-detection](src/fish-detection/README.md#vertex-ai-pipeline)).

**Monitoring.** Every API request is a structured Cloud Logging entry (status, latency, each downstream call, the model's answer); unexpected errors go to Error Reporting ([Monitoring](#monitoring)).

**API.** `/chat` is connected to the RAG; new `/detect` and location endpoints; `/chat` is size- and rate-limited (it spends Gemini calls); tested with stubbed services ([Using the deployed API](#using-the-deployed-api)).

**Fish identification.**
- The identifier is now the **zero-shot BioCLIP 2 classifier** instead of the CNN: ~1,970 species from the regulations plus what GBIF records near anglers in each state and federal-waters region, weighed by where the fish was caught. 77.5% on iNaturalist test photos at their real location.
- **Location service:** the jurisdiction and catch date from the photo's GPS, the device or a list.
- **Auto-crop detector:** a YOLO fish detector retrained on iNaturalist photos pseudo-labelled with YOLO-World, tracked in Weights & Biases; the app asks the angler to confirm the crop.
- Image dataset v3 (fishnet, large-scale-fish, iNaturalist; 77 classes, 206,617 crops).

**Regulations chat (RAG).**
- Documents v4 (`rag_docs_v4`): Florida, Texas saltwater, Alabama limits, Georgia 2026–27.
- Agentic document discovery (`cli.py --discover`): Gemini searches agency sites for new documents, for review.
- **Species tags:** Gemini lists the species each chunk names; they're resolved against ITIS into a versioned species list (`species_v1.2` resolves names that mean different fish in different states, e.g. "rockfish"). Chunks are tagged with the classifier's class keys, so a question about the identified fish prefers its rules.
- All tuning parameters in `src/llm-rag/rag_config.py`; answers use the conversation so far and cite only the sources they use.

## Components

| Component | Folder | What it does |
|---|---|---|
| Web app | [`src/frontend`](src/frontend/README.md) | Photo upload or skip → where and when it was caught (the photo's GPS, the device, or a list) → optional crop → species → chat with cited sources. React + Vite |
| API | [`src/api-service`](src/api-service/README.md) | FastAPI backend the web app calls: `/predict`, `/detect`, `/chat`, `/feedback`, `/locate`, `/locate/photo`, `/jurisdictions`. Forwards to the services below; size and rate limits on `/chat`; structured request logs |
| Fish identifier | [`src/zero-shot-deploy`](src/zero-shot-deploy/README.md) | Serves a zero-shot release: BioCLIP 2 choosing between ~1,970 species, weighed by the jurisdiction. GPU on the VM, CPU on Cloud Run (~2 s a photo) |
| Zero-shot pipeline | [`src/zero-shot`](src/zero-shot/README.md) | Builds the classes (the regulations' species plus GBIF records near anglers), location tiers and evaluation; data versioned with DVC; publishes releases. **77.5% on iNaturalist test photos at their real location** (70.7% for the same photos without it) |
| Location service | [`src/location-service`](src/location-service/README.md) | Jurisdiction (state, federal-waters region, outside US waters) and catch date, from the photo's GPS, the device's GPS or the angler's choice |
| Detector | [`src/detector-service`](src/detector-service/README.md), [`src/fish-detection`](src/fish-detection/README.md) | ONNX YOLO fish detector for the auto-crop step, and its training: locally, or as a Vertex AI pipeline, tracked in W&B |
| Regulation RAG | [`src/llm-rag`](src/llm-rag/README.md) | Downloads federal (eCFR Title 50) and state regulations, chunks, tags species, embeds with Gemini into ChromaDB; `rag-service` answers with state and species filtering and citations |
| End-to-end pipeline | [`pipeline/`](pipeline/README.md) | One `docker compose` command: rebuild the RAG index, run the zero-shot pipeline, start the app and send a photo and questions through it |
| CNN (kept, not the default) | [`src/image-preprocessing`](src/image-preprocessing/README.md), [`src/cnn-training`](src/cnn-training/README.md), [`src/cnn-deploy`](src/cnn-deploy/README.md) | The previous identifier: dataset pipeline (`dataset_v2`, 25 classes), MobileNetV2 training (60.5% test accuracy, W&B tracked) and its server. Used with `CLASSIFIER=cnn --profile cnn` |

**Why the switch from the CNN:** its 25 classes come from its training datasets (Kaggle market fish, Fishnet longline species) and miss common recreational species such as largemouth bass. The zero-shot model needs no training data, so its classes follow where anglers fish.

**Known limitations:**
- Photos of a person holding a fish can mislead the classifier; the auto-crop helps. Species no regulation covers get "cannot confirm".
- The documents cover 18 states (list in [Data and versioning](#data-and-versioning)); for other states the chat says it has no regulations and answers from federal rules only.
- Title 50 chunks have no species tags, so species-specific federal rules only come up through the untagged half of the search; federal documents aren't filtered by region.
- A species name containing a state name ("Florida pompano") is read as that state in a question.
- On Cloud Run the first photo after idling waits for the classifier to start (up to a couple of minutes).

## How it fits together

```
                          ┌────────────────────┐
  browser  ─────────────► │ frontend           │  React + Vite
                          └─────────┬──────────┘
                                    │ /locate*  /detect  /predict  /chat
                          ┌─────────▼──────────┐
                          │ api-service        │  FastAPI; ID tokens to the private services on Cloud Run
                          └─┬───────┬──────┬───┬┘
              /locate*      │       │      │   │ /chat: question, rag_keys, location, history
  ┌─────────────────────────▼┐ ┌────▼──────┴─┐ ┌▼──────────────────────────────────┐
  │ location-service         │ │ detector-   │ │ rag-service (llm-rag)             │
  │ jurisdiction + catch date│ │ service     │ │ ChromaDB (server locally,         │
  └─────────────▲────────────┘ │ zero-shot-  │ │ embedded on Cloud Run) + Gemini   │
                │              │ deploy      │ └─────────────▲─────────────────────┘
                │              └──────▲──────┘               │ index: gs://rag-regulation-docs/chromadb/
                │ jurisdictions       │ classes, text features, weights
                └──── gs://poisson-app/models/zero-shot/<release>/, models/bioclip-2/
                                      │ published by                 │ published by
                          ┌───────────┴──────────────────┐  ┌────────┴───────────────────────────┐
                          │ zero-shot pipeline           │  │ llm-rag pipeline                   │
                          │ regulations' species + GBIF  │  │ eCFR + state docs → chunks →       │
                          │ → classes, location tiers    │  │ species tags → embeddings          │
                          │ (DVC: zero_shot_data_v*)     │  │ (DVC: rag_docs_v*, species_v*)     │
                          └──────────────────────────────┘  └────────────────────────────────────┘

  Detector training (fish-detection, Vertex AI pipeline) → gs://poisson-app/models/fish-detector/ → detector-service
  Kept for now (CLASSIFIER=cnn --profile cnn): image-preprocessing → cnn-training → cnn-deploy
```

Local ports: frontend 8080, api-service 9000, chromadb 8000, cnn-deploy 8001, zero-shot-deploy 8002, location-service 8003, detector-service 8004, rag-service 8005. The pipelines run on demand; the rest is the long-running app.

## Repository structure

```
Poisson/
├── .github/workflows/ci.yml    # CI: lint, build, unit / integration / system tests, coverage (docs/testing.md)
├── docker-compose.yml          # every container, run from the repo root
├── docker-compose.ci.yml       # the app with stand-in models, for system tests (no GCP access needed)
├── docker-compose.gcp.yml      # overrides for a GCP VM (the VM's credentials, NVIDIA GPU)
├── ruff.toml                   # Python lint and format rules
├── .pre-commit-config.yaml     # lint and format checks on each commit
├── docs/                       # design.md: UI, architecture, data flow, API contract; testing.md: tests and CI; model-validation.md: deployment thresholds; ml-pipeline.md: retraining and deployment
├── deploy.sh                   # Cloud Run deployment (GKE: src/deployment)
├── cloudbuild.dockerfile.yaml  # Cloud Build for images from a Dockerfile not named "Dockerfile"
├── pipeline/                   # end-to-end pipeline and smoke test: check.py, sample_input/, output/, logs/
├── screenshots/                # UI and deployment screenshots
└── src/
    ├── deployment/             # GKE: the deployment container, Pulumi stacks, k8s/ YAML, scripts (its README)
    ├── frontend/               # web app: React + Vite (src/App.jsx, src/api.js, public/config.js)
    ├── api-service/            # FastAPI backend: api/ (main, limits, monitoring, service_auth), tests/
    ├── zero-shot/              # zero-shot pipeline: cli.py, release.py; geo/fishbase/gbif .dvc
    ├── zero-shot-deploy/       # fish identifier server; Dockerfile (GPU), Dockerfile.cpu (Cloud Run)
    ├── location-service/       # jurisdiction + catch date server, tests/
    ├── fish-detection/         # detector training (YOLO, W&B): train.py, vertex_pipeline.py
    ├── detector-service/       # detector server, tests/
    ├── llm-rag/                # RAG: cli.py, rag_config.py, chat.py, rag_service.py, tests/;
    │                           #   docs.dvc, species.dvc; Dockerfile (pipeline), Dockerfile.rag-service
    ├── image-preprocessing/    # CNN dataset pipeline; data/processed/combined.dvc
    ├── cnn-training/           # CNN training
    └── cnn-deploy/             # CNN server (kept, not the default)
```

Each service folder has its own `Dockerfile`, `pyproject.toml` + `uv.lock` (Python) and `README.md`.

## Getting started

**Prerequisites:**
- Docker with Compose v2.24 or newer (`docker compose version`).
- Access to the GCP project `ac215-poisson` and its buckets: the app's servers download models and indexes from them at startup.
- **On Windows:** run commands in Git Bash. When typing `docker` commands that contain container paths, put `MSYS_NO_PATHCONV=1` in front (the `docker-shell.sh` scripts do this).
- Keep the repo out of iCloud-synced folders (Desktop/Documents on a Mac): Docker can't read offloaded files.

**Keys** never go in the repo. Put them in a `secrets/` folder **next to** the repo; `docker-compose.yml` mounts it at `/secrets`:

```
parent-folder/
├── Poisson/                       # this repo
└── secrets/
    ├── llm-service-account.json   # llm-rag, rag-service: Vertex AI (Gemini) + gs://rag-regulation-docs
    ├── data-service-account.json  # the model servers, location-service and the image/zero-shot/CNN pipelines: gs://poisson-app
    └── wandb.txt                  # cnn-training, fish-detection: Weights & Biases API key, one line
```

Ask a project owner for the keys.

## Running the app

From the repo root:

```bash
docker compose up --build
```

Open http://localhost:8080. API docs: http://localhost:9000/docs.

- **First start:** `zero-shot-deploy` downloads the BioCLIP 2 weights (1.7 GB) into a Docker volume. Until `curl localhost:8002/health` answers, photos get "The fish identifier is not available right now". It runs on the CPU locally (about a second per photo on a Mac).
- **The chat** needs a ChromaDB index: build it once with `python cli.py --pipeline` in the llm-rag container ([below](#running-the-pipelines)).
- **Edits:** the frontend, API and rag-service folders are mounted, so edits apply on reload. Rebuild the model servers after changing their code.
- **With the CNN instead:** `CLASSIFIER=cnn docker compose --profile cnn up --build` (it ignores the location).
- **Without GCP access** (no keys, no model download): `docker compose -f docker-compose.ci.yml up -d --build --wait` starts the frontend (http://localhost:8080), the API (http://localhost:9000) and location-service, with stand-ins for the fish identifier, the detector and the chat that give fixed answers. It's what the system tests use ([Testing and CI](#testing-and-ci)).

Stop with Ctrl+C or `docker compose down`.

## Running the pipelines

Pipeline containers are in the `pipelines` compose profile, so `docker compose up` doesn't start them. Each folder's `docker-shell.sh` opens a shell in its container (add `--pipeline` to run the whole pipeline first); the README has every step.

| Pipeline | Command | Does |
|---|---|---|
| Regulation RAG | `sh src/llm-rag/docker-shell.sh` | Shell with the bucket's `docs/` mounted (gcsfuse, so the container is privileged). `python cli.py --pipeline`: chunk → embed → load ChromaDB; `--publish-index` for Cloud Run; `--chat` to ask questions |
| Zero-shot | `sh src/zero-shot/docker-shell.sh --pipeline` locally; on Vertex AI, `./scripts/retrain.sh zero-shot --commit <SHA>` in the deployment container | Weights, versioned data, classes and evaluation; publishing a release (`--publish`) is a separate step. The Vertex AI pipeline (checkout → classes → evaluate → publish if it meets the thresholds) runs one commit's code |
| Detector training | `ACCELERATOR=NVIDIA_TESLA_T4 uv run --group vertex python vertex_pipeline.py --submit --publish` in `src/fish-detection` (`--smoke` for a small CPU run), or `./scripts/retrain.sh fish-detector` | The Vertex AI pipeline (prep → pseudo-label → train → evaluate → publish if it meets the thresholds), logged to W&B; or the same steps locally with uv ([its README](src/fish-detection/README.md)) |

**Automated retraining and deployment** ([docs/ml-pipeline.md](docs/ml-pipeline.md)): the Retrain workflow starts a model's Vertex AI pipeline when its training code or data changes on `main` (the detector also when its training photos grow by 20%, checked weekly); a model that meets the thresholds is published, and the Promote workflow runs the deployment gate against production, promotes it and deploys it. Automatic retraining is off until the repository variable `AUTO_RETRAIN` is `true`; Run workflow always works.
| Image dataset (CNN) | `sh src/image-preprocessing/docker-shell.sh --pipeline` | download → crop → audit → combine → upload (the combined set alone is ~13 GB; with iNaturalist, plan for considerably more disk) |
| CNN training | `docker compose run --rm cnn-training` | Head + fine-tuning, logged to W&B, uploaded to `gs://poisson-app/models/` |

**End-to-end pipeline:** one command rebuilds the RAG index, runs the zero-shot pipeline, starts the app and sends a sample photo and questions through it as the web app does, checking each answer ([pipeline/README.md](pipeline/README.md)):

```bash
docker compose --profile pipeline up --build --exit-code-from pipeline-check
```

The last step (`pipeline/check.py`) also checks the deployed app: `API_URL=<api-service URL> docker compose --profile pipeline run --rm --no-deps pipeline-check`.

## Running on a GCP VM

On a Compute Engine VM whose service account can use Vertex AI and both buckets, stack `docker-compose.gcp.yml` on the base file: the containers use the VM's credentials (no key files except `wandb.txt`) and its NVIDIA GPUs.

```bash
docker compose -f docker-compose.yml -f docker-compose.gcp.yml up -d --build
```

Allow the page's origin in a `.env` file at the repo root, `ALLOWED_ORIGINS=http://<VM external IP>:8080`, and open ports 8080 and 9000 in the firewall. The same `-f ... -f ...` prefix works for `run` and the end-to-end pipeline. On a VM without a GPU, or as a user other than ID 1000, see [Troubleshooting](#troubleshooting).

## Deploying to Kubernetes (GKE)

The app runs on a GKE cluster at **https://poisson.lol** (also `http://136.81.243.75`), deployed as in the course's example app: Pulumi
creates the static IP, the images and the cluster, Kubernetes YAML describes the six services, and a
GKE Gateway (Google's load balancer) sends `/api/*` to the API and everything else to the web app. Each
service acts as its own Google service account through Workload Identity, so no key files are in the
cluster. The API scales between 2 and 6 pods with its CPU (HorizontalPodAutoscaler), and every service
keeps at least one pod running, so there are no cold starts. [src/deployment/README.md](src/deployment/README.md)
has the steps, the scaling commands and the costs; in short, from `src/deployment`:

```bash
./docker-shell.sh                 # the deployment container: gcloud, kubectl, Pulumi; needs secrets/deployment.json
./scripts/deploy-app.sh           # build the images that changed and roll them out
kubectl -n poisson get pods,hpa   # look around
```

Every change merged into `main` that touches a service is deployed this way by
`.github/workflows/deploy-app.yml`, after CI passes.

## Deploying to Cloud Run

`deploy.sh` builds each image with Cloud Build (source upload only), stores it in Artifact Registry (`us-central1-docker.pkg.dev/ac215-poisson/poisson`) and deploys it to Cloud Run in `us-central1`, the buckets' region. Images are tagged with the last commit that changed their folder (`-dirty` with uncommitted changes); when that image already exists the build is skipped, so redeploying only to change a setting takes seconds (`FORCE_BUILD=1` rebuilds anyway). With `gcloud` logged in, from the repo root:

```bash
./deploy.sh setup             # once: APIs, the image repository, service accounts and roles
./deploy.sh rag-service
./deploy.sh location-service
./deploy.sh zero-shot-deploy
./deploy.sh detector-service
./deploy.sh api-service       # looks up the services above; rerun it after deploying another one
./deploy.sh frontend          # pointed at the API, and allowed by it (CORS); its URL is the app
./deploy.sh rag-refresh       # the regulation refresh job (below); needs its GitHub token secret first
./deploy.sh rag-refresh-schedule   # run it monthly with Cloud Scheduler
```

| Service | Image | Resources | Access |
|---|---|---|---|
| `frontend` | `src/frontend/Dockerfile` (`serve.sh` writes the API's URL into `config.js`) | 1 CPU, 256 MiB | public |
| `api-service` | `src/api-service/Dockerfile` | 1 CPU, 512 MiB | public |
| `rag-service` | `src/llm-rag/Dockerfile.rag-service` | 1 CPU, 1 GiB | private |
| `zero-shot-deploy` | `src/zero-shot-deploy/Dockerfile.cpu` | 4 CPU, 8 GiB | private |
| `location-service` | `src/location-service/Dockerfile` | 1 CPU, 512 MiB | private |
| `detector-service` | `src/detector-service/Dockerfile` | 1 CPU, 1 GiB | private |

- **Access:** each service runs as its own service account. The private ones only read their bucket (rag-service also uses Vertex AI); api-service may invoke them and sends an ID token with each request.
- **Pinned data:** rag-service serves `RAG_INDEX` (default: the index named in `deploy.sh`) and the zero-shot services `ZERO_SHOT_RELEASE` (default: the newest release at deploy time, then pinned), so publishing a new index or release changes nothing until it's deployed (e.g. `RAG_INDEX=index_<timestamp> ./deploy.sh rag-service`).
- **Scaling:** every service scales to zero and is capped at 2–3 instances. After idling, the first photo waits up to a couple of minutes while zero-shot-deploy downloads and loads BioCLIP 2 (the API waits up to 180 s; Cloud Run's request timeout is 300 s), and the first question up to a minute. For a demo, keep one classifier warm with `gcloud run services update zero-shot-deploy --min-instances 1 --project ac215-poisson --region us-central1` (set it back to `0` afterwards).
- **Checking a private service:** `curl -H "Authorization: Bearer $(gcloud auth print-identity-token)" <service URL>/health`.

### Regulation refresh (Cloud Run Job)

`rag-refresh` keeps the regulation documents current and adds states without anyone looking up links: the discovery agent searches every state's agency sites, the changes it is confident about are applied, the documents are downloaded and versioned with DVC, and a new index is built, checked and published. It then opens a pull request with the new `docs.dvc`, `species.dvc`, `regional_regulations.csv` and a report. Users only see the new index after someone merges the PR, tags it and deploys the index (rag-service is pinned). Details, the safety gate and costs: [src/llm-rag README, Scheduled refresh](src/llm-rag/README.md#3-scheduled-refresh-cloud-run-job).

| Job | Image | Resources | Schedule |
|---|---|---|---|
| `rag-refresh` | `src/llm-rag/Dockerfile` (the pipeline image), entry `refresh_job.sh` | 2 CPU, 4 GiB, 8 h timeout, no retries | `REFRESH_SCHEDULE`, default 06:00 ET on the 1st of each month |

## Using the deployed API

The API is public; the other services are only reachable through it.

```bash
API=$(gcloud run services describe api-service --project ac215-poisson --region us-central1 --format 'value(status.url)')
```

A regulations question, with the species and location as the app sends them:

```bash
curl -s -X POST "$API/chat" -H "Content-Type: application/json" -d '{"message": "What is the size and bag limit?", "species": "striped bass", "rag_keys": ["striped_bass"], "location": {"jurisdiction": "Virginia", "kind": "state"}}'
```

Identify a fish caught in Georgia:

```bash
curl -s -X POST "$API/predict" -F "file=@pipeline/sample_input/black_crappie.jpg" -F "jurisdiction=Georgia"
```

The jurisdiction of a point:

```bash
curl -s -X POST "$API/locate" -H "Content-Type: application/json" -d '{"latitude": 27.98, "longitude": -83.60}'
```

Every endpoint, its fields and error codes: [src/api-service/README.md](src/api-service/README.md); interactive docs at `$API/docs`.

## Monitoring

Cloud Run sends everything the services print to **Cloud Logging**, and records request counts, latencies, instance counts, CPU and memory as **metrics**.

| What | Source | Contents |
|---|---|---|
| **Every API request** (not `/health`) | `src/api-service/api/monitoring.py`, one JSON line each (a structured entry) | `request_id` (also returned as the `X-Request-ID` header), `method`, `path`, `status`, `latency_ms`; `calls`: each downstream service with its `status` (or `unreachable`) and `latency_ms`; `/predict`: `species`, `confidence`, `confirmed`, `tier`, `jurisdiction`, `model` (the release and BioCLIP 2 version that answered); `/detect`: `found`, `confidence`, `fish` (how many boxes; an unreachable detector degrades to `enabled: false`); `/feedback`: `feedback`, `predicted`, `correct`, `jurisdiction`, `model` (`jsonPayload.feedback=true` lists every correction); `/chat`: `species`, `jurisdiction`, `question_chars`, `sources`. Severity `ERROR` for 5xx, `WARNING` for 429. Never the question's text, the photo or the caller's IP |
| **Unexpected errors** | the same entries, with the stack trace | grouped in **Error Reporting** |
| Each chat answer | rag-service | the states searched, species, chunks retrieved and cited |
| Startup | every service | the model, release or index loaded |
| Every HTTP request | Cloud Run | status, latency, size (the API's entries are grouped under it by trace ID) |

**In the Cloud Console** (project `ac215-poisson`): **Cloud Run** → a service → **Logs** or **Metrics**; **Logging → Logs Explorer** to search, e.g. failed API requests:

```
resource.type="cloud_run_revision"
resource.labels.service_name="api-service"
jsonPayload.status>=500
```

Other searches: `jsonPayload.path="/chat" AND jsonPayload.latency_ms>10000` (slow answers), `jsonPayload.path="/predict" AND jsonPayload.confirmed=false` (photos the model couldn't confirm), `jsonPayload.model:"release_1794439034"` (one release's predictions, to compare releases), `jsonPayload.request_id="<X-Request-ID from a response>"` (one request). **Error Reporting** lists unexpected errors by stack trace. From the terminal:

```bash
gcloud run services logs read api-service --project ac215-poisson --region us-central1 --limit 50
```

Locally, `docker compose logs api-service` shows the same JSON lines. Vertex AI pipeline runs have their own per-step logs under **Vertex AI → Pipelines**.

## Configuration

`docker-compose.yml` holds the local settings. These can be overridden from the shell or a `.env` file at the repo root (not committed):

| Variable | Default | Used by |
|---|---|---|
| `GCP_PROJECT` | `ac215-poisson` | every service and pipeline that uses GCP |
| `RAG_BUCKET_NAME` | `rag-regulation-docs` | llm-rag, rag-service |
| `IMAGE_BUCKET_NAME` | `poisson-app` | the model servers, location-service, the zero-shot, image and CNN pipelines |
| `ZERO_SHOT_RELEASE` | `latest` | zero-shot-deploy and location-service: the release to serve (`release_<timestamp>`) |
| `CLASSIFIER` | `zero-shot` | api-service: `zero-shot` or `cnn` (with `--profile cnn`) |
| `DETECTOR_ENABLED` | `true` | detector-service: `false` turns the auto-crop step off |
| `ALLOWED_ORIGINS` | `http://localhost:8080,http://127.0.0.1:8080` | api-service with `docker-compose.gcp.yml`: browser origins allowed (CORS) |
| `GOOGLE_CLIENT_ID`, `ALLOWED_DOMAINS`, `ALLOWED_EMAILS` | empty (sign-in off) | `deploy.sh api-service` and `deploy.sh frontend`: turn on "Sign in with Google" and say who may use the app ([src/api-service](src/api-service/README.md#sign-in)) |

api-service reaches the other services through `ZERO_SHOT_DEPLOY_URL`, `CNN_DEPLOY_URL`, `DETECTOR_URL`, `LOCATION_SERVICE_URL` and `RAG_SERVICE_URL` (compose: `http://<service>:<port>`; Cloud Run: set by `deploy.sh`); its other settings are in [its README](src/api-service/README.md#configuration). Chat settings (models, prompt, chunking, retrieval) are in `src/llm-rag/rag_config.py` ([Tuning the RAG](src/llm-rag/README.md#tuning-the-rag)); `deploy.sh`'s settings are at its top.

## Data and versioning

| Location | Contents |
|---|---|
| `gs://rag-regulation-docs/docs/` | Regulation documents: `title50/`, `regional_regulations/` |
| `gs://rag-regulation-docs/species/` | Species lists rag-service reads with an index published before indexes carried their own (`cli.py --upload-species`) |
| `gs://rag-regulation-docs/chromadb/index_<timestamp>/` | Published regulation indexes, each with the species lists it was tagged with; `chromadb/LATEST` names the newest |
| `gs://rag-regulation-docs/refresh/` | The refresh job's state between runs (`outputs/`: chunks, embeddings, ITIS cache) and each run's report and agent traces (`runs/<timestamp>/`) |
| `gs://poisson-app/models/zero-shot/release_<timestamp>/` | Zero-shot releases: classes, text features, jurisdictions |
| `gs://poisson-app/models/bioclip-2/` | BioCLIP 2 weights (pinned revision) |
| `gs://poisson-app/models/fish-detector/` | Detector runs (ONNX) |
| `gs://poisson-app/vertex-pipelines/` | Vertex AI pipeline artifacts (detector training) |
| `gs://poisson-app/combined/`, `gs://poisson-app/models/experiment_<timestamp>/` | CNN dataset and trained CNNs |
| `gs://<bucket>/dvc_store/` | DVC versions of the data in each bucket |

Each data version is a Git tag at the commit with the matching `.dvc` file:

| Tags | Data (`.dvc` file) | Current |
|---|---|---|
| `rag_docs_v2`, `rag_docs_v3.0`, `rag_docs_v4` | Regulation documents (`src/llm-rag/docs.dvc`) | `rag_docs_v4`: 1,395 files |
| `species_v0` … `species_v1.2` | Species lists and per-chunk species mentions (`src/llm-rag/species.dvc`) | `species_v1.2` |
| `zero_shot_data_v1`, `zero_shot_data_v2` | GBIF, FishBase and map data (`src/zero-shot/{gbif,fishbase,geo}.dvc`) | `zero_shot_data_v2` |
| `dataset_v1`, `dataset_v2` | CNN image dataset (`src/image-preprocessing/data/processed/combined.dvc`) | `dataset_v2`: 25 classes, 57,627 crops |

The regulation documents are eCFR Title 50 (Parts 600–699, 32, 223, 224 and 300; 1,239 sections), two federal guides, and 77 state documents from 18 states: Alabama, Alaska, California, Connecticut, Delaware, Florida, Georgia, Hawaii, Louisiana, Maine, Mississippi, New York, North Carolina, Pennsylvania, Rhode Island, South Carolina, Texas and Virginia. The list is `src/llm-rag/regs_data_input/regional_regulations.csv` (Massachusetts and New Jersey are listed but have no documents yet).

The [refresh job](#regulation-refresh-cloud-run-job) proposes the next `rag_docs_v*` and `species_v*` versions in its pull request, with the tag commands to run after merging.

Retrieve a version with `dvc get` (with credentials that can read the bucket), e.g.:

```bash
dvc get https://github.com/Poisson-FishApp/AC215_Poisson src/llm-rag/species/species.csv --rev species_v1.2 -o species.csv
```

Tags made before the move into `src/` (`dataset_v1`, `dataset_v2`, `rag_docs_v2`) use paths without `src/`. The ChromaDB server's data and the chunk and embedding files (`src/llm-rag/docker-volumes/`, `outputs/`) are local only; rebuild them with `python cli.py --pipeline`.

## Testing and CI

Every push and pull request runs the [CI pipeline](.github/workflows/ci.yml) on GitHub Actions: lint (Ruff, ESLint), build each service's image, then unit, integration and system tests, with coverage (at least 70% for each backend service; currently 77–97%, per service in [docs/testing.md](docs/testing.md#coverage)). Results and coverage reports are on the run's page under **Actions**. The full strategy, what each test covers and every way to run them: **[docs/testing.md](docs/testing.md)**.

| Tests | Where | Run (from the repo root) |
|---|---|---|
| Unit and integration, per service | `src/{api-service,location-service,detector-service,zero-shot-deploy,llm-rag}/tests/{unit,integration}/` | `cd src/api-service && uv run pytest` (same in each folder); or in Docker as CI does: `docker build --target test -t poisson-api-service:test src/api-service && docker run --rm poisson-api-service:test` |
| System: the user flows across the running app | `src/api-service/tests/system/` | `docker compose -f docker-compose.ci.yml up -d --build --wait`, then `mkdir -p test-results && docker compose -f docker-compose.ci.yml run --rm system-tests`, then `docker compose -f docker-compose.ci.yml down` |
| Frontend | `src/frontend/src/**/*.test.js(x)` | `cd src/frontend && npm ci && npm test` |
| Coverage | | `cd src/api-service && uv run pytest tests/unit tests/integration --cov --cov-report=term-missing` |
| Lint and format | `ruff.toml`, `src/frontend/eslint.config.js` | `uvx ruff check . && uvx ruff format --check .`, `cd src/frontend && npm run lint`, or all at once: `pre-commit run --all-files` |

To run the lint and format checks on each commit: `pip install pre-commit && pre-commit install` (once).

None of these need GCP keys: the services they don't run are stubbed. The real models and the regulation chat are checked by the end-to-end pipeline ([`pipeline/`](pipeline/README.md)); the image pipeline has a leakage audit (`python cli.py --audit`).

**Model validation.** A model version reaches users only if it passes the deployment gate: its scores must meet the thresholds in [`src/deployment/model_thresholds.json`](src/deployment/model_thresholds.json) and be no worse than the production version's beyond a small allowance. Both models' Vertex AI pipelines also refuse to publish a model below the thresholds, and the regulation refresh has its own index gate. The metrics, the thresholds and why they were chosen: **[docs/model-validation.md](docs/model-validation.md)**. Retraining and deployment run by themselves, gated the same way: **[docs/ml-pipeline.md](docs/ml-pipeline.md)**.

## Troubleshooting

- **"port is already allocated"** or **"container name ... is already in use"**: a leftover container. Find it with `docker ps -a`, then `docker stop <name>` / `docker rm <name>` (data in `src/llm-rag/docker-volumes` is kept).
- **The chat says "Sorry, something went wrong"**: the API isn't running, or the page's address isn't in `ALLOWED_ORIGINS`. The browser's developer console shows the exact error.
- **Photos get "The fish identifier is not available right now"**: `zero-shot-deploy` is still loading or stopped; check `docker compose logs zero-shot-deploy` (a missing key or no published release stops it). On Cloud Run, see the scaling note in [Deploying to Cloud Run](#deploying-to-cloud-run).
- **`could not mount gs://rag-regulation-docs/docs`** in the llm-rag container: the key is missing from `../secrets` or can't access the bucket.
- **On a VM: `could not select device driver "nvidia"`**: Docker can't use a GPU there. Override the GPU requests with a file containing `services: {zero-shot-cli: {deploy: !reset {}}, zero-shot-deploy: {deploy: !reset {}}, pipeline-zero-shot: {deploy: !reset {}}}` (`-f nogpu.yml`).
- **On a VM: `Permission denied` writing to the repo from a container**: the containers run as user ID 1000; if your account has another ID, add `--user root` to `docker compose run` and `sudo chown -R $USER:$USER ~/Poisson` afterwards.
- **`$'\r': command not found`** in a `.sh` script: Windows line endings. Fix with `sed -i 's/\r$//' <script>`; to stop it, add `*.sh text eol=lf` to `.git/info/attributes`.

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
