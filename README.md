# Poisson

Fishing species identification and regulations guidance.

[![CI](https://github.com/Poisson-FishApp/AC215_Poisson/actions/workflows/ci.yml/badge.svg)](https://github.com/Poisson-FishApp/AC215_Poisson/actions/workflows/ci.yml)

**Authors:** Emily Weng, Katelyn Power and Adriana Manjon

**Live app:** https://poisson.lol

Poisson helps anglers decide what to do with a fish they've caught. Take a photo: the app works out where and when it was caught, identifies the species, and explains the fishing regulations that apply there (size limit, bag limit, season), citing the official documents. Then keep asking questions in a chat ("What's the bag limit in Georgia?").

![Poisson identifies a mahi-mahi caught in federal waters off Florida](screenshots/app-result.jpg)

| Document | Contents |
|---|---|
| [docs/design.md](docs/design.md) | UI and user flows, solution and technical architecture, data flow, sequence diagrams, API contract, code organization, security |
| [docs/testing.md](docs/testing.md) | Test strategy, what each test covers, running the tests, coverage, the CI pipeline |
| [docs/ml-pipeline.md](docs/ml-pipeline.md) | Automated retraining, promotion and deployment of the image models |
| [docs/model-validation.md](docs/model-validation.md) | The metrics and thresholds a model must meet before it is deployed |
| [docs/blog/index.qmd](docs/blog/index.qmd) | Project write-up for a general audience (Quarto page for the course project showcase) |
| `src/<component>/README.md` | How each component works and how to run, test and deploy it |

## Contents

- [Features](#features)
- [Components](#components)
- [How it fits together](#how-it-fits-together)
- [Repository structure](#repository-structure)
- [Getting started](#getting-started)
- [Running the app](#running-the-app)
- [Running the pipelines](#running-the-pipelines)
- [Deploying to Kubernetes (GKE)](#deploying-to-kubernetes-gke)
- [Deploying to Cloud Run](#deploying-to-cloud-run)
- [Running on a GCP VM](#running-on-a-gcp-vm)
- [Using the API](#using-the-api)
- [Monitoring](#monitoring)
- [Configuration](#configuration)
- [Data and versioning](#data-and-versioning)
- [Testing and CI/CD](#testing-and-cicd)
- [Known limitations](#known-limitations)
- [Troubleshooting](#troubleshooting)

## Features

**Identify a catch.**
- **Photo** from the phone's library or camera (**Take a photo** opens the camera directly), or dragged in on a computer.
- **Location and date** from the photo's GPS; for a photo just taken, the phone's location, used automatically once the angler allows it (phone browsers strip GPS from photos); or a list of states and federal-waters regions.
- **Auto-crop:** a YOLO detector draws a box around every fish in the photo; the angler can drag it, pick another fish, or use the full photo.
- **Species:** a zero-shot BioCLIP 2 classifier chooses among ~1,970 species, weighted by what's recorded where the fish was caught (77.5% top-1 on iNaturalist test photos at their real location). Below the confidence threshold it shows its top guesses instead of a single answer.
- **Wrong species?** The angler names the fish; the photo (a copy without its location data) and the correction are stored as a labelled example in a private bucket (`/feedback`), and the chat switches to the corrected species.

**Regulations chat.** Retrieval-augmented generation over federal regulations (eCFR Title 50) and state regulation documents: retrieval filtered by jurisdiction and species, answers written by Gemini from the retrieved passages only, each statement cited.

**Explore.** A map: tap a spot, use your location or pick a state, and see the species recorded there, regulated ones first, each one tap away from its rules in the chat.

**Catch log.** Save catches (from a photo, from the chat or by hand) with photo, place, date and notes; edit them and download them as CSV. **Map** shows each catch's spot (from the photo's GPS, the phone, or a pin placed on the map), and pins can be placed, moved or removed. Signed out, the log stays in the browser; with the optional **Sign in with Google**, it's kept in your account (Firestore) and follows you to any device.

**Behind the scenes.**
- Runs on GKE behind one HTTPS address, with the API autoscaling between 2 and 6 pods.
- Every push runs CI (lint, unit, integration and system tests, at least 70% coverage per backend service); every merge into `main` deploys.
- A monthly job uses an agent to find updated regulation documents, rebuilds the index, checks it and opens a pull request for review.
- The image models retrain on Vertex AI when their code or data changes, and reach users only through a validation gate.

## Components

| Component | Folder | What it does |
|---|---|---|
| Web app | [`src/frontend`](src/frontend/README.md) | React + Vite: Identify (photo → location → crop → species → chat), Explore and My log tabs (with the catch map), optional Google sign-in |
| API | [`src/api-service`](src/api-service/README.md) | FastAPI gateway the web app calls: `/locate`, `/detect`, `/predict`, `/chat`, `/feedback`, `/species`, `/log`, `/me`. Forwards to the services below; verifies sign-in tokens; size and rate limits; structured request logs |
| Fish identifier | [`src/zero-shot-deploy`](src/zero-shot-deploy/README.md) | Serves a zero-shot release: BioCLIP 2 choosing between ~1,970 species, weighted by jurisdiction. CPU in production (~2 s a photo), GPU on a VM |
| Zero-shot pipeline | [`src/zero-shot`](src/zero-shot/README.md) | Builds the classes (the regulations' species plus GBIF records near anglers), location tiers, jurisdiction boundaries and evaluation; publishes releases. **77.5% top-1 on iNaturalist test photos at their real location** (70.7% without it) |
| Location service | [`src/location-service`](src/location-service/README.md) | Jurisdiction (state, federal-waters region, outside US waters) and catch date from the photo's GPS, the device's GPS or the angler's choice |
| Detector | [`src/detector-service`](src/detector-service/README.md), [`src/fish-detection`](src/fish-detection/README.md) | ONNX YOLO fish detector for the auto-crop step, and its training (Vertex AI pipeline, tracked in W&B) |
| Regulation RAG | [`src/llm-rag`](src/llm-rag/README.md) | Downloads federal and state regulations, chunks them, tags species, embeds them with Gemini into ChromaDB; `rag-service` answers with jurisdiction and species filtering and citations; the monthly refresh job |
| Deployment | [`src/deployment`](src/deployment/README.md) | GKE: Pulumi stacks, Kubernetes YAML, deploy scripts, the model registry and deployment gate |
| End-to-end pipeline | [`pipeline/`](pipeline/README.md) | One `docker compose` command: rebuild the RAG index, run the zero-shot pipeline, start the app and send a photo and questions through it |
| CNN (alternative classifier) | [`src/image-preprocessing`](src/image-preprocessing/README.md), [`src/cnn-training`](src/cnn-training/README.md), [`src/cnn-deploy`](src/cnn-deploy/README.md) | The first identifier: dataset pipeline (25 classes), MobileNetV2 training (60.5% test accuracy) and its server. Used with `CLASSIFIER=cnn --profile cnn` |

**Why zero-shot instead of the CNN:** the CNN's 25 classes come from its training datasets (Kaggle market fish, Fishnet longline species) and miss common recreational species such as largemouth bass. The zero-shot model needs no per-species training data, so its classes follow where anglers fish.

## How it fits together

```
                          ┌────────────────────┐
  browser  ─────────────► │ frontend           │  React + Vite
                          └─────────┬──────────┘
                                    │ /locate*  /detect  /predict  /chat  /log
                          ┌─────────▼──────────┐
                          │ api-service        │  FastAPI gateway ──► Firestore (signed-in catch logs),
                          │                    │                      gs://<project>-feedback (corrections)
                          └─┬───────┬──────┬───┬┘
              /locate*      │       │      │   │ /chat: question, rag_keys, location, history
  ┌─────────────────────────▼┐ ┌────▼──────┴─┐ ┌▼──────────────────────────────────┐
  │ location-service         │ │ detector-   │ │ rag-service (llm-rag)             │
  │ jurisdiction + catch date│ │ service     │ │ ChromaDB (server locally,         │
  └─────────────▲────────────┘ │ zero-shot-  │ │ embedded in production) + Gemini  │
                │              │ deploy      │ └─────────────▲─────────────────────┘
                │              └──────▲──────┘               │ index: gs://rag-regulation-docs/chromadb/
                │ jurisdictions       │ classes, text features, weights
                └──── gs://poisson-app/models/zero-shot/<release>/, models/bioclip-2/
                                      │ published by                 │ published by
                          ┌───────────┴──────────────────┐  ┌────────┴───────────────────────────┐
                          │ zero-shot pipeline           │  │ llm-rag pipeline / monthly refresh │
                          │ regulations' species + GBIF  │  │ eCFR + state docs → chunks →       │
                          │ → classes, location tiers    │  │ species tags → embeddings          │
                          │ (DVC: zero_shot_data_v*)     │  │ (DVC: rag_docs_v*, species_v*)     │
                          └──────────────────────────────┘  └────────────────────────────────────┘

  Detector training (fish-detection, Vertex AI pipeline) → gs://poisson-app/models/fish-detector/ → detector-service
  Alternative classifier (CLASSIFIER=cnn --profile cnn): image-preprocessing → cnn-training → cnn-deploy
```

Local ports: frontend 8080, api-service 9000, chromadb 8000, cnn-deploy 8001, zero-shot-deploy 8002, location-service 8003, detector-service 8004, rag-service 8005. The pipelines run on demand; the rest is the long-running app.

## Repository structure

```
Poisson/
├── .github/
│   ├── workflows/              # ci, deploy-app, retrain, promote-model, classes-refresh
│   ├── actions/test-image/     # builds a service's test image (used by ci.yml)
│   └── scripts/                # CI test-report summary
├── docker-compose.yml          # every container, run from the repo root
├── docker-compose.ci.yml       # the app with stand-in models, for system tests (no GCP access needed)
├── docker-compose.gcp.yml      # overrides for a GCP VM (the VM's credentials, NVIDIA GPU)
├── deploy.sh                   # Cloud Run deployment
├── cloudbuild.dockerfile.yaml  # Cloud Build for images from a Dockerfile not named "Dockerfile"
├── ruff.toml, .pre-commit-config.yaml   # Python lint and format rules; checks on each commit
├── docs/                       # design, testing, ML pipeline, model validation, blog
├── pipeline/                   # end-to-end pipeline and smoke test: check.py, sample_input/, output/, logs/
├── screenshots/                # UI and deployment screenshots used by the docs
└── src/
    ├── frontend/               # web app: React + Vite
    ├── api-service/            # FastAPI gateway: api/, tests/ (unit, integration, system)
    ├── location-service/       # jurisdiction + catch date server
    ├── detector-service/       # fish detector server (ONNX)
    ├── zero-shot-deploy/       # fish identifier server; Dockerfile (GPU), Dockerfile.cpu (production)
    ├── llm-rag/                # RAG pipeline, rag-service, refresh job; Dockerfile (pipeline), Dockerfile.rag-service
    ├── zero-shot/              # zero-shot pipeline: classes, tiers, evaluation, releases, Vertex AI pipeline
    ├── fish-detection/         # detector training: train.py, vertex_pipeline.py
    ├── deployment/             # GKE: deployment container, Pulumi, k8s/ YAML, scripts, model gate
    ├── image-preprocessing/    # CNN dataset pipeline
    ├── cnn-training/           # CNN training
    └── cnn-deploy/             # CNN server
```

Each component folder has its own `Dockerfile`, dependency lockfile (`pyproject.toml` + `uv.lock`, or `package.json` + `package-lock.json`) and `README.md`.

## Getting started

**Prerequisites:**
- Docker with Compose v2.24 or newer (`docker compose version`).
- Access to the GCP project `ac215-poisson` and its buckets: the app's servers download models and indexes from them at startup. (To try the app without GCP access, see the stand-in setup under [Running the app](#running-the-app).)
- **On Windows:** run commands in Git Bash. When typing `docker` commands that contain container paths, put `MSYS_NO_PATHCONV=1` in front (the `docker-shell.sh` scripts do this).
- Keep the repo out of iCloud-synced folders (Desktop/Documents on a Mac): Docker can't read offloaded files.

**Keys** never go in the repo. Put them in a `secrets/` folder **next to** the repo; `docker-compose.yml` mounts it at `/secrets`:

```
parent-folder/
├── Poisson/                       # this repo
└── secrets/
    ├── llm-service-account.json   # llm-rag, rag-service: Vertex AI (Gemini) + gs://rag-regulation-docs
    ├── data-service-account.json  # model servers, location-service, image/zero-shot/CNN pipelines: gs://poisson-app
    ├── deployment.json            # src/deployment: GKE, Artifact Registry, Pulumi state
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
- **Without GCP access** (no keys, no model download): `docker compose -f docker-compose.ci.yml up -d --build --wait` starts the frontend (http://localhost:8080), the API (http://localhost:9000) and location-service, with stand-ins for the fish identifier, the detector and the chat that give fixed answers. The system tests use this setup.

Stop with Ctrl+C or `docker compose down`.

## Running the pipelines

Pipeline containers are in the `pipelines` compose profile, so `docker compose up` doesn't start them. Each folder's `docker-shell.sh` opens a shell in its container (add `--pipeline` to run the whole pipeline first); each component's README has every step.

| Pipeline | Command | Does |
|---|---|---|
| Regulation RAG | `sh src/llm-rag/docker-shell.sh` | Shell with the bucket's `docs/` mounted (gcsfuse, so the container is privileged). `python cli.py --pipeline`: chunk → embed → load ChromaDB; `--publish-index` for production; `--chat` to ask questions |
| Zero-shot | `sh src/zero-shot/docker-shell.sh --pipeline` locally; on Vertex AI, `./scripts/retrain.sh zero-shot --commit <SHA>` in the deployment container | Weights, versioned data, classes and evaluation; publishing a release (`--publish`) is a separate step |
| Detector training | `./scripts/retrain.sh fish-detector` in the deployment container, or `uv run --group vertex python vertex_pipeline.py --submit --publish` in `src/fish-detection` (`--smoke` for a small CPU run) | Vertex AI pipeline: prep → pseudo-label → train → evaluate → publish if it meets the thresholds, logged to W&B |
| Image dataset (CNN) | `sh src/image-preprocessing/docker-shell.sh --pipeline` | download → crop → audit → combine → upload (the combined set alone is ~13 GB) |
| CNN training | `docker compose run --rm cnn-training` | Head + fine-tuning, logged to W&B, uploaded to `gs://poisson-app/models/` |

**Automated retraining and deployment** ([docs/ml-pipeline.md](docs/ml-pipeline.md)): the Retrain workflow starts a model's Vertex AI pipeline when its training code or data changes on `main` (the detector also when its training photos grow by 20%, checked weekly). A model that meets the thresholds is published, and the Promote workflow runs the deployment gate against production, promotes it and deploys it. Automatic retraining runs only while the repository variable `AUTO_RETRAIN` is `true`; Run workflow always works.

**End-to-end pipeline:** one command rebuilds the RAG index, runs the zero-shot pipeline, starts the app and sends a sample photo and questions through it as the web app does, checking each answer ([pipeline/README.md](pipeline/README.md)):

```bash
docker compose --profile pipeline up --build --exit-code-from pipeline-check
```

The last step (`pipeline/check.py`) can also check a deployed app: `API_URL=<API URL> docker compose --profile pipeline run --rm --no-deps pipeline-check`.

## Deploying to Kubernetes (GKE)

Production runs on a GKE cluster at **https://poisson.lol**. Pulumi creates the static IP, the images and the cluster; Kubernetes YAML describes the six services; a GKE Gateway (Google's load balancer) sends `/api/*` to the API and everything else to the web app. Each service acts as its own Google service account through Workload Identity, so no key files are in the cluster. The API scales between 2 and 6 pods with its CPU (HorizontalPodAutoscaler), and every service keeps at least one pod running, so there are no cold starts.

From `src/deployment`:

```bash
./docker-shell.sh                 # the deployment container: gcloud, kubectl, Pulumi; needs secrets/deployment.json
./scripts/deploy-app.sh           # build the images that changed and roll them out
kubectl -n poisson get pods,hpa   # look around
```

Every change merged into `main` that touches a service is deployed this way by `.github/workflows/deploy-app.yml`, after CI passes. First-time setup, HTTPS, the scaling demo, model versions and costs: [src/deployment/README.md](src/deployment/README.md).

## Deploying to Cloud Run

The same services also deploy to Cloud Run, each scaling to zero. `deploy.sh` builds each image with Cloud Build, stores it in Artifact Registry (`us-central1-docker.pkg.dev/ac215-poisson/poisson`) and deploys it to `us-central1`. Images are tagged with the last commit that changed their folder, and an existing image isn't rebuilt (`FORCE_BUILD=1` rebuilds anyway). With `gcloud` logged in, from the repo root:

```bash
./deploy.sh setup             # once: APIs, the image repository, service accounts and roles, Firestore, the corrections bucket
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

- **Access:** each service runs as its own service account with only the roles it needs. api-service may invoke the private services and sends a Google ID token with each request.
- **Pinned data:** rag-service serves `RAG_INDEX` (default: the index named in `deploy.sh`) and the zero-shot services `ZERO_SHOT_RELEASE` (the newest release at deploy time, then pinned), so publishing a new index or release changes nothing until it's deployed.
- **Cold starts:** after idling, the first photo waits up to a couple of minutes while zero-shot-deploy loads BioCLIP 2. Keep one warm with `gcloud run services update zero-shot-deploy --min-instances 1 --project ac215-poisson --region us-central1`.

### Regulation refresh (Cloud Run Job)

`rag-refresh` keeps the regulation documents current and adds states without anyone looking up links: a discovery agent searches every state's agency sites, the changes it's confident about are applied, the documents are downloaded and versioned with DVC, and a new index is built, checked by a gate (no lost states or chunks) and published. It then opens a pull request with the new `.dvc` files, `regional_regulations.csv` and a report. Users see the new index only after the PR is merged and the index deployed. It runs at 06:00 ET on the 1st of each month (Cloud Scheduler; 2 CPU, 4 GiB, 8 h timeout). Details: [src/llm-rag/README.md](src/llm-rag/README.md#scheduled-refresh-cloud-run-job).

## Running on a GCP VM

On a Compute Engine VM whose service account can use Vertex AI and both buckets, stack `docker-compose.gcp.yml` on the base file: the containers use the VM's credentials (no key files except `wandb.txt`) and its NVIDIA GPUs.

```bash
docker compose -f docker-compose.yml -f docker-compose.gcp.yml up -d --build
```

Allow the page's origin in a `.env` file at the repo root, `ALLOWED_ORIGINS=http://<VM external IP>:8080`, and open ports 8080 and 9000 in the firewall. The same `-f ... -f ...` prefix works for `run` and the end-to-end pipeline. On a VM without a GPU, or as a user other than ID 1000, see [Troubleshooting](#troubleshooting).

## Using the API

The API is public; the other services are only reachable through it. On the cluster it's under `/api`:

```bash
API=https://poisson.lol/api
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

Every endpoint, its fields and error codes: [src/api-service/README.md](src/api-service/README.md) and [docs/design.md](docs/design.md#6-api-contract); interactive docs at http://localhost:9000/docs when running locally.

## Monitoring

GKE and Cloud Run send everything the services print to **Cloud Logging**, and record request counts, latencies, CPU and memory as **metrics**.

| What | Source | Contents |
|---|---|---|
| **Every API request** (not `/health`) | `src/api-service/api/monitoring.py`, one structured JSON entry each | `request_id` (also the `X-Request-ID` header), `method`, `path`, `status`, `latency_ms`; each downstream call's status and latency; per endpoint, e.g. `/predict`: species, confidence, tier, jurisdiction, model release; `/chat`: species, jurisdiction, question length, sources. Severity `ERROR` for 5xx, `WARNING` for 429. Never the question's text, the photo or the caller's IP |
| **Unexpected errors** | the same entries, with the stack trace | grouped in **Error Reporting** |
| Each chat answer | rag-service | the states searched, species, chunks retrieved and cited |
| Startup | every service | the model, release or index loaded |

**Logs Explorer** (project `ac215-poisson`) searches, e.g. failed API requests: `jsonPayload.status>=500` on the api-service container. Other useful queries: `jsonPayload.path="/chat" AND jsonPayload.latency_ms>10000` (slow answers), `jsonPayload.path="/predict" AND jsonPayload.confirmed=false` (photos the model couldn't confirm), `jsonPayload.feedback=true` (species corrections), `jsonPayload.request_id="<X-Request-ID>"` (one request). On the cluster, `kubectl -n poisson logs deploy/api-service`; locally, `docker compose logs api-service`. Vertex AI pipeline runs have per-step logs under **Vertex AI → Pipelines**.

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
| `ALLOWED_ORIGINS` | `http://localhost:8080,http://127.0.0.1:8080` | api-service: browser origins allowed (CORS) |
| `GOOGLE_CLIENT_ID`, `SIGN_IN_REQUIRED`, `ALLOWED_DOMAINS`, `ALLOWED_EMAILS` | empty (sign-in off) | api-service and frontend: turn on "Sign in with Google", make it required, and say who may sign in ([src/api-service](src/api-service/README.md#sign-in)) |

api-service reaches the other services through `ZERO_SHOT_DEPLOY_URL`, `CNN_DEPLOY_URL`, `DETECTOR_URL`, `LOCATION_SERVICE_URL` and `RAG_SERVICE_URL`; its other settings are in [its README](src/api-service/README.md#configuration). Chat settings (models, prompt, chunking, retrieval) are in `src/llm-rag/rag_config.py` ([Tuning the RAG](src/llm-rag/README.md#tuning-the-rag)). Cluster settings are in `src/deployment/k8s/base/config.yaml` and `scripts/deploy-k8s.sh`; Cloud Run settings at the top of `deploy.sh`.

## Data and versioning

| Location | Contents |
|---|---|
| `gs://rag-regulation-docs/docs/` | Regulation documents: `title50/`, `regional_regulations/` |
| `gs://rag-regulation-docs/chromadb/index_<timestamp>/` | Published regulation indexes, each with the species lists it was tagged with; `chromadb/LATEST` names the newest |
| `gs://rag-regulation-docs/refresh/` | The refresh job's state between runs and each run's report and agent traces |
| `gs://poisson-app/models/zero-shot/release_<timestamp>/` | Zero-shot releases: classes, text features, jurisdictions, evaluation scores |
| `gs://poisson-app/models/bioclip-2/` | BioCLIP 2 weights (pinned revision) |
| `gs://poisson-app/models/fish-detector/` | Detector runs (ONNX, metrics) |
| `gs://poisson-app/vertex-pipelines/`, `gs://poisson-app/eval/` | Vertex AI pipeline artifacts; the identifier's test bundle |
| `gs://poisson-app/combined/`, `gs://poisson-app/models/experiment_<timestamp>/` | CNN dataset and trained CNNs |
| `gs://<bucket>/dvc_store/` | DVC versions of the data in each bucket |

Each data version is a Git tag at the commit with the matching `.dvc` file:

| Tags | Data (`.dvc` file) | Current |
|---|---|---|
| `rag_docs_v*` | Regulation documents (`src/llm-rag/docs.dvc`) | `rag_docs_v6` |
| `species_v*` | Species lists and per-chunk species mentions (`src/llm-rag/species.dvc`) | `species_v3` |
| `zero_shot_data_v*` | GBIF, FishBase and map data (`src/zero-shot/{gbif,fishbase,geo}.dvc`) | `zero_shot_data_v2` |
| `dataset_v*` | CNN image dataset (`src/image-preprocessing/data/processed/combined.dvc`) | `dataset_v2`: 25 classes, 57,627 crops |

The regulation documents are eCFR Title 50 (Parts 600–699, 32, 223, 224 and 300; 1,239 sections), two federal guides, and 198 state and regional documents (listed in `src/llm-rag/regs_data_input/regional_regulations.csv`) covering 52 of the 61 states, territories and federal-waters regions the refresh job tracks (`state_agencies.csv`). The refresh job proposes the next `rag_docs_v*` and `species_v*` versions in its pull request.

Retrieve a version with `dvc get` (with credentials that can read the bucket), e.g.:

```bash
dvc get https://github.com/Poisson-FishApp/AC215_Poisson src/llm-rag/species/species.csv --rev species_v3 -o species.csv
```

Tags made before the code moved into `src/` (`dataset_v1`, `dataset_v2`, `rag_docs_v2`) use paths without `src/`. The ChromaDB server's data and the chunk and embedding files (`src/llm-rag/docker-volumes/`, `outputs/`) are local only; rebuild them with `python cli.py --pipeline`.

## Testing and CI/CD

Every push and pull request runs the [CI pipeline](.github/workflows/ci.yml) on GitHub Actions: lint (Ruff, ESLint), build each service's test image, then unit, integration and system tests with coverage (at least 70% for each backend service). Results and coverage reports are on the run's page under **Actions**. Strategy, what each test covers and every way to run them: **[docs/testing.md](docs/testing.md)**.

| Tests | Where | Run (from the repo root) |
|---|---|---|
| Unit and integration, per service | `src/{api-service,location-service,detector-service,zero-shot-deploy,llm-rag}/tests/{unit,integration}/` | `cd src/api-service && uv run pytest` (same in each folder); or as CI does: `docker build --target test -t poisson-api-service:test src/api-service && docker run --rm poisson-api-service:test` |
| System: the user flows across the running app | `src/api-service/tests/system/` | `docker compose -f docker-compose.ci.yml up -d --build --wait`, then `mkdir -p test-results && docker compose -f docker-compose.ci.yml run --rm system-tests`, then `docker compose -f docker-compose.ci.yml down` |
| Frontend | `src/frontend/src/**/*.test.js(x)` | `cd src/frontend && npm ci && npm test` |
| Lint and format | `ruff.toml`, `src/frontend/eslint.config.js` | `pre-commit run --all-files` (once: `pip install pre-commit && pre-commit install`) |

None of these need GCP keys: the services they don't run are stubbed. The real models and the regulation chat are checked by the end-to-end pipeline ([`pipeline/`](pipeline/README.md)).

| Workflow | Runs on | Does |
|---|---|---|
| [`ci.yml`](.github/workflows/ci.yml) | every push and pull request | lint, build, tests, coverage |
| [`deploy-app.yml`](.github/workflows/deploy-app.yml) | merge into `main`, after CI | builds the changed images and rolls them out on GKE |
| [`retrain.yml`](.github/workflows/retrain.yml) | model code or data changes on `main`; weekly detector data check; by hand | submits the model's Vertex AI pipeline |
| [`promote-model.yml`](.github/workflows/promote-model.yml) | a pipeline published a model | registers it, runs the deployment gate, promotes and deploys it |
| [`classes-refresh.yml`](.github/workflows/classes-refresh.yml) | the identifier's pipeline proposed new classes | opens a pull request with them |

**Model validation.** A model version reaches users only if its scores meet the thresholds in [`src/deployment/model_thresholds.json`](src/deployment/model_thresholds.json) and are no worse than production's beyond a small allowance; the pipelines also refuse to publish a model below the thresholds, and the regulation refresh has its own index gate. Details: **[docs/model-validation.md](docs/model-validation.md)**.

## Known limitations

- Photos of a person holding a fish can mislead the classifier; the auto-crop helps. Species no regulation covers get "cannot confirm".
- For places without documents, the chat says so and answers from federal rules only.
- Title 50 chunks have no species tags, so species-specific federal rules only come up through the untagged half of the search; federal documents aren't filtered by region.
- A species name containing a state name ("Florida pompano") is read as that state in a question.
- Species corrections from `/feedback` are stored but not yet used to score or retrain the models.
- Phone browsers strip GPS from photos, so a photo's place comes from the phone's location only when it was just taken (and location is allowed); an older photo without GPS needs a place chosen by hand. iPhone Safari may ask for location permission again in each session unless it's set to **Allow** for the site.
- Poisson gives guidance, not legal advice: anglers should confirm with the official source it cites.

## Troubleshooting

- **"port is already allocated"** or **"container name ... is already in use"**: a leftover container. Find it with `docker ps -a`, then `docker stop <name>` / `docker rm <name>` (data in `src/llm-rag/docker-volumes` is kept).
- **The chat says "Sorry, something went wrong"**: the API isn't running, or the page's address isn't in `ALLOWED_ORIGINS`. The browser's developer console shows the exact error.
- **Photos get "The fish identifier is not available right now"**: `zero-shot-deploy` is still loading or stopped; check `docker compose logs zero-shot-deploy` (a missing key or no published release stops it).
- **`could not mount gs://rag-regulation-docs/docs`** in the llm-rag container: the key is missing from `../secrets` or can't access the bucket.
- **On a VM: `could not select device driver "nvidia"`**: Docker can't use a GPU there. Override the GPU requests with a file containing `services: {zero-shot-cli: {deploy: !reset {}}, zero-shot-deploy: {deploy: !reset {}}, pipeline-zero-shot: {deploy: !reset {}}}` (`-f nogpu.yml`).
- **On a VM: `Permission denied` writing to the repo from a container**: the containers run as user ID 1000; if your account has another ID, add `--user root` to `docker compose run` and `sudo chown -R $USER:$USER ~/Poisson` afterwards.
- **`$'\r': command not found`** in a `.sh` script: Windows line endings. Fix with `sed -i 's/\r$//' <script>`; to stop it, add `*.sh text eol=lf` to `.git/info/attributes`.
